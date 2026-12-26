"""Deterministic cross-document consistency checks for export document packs."""

from collections import defaultdict
import re
from uuid import uuid4

from pydantic import BaseModel, Field

from liquidtrade.models import (
    DocumentExtractionResult,
    DocumentType,
    VerificationStatus,
)


class DocumentAuditCheck(BaseModel):
    """One explainable consistency or completeness finding."""

    finding_id: str = Field(default_factory=lambda: str(uuid4()))
    check_type: str
    severity: str
    message: str
    field_name: str | None = None
    document_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    observed_values: dict[str, str] = Field(default_factory=dict)
    token_similarity: float | None = Field(default=None, ge=0, le=1)


class DocumentAuditResult(BaseModel):
    checks: list[DocumentAuditCheck] = Field(default_factory=list)
    compared_field_count: int = Field(ge=0)
    missing_document_types: list[DocumentType] = Field(default_factory=list)


_REQUIRED_DOCUMENT_TYPES = (
    DocumentType.COMMERCIAL_INVOICE,
    DocumentType.PACKING_LIST,
    DocumentType.BILL_OF_LADING,
)

_COMPARISON_RULES: dict[str, frozenset[DocumentType]] = {
    "exporter_name": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "importer_name": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "goods_description": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "shipment_reference": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "quantity": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "unit_of_measure": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "gross_weight": frozenset(
        {DocumentType.PACKING_LIST, DocumentType.BILL_OF_LADING}
    ),
    "net_weight": frozenset(
        {DocumentType.PACKING_LIST, DocumentType.BILL_OF_LADING}
    ),
    "package_count": frozenset(
        {DocumentType.PACKING_LIST, DocumentType.BILL_OF_LADING}
    ),
    "container_number": frozenset(
        {DocumentType.PACKING_LIST, DocumentType.BILL_OF_LADING}
    ),
}
_SEMANTIC_REVIEW_FIELDS = {"goods_description"}
_SEMANTIC_MATCH_THRESHOLD = 0.65


def _semantic_tokens(value: str) -> set[str]:
    """Normalize words conservatively for explainable description comparison."""
    ignored_words = {"the", "of", "and", "for", "goods", "description"}
    tokens = set(re.findall(r"[a-z0-9]+", value.lower())) - ignored_words
    return {
        token[:-1] if len(token) > 3 and token.endswith("s") else token
        for token in tokens
    }


def _minimum_token_similarity(values: list[str]) -> float:
    token_sets = [_semantic_tokens(value) for value in values]
    similarities = []
    for index, left in enumerate(token_sets):
        for right in token_sets[index + 1 :]:
            union = left | right
            similarities.append(len(left & right) / len(union) if union else 1.0)
    return min(similarities, default=0.0)


def audit_document_consistency(
    extractions: list[DocumentExtractionResult],
) -> DocumentAuditResult:
    """Compare confidently extracted fields without inventing missing values.

    The function intentionally performs exact normalized-value comparisons only.
    It raises review findings rather than deciding whether a discrepancy is valid.
    """
    checks: list[DocumentAuditCheck] = []
    present_types = {
        extraction.document_type
        for extraction in extractions
        if extraction.document_type in _REQUIRED_DOCUMENT_TYPES
    }
    missing_types = [
        document_type
        for document_type in _REQUIRED_DOCUMENT_TYPES
        if document_type not in present_types
    ]
    for document_type in missing_types:
        checks.append(
            DocumentAuditCheck(
                check_type="missing_document",
                severity="warning",
                message=(
                    f"{document_type.value.replace('_', ' ').title()} is missing "
                    "from the default export document pack."
                ),
            )
        )

    compared_field_count = 0
    for field_name, supported_types in _COMPARISON_RULES.items():
        values: dict[str, list[tuple[DocumentExtractionResult, str, str]]] = defaultdict(list)
        for extraction in extractions:
            if extraction.document_type not in supported_types:
                continue
            for evidence in extraction.evidence_fields:
                if (
                    evidence.field_name != field_name
                    or evidence.verification_status is not VerificationStatus.EXTRACTED
                    or evidence.normalized_value is None
                ):
                    continue
                values[evidence.normalized_value].append(
                    (extraction, evidence.evidence_id, evidence.extracted_value or "")
                )

        source_ids = {
            extraction.source_document_id
            for matches in values.values()
            for extraction, _, _ in matches
        }
        if len(source_ids) < 2:
            continue
        compared_field_count += 1
        if len(values) == 1:
            continue

        observed_values: dict[str, str] = {}
        evidence_ids: list[str] = []
        for matches in values.values():
            for extraction, evidence_id, raw_value in matches:
                observed_values[extraction.source_filename] = raw_value
                evidence_ids.append(evidence_id)
        raw_values = list(observed_values.values())
        if field_name in _SEMANTIC_REVIEW_FIELDS:
            similarity = _minimum_token_similarity(raw_values)
            if similarity >= _SEMANTIC_MATCH_THRESHOLD:
                checks.append(
                    DocumentAuditCheck(
                        check_type="semantic_match_needs_review",
                        severity="warning",
                        field_name=field_name,
                        message=(
                            f"{field_name.replace('_', ' ').title()} differs in wording "
                            "but has similar normalized tokens; confirm it describes the "
                            "same goods."
                        ),
                        document_ids=sorted(source_ids),
                        evidence_ids=evidence_ids,
                        observed_values=observed_values,
                        token_similarity=similarity,
                    )
                )
                continue
        checks.append(
            DocumentAuditCheck(
                check_type="field_mismatch",
                severity="critical",
                field_name=field_name,
                message=(
                    f"{field_name.replace('_', ' ').title()} has conflicting "
                    "values across export documents."
                ),
                document_ids=sorted(source_ids),
                evidence_ids=evidence_ids,
                observed_values=observed_values,
            )
        )

    return DocumentAuditResult(
        checks=checks,
        compared_field_count=compared_field_count,
        missing_document_types=missing_types,
    )
