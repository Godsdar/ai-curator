from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.schemas import Request

Name = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class ChoiceIn(Request):
    provider: Name
    model: Name


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    model: str
    # The texts leave the school.
    is_external: bool
    # Dollars per million tokens. Empty for a local model.
    input_price: Decimal | None
    output_price: Decimal | None


class SettingsOut(BaseModel):
    """Whether there is a key, and never the key itself."""

    current: ModelOut
    available: list[ModelOut]
    # The model an administrator has chosen, if it cannot be used now and another one answers.
    missing: str | None
    has_key: bool
    spent_today_usd: Decimal
    daily_limit_usd: float


class CheckOut(BaseModel):
    model: str
    ok: bool
    latency_ms: int
    message: str
