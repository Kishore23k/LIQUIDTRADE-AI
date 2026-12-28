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


class ShipmentEventType(StrEnum):
    COMMERCIAL_INVOICE_ISSUE = "commercial_invoice_issue"
    PACKING_LIST_ISSUE = "packing_list_issue"
    BILL_OF_LADING_ISSUE = "bill_of_lading_issue"
    CARGO_RECEIVED = "cargo_received"
    VESSEL_DEPARTURE = "vessel_departure"
    VESSEL_ARRIVAL = "vessel_arrival"
    CUSTOMS_CLEARANCE = "customs_clearance"
    DELIVERY_CONFIRMATION = "delivery_confirmation"


class ShipmentEventCertainty(StrEnum):
    CONFIRMED_DOCUMENTARY = "confirmed_documentary"
    ESTIMATED = "estimated"
    SIMULATED = "simulated"
    UNVERIFIED = "unverified"
    CONFLICTING = "conflicting"


class ShipmentDatePrecision(StrEnum):
    DATE = "date"
    TIMESTAMP = "timestamp"


class ShipmentAssessmentStatus(StrEnum):
    DOCUMENTARY_PROGRESS_SUPPORTED = "DOCUMENTARY_PROGRESS_SUPPORTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"


class ShipmentChronologyEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    workflow_id: str
    event_type: ShipmentEventType
    event_date: str
    date_precision: ShipmentDatePrecision
    certainty: ShipmentEventCertainty
    source_document_id: str
    evidence_id: str
    source_filename: str
    source_page: int | None = Field(default=None, ge=1)
    original_source_text: str = Field(min_length=1)
    assessment_explanation: str = Field(min_length=1)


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
