"""Bitrix24 through an incoming webhook. Decision D51.

Deals and contacts go through REST 3.0. The search for a contact by phone or email exists only
in the previous version, which has another address.
"""

import asyncio
import logging
import re
import time
from collections.abc import Iterable
from typing import Any

import httpx

from app.crm.base import Contact, CrmError, CrmRejected, CrmUnavailable, Deal

logger = logging.getLogger(__name__)
ORIGINATOR = "ai-curator"
# Bitrix24 stops a request after 60 seconds. We wait longer on purpose: if we gave up earlier,
# the deal could appear after our next search for it, and there would be two.
TIMEOUT = httpx.Timeout(65, connect=3)
# The documented limit drains by two requests a second, so at this pace it never fills up.
PAUSE = 0.5

UNAVAILABLE = {
    "QUERY_LIMIT_EXCEEDED": "limit",
    "OPERATION_TIME_LIMIT": "limit",
    "BITRIX_REST_V3_EXCEPTION_RATELIMITEXCEPTION": "limit",
    "BITRIX_REST_V3_EXCEPTION_LIMITER_QUERYTIMELIMITEXCEPTION": "limit",
    # The key of this request has already created something with other settings, but the search
    # did not find it. It is there, so the next search may.
    "BITRIX_REST_V3_EXCEPTION_IDEMPOTENCYKEYREUSEDEXCEPTION": "not_found_yet",
}
REJECTED = {
    "INVALID_CREDENTIALS": "bad_webhook",
    "NO_AUTH_FOUND": "bad_webhook",
    "PORTAL_DELETED": "bad_webhook",
    "ACCESS_DENIED": "no_rest",
    "insufficient_scope": "no_rights",
    "ERROR_METHOD_NOT_FOUND": "no_rights",
    "BITRIX_REST_V3_EXCEPTION_INSUFFICIENTSCOPEEXCEPTION": "no_rights",
    "BITRIX_REST_V3_EXCEPTION_METHODNOTFOUNDEXCEPTION": "no_rights",
}
SETTINGS = {"categoryId", "stageId", "assignedById"}
CONTACT = {"name", "lastName", "phone", "email"}


