import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.applications.models import CrmStatus
from app.core.schemas import Request
from app.users.schemas import Email, FullName


def international(value: str) -> str:
    """+79001234567, whichever way it was typed. The CRM finds people by the phone."""
    # With the dashes that a phone gets when it is copied from a page.
    digits = re.sub(r"[\s().\-\u2010-\u2015]", "", value)
    if re.fullmatch(r"[78]\d{10}", digits, re.ASCII):
        digits = f"+7{digits[1:]}"
    if not re.fullmatch(r"\+[1-9]\d{7,14}", digits, re.ASCII):
        raise ValueError("not a phone number")
    return digits


Phone = Annotated[str, StringConstraints(max_length=40), AfterValidator(international)]


class ApplicationIn(Request):
    course_id: uuid.UUID
    full_name: FullName
    email: Email
    phone: Phone
    # Without the consent there is nothing to save.
    consent: Literal[True]
    idempotency_key: uuid.UUID


class OpenCourse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str


class OpenCourseList(BaseModel):
    items: list[OpenCourse]


class ApplicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    course_title: str = ""
    full_name: str
    email: str
    phone: str
    other_phone: str | None
    created_at: datetime
    crm_status: CrmStatus
    crm_deal_id: str | None
    crm_error: str | None


class ApplicationPage(BaseModel):
    items: list[ApplicationOut]
    total: int
    # Of the whole list, not of this page.
    failed: int
