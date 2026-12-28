from decimal import Decimal
from datetime import datetime, timezone

import pymupdf
import pytest

from liquidtrade.database.db import Database
from liquidtrade.models import (
    ClassificationStatus,
    DocumentType,
    ExtractionMethod,
    ExtractionStatus,
    PDFExtractionStatus,
    ShipmentCase,
    VerificationStatus,
    WorkflowExecution,
    WorkflowStatus,
)
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_classifier import classify_document
from liquidtrade.services.document_consistency import audit_document_consistency
from liquidtrade.services.document_intelligence import DocumentIntelligenceService
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.tools.pdf_extractor import extract_pdf_document


def make_pdf(*pages: str) -> bytes:
    document = pymupdf.open()
    for page_text in pages:
        page = document.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), page_text, fontsize=11)
    content = document.tobytes()
    document.close()
    return content


def make_workflow(tmp_path) -> WorkflowOrchestrator:
    workflow = WorkflowOrchestrator(
        Database(tmp_path / "test.db"),
        DocumentStorage(tmp_path / "uploads", 1_000_000),
    )
    workflow.initialize()
    return workflow


def test_classifier_identifies_supported_document_types() -> None:
    text_by_type = {
        DocumentType.COMMERCIAL_INVOICE: "COMMERCIAL INVOICE\nInvoice No: INV-1",
        DocumentType.PACKING_LIST: "PACKING LIST\nPackage Count: 4",
        DocumentType.BILL_OF_LADING: "BILL OF LADING\nPort of Loading: Mumbai",
        DocumentType.CERTIFICATE_OF_ORIGIN: "CERTIFICATE OF ORIGIN\nIndia",
        DocumentType.INSURANCE_CERTIFICATE: "INSURANCE CERTIFICATE\nPolicy Number: P-1",
        DocumentType.PURCHASE_ORDER: "PURCHASE ORDER\nPO Number: PO-1",
        DocumentType.LETTER_OF_CREDIT: "LETTER OF CREDIT\nLC Number: LC-1",
    }

    for expected_type, text in text_by_type.items():
        result = classify_document(extract_pdf_document(make_pdf(text)).pages)
        assert result.document_type is expected_type
        assert result.status is ClassificationStatus.CLASSIFIED
        assert result.supporting_indicators

    unknown = classify_document(extract_pdf_document(make_pdf("General document")).pages)
    assert unknown.document_type is DocumentType.UNKNOWN
    assert unknown.status is ClassificationStatus.UNKNOWN

    ambiguous = classify_document(
        extract_pdf_document(make_pdf("Invoice No: INV-1")).pages
    )
    assert ambiguous.document_type is DocumentType.UNKNOWN
    assert ambiguous.status is ClassificationStatus.AMBIGUOUS


def test_extraction_validates_fields_and_persists_page_evidence(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    invoice_lines = [
        "COMMERCIAL INVOICE",
        "Invoice No: INV-100",
        "Invoice Date: 2026-11-30",
        "Exporter: Example Exporter",
        "Importer: UAE Buyer",
        "Shipment Reference: SHIP-50",
        "Currency: USD",
        "Total Amount: USD 25,000.00",
        "Description of Goods: Cotton garments",
        "HS Code: 620342",
        "Quantity: 100",
        "Unit of Measure: PCS",
    ]
    invoice = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf("\n".join(invoice_lines[:7]), "\n".join(invoice_lines[7:])),
    )
    packing_list = workflow.register_document(
        case.case_id,
        "packing-list.pdf",
        make_pdf(
            "PACKING LIST\nPacking List No: PL-1\n"
            "Description of Goods: Cotton garments\n"
            "Gross Weight: 500.5\nPackage Count: 20"
        ),
    )
    service = DocumentIntelligenceService(workflow.database)

    invoice_result = service.process_document(invoice)
    list_result = service.process_document(packing_list)

    assert invoice_result.document_type is DocumentType.COMMERCIAL_INVOICE
    assert invoice_result.extraction_status is ExtractionStatus.COMPLETED
    assert invoice_result.pdf_status is PDFExtractionStatus.COMPLETE
    assert invoice_result.structured_document.total_value == Decimal("25000")
    amount_evidence = next(
        item
        for item in invoice_result.evidence_fields
        if item.field_name == "total_value"
    )
    assert amount_evidence.source_document_id == invoice.document_id
    assert amount_evidence.source_filename == "invoice.pdf"
    assert amount_evidence.page_number == 2
    assert amount_evidence.bounding_box is not None
    assert amount_evidence.confidence_score is None
    assert list_result.structured_document.gross_weight == Decimal("500.5")

    retrieved = workflow.database.get_latest_document_extraction(invoice.document_id)
    assert retrieved == invoice_result
    assert len(workflow.database.list_document_extractions(case.case_id)) == 2
    assert {item.source_document_id for item in workflow.database.list_document_extractions(case.case_id)} == {
        invoice.document_id,
        packing_list.document_id,
    }


