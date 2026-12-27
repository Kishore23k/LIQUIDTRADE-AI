"""Deterministic cross-document consistency checks for export document packs."""

from collections import defaultdict
from datetime import date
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
    rule_id: str | None = None
    rule_version: int | None = Field(default=None, ge=1)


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
    "exporter_name": frozenset((*_REQUIRED_DOCUMENT_TYPES, DocumentType.PURCHASE_ORDER)),
    "importer_name": frozenset((*_REQUIRED_DOCUMENT_TYPES, DocumentType.PURCHASE_ORDER)),
    "goods_description": frozenset((*_REQUIRED_DOCUMENT_TYPES, DocumentType.PURCHASE_ORDER)),
    "shipment_reference": frozenset(_REQUIRED_DOCUMENT_TYPES),
    "quantity": frozenset((*_REQUIRED_DOCUMENT_TYPES, DocumentType.PURCHASE_ORDER)),
    "unit_of_measure": frozenset((*_REQUIRED_DOCUMENT_TYPES, DocumentType.PURCHASE_ORDER)),
    "currency": frozenset({
        DocumentType.COMMERCIAL_INVOICE,
        DocumentType.PURCHASE_ORDER,
        DocumentType.LETTER_OF_CREDIT,
    }),
    "total_value": frozenset({DocumentType.COMMERCIAL_INVOICE, DocumentType.PURCHASE_ORDER}),
    "port_of_loading": frozenset({DocumentType.BILL_OF_LADING, DocumentType.LETTER_OF_CREDIT}),
    "port_of_discharge": frozenset({DocumentType.BILL_OF_LADING, DocumentType.LETTER_OF_CREDIT}),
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
    *,
    required_document_types: tuple[DocumentType, ...] | None = None,
) -> DocumentAuditResult:
    """Compare confidently extracted fields without inventing missing values.

    The function intentionally performs exact normalized-value comparisons only.
    It raises review findings rather than deciding whether a discrepancy is valid.
    """
    checks: list[DocumentAuditCheck] = []
    required_types = (
        _REQUIRED_DOCUMENT_TYPES
        if required_document_types is None
        else required_document_types
    )
    present_types = {
        extraction.document_type
        for extraction in extractions
        if extraction.document_type in required_types
    }
    missing_types = [
        document_type
        for document_type in required_types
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

    checks.extend(_letter_of_credit_party_checks(extractions))
    checks.extend(_letter_of_credit_required_document_checks(extractions))
    checks.extend(_letter_of_credit_date_checks(extractions))

    return DocumentAuditResult(
        checks=checks,
        compared_field_count=compared_field_count,
        missing_document_types=missing_types,
    )


def _letter_of_credit_party_checks(
    extractions: list[DocumentExtractionResult],
) -> list[DocumentAuditCheck]:
    """Compare invoice parties to the differently named LC applicant/beneficiary fields."""
    checks = []
    comparisons = (
        ("exporter_name", "beneficiary_name", "LC beneficiary"),
        ("importer_name", "applicant_name", "LC applicant"),
    )
    for invoice_field, lc_field, lc_label in comparisons:
        invoice_evidence = _first_evidence(
            extractions, DocumentType.COMMERCIAL_INVOICE, invoice_field
        )
        lc_evidence = _first_evidence(extractions, DocumentType.LETTER_OF_CREDIT, lc_field)
        if invoice_evidence is None or lc_evidence is None:
            continue
        invoice_extraction, invoice_value, invoice_id = invoice_evidence
        lc_extraction, lc_value, lc_id = lc_evidence
        if invoice_value == lc_value:
            continue
        checks.append(
            DocumentAuditCheck(
                check_type="letter_of_credit_party_mismatch",
                severity="critical",
                field_name=invoice_field,
                message=(
                    f"Invoice {invoice_field.replace('_', ' ')} does not match the "
                    f"{lc_label.lower()}."
                ),
                document_ids=[
                    invoice_extraction.source_document_id,
                    lc_extraction.source_document_id,
                ],
                evidence_ids=[invoice_id, lc_id],
                observed_values={
                    invoice_extraction.source_filename: invoice_value,
                    lc_extraction.source_filename: lc_value,
                },
            )
        )
    return checks


def _first_evidence(
    extractions: list[DocumentExtractionResult],
    document_type: DocumentType,
    field_name: str,
) -> tuple[DocumentExtractionResult, str, str] | None:
    for extraction in extractions:
        if extraction.document_type is not document_type:
            continue
        for evidence in extraction.evidence_fields:
            if (
                evidence.field_name == field_name
                and evidence.verification_status is VerificationStatus.EXTRACTED
                and evidence.normalized_value is not None
            ):
                return extraction, evidence.normalized_value, evidence.evidence_id
    return None


def _letter_of_credit_required_document_checks(
    extractions: list[DocumentExtractionResult],
) -> list[DocumentAuditCheck]:
    """Check supported document names explicitly listed in an LC clause."""
    present_types = {extraction.document_type for extraction in extractions}
    checks: list[DocumentAuditCheck] = []
    for extraction in extractions:
        if extraction.document_type is not DocumentType.LETTER_OF_CREDIT:
            continue
        required_evidence = next(
            (
                evidence
                for evidence in extraction.evidence_fields
                if evidence.field_name == "required_documents"
                and evidence.verification_status is VerificationStatus.EXTRACTED
                and evidence.extracted_value
            ),
            None,
        )
        if required_evidence is None:
            continue
        required_types = _parse_lc_required_document_names(required_evidence.extracted_value)
        for required_type in required_types - present_types:
            checks.append(
                DocumentAuditCheck(
                    check_type="lc_required_document_missing",
                    severity="critical",
                    field_name="required_documents",
                    message=(
                        f"Letter of Credit requires {required_type.value.replace('_', ' ').title()}, "
                        "but it is missing from the active document pack."
                    ),
                    document_ids=[extraction.source_document_id],
                    evidence_ids=[required_evidence.evidence_id],
                    observed_values={
                        extraction.source_filename: required_evidence.extracted_value
                    },
                )
            )
    return checks


def _parse_lc_required_document_names(value: str) -> set[DocumentType]:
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


def _letter_of_credit_date_checks(
    extractions: list[DocumentExtractionResult],
) -> list[DocumentAuditCheck]:
    """Check explicit LC shipment and expiry dates against shipment evidence."""
    checks: list[DocumentAuditCheck] = []
    for lc in (
        extraction
        for extraction in extractions
        if extraction.document_type is DocumentType.LETTER_OF_CREDIT
    ):
        latest = _first_evidence([lc], DocumentType.LETTER_OF_CREDIT, "latest_shipment_date")
        expiry = _first_evidence([lc], DocumentType.LETTER_OF_CREDIT, "expiry_date")
        if latest is not None and expiry is not None:
            _, latest_value, latest_id = latest
            _, expiry_value, expiry_id = expiry
            if _iso_date(latest_value) > _iso_date(expiry_value):
                checks.append(
                    DocumentAuditCheck(
                        check_type="lc_invalid_date_window",
                        severity="critical",
                        field_name="latest_shipment_date",
                        message="LC latest shipment date is after its expiry date.",
                        document_ids=[lc.source_document_id],
                        evidence_ids=[latest_id, expiry_id],
                        observed_values={
                            lc.source_filename: (
                                f"latest shipment {latest_value}; expiry {expiry_value}"
                            )
                        },
                    )
                )
        if latest is None:
            continue
        _, latest_value, latest_id = latest
        latest_date = _iso_date(latest_value)
        for bill in (
            extraction
            for extraction in extractions
            if extraction.document_type is DocumentType.BILL_OF_LADING
        ):
            shipment = _first_evidence([bill], DocumentType.BILL_OF_LADING, "shipment_date")
            if shipment is None:
                continue
            _, shipment_value, shipment_id = shipment
            if _iso_date(shipment_value) <= latest_date:
                continue
            checks.append(
                DocumentAuditCheck(
                    check_type="lc_latest_shipment_date_exceeded",
                    severity="critical",
                    field_name="shipment_date",
                    message="Bill of Lading shipment date is after the LC latest shipment date.",
                    document_ids=[lc.source_document_id, bill.source_document_id],
                    evidence_ids=[latest_id, shipment_id],
                    observed_values={
                        lc.source_filename: latest_value,
                        bill.source_filename: shipment_value,
                    },
                )
            )
    return checks


def _iso_date(value: str) -> date:
    return date.fromisoformat(value)
