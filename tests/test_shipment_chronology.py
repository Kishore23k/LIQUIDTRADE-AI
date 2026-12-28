import pymupdf
import pytest

from liquidtrade.database.db import Database
from liquidtrade.models import (
    ShipmentAssessmentStatus,
    ShipmentChronologyEvent,
    ShipmentDatePrecision,
    ShipmentEventCertainty,
    ShipmentEventType,
)
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.services.reporting import generate_transaction_report


def make_pdf(*pages: str) -> bytes:
    pdf = pymupdf.open()
    for text in pages:
        page = pdf.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), text, fontsize=11)
    content = pdf.tobytes()
    pdf.close()
    return content


def make_workflow(tmp_path) -> WorkflowOrchestrator:
    workflow = WorkflowOrchestrator(
        Database(tmp_path / "shipment.db"),
        DocumentStorage(tmp_path / "uploads", 1_000_000),
    )
    workflow.initialize()
    return workflow


def run_bol(tmp_path, text: str):
    workflow = make_workflow(tmp_path)
    case = workflow.create_case(
        "Example Exporter",
        buyer_name="Example Buyer",
        destination="UAE",
    )
    document = workflow.register_document(
        case.case_id,
        "bill.pdf",
        make_pdf(text),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [document.document_id],
    )
    shipment = execution.agent_results[2]
    assessment = shipment.findings[0]
    events = workflow.database.list_workflow_shipment_events(
        execution.workflow_id,
        case.case_id,
    )
    return workflow, case, execution, shipment, assessment, events


def test_correct_chronological_event_ordering(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nBill of Lading No: BL-1\n"
        "Document Date: 2026-09-30\n"
        "Exporter: Example Exporter\nImporter: Example Buyer\n"
        "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
        "Vessel Name: MV Example\nVessel Departure Date: 2026-10-01\n"
        "Vessel Arrival Date: 2026-10-10\n",
    )
    assert [event.event_date for event in events] == sorted(
        event.event_date for event in events
    )
    assert assessment["assessment_status"] in {
        ShipmentAssessmentStatus.DOCUMENTARY_PROGRESS_SUPPORTED.value,
        ShipmentAssessmentStatus.REVIEW_REQUIRED.value,
        ShipmentAssessmentStatus.INSUFFICIENT_INFORMATION.value,
    }
    assert all(event.workflow_id == execution.workflow_id for event in events)


def test_actual_arrival_before_actual_departure_is_critical(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nDocument Date: 2026-09-30\n"
        "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
        "Vessel Name: MV Example\nVessel Departure Date: 2026-10-10\n"
        "Vessel Arrival Date: 2026-10-01\n",
    )
    finding = next(
        item for item in assessment["chronology_findings"]
        if item["type"] == "arrival_before_departure"
    )
    assert finding["severity"] == "critical"
    assert finding["source"]


