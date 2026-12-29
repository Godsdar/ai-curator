"""IMITATION of the Bitrix24 REST API: only the four methods our adapter calls.

Written from the documentation, never compared with a real portal. It can do what makes a real
CRM dangerous: be slow, refuse, fail, and create a deal but lose the answer.

    uvicorn mocks.bitrix:app --port 8000
    BITRIX_WEBHOOK_URL=http://localhost:8000/rest/1/imitation/
"""

import asyncio
import json
from collections import defaultdict, deque
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

USER, CODE = "1", "imitation"
V3 = "BITRIX_REST_V3_EXCEPTION_"
# What a new portal has: one pipeline with its stages, one more pipeline, two employees.
STAGES = {0: ["NEW", "WON", "LOSE"], 9: ["C9:NEW", "C9:WON", "C9:LOSE"]}
EMPLOYEES = {1, 7}
FIELDS = {
    "crm.contact.add": {"name", "lastName", "email", "phone", "originatorId", "originId"},
    "crm.deal.add": {
        *("title", "contactsId", "originatorId", "originId", "comments"),
        *("categoryId", "stageId", "assignedById"),
    },
}


class Failure(StrEnum):
    # Works, but answers after `delay` seconds.
    SLOW = "slow"
    # Refuses because of too many requests. Nothing is created.
    LIMIT = "limit"
    # Breaks before doing anything.
    ERROR = "error"
    # Does the work, then the connection breaks.
    LOST = "lost"


