"""Uploaded document metadata."""

from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class DocumentRecord(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    document_id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    original_filename: str = Field(min_length=1, max_length=255)
    stored_filename: str = Field(min_length=1, max_length=255)
    storage_path: str
    content_type: str
    size_bytes: int = Field(gt=0)
    is_active: bool = True
    replaces_document_id: str | None = None
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
