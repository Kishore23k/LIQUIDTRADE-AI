from liquidtrade.models import (
    ClassificationStatus,
    DocumentClassification,
    DocumentExtractionResult,
    DocumentType,
    ExtractionStatus,
    PDFExtractionStatus,
)
from liquidtrade.models.validation_rule import RuleSeverity, RuleType, ValidationRule
from liquidtrade.services.document_checklist import (
    ChecklistStatus,
    build_case_document_checklist,
)


def extracted(document_type: DocumentType, status: ExtractionStatus) -> DocumentExtractionResult:
    return DocumentExtractionResult(
        case_id="case-1",
        source_document_id=f"{document_type.value}-id",
        source_filename=f"{document_type.value}.pdf",
        document_type=document_type,
        classification=DocumentClassification(
            document_type=document_type, status=ClassificationStatus.CLASSIFIED
        ),
        extraction_status=status,
        pdf_status=PDFExtractionStatus.COMPLETE,
        page_count=1,
    )


def test_case_checklist_tracks_missing_review_and_validated_documents() -> None:
    rules = [
        ValidationRule(
            rule_id="invoice-required",
            name="Invoice required",
            description="Invoice is required.",
            rule_type=RuleType.REQUIRED_DOCUMENT,
            severity=RuleSeverity.WARNING,
            configuration={"document_type": "commercial_invoice"},
        ),
        ValidationRule(
            rule_id="packing-required",
            name="Packing list required",
            description="Packing list is required.",
            rule_type=RuleType.REQUIRED_DOCUMENT,
            severity=RuleSeverity.WARNING,
            configuration={"document_type": "packing_list"},
        ),
        ValidationRule(
            rule_id="bol-required",
            name="Bill of lading required",
            description="Bill of lading is required.",
            rule_type=RuleType.REQUIRED_DOCUMENT,
            severity=RuleSeverity.WARNING,
            configuration={"document_type": "bill_of_lading"},
        ),
    ]
    checklist = build_case_document_checklist(
        rules,
        [
            extracted(DocumentType.COMMERCIAL_INVOICE, ExtractionStatus.COMPLETED),
            extracted(DocumentType.PACKING_LIST, ExtractionStatus.NEEDS_REVIEW),
        ],
        open_critical_findings=0,
    )

    statuses = {item.document_type: item.status for item in checklist.items}
    assert checklist.required_count == 3
    assert checklist.uploaded_count == 2
    assert checklist.validated_count == 1
    assert checklist.missing_count == 1
    assert statuses[DocumentType.COMMERCIAL_INVOICE] is ChecklistStatus.VALIDATED
    assert statuses[DocumentType.PACKING_LIST] is ChecklistStatus.NEEDS_REVIEW
    assert statuses[DocumentType.BILL_OF_LADING] is ChecklistStatus.MISSING
    assert not checklist.ready_for_submission
