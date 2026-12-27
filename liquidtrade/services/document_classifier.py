"""Deterministic document classification from page text indicators."""

import re
from dataclasses import dataclass

from liquidtrade.models import (
    ClassificationIndicator,
    ClassificationStatus,
    DocumentClassification,
    DocumentType,
    PDFPageText,
)


@dataclass(frozen=True)
class _IndicatorRule:
    document_type: DocumentType
    phrase: str
    pattern: re.Pattern[str]
    weight: int


def _rule(
    document_type: DocumentType, phrase: str, pattern: str, weight: int = 1
) -> _IndicatorRule:
    return _IndicatorRule(
        document_type=document_type,
        phrase=phrase,
        pattern=re.compile(pattern, re.IGNORECASE),
        weight=weight,
    )


_RULES = (
    _rule(
        DocumentType.COMMERCIAL_INVOICE,
        "Commercial Invoice",
        r"\bcommercial\s+invoice\b",
        3,
    ),
    _rule(
        DocumentType.COMMERCIAL_INVOICE,
        "Invoice number or date",
        r"\binvoice\s+(?:no\.?|number|date)\b",
    ),
    _rule(
        DocumentType.COMMERCIAL_INVOICE,
        "Total invoice amount or value",
        r"\btotal\s+(?:invoice\s+)?(?:amount|value)\b",
    ),
    _rule(DocumentType.PACKING_LIST, "Packing List", r"\bpacking\s+list\b", 3),
    _rule(DocumentType.PACKING_LIST, "Package count", r"\bpackage\s+count\b"),
    _rule(DocumentType.PACKING_LIST, "Gross weight", r"\bgross\s+weight\b"),
    _rule(
        DocumentType.BILL_OF_LADING,
        "Bill of Lading",
        r"\bbill\s+of\s+lading\b",
        3,
    ),
    _rule(
        DocumentType.BILL_OF_LADING,
        "Port of loading or discharge",
        r"\bport\s+of\s+(?:loading|discharge)\b",
    ),
    _rule(
        DocumentType.BILL_OF_LADING,
        "Vessel name or voyage",
        r"\bvessel\s+(?:name|voyage)\b",
    ),
    _rule(
        DocumentType.CERTIFICATE_OF_ORIGIN,
        "Certificate of Origin",
        r"\bcertificate\s+of\s+origin\b",
        3,
    ),
    _rule(
        DocumentType.CERTIFICATE_OF_ORIGIN,
        "Country of origin",
        r"\bcountry\s+of\s+origin\b",
    ),
    _rule(
        DocumentType.CERTIFICATE_OF_ORIGIN,
        "Origin criteria",
        r"\borigin\s+criteria\b",
    ),
    _rule(
        DocumentType.INSURANCE_CERTIFICATE,
        "Insurance Certificate",
        r"\binsurance\s+certificate\b",
        3,
    ),
    _rule(
        DocumentType.INSURANCE_CERTIFICATE,
        "Policy number",
        r"\bpolicy\s+(?:no\.?|number)\b",
    ),
    _rule(
        DocumentType.INSURANCE_CERTIFICATE,
        "Insured value or amount",
        r"\binsured\s+(?:value|amount)\b",
    ),
    _rule(DocumentType.PURCHASE_ORDER, "Purchase Order", r"\bpurchase\s+order\b", 3),
    _rule(
        DocumentType.PURCHASE_ORDER,
        "PO number",
        r"\b(?:purchase\s+order|po)\s*(?:no\.?|number|#)\b",
    ),
    _rule(
        DocumentType.PURCHASE_ORDER,
        "Delivery date",
        r"\bdelivery\s+date\b",
    ),
    _rule(DocumentType.LETTER_OF_CREDIT, "Letter of Credit", r"\bletter\s+of\s+credit\b", 3),
    _rule(
        DocumentType.LETTER_OF_CREDIT,
        "LC number",
        r"\b(?:letter\s+of\s+credit|lc)\s*(?:no\.?|number|#)\b",
    ),
    _rule(
        DocumentType.LETTER_OF_CREDIT,
        "Issuing bank",
        r"\bissuing\s+bank\b",
    ),
)


def classify_document(pages: list[PDFPageText]) -> DocumentClassification:
    indicators: list[ClassificationIndicator] = []
    scores: dict[DocumentType, int] = {}
    seen_rules: set[tuple[DocumentType, str]] = set()

    for page in pages:
        if not page.text.strip():
            continue
        for rule in _RULES:
            if not rule.pattern.search(page.text):
                continue
            indicators.append(
                ClassificationIndicator(
                    phrase=rule.phrase,
                    candidate_type=rule.document_type,
                    page_number=page.page_number,
                )
            )
            rule_key = (rule.document_type, rule.phrase)
            if rule_key not in seen_rules:
                scores[rule.document_type] = (
                    scores.get(rule.document_type, 0) + rule.weight
                )
                seen_rules.add(rule_key)

    if not scores:
        return DocumentClassification(
            document_type=DocumentType.UNKNOWN,
            status=ClassificationStatus.UNKNOWN,
        )

    highest_score = max(scores.values())
    leaders = [
        document_type
        for document_type, score in scores.items()
        if score == highest_score
    ]
    if len(leaders) != 1 or highest_score < 2:
        return DocumentClassification(
            document_type=DocumentType.UNKNOWN,
            status=ClassificationStatus.AMBIGUOUS,
            supporting_indicators=indicators,
        )

    winning_type = leaders[0]
    return DocumentClassification(
        document_type=winning_type,
        status=ClassificationStatus.CLASSIFIED,
        supporting_indicators=[
            indicator
            for indicator in indicators
            if indicator.candidate_type is winning_type
        ],
    )
