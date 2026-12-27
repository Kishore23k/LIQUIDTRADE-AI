"""Case-level document-pack completeness and readiness tracking."""

from enum import StrEnum

from pydantic import BaseModel, Field

from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentType,
    ExtractionStatus,
    VerificationStatus,
)
from liquidtrade.models.validation_rule import RuleType, ValidationRule


class ChecklistStatus(StrEnum):
    MISSING = "missing"
    VALIDATED = "validated"
    NEEDS_REVIEW = "needs_review"


class ChecklistItem(BaseModel):
    document_type: DocumentType
    status: ChecklistStatus
    sources: list[str] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)


class CaseDocumentChecklist(BaseModel):
    items: list[ChecklistItem] = Field(default_factory=list)
    required_count: int = Field(ge=0)
    uploaded_count: int = Field(ge=0)
    validated_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    needs_review_count: int = Field(ge=0)
    ready_for_submission: bool


def build_case_document_checklist(
    rules: list[ValidationRule],
    extractions: list[DocumentExtractionResult],
    open_critical_findings: int,
) -> CaseDocumentChecklist:
    """Combine active required-document rules and explicit LC document clauses."""
    requirements: dict[DocumentType, list[str]] = {}
    for rule in rules:
        if not rule.is_active or rule.rule_type is not RuleType.REQUIRED_DOCUMENT:
            continue
        document_type = DocumentType(str(rule.configuration["document_type"]))
        requirements.setdefault(document_type, []).append(f"Rule: {rule.name}")

    for extraction in extractions:
        if extraction.document_type is not DocumentType.LETTER_OF_CREDIT:
            continue
        for evidence in extraction.evidence_fields:
            if (
                evidence.field_name == "required_documents"
                and evidence.verification_status is VerificationStatus.EXTRACTED
                and evidence.extracted_value
            ):
                for document_type in _parse_required_document_names(evidence.extracted_value):
                    requirements.setdefault(document_type, []).append(
                        f"LC: {extraction.source_filename}"
                    )

    items: list[ChecklistItem] = []
    for document_type, sources in sorted(requirements.items(), key=lambda item: item[0].value):
        matching = [
            extraction for extraction in extractions if extraction.document_type is document_type
        ]
        if not matching:
            status = ChecklistStatus.MISSING
        elif any(
            extraction.extraction_status is ExtractionStatus.COMPLETED
            for extraction in matching
        ):
            status = ChecklistStatus.VALIDATED
        else:
            status = ChecklistStatus.NEEDS_REVIEW
        items.append(
            ChecklistItem(
                document_type=document_type,
                status=status,
                sources=sources,
                document_ids=[item.source_document_id for item in matching],
            )
        )

    missing_count = sum(item.status is ChecklistStatus.MISSING for item in items)
    validated_count = sum(item.status is ChecklistStatus.VALIDATED for item in items)
    needs_review_count = sum(item.status is ChecklistStatus.NEEDS_REVIEW for item in items)
    return CaseDocumentChecklist(
        items=items,
        required_count=len(items),
        uploaded_count=len(items) - missing_count,
        validated_count=validated_count,
        missing_count=missing_count,
        needs_review_count=needs_review_count,
        ready_for_submission=(
            bool(items)
            and missing_count == 0
            and needs_review_count == 0
            and open_critical_findings == 0
        ),
    )


def _parse_required_document_names(value: str) -> set[DocumentType]:
    normalized = " ".join(value.lower().replace("/", " ").split())
    labels = (
        ("commercial invoice", DocumentType.COMMERCIAL_INVOICE),
        ("packing list", DocumentType.PACKING_LIST),
        ("bill of lading", DocumentType.BILL_OF_LADING),
        ("certificate of origin", DocumentType.CERTIFICATE_OF_ORIGIN),
        ("insurance certificate", DocumentType.INSURANCE_CERTIFICATE),
        ("purchase order", DocumentType.PURCHASE_ORDER),
    )
    return {document_type for label, document_type in labels if label in normalized}
