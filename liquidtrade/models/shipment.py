"""Shipment case data models."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ShipmentStatus(StrEnum):
    CREATED = "created"
    DOCUMENTS_RECEIVED = "documents_received"
    IN_REVIEW = "in_review"
    COMPLETED = "completed"


class ShipmentCase(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    case_id: str = Field(default_factory=lambda: str(uuid4()))
    organization_id: str | None = None
    case_reference: str = Field(default_factory=lambda: f"LT-{uuid4().hex[:8].upper()}")
    exporter_name: str = Field(min_length=1, max_length=200)
    buyer_name: str | None = Field(default=None, max_length=200)
    commodity: str | None = Field(default=None, max_length=200)
    origin: str | None = Field(default=None, max_length=200)
    destination: str | None = Field(default=None, max_length=200)
    status: ShipmentStatus = ShipmentStatus.CREATED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("exporter_name")
    @classmethod
    def exporter_name_must_not_be_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Exporter name must not be blank")
        return normalized
