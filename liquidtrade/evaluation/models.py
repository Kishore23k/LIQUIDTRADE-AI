"""Ground-truth and benchmark data models."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class DatasetSource(StrEnum):
    SYNTHETIC = "synthetic"
    AUTHORISED_REAL = "authorised_real"


class AnnotationStatus(StrEnum):
    DRAFT = "draft"
    HUMAN_VERIFIED = "human_verified"
    CONFLICTING = "conflicting"


class GroundTruthField(BaseModel):
    field_name: str = Field(min_length=1)
    correct_value: str | None = None
    normalized_value: str | None = None
    source_document_id: str
    page_number: int | None = Field(default=None, ge=1)
    evidence_text: str | None = None
    expected_certainty: str = "extracted"
    ambiguous: bool = False
    conflicting: bool = False


class GroundTruthDiscrepancy(BaseModel):
    discrepancy_id: str = Field(min_length=1)
    scope_document_ids: list[str] = Field(default_factory=list)
    type: str = Field(min_length=1)
    description: str
    source_document_ids: list[str] = Field(default_factory=list)


class GroundTruthShipmentEvent(BaseModel):
    event_type: str
    event_date: str | None = None
    expected_certainty: str
    source_document_id: str
    evidence_id: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    evidence_text: str | None = None


class BenchmarkDocument(BaseModel):
    document_id: str = Field(min_length=1)
    document_type: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    layout_category: str = "text_pdf"
    pdf_text: str | None = None
    content_path: str | None = None
    ground_truth_fields: list[GroundTruthField] = Field(default_factory=list)

    @model_validator(mode="after")
    def requires_document_source(self) -> "BenchmarkDocument":
        if self.pdf_text is None and self.content_path is None:
            raise ValueError("Benchmark document requires pdf_text or content_path")
        return self


class BenchmarkCase(BaseModel):
    benchmark_id: str = Field(min_length=1)
    package_id: str = Field(min_length=1)
    dataset_source: DatasetSource
    layout_category: str = "mixed"
    documents: list[BenchmarkDocument] = Field(default_factory=list)
    expected_discrepancies: list[GroundTruthDiscrepancy] = Field(default_factory=list)
    expected_shipment_events: list[GroundTruthShipmentEvent] = Field(default_factory=list)
    expected_review_outcome: str
    annotation_status: AnnotationStatus
    ground_truth_reviewer_reference: str = Field(min_length=1)
    human_review_notes: str | None = None
    manual_review_duration_seconds: float | None = Field(default=None, ge=0)
    agent_assisted_review_duration_seconds: float | None = Field(
        default=None,
        ge=0,
    )