class FakeBitrix:
    def __init__(self) -> None:
        self.contacts: list[dict[str, Any]] = []
        self.deals: list[dict[str, Any]] = []
        # What happens to the next calls of a method, one entry per call.
        self.failures: defaultdict[str, deque[Failure | None]] = defaultdict(deque)
        self.delay = 0.0
        # A new deal is not found by the search: an index that lags, or missing rights.
        self.search_is_blind = False
        self.keeps_idempotency_keys = True
        # An error instead of any answer: status and body.
        self.refusal: tuple[int, dict[str, Any]] | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._answers: dict[tuple[str, str], tuple[str, Any]] = {}
        self.app = FastAPI(title="Imitation of Bitrix24", docs_url=None, redoc_url=None)
        self.app.post("/rest/api/{user}/{code}/{method}")(self._current)
        self.app.post("/rest/{user}/{code}/{method}")(self._previous)
        # Not a part of Bitrix24: shows a developer what has been created.
        self.app.get("/imitation")(self._show)

    async def _show(self) -> dict[str, Any]:
        return {"deals": self.deals, "contacts": self.contacts}

    async def _current(self, user: str, code: str, method: str, request: Request) -> Response:
        """REST 3.0: errors are objects, names of fields are strict."""
        actions = {
            "crm.contact.add": self._add_contact,
            "crm.deal.add": self._add_deal,
            "crm.deal.list": self._list_deals,
        }
        if (user, code) != (USER, CODE):
            return _refuse(401, f"{V3}ACCESSDENIEDEXCEPTION")
        if method not in actions:
            return _refuse(404, f"{V3}METHODNOTFOUNDEXCEPTION")
        body = await request.json()
        key = request.headers.get("Idempotency-Key")
        return await self._answer(method, body, lambda: self._once(method, body, key, actions))

    async def _previous(self, user: str, code: str, method: str, request: Request) -> Response:
        """The previous version: errors are strings."""
        if (user, code) != (USER, CODE):
            return JSONResponse(
                {"error": "INVALID_CREDENTIALS", "error_description": "Invalid credentials"}, 401
            )
        if method != "crm.duplicate.findbycomm":
            return JSONResponse(
                {"error": "ERROR_METHOD_NOT_FOUND", "error_description": "Method not found!"}, 404
            )
        body = await request.json()
        return await self._answer(method, body, lambda: _result(self._find_contacts(body)))

    async def _answer(self, method: str, body: dict[str, Any], act: Any) -> Response:
        self.calls.append((method, body))
        planned = self.failures[method]
        failure = planned.popleft() if planned else None
        if self.refusal:
            return JSONResponse(self.refusal[1], self.refusal[0])
        if failure == Failure.LIMIT:
            text = {"error": "QUERY_LIMIT_EXCEEDED", "error_description": "Too many requests"}
            return JSONResponse(text, 503)
        if failure == Failure.ERROR:
            return Response("<html>Internal Server Error</html>", 500, media_type="text/html")
        answer: Response = act()
        if failure == Failure.LOST:
            # Promises more bytes than it sends, so the server has to cut the connection.
            return Response(b"", headers={"Content-Length": "1000"})
        await asyncio.sleep(self.delay if failure == Failure.SLOW else 0)
        return answer

    def _once(self, method: str, body: dict[str, Any], key: str | None, actions: Any) -> Response:
        """The same key returns the stored answer. Only successful answers are stored."""
        same = json.dumps(body, sort_keys=True)
        if key and self.keeps_idempotency_keys and (method, key) in self._answers:
            stored, result = self._answers[method, key]
            if stored != same:
                return _refuse(422, f"{V3}IDEMPOTENCYKEYREUSEDEXCEPTION")
            return _result(result, {"Idempotent-Replayed": "true"})
        answer = actions[method](body)
        if isinstance(answer, Response):
            return answer
        if key:
            self._answers[method, key] = same, answer
        return _result(answer)

    def _list_deals(self, body: dict[str, Any]) -> Any:
        found = [] if self.search_is_blind else self.deals
        for field, _, value in body["filter"]:
            found = [deal for deal in found if deal.get(field) == value]
        found = sorted(found, key=lambda deal: int(deal["id"]))[: body["pagination"]["limit"]]
        return {"items": [{name: deal[name] for name in body["select"]} for deal in found]}

    def _add_deal(self, body: dict[str, Any]) -> Any:
        fields = body["fields"]
        pipeline = fields.get("categoryId", 0)
        stages = STAGES.get(pipeline, [])
        contacts = {contact["id"] for contact in self.contacts}
        checks = {
            "categoryId": pipeline in STAGES,
            "stageId": fields.get("stageId", next(iter(stages), None)) in stages,
            "assignedById": fields.get("assignedById", 1) in EMPLOYEES,
            "contactsId": set(fields.get("contactsId", [])) <= contacts,
            "title": len(fields.get("title", "")) <= 255,
        }
        return self._add("crm.deal.add", fields, checks, self.deals)

    def _add_contact(self, body: dict[str, Any]) -> Any:
        fields = body["fields"]
        checks = {
            "name": bool(fields.get("name") or fields.get("lastName")),
            "lastName": len(fields.get("lastName", "")) <= 50,
            "email": all("@" in item["value"] for item in fields.get("email", [])),
        }
        return self._add("crm.contact.add", fields, checks, self.contacts)

    @staticmethod
    def _add(
        method: str, fields: dict[str, Any], checks: dict[str, bool], table: list[dict[str, Any]]
    ) -> Any:
        if fields.keys() - FIELDS[method]:
            return _refuse(400, f"{V3}UNKNOWNDTOPROPERTYEXCEPTION")
        if wrong := [name for name, is_right in checks.items() if not is_right]:
            return _refuse(400, f"{V3}VALIDATION_DTOVALIDATIONEXCEPTION", wrong)
        table.append({"id": len(table) + 101, **fields})
        return {"id": table[-1]["id"]}

    def _find_contacts(self, body: dict[str, Any]) -> Any:
        """Compares exactly: how a real portal compares phones is not documented."""
        kind = body["type"].lower()
        found = [
            contact["id"]
            for contact in self.contacts
            if {item["value"] for item in contact.get(kind, [])} & set(body["values"])
        ]
        return {"CONTACT": found} if found else []


def _result(result: Any, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse({"result": result, "time": {"duration": 0.01}}, headers=headers)


def _refuse(status: int, code: str, fields: list[str] | None = None) -> Response:
    error: dict[str, Any] = {"code": code, "message": "imitation of a refusal"}
    if fields:
        error["validation"] = [{"field": name, "message": "wrong value"} for name in fields]
    return JSONResponse({"error": error}, status)


app = FakeBitrix().app
