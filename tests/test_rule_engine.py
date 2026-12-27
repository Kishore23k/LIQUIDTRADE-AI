from liquidtrade.models import (
    ClassificationStatus,
    DocumentClassification,
    DocumentExtractionResult,
    DocumentType,
    EvidenceField,
    ExtractionMethod,
    ExtractionStatus,
    PDFExtractionStatus,
    VerificationStatus,
)
from liquidtrade.models.validation_rule import RuleSeverity, RuleType, ValidationRule
from liquidtrade.services.rule_engine import RuleEngine


def extraction(document_type: DocumentType, field_name: str, value: str) -> DocumentExtractionResult:
    document_id = f"{document_type.value}-document"
    return DocumentExtractionResult(
        case_id="case-1",
        source_document_id=document_id,
        source_filename=f"{document_type.value}.pdf",
        document_type=document_type,
        classification=DocumentClassification(
            document_type=document_type, status=ClassificationStatus.CLASSIFIED
        ),
        extraction_status=ExtractionStatus.COMPLETED,
        pdf_status=PDFExtractionStatus.COMPLETE,
        page_count=1,
        evidence_fields=[
            EvidenceField(
                field_name=field_name,
                extracted_value=value,
                normalized_value=value,
                source_document_id=document_id,
                source_filename=f"{document_type.value}.pdf",
                page_number=1,
                extraction_method=ExtractionMethod.LABEL_PATTERN,
                verification_status=VerificationStatus.EXTRACTED,
            )
        ],
    )


def test_rule_engine_flags_missing_document_and_insufficient_insurance() -> None:
    rules = [
        ValidationRule(
            rule_id="require-bol",
            name="Bill of lading required",
            description="Requires bill of lading.",
            rule_type=RuleType.REQUIRED_DOCUMENT,
            severity=RuleSeverity.WARNING,
            configuration={"document_type": "bill_of_lading"},
        ),
        ValidationRule(
            rule_id="insurance-110",
            name="Insurance at 110%",
            description="Requires insurance coverage of at least 110%.",
            rule_type=RuleType.MINIMUM_FIELD_RATIO,
            severity=RuleSeverity.CRITICAL,
            configuration={
                "numerator_document_type": "insurance_certificate",
                "numerator_field": "insured_value",
                "denominator_document_type": "commercial_invoice",
                "denominator_field": "total_value",
                "minimum_ratio": 1.1,
            },
        ),
    ]
    findings = RuleEngine().evaluate(
        rules,
        [
            extraction(DocumentType.COMMERCIAL_INVOICE, "total_value", "100"),
            extraction(DocumentType.INSURANCE_CERTIFICATE, "insured_value", "105"),
        ],
    )

    assert {finding.rule_id for finding in findings} == {"require-bol", "insurance-110"}
    assert next(finding for finding in findings if finding.rule_id == "insurance-110").severity == "critical"