def test_missing_values_are_explicitly_marked_for_review(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    document = workflow.register_document(
        case.case_id,
        "incomplete-invoice.pdf",
        make_pdf("COMMERCIAL INVOICE"),
    )
    result = DocumentIntelligenceService(workflow.database).process_document(document)

    assert result.extraction_status is ExtractionStatus.NEEDS_REVIEW
    missing = {
        evidence.field_name
        for evidence in result.evidence_fields
        if evidence.verification_status is VerificationStatus.MISSING
    }
    assert {"document_number", "document_date", "total_value"} <= missing
    assert all(
        evidence.page_number is None
        for evidence in result.evidence_fields
        if evidence.verification_status is VerificationStatus.MISSING
    )

def test_invalid_labeled_value_is_retained_and_marked_for_review(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    document = workflow.register_document(
        case.case_id,
        "invalid-invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: INV-1\n"
            "Invoice Date: 2026-99-99\nCurrency: USD\nTotal Amount: 100.00"
        ),
    )

    result = DocumentIntelligenceService(workflow.database).process_document(document)

    date_evidence = next(
        item for item in result.evidence_fields if item.field_name == "document_date"
    )
    assert result.extraction_status is ExtractionStatus.NEEDS_REVIEW
    assert date_evidence.extracted_value == "2026-99-99"
    assert date_evidence.verification_status is VerificationStatus.NEEDS_REVIEW
    assert result.errors


def test_non_pdf_image_is_persisted_as_ocr_required_not_extracted(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    pixmap = pymupdf.Pixmap(
        pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), False
    )
    pixmap.clear_with(255)
    image = workflow.register_document(
        case.case_id, "scan.png", pixmap.tobytes("png")
    )

    result = DocumentIntelligenceService(workflow.database).process_document(image)

    assert result.pdf_status is PDFExtractionStatus.OCR_REQUIRED
    assert result.extraction_status is ExtractionStatus.OCR_REQUIRED
    assert result.structured_document is None
    assert workflow.database.get_latest_document_extraction(image.document_id) == result


def test_configured_ocr_processes_an_image_and_marks_evidence_as_ocr(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    pixmap = pymupdf.Pixmap(
        pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), False
    )
    pixmap.clear_with(255)
    image = workflow.register_document(
        case.case_id, "scanned-invoice.png", pixmap.tobytes("png")
    )

    class FixedOCR:
        def extract_page_text(self, image_bytes: bytes, page_number: int) -> str:
            assert image_bytes
            assert page_number == 1
            return "COMMERCIAL INVOICE\nInvoice No: INV-1\nCurrency: USD\nTotal Amount: 100"

    result = DocumentIntelligenceService(
        workflow.database, ocr_adapter=FixedOCR()
    ).process_document(image)

    assert result.pdf_status is PDFExtractionStatus.COMPLETE
    assert result.document_type is DocumentType.COMMERCIAL_INVOICE
    invoice_number = next(
        evidence
        for evidence in result.evidence_fields
        if evidence.field_name == "document_number"
    )
    assert invoice_number.extraction_method is ExtractionMethod.OCR
    workflow.save_evidence_review(
        invoice_number.evidence_id,
        "corrected",
        corrected_value="INV-01",
        review_note="Verified against the signed invoice.",
    )
    review = workflow.list_evidence_reviews([invoice_number.evidence_id])[
        invoice_number.evidence_id
    ]
    assert review["review_status"] == "corrected"
    assert review["corrected_value"] == "INV-01"


def test_corrupt_pdf_errors_and_unknown_document_are_persisted(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    corrupt_pdf = workflow.register_document(
        case.case_id, "corrupt.pdf", b"%PDF-1.7 corrupted content"
    )
    unknown_pdf = workflow.register_document(
        case.case_id, "unknown.pdf", make_pdf("A generic document with no labels")
    )
    service = DocumentIntelligenceService(workflow.database)

    failed = service.process_document(corrupt_pdf)
    unknown = service.process_document(unknown_pdf)

    assert failed.extraction_status is ExtractionStatus.FAILED
    assert failed.errors
    assert workflow.database.get_latest_document_extraction(corrupt_pdf.document_id)
    assert unknown.extraction_status is ExtractionStatus.UNKNOWN_DOCUMENT
    assert unknown.structured_document is None


def test_purchase_order_and_letter_of_credit_fields_are_extracted(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    purchase_order = workflow.register_document(
        case.case_id,
        "purchase-order.pdf",
        make_pdf(
            "PURCHASE ORDER\nPO Number: PO-100\nBuyer: UAE Buyer\n"
            "Description of Goods: Cotton garments\nQuantity: 100\nUnit of Measure: PCS\n"
            "Currency: USD\nTotal Amount: USD 25000\nIncoterm: CIF\n"
            "Delivery Date: 2026-12-20"
        ),
    )
    letter_of_credit = workflow.register_document(
        case.case_id,
        "letter-of-credit.pdf",
        make_pdf(
            "LETTER OF CREDIT\nLC Number: LC-200\nIssuing Bank: Example Bank\n"
            "Applicant: UAE Buyer\nBeneficiary: Example Exporter\nCurrency: USD\n"
            "LC Amount: USD 30000\nExpiry Date: 2026-12-31\n"
            "Latest Shipment Date: 2026-12-20\nPort of Loading: Mumbai\n"
            "Port of Discharge: Jebel Ali\nIncoterm: CIF\n"
            "Required Documents: Commercial Invoice, Insurance Certificate"
        ),
    )
    late_bill = workflow.register_document(
        case.case_id,
        "late-bill.pdf",
        make_pdf(
            "BILL OF LADING\nBill of Lading No: BL-300\nExporter: Example Exporter\n"
            "Importer: UAE Buyer\nPort of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: Example Vessel\nShipment Date: 2026-12-21"
        ),
    )
    service = DocumentIntelligenceService(workflow.database)

    po_result = service.process_document(purchase_order)
    lc_result = service.process_document(letter_of_credit)
    bill_result = service.process_document(late_bill)

    assert po_result.document_type is DocumentType.PURCHASE_ORDER
    assert po_result.structured_document.document_number == "PO-100"
    assert po_result.structured_document.total_value == Decimal("25000")
    assert lc_result.document_type is DocumentType.LETTER_OF_CREDIT
    assert lc_result.structured_document.document_number == "LC-200"
    assert lc_result.structured_document.credit_amount == Decimal("30000")
    assert lc_result.structured_document.required_documents == [
        DocumentType.COMMERCIAL_INVOICE,
        DocumentType.INSURANCE_CERTIFICATE,
    ]
    assert bill_result.structured_document.shipment_date.isoformat() == "2026-12-21"
    checklist = audit_document_consistency([lc_result, bill_result])
    assert any(
        finding.check_type == "lc_required_document_missing"
        and "Insurance Certificate" in finding.message
        for finding in checklist.checks
    )
    assert any(
        finding.check_type == "lc_latest_shipment_date_exceeded"
        for finding in checklist.checks
    )


def test_workflow_auditor_flags_cross_document_mismatches_with_evidence(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: INV-1\nInvoice Date: 2026-11-30\n"
            "Exporter: Example Exporter\nImporter: UAE Buyer\nCurrency: USD\n"
            "Total Amount: USD 25000\nDescription of Goods: Cotton garments\n"
            "Quantity: 100\nUnit of Measure: PCS"
        ),
    )
    workflow.register_document(
        case.case_id,
        "packing-list.pdf",
        make_pdf(
            "PACKING LIST\nPacking List No: PL-1\nDescription of Goods: Cotton garment products\n"
            "Quantity: 90\nUnit of Measure: PCS\nGross Weight: 500\nPackage Count: 20"
        ),
    )
    workflow.register_document(
        case.case_id,
        "bill-of-lading.pdf",
        make_pdf(
            "BILL OF LADING\nBill of Lading No: BL-1\nExporter: Example Exporter\n"
            "Importer: UAE Buyer\nDescription of Goods: Cotton garments\nQuantity: 100\n"
            "Unit of Measure: PCS\nPort of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: Example Vessel"
        ),
    )

    execution = workflow.run_foundation_workflow(case.case_id)
    auditor = next(
        result for result in execution.agent_results if result.agent_name == "document_auditor"
    )
    quantity_mismatch = next(
        finding
        for finding in auditor.findings
        if finding.get("check_type") == "field_mismatch"
        and finding.get("field_name") == "quantity"
    )

    assert auditor.status.value == "completed"
    assert quantity_mismatch["severity"] == "critical"
    assert quantity_mismatch["observed_values"]["invoice.pdf"] == "100"
    assert quantity_mismatch["observed_values"]["packing-list.pdf"] == "90"
    assert quantity_mismatch["evidence_ids"]
    semantic_description_match = next(
        finding
        for finding in auditor.findings
        if finding.get("check_type") == "semantic_match_needs_review"
        and finding.get("field_name") == "goods_description"
    )
    assert semantic_description_match["severity"] == "warning"
    assert semantic_description_match["token_similarity"] >= 0.65

    saved_findings = workflow.list_review_findings(execution.workflow_id)
    saved_quantity_mismatch = next(
        finding
        for finding in saved_findings
        if finding["check_type"] == "field_mismatch"
        and finding["field_name"] == "quantity"
    )
    assert saved_quantity_mismatch["status"] == "open"
    assert workflow.resolve_review_finding(
        saved_quantity_mismatch["finding_id"], "Packing list replaced after review."
    )
    resolved = next(
        finding
        for finding in workflow.list_review_findings(execution.workflow_id)
        if finding["finding_id"] == saved_quantity_mismatch["finding_id"]
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolution_note"] == "Packing list replaced after review."


def test_workflow_extraction_buffer_discard_prevents_late_repopulation(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    document = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice Number: INV-1\n"
            "Invoice Date: 2026-11-30\nExporter: Example Exporter\n"
            "Importer: UAE Buyer\nCurrency: USD\nTotal Invoice Value: USD 100"
        ),
    )
    workflow_id = "workflow-under-test"
    workflow.database.create_workflow_execution(
        WorkflowExecution(
            workflow_id=workflow_id,
            case_id=case.case_id,
            status=WorkflowStatus.RUNNING,
            started_at=datetime.now(timezone.utc),
        )
    )
    claimed = workflow.database.claim_unlinked_workflow_documents(
        workflow_id,
        case.case_id,
        [document.document_id],
    )
    assert claimed == [document]

    service = workflow.document_intelligence
    service.start_extraction_lifecycle(workflow_id)
    service.process_document(
        document,
        persist=False,
        workflow_id=workflow_id,
    )
    service.discard_pending_extractions(workflow_id)
    service.process_document(
        document,
        persist=False,
        workflow_id=workflow_id,
    )

    assert service.flush_pending_extractions(workflow_id, [document]) == []
    assert workflow.database.list_workflow_document_extractions(
        workflow_id,
        case.case_id,
    ) == []
