"""Classification and persisted document-intelligence result models."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from liquidtrade.models.document_schemas import DocumentData, DocumentType
from liquidtrade.models.evidence import EvidenceField
from liquidtrade.models.pdf_document import PDFExtractionStatus


class ClassificationStatus(StrEnum):
    CLASSIFIED = "classified"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


class ExtractionStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    OCR_REQUIRED = "ocr_required"
    UNKNOWN_DOCUMENT = "unknown_document"
    FAILED = "failed"


class ClassificationIndicator(BaseModel):
    phrase: str = Field(min_length=1)
    candidate_type: DocumentType
    page_number: int = Field(ge=1)


class DocumentClassification(BaseModel):
    document_type: DocumentType
    status: ClassificationStatus
    supporting_indicators: list[ClassificationIndicator] = Field(
        default_factory=list
    )


class DocumentExtractionResult(BaseModel):
    extraction_id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    source_document_id: str
    source_filename: str
    document_type: DocumentType
    classification: DocumentClassification
    extraction_status: ExtractionStatus
    pdf_status: PDFExtractionStatus
    page_count: int = Field(ge=0)
    structured_document: DocumentData | None = None
    evidence_fields: list[EvidenceField] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    extracted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def validate_source_references(self) -> "DocumentExtractionResult":
        if self.classification.document_type is not self.document_type:
            raise ValueError("Classification type must match extraction type")
        if self.structured_document is not None:
            if self.structured_document.document_type is not self.document_type:
                raise ValueError("Structured data type must match extraction type")
        for evidence in self.evidence_fields:
            if evidence.source_document_id != self.source_document_id:
                raise ValueError("Evidence must reference this source document")
            if evidence.source_filename != self.source_filename:
                raise ValueError("Evidence filename must match its source document")
            if evidence.page_number is not None and evidence.page_number > self.page_count:
                raise ValueError("Evidence page number exceeds the PDF page count")
        return self
