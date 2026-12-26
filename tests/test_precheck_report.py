import pymupdf

from liquidtrade.models import DocumentRecord, ShipmentCase
from liquidtrade.services.precheck_report import (
    build_precheck_csv,
    build_precheck_pdf,
    calculate_readiness,
)


def test_precheck_reports_include_case_documents_and_resolution() -> None:
    case = ShipmentCase(
        exporter_name="Example Exporter",
        buyer_name="UAE Buyer",
        origin="Mumbai",
        destination="Jebel Ali",
    )
    document = DocumentRecord(
        case_id=case.case_id,
        original_filename="invoice.pdf",
        stored_filename="unique.pdf",
        storage_path="/tmp/unique.pdf",
        content_type="application/pdf",
        size_bytes=123,
    )
    findings: list[dict[str, object]] = [
        {
            "severity": "critical",
            "status": "open",
            "check_type": "field_mismatch",
            "field_name": "quantity",
            "message": "Quantity has conflicting values across export documents.",
            "observed_values": {"invoice.pdf": "100", "packing-list.pdf": "90"},
            "resolution_note": None,
        },
        {
            "severity": "warning",
            "status": "resolved",
            "check_type": "missing_document",
            "message": "Bill of Lading was missing.",
            "observed_values": {},
            "resolution_note": "Uploaded after carrier release.",
        },
    ]

    csv_report = build_precheck_csv(case, [document], findings)
    pdf_report = build_precheck_pdf(case, [document], findings)

    assert calculate_readiness(findings) == 75
    assert case.case_reference in csv_report
    assert "invoice.pdf" in csv_report
    assert "Uploaded after carrier release." in csv_report
    opened_pdf = pymupdf.open(stream=pdf_report, filetype="pdf")
    assert opened_pdf.page_count >= 1
    assert case.case_reference in "".join(page.get_text() for page in opened_pdf)
    opened_pdf.close()
