"""Deterministic, local tools exposed to agents through the registry."""

from pydantic import BaseModel, Field

from liquidtrade.models import DocumentExtractionResult, DocumentRecord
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


class ProcessDocumentsOutput(BaseModel):
    extractions: list[DocumentExtractionResult] = Field(default_factory=list)


class AuditDocumentsInput(BaseModel):
    documents: list[DocumentRecord] = Field(default_factory=list)


class AuditDocumentsOutput(BaseModel):
    audit: DocumentAuditResult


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
