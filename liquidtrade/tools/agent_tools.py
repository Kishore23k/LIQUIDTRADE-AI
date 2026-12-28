"""Deterministic, local tools exposed to agents through the registry."""

from pydantic import BaseModel, Field

from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentRecord,
    ShipmentChronologyEvent,
)
from liquidtrade.services.document_consistency import DocumentAuditResult


class DocumentManifestInput(BaseModel):
    documents: list[DocumentRecord] = Field(default_factory=list)


class DocumentManifestOutput(BaseModel):
    document_count: int = Field(ge=0)
    pdf_count: int = Field(ge=0)
    image_count: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    evidence_ids: list[str] = Field(default_factory=list)


class ProcessDocumentsInput(BaseModel):
    documents: list[DocumentRecord] = Field(default_factory=list)
    workflow_id: str | None = None


class ProcessDocumentsOutput(BaseModel):
    extractions: list[DocumentExtractionResult] = Field(default_factory=list)


class AuditDocumentsInput(BaseModel):
    documents: list[DocumentRecord] = Field(default_factory=list)
    workflow_id: str | None = None


class AuditDocumentsOutput(BaseModel):
    audit: DocumentAuditResult


class CaseExtractionsInput(BaseModel):
    case_id: str = Field(min_length=1)
    workflow_id: str = Field(min_length=1)


class CaseExtractionsOutput(BaseModel):
    extractions: list[DocumentExtractionResult] = Field(default_factory=list)


class ShipmentEventsInput(BaseModel):
    case_id: str = Field(min_length=1)
    workflow_id: str = Field(min_length=1)
    events: list[ShipmentChronologyEvent] = Field(default_factory=list)


class ShipmentEventsOutput(BaseModel):
    events: list[ShipmentChronologyEvent] = Field(default_factory=list)


def build_document_manifest(
    payload: DocumentManifestInput,
) -> DocumentManifestOutput:
    """Summarize stored document metadata without classifying document contents."""
    documents = payload.documents
    return DocumentManifestOutput(
        document_count=len(documents),
        pdf_count=sum(document.content_type == "application/pdf" for document in documents),
        image_count=sum(document.content_type.startswith("image/") for document in documents),
        total_bytes=sum(document.size_bytes for document in documents),
        evidence_ids=[document.document_id for document in documents],
    )
