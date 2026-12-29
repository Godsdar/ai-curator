import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.materials.models import Kind, Status


class MaterialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_name: str
    kind: Kind
    size_bytes: int
    status: Status
    error_code: str | None
    created_at: datetime
    chunk_count: int = 0


class MaterialList(BaseModel):
    items: list[MaterialOut]


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ordinal: int
    text: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None


class MaterialDetails(MaterialOut):
    # Only the beginning, enough to see whether the text was read correctly.
    chunks: list[ChunkOut]
