"""Source-linked evidence for an extracted document field."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class ExtractionMethod(StrEnum):
    LABEL_PATTERN = "label_pattern"
    AI = "ai"
    OCR = "ocr"
    MANUAL = "manual"


class VerificationStatus(StrEnum):
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    MISSING = "missing"


class EvidenceField(BaseModel):
    evidence_id: str = Field(default_factory=lambda: str(uuid4()))
    field_name: str = Field(min_length=1, max_length=100)
    extracted_value: str | None = None
    normalized_value: str | None = None
    source_document_id: str
    source_filename: str = Field(min_length=1, max_length=255)
    page_number: int | None = Field(default=None, ge=1)
    bounding_box: tuple[float, float, float, float] | None = None
    extraction_method: ExtractionMethod
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    verification_status: VerificationStatus
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def validate_evidence_location(self) -> "EvidenceField":
        if self.bounding_box is not None:
            x0, y0, x1, y1 = self.bounding_box
            if x1 < x0 or y1 < y0:
                raise ValueError("Bounding box coordinates must be ordered")
            if self.page_number is None:
                raise ValueError("A bounding box requires a source page number")
        if self.verification_status is VerificationStatus.MISSING:
            if self.extracted_value is not None or self.normalized_value is not None:
                raise ValueError("Missing evidence cannot contain an extracted value")
            if self.page_number is not None or self.bounding_box is not None:
                raise ValueError("Missing evidence cannot claim a source location")
        elif self.extracted_value is None:
            raise ValueError("Non-missing evidence requires an extracted value")
        return self