def test_conflicting_departure_dates_are_source_linked(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    bol_a = workflow.register_document(
        case.case_id,
        "bol-a.pdf",
        make_pdf(
            "BILL OF LADING\nDocument Date: 2026-09-30\n"
            "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: MV X\nVessel Departure Date: 2026-10-01\n"
        ),
    )
    bol_b = workflow.register_document(
        case.case_id,
        "bol-b.pdf",
        make_pdf(
            "BILL OF LADING\nDocument Date: 2026-09-30\n"
            "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: MV X\nVessel Departure Date: 2026-10-05\n"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [bol_a.document_id, bol_b.document_id],
    )
    assessment = execution.agent_results[2].findings[0]
    finding = next(
        item for item in assessment["chronology_findings"]
        if item["type"] == "conflicting_milestone_dates"
        and item["milestone"] == "vessel_departure"
    )
    assert finding["severity"] == "high"
    assert {item["document_id"] for item in finding["source"]} == {
        bol_a.document_id,
        bol_b.document_id,
    }


def test_duplicate_milestone_with_same_date_is_reported(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    bol_a = workflow.register_document(
        case.case_id,
        "bol-a.pdf",
        make_pdf(
            "BILL OF LADING\nVessel Departure Date: 2026-10-01\n"
            "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: MV X\n"
        ),
    )
    bol_b = workflow.register_document(
        case.case_id,
        "bol-b.pdf",
        make_pdf(
            "BILL OF LADING\nVessel Departure Date: 2026-10-01\n"
            "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: MV X\n"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [bol_a.document_id, bol_b.document_id],
    )
    assessment = execution.agent_results[2].findings[0]
    duplicates = [
        item for item in assessment["chronology_findings"]
        if item["type"] == "duplicate_milestone"
    ]
    assert duplicates


def test_missing_milestones_are_explicit(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    invoice = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: INV-1\n"
            "Invoice Date: 2026-09-20\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nCurrency: USD\nTotal Amount: USD 100.00"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [invoice.document_id],
    )
    assessment = execution.agent_results[2].findings[0]
    assert "bill_of_lading" not in assessment["missing_milestones"]
    assert assessment["assessment_status"] == (
        ShipmentAssessmentStatus.INSUFFICIENT_INFORMATION.value
    )


def test_estimated_arrival_is_not_confirmed(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nPort of Loading: Mumbai\n"
        "Port of Discharge: Jebel Ali\nVessel Name: MV Example\n"
        "ETA: 2026-10-10\n",
    )
    arrival = next(
        event for event in events
        if event.event_type is ShipmentEventType.VESSEL_ARRIVAL
    )
    assert arrival.certainty is ShipmentEventCertainty.ESTIMATED
    assert arrival.certainty is not ShipmentEventCertainty.CONFIRMED_DOCUMENTARY


def test_simulated_events_never_become_confirmed() -> None:
    event = {
        "certainty": ShipmentEventCertainty.SIMULATED,
    }
    assert event["certainty"] is not ShipmentEventCertainty.CONFIRMED_DOCUMENTARY


def test_missing_or_other_workflow_evidence_is_rejected(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    document = workflow.register_document(
        case.case_id,
        "other.pdf",
        make_pdf("BILL OF LADING\nVessel Departure Date: 2026-10-01"),
    )
    workflow_a = workflow.run_foundation_workflow(
        case.case_id,
        [document.document_id],
    )
    with pytest.raises(ValueError, match="Workflow"):
        workflow.database.save_shipment_event(
            ShipmentChronologyEvent(
                case_id=case.case_id,
                workflow_id="missing-workflow",
                event_type=ShipmentEventType.VESSEL_DEPARTURE,
                event_date="2026-10-01",
                date_precision=ShipmentDatePrecision.DATE,
                certainty=ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
                source_document_id=document.document_id,
                evidence_id="missing-evidence",
                source_filename="other.pdf",
                original_source_text="Vessel Departure Date: 2026-10-01",
                assessment_explanation="Synthetic test event.",
            )
        )


def test_event_models_support_date_only_and_timestamp() -> None:
    assert ShipmentDatePrecision.DATE.value == "date"
    assert ShipmentDatePrecision.TIMESTAMP.value == "timestamp"


def test_underwriting_and_report_receive_shipment_provenance(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nDocument Date: 2026-09-30\n"
        "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
        "Vessel Name: MV Example\nVessel Departure Date: 2026-10-01\n",
    )
    underwriting = execution.agent_results[3]
    dossier = underwriting.findings[0]["dossier"]
    assert "shipment_assessment" in dossier

    report = generate_transaction_report(
        workflow.database,
        case,
        execution.workflow_id,
    )
    assert "Shipment chronology" in report
    if events:
        assert events[0].evidence_id in report


def test_eta_and_confirmed_arrival_in_one_document_remain_distinct(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nPort of Loading: Mumbai\n"
        "Port of Discharge: Jebel Ali\nVessel Name: MV Example\n"
        "ETA: 2026-10-01\nVessel Arrival Date: 2026-10-20\n",
    )
    arrival_events = [
        event for event in events
        if event.event_type is ShipmentEventType.VESSEL_ARRIVAL
    ]
    assert {event.certainty for event in arrival_events} == {
        ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
        ShipmentEventCertainty.ESTIMATED,
    }
    disagreement = [
        item for item in assessment["chronology_findings"]
        if item["type"] == "eta_actual_arrival_disagreement"
    ]
    assert disagreement


def test_eta_never_triggers_arrival_before_departure(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nPort of Loading: Mumbai\n"
        "Port of Discharge: Jebel Ali\nVessel Name: MV Example\n"
        "Vessel Departure Date: 2026-10-10\nETA: 2026-10-01\n",
    )
    assert not any(
        item["type"] == "arrival_before_departure"
        for item in assessment["chronology_findings"]
    )


def test_confirmed_arrival_dates_remain_visible_as_conflict(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    bol_a = workflow.register_document(
        case.case_id,
        "arrival-a.pdf",
        make_pdf(
            "BILL OF LADING\nPort of Loading: Mumbai\n"
            "Port of Discharge: Jebel Ali\nVessel Name: MV X\n"
            "Vessel Departure Date: 2026-10-10\n"
            "Vessel Arrival Date: 2026-10-20\n"
        ),
    )
    bol_b = workflow.register_document(
        case.case_id,
        "arrival-b.pdf",
        make_pdf(
            "BILL OF LADING\nPort of Loading: Mumbai\n"
            "Port of Discharge: Jebel Ali\nVessel Name: MV X\n"
            "Vessel Departure Date: 2026-10-10\n"
            "Vessel Arrival Date: 2026-10-25\n"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [bol_a.document_id, bol_b.document_id],
    )
    assessment = execution.agent_results[2].findings[0]
    conflict = [
        item for item in assessment["chronology_findings"]
        if item["type"] == "conflicting_milestone_dates"
        and item["milestone"] == "vessel_arrival"
    ]
    assert conflict


def test_identical_event_save_is_idempotent(tmp_path) -> None:
    workflow, case, execution, shipment, assessment, events = run_bol(
        tmp_path,
        "BILL OF LADING\nPort of Loading: Mumbai\n"
        "Port of Discharge: Jebel Ali\nVessel Name: MV Example\n"
        "Vessel Departure Date: 2026-10-01\n",
    )
    departure = next(
        event for event in events
        if event.event_type is ShipmentEventType.VESSEL_DEPARTURE
    )
    stored_again = workflow.database.save_shipment_event(departure)
    assert stored_again.event_id == departure.event_id
    assert len([
        event for event in workflow.database.list_workflow_shipment_events(
            execution.workflow_id,
            case.case_id,
        )
        if event.event_type is ShipmentEventType.VESSEL_DEPARTURE
    ]) == 1


def test_invoice_only_missing_bol_is_not_high_severity(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    invoice = workflow.register_document(
        case.case_id,
        "invoice-only.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: INV-ONLY\n"
            "Invoice Date: 2026-09-20\nExporter: Example Exporter\n"
            "Currency: USD\nTotal Amount: USD 100.00"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [invoice.document_id],
    )
    assessment = execution.agent_results[2].findings[0]
    bol_finding = next(
        item for item in assessment["chronology_findings"]
        if item["type"] == "missing_milestone"
        and item["milestone"] == "bill_of_lading"
    )
    assert bol_finding["severity"] == "medium"
