"""Repeatable synthetic demonstrations for the LiquidTrade AI MVP."""

from pathlib import Path

import pymupdf

from liquidtrade.database.db import Database
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage


def make_pdf(text: str) -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), text, fontsize=11)
    content = document.tobytes()
    document.close()
    return content


def main() -> None:
    root = Path("demo_output")
    root.mkdir(exist_ok=True)
    workflow = WorkflowOrchestrator(
        Database(root / "demo.db"),
        DocumentStorage(root / "uploads", 1_000_000),
    )
    workflow.initialize()

    scenarios = {
        "complete": (
            "COMMERCIAL INVOICE\nInvoice No: DEMO-1\nInvoice Date: 2026-12-01\n"
            "Exporter: Demo Exporter\nImporter: Demo Buyer\nShipment Reference: DEMO-S1\n"
            "Currency: USD\nQuantity: 100\nUnit: PCS\nUnit Price: USD 10.00\n"
            "Subtotal: USD 1000.00\nTotal Amount: USD 1000.00"
        ),
        "missing_importer": (
            "COMMERCIAL INVOICE\nInvoice No: DEMO-2\nInvoice Date: 2026-12-01\n"
            "Exporter: Demo Exporter\nShipment Reference: DEMO-S2\n"
            "Currency: USD\nTotal Amount: USD 1000.00"
        ),
        "arithmetic_discrepancy": (
            "COMMERCIAL INVOICE\nInvoice No: DEMO-3\nInvoice Date: 2026-12-01\n"
            "Exporter: Demo Exporter\nImporter: Demo Buyer\nCurrency: USD\n"
            "Quantity: 10\nUnit Price: USD 100.00\nSubtotal: USD 1000.00\n"
            "Tax: USD 100.00\nTotal Amount: USD 5000.00"
        ),
        "quantity_conflict": (
            "COMMERCIAL INVOICE\nInvoice No: DEMO-4\nInvoice Date: 2026-12-01\n"
            "Exporter: Demo Exporter\nImporter: Demo Buyer\nCurrency: USD\n"
            "Quantity: 100\nTotal Amount: USD 1000.00"
        ),
        "missing_shipment": "COMMERCIAL INVOICE\nInvoice No: DEMO-5\n",
        "failed_extraction": "%PDF-1.7 corrupted content",
    }

    for name, text in scenarios.items():
        case = workflow.create_case(
            "Demo Exporter",
            buyer_name="Demo Buyer",
            destination="UAE",
        )
        is_corrupt = name == "failed_extraction"
        filename = f"{name}.pdf"
        content = text.encode("utf-8") if is_corrupt else make_pdf(text)
        workflow.register_document(case.case_id, filename, content)
        try:
            execution = workflow.run_foundation_workflow(case.case_id)
            underwriting = execution.agent_results[-1]
            dossier = (
                underwriting.findings[0]["dossier"]
                if underwriting.findings
                else {"assessment_status": "INSUFFICIENT_INFORMATION"}
            )
            print(f"{name}: workflow={execution.status.value}, "
                  f"assessment={dossier['assessment_status']}")
        except Exception as exc:
            print(f"{name}: failed safely: {exc}")


if __name__ == "__main__":
    main()
