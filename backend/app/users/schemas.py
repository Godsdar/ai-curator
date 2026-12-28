import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from app.users.models import Role

Email = Annotated[EmailStr, AfterValidator(str.lower)]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# The upper bound keeps a huge password from tying up the processor.
NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=128)]


class UserOut(BaseModel):
    """Fields that may leave the server. password_hash is not here and must never be."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    is_active: bool
    is_demo: bool
    created_at: datetime


class UserPage(BaseModel):
    items: list[UserOut]
    total: int


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    full_name: FullName
    role: Role
    password: NewPassword


class UserUpdate(BaseModel):
    """Only the fields sent are changed. Explicit null is rejected: the database has none."""

    model_config = ConfigDict(extra="forbid")

    full_name: FullName | None = None
    role: Role | None = None
    is_active: bool | None = None
    password: NewPassword | None = None

    @model_validator(mode="after")
    def reject_nulls(self) -> "UserUpdate":
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("поле не может быть null")
        return self