class Bitrix:
    def __init__(self, webhook_url: str, *, timeout: httpx.Timeout = TIMEOUT, pause: float = PAUSE):
        portal, _, key = webhook_url.rstrip("/").partition("/rest/")
        self._previous = f"{portal}/rest/{key}/"
        self._current = f"{portal}/rest/api/{key}/"
        self._http = httpx.AsyncClient(timeout=timeout)
        self._pause = pause
        self._next_at = 0.0
        self._turn = asyncio.Lock()

    async def close(self) -> None:
        await self._http.aclose()

    async def find_deal(self, origin_id: str) -> str | None:
        result = await self._call(
            "crm.deal.list",
            {
                "select": ["id"],
                "filter": [["originatorId", "=", ORIGINATOR], ["originId", "=", origin_id]],
                "order": {"id": "ASC"},
                "pagination": {"limit": 1},
            },
        )
        try:
            items = result["items"]
            return str(items[0]["id"]) if items else None
        except (TypeError, KeyError, IndexError):
            raise CrmUnavailable("bad_response") from None

    async def create_deal(self, deal: Deal) -> str:
        fields: dict[str, Any] = {
            "title": deal.title[:255],
            "contactsId": [int(deal.contact_id)],
            "originatorId": ORIGINATOR,
            "originId": deal.origin_id,
            "comments": _plain(deal.comment),
            "categoryId": deal.pipeline_id,
            "stageId": deal.stage_id,
            "assignedById": deal.responsible_id,
        }
        return await self._create("crm.deal.add", fields, key=deal.origin_id)

    async def find_contact(self, contact: Contact) -> str | None:
        for kind, values in (("EMAIL", [contact.email]), ("PHONE", _spellings(contact.phone))):
            found = await self._call(
                "crm.duplicate.findbycomm",
                {"entity_type": "CONTACT", "type": kind, "values": values},
                previous=True,
            )
            # An empty answer is a list, a full one is an object.
            if found:
                try:
                    return str(min(found["CONTACT"]))
                except (TypeError, KeyError, ValueError):
                    raise CrmUnavailable("bad_response") from None
        return None

    async def create_contact(self, contact: Contact, *, origin_id: str) -> str:
        first, _, last = contact.full_name.partition(" ")
        fields = {
            "name": first[:50],
            "lastName": last.strip()[:50] or None,
            "email": [{"valueTypeId": "WORK", "value": contact.email}],
            "phone": [{"valueTypeId": "WORK", "value": contact.phone}],
            "originatorId": ORIGINATOR,
            "originId": origin_id,
        }
        return await self._create("crm.contact.add", fields, key=origin_id)

    async def _create(self, method: str, fields: dict[str, Any], *, key: str) -> str:
        # For 24 hours the same key returns the first answer instead of creating a second object.
        headers = {"Idempotency-Key": key}
        given = {name: value for name, value in fields.items() if value is not None}
        result = await self._call(method, {"fields": given}, headers=headers)
        try:
            return str(int(result["id"]))
        except (TypeError, KeyError, ValueError):
            raise CrmUnavailable("bad_response") from None

    async def _call(
        self,
        method: str,
        body: dict[str, Any],
        *,
        previous: bool = False,
        headers: dict[str, str] | None = None,
    ) -> Any:
        await self._wait_for_turn()
        address = self._previous if previous else self._current
        try:
            reply = await self._http.post(address + method, json=body, headers=headers)
        except httpx.HTTPError as exc:
            # "from None" everywhere: a chained error could bring the address into the log.
            logger.warning("no answer", extra={"method": method, "reason": type(exc).__name__})
            raise CrmUnavailable("no_connection") from None
        try:
            answer = reply.json()
        except ValueError:
            answer = None
        # The documentation: look for the "error" key, not at the status or the value.
        if isinstance(answer, dict) and "error" in answer:
            raise _explain(method, reply.status_code, answer["error"])
        if reply.status_code == 200 and isinstance(answer, dict) and "result" in answer:
            return answer["result"]
        logger.warning("strange answer", extra={"method": method, "status": reply.status_code})
        if reply.status_code == 200 or reply.status_code in {408, 429} or reply.status_code >= 500:
            raise CrmUnavailable("bad_response")
        raise CrmRejected("bad_webhook")

    async def _wait_for_turn(self) -> None:
        async with self._turn:
            await asyncio.sleep(self._next_at - time.monotonic())
            self._next_at = time.monotonic() + self._pause


def _explain(method: str, status: int, error: Any) -> CrmError:
    """REST 3.0 sends an object, the previous version and system errors a string."""
    details = error if isinstance(error, dict) else {"code": error}
    code = str(details.get("code") or "")
    fields = set(_fields(details.get("validation")))
    # Without the text of the error: it may repeat the phone and the email.
    extra = {"method": method, "status": status, "crm_code": code, "fields": sorted(fields)}
    logger.warning("the CRM has refused", extra=extra)
    if code in UNAVAILABLE:
        return CrmUnavailable(UNAVAILABLE[code])
    if code in REJECTED:
        return CrmRejected(REJECTED[code])
    if code == "BITRIX_REST_V3_EXCEPTION_ACCESSDENIEDEXCEPTION":
        return CrmRejected("bad_webhook" if status == 401 else "no_rights")
    if status >= 500 or status in {408, 429}:
        return CrmUnavailable("crm_error")
    if fields & SETTINGS:
        return CrmRejected("bad_settings")
    if fields & CONTACT:
        return CrmRejected("bad_contact")
    return CrmRejected("rejected")


def _fields(validation: Any) -> Iterable[str]:
    for item in validation if isinstance(validation, list) else []:
        if isinstance(item, dict) and isinstance(item.get("field"), str):
            # A field inside a list may come as phone[0].value.
            yield re.split(r"[.\[]", item["field"])[0]


def _spellings(phone: str) -> list[str]:
    """How the search compares phones is not documented, so it gets the usual ways to write one."""
    digits = phone.removeprefix("+")
    return [phone, digits, *([f"8{digits[1:]}"] if digits.startswith("7") else [])]


def _plain(text: str) -> str:
    """Comments support BB codes. The text comes from a public form and must stay a text."""
    return text.replace("[", "(").replace("]", ")")
