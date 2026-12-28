import pytest
import pymupdf
from pathlib import Path

from liquidtrade.agents import AgentExecutionContext, BaseAgent, DocumentAuditor
from liquidtrade.database.db import Database
from liquidtrade.models import (
    AgentResult,
    AgentStatus,
    AgentTask,
    ShipmentStatus,
    WorkflowStatus,
)
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.tools.registry import ToolRegistry


def make_workflow(
    tmp_path, max_size_bytes=1000, max_agent_retries=1
) -> WorkflowOrchestrator:
    database = Database(tmp_path / "test.db")
    workflow = WorkflowOrchestrator(
        database,
        DocumentStorage(tmp_path / "uploads", max_size_bytes),
        max_agent_retries=max_agent_retries,
    )
    workflow.initialize()
    return workflow


def make_pdf(text: str) -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), text, fontsize=11)
    content = pdf.tobytes()
    pdf.close()
    return content


def test_case_workflow_returns_results_and_persists_execution_history(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Exporter", destination="UAE")
    document = workflow.register_document(
        case.case_id,
        "../invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice Number: INV-1\n"
            "Invoice Date: 2026-10-01\nExporter: Exporter\n"
            "Importer: Buyer\nCurrency: USD\nTotal Invoice Value: 100"
        ),
    )

    assert document.original_filename == "invoice.pdf"
    assert document.stored_filename != document.original_filename
    assert workflow.list_documents(case.case_id) == [document]
    assert workflow.database.get_case(case.case_id).status is ShipmentStatus.DOCUMENTS_RECEIVED

    execution = workflow.run_foundation_workflow(case.case_id)

    assert execution.status is WorkflowStatus.COMPLETED
    assert [result.agent_name for result in execution.agent_results] == [
        "intake",
        "document_auditor",
        "shipment_guardian",
        "underwriting",
    ]
    assert [result.status for result in execution.agent_results] == [
        AgentStatus.COMPLETED,
        AgentStatus.COMPLETED,
        AgentStatus.COMPLETED,
        AgentStatus.COMPLETED,
    ]
    assert execution.agent_results[0].findings[0]["document_count"] == 1
    assert document.document_id in execution.agent_results[0].evidence_ids
    snapshot = workflow.database.list_workflow_document_extractions(
        execution.workflow_id,
        case.case_id,
    )
    assert [extraction.source_document_id for extraction in snapshot] == [
        document.document_id
    ]

    history = workflow.list_agent_executions(case.case_id)
    assert [record.agent_name for record in history] == [
        "intake",
        "document_auditor",
        "shipment_guardian",
        "underwriting",
    ]
    assert [record.sequence for record in history] == [0, 1, 2, 3]
    assert history[1].depends_on == ["intake"]
    assert history[2].depends_on == ["intake"]
    assert history[3].depends_on == [
        "intake",
        "document_auditor",
        "shipment_guardian",
    ]
    assert all(record.output is not None for record in history)
    assert all(record.finished_at is not None for record in history)
    assert workflow.list_workflow_executions(case.case_id)[0].status is WorkflowStatus.COMPLETED
    assert workflow.list_workflow_executions(case.case_id)[0].execution_count == 4
    assert workflow.database.get_case(case.case_id).status is ShipmentStatus.IN_REVIEW


def test_individual_agent_failure_does_not_stop_later_agents(tmp_path) -> None:
    workflow = make_workflow(tmp_path)

    class BrokenAuditor(DocumentAuditor):
        def run(
            self, task: AgentTask, context: AgentExecutionContext
        ) -> AgentResult:
            raise RuntimeError("controlled auditor failure")

    case = workflow.create_case("Exporter")
    workflow.agents[1] = BrokenAuditor(workflow.tool_registry)

    execution = workflow.run_foundation_workflow(case.case_id)

    assert execution.status is WorkflowStatus.PARTIAL_FAILURE
    assert execution.agent_results[1].status is AgentStatus.FAILED
    assert execution.agent_results[1].errors == ["controlled auditor failure"]
    assert execution.agent_results[2].status is AgentStatus.COMPLETED
    assert execution.agent_results[3].status is AgentStatus.COMPLETED
    assert len(workflow.list_agent_executions(case.case_id)) == 4


def test_timed_out_agent_retries_only_within_configured_limit(tmp_path) -> None:
    workflow = make_workflow(tmp_path, max_agent_retries=1)

    class RetryOnceAgent(BaseAgent):
        def __init__(self, registry: ToolRegistry) -> None:
            super().__init__(
                "intake",
                "Returns a timeout once for retry testing.",
                tool_registry=registry,
            )

        def run(
            self, task: AgentTask, context: AgentExecutionContext
        ) -> AgentResult:
            if task.attempt == 1:
                return AgentResult(
                    agent_name=self.name,
                    status=AgentStatus.TIMED_OUT,
                    case_id=task.case_id,
                    summary="Retryable timeout.",
                    retryable=True,
                )
            return AgentResult(
                agent_name=self.name,
                status=AgentStatus.COMPLETED,
                case_id=task.case_id,
                summary="Succeeded on retry.",
            )

    case = workflow.create_case("Exporter")
    workflow.agents[0] = RetryOnceAgent(workflow.tool_registry)

    execution = workflow.run_foundation_workflow(case.case_id)

    intake_attempts = [
        record
        for record in workflow.list_agent_executions(case.case_id)
        if record.agent_name == "intake"
    ]
    assert execution.agent_results[0].status is AgentStatus.COMPLETED
    assert [record.attempt for record in intake_attempts] == [1, 2]
    assert [record.status for record in intake_attempts] == [
        AgentStatus.TIMED_OUT,
        AgentStatus.COMPLETED,
    ]


def test_upload_rejects_bad_type_size_and_unknown_case(tmp_path) -> None:
    workflow = make_workflow(tmp_path, max_size_bytes=10)
    case = workflow.create_case("Exporter")

    with pytest.raises(ValueError, match="Unsupported file type"):
        workflow.register_document(case.case_id, "invoice.exe", b"data")
    with pytest.raises(ValueError, match="does not match"):
        workflow.register_document(case.case_id, "invoice.pdf", b"not a pdf")
    with pytest.raises(ValueError, match="exceeds"):
        workflow.register_document(case.case_id, "invoice.pdf", b"%PDF-" + b"x" * 10)
    with pytest.raises(ValueError, match="not found"):
        workflow.register_document("missing", "invoice.pdf", b"%PDF-")


def test_replacement_document_becomes_active_and_preserves_history(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Exporter")
    original = workflow.register_document(
        case.case_id, "invoice.pdf", b"%PDF-1.7 original"
    )

    replacement = workflow.replace_document(
        case.case_id,
        original.document_id,
        "corrected-invoice.pdf",
        b"%PDF-1.7 corrected",
    )

    assert workflow.list_documents(case.case_id) == [replacement]
    assert replacement.replaces_document_id == original.document_id
    assert Path(replacement.storage_path).read_bytes() == b"%PDF-1.7 corrected"
    original_from_database = workflow.database.get_document(original.document_id)
    assert original_from_database is not None and not original_from_database.is_active
    history = workflow.list_document_history(case.case_id)
    assert {document.document_id for document in history} == {
        original.document_id,
        replacement.document_id,
    }
    with pytest.raises(ValueError, match="Only an active"):
        workflow.replace_document(
            case.case_id,
            original.document_id,
            "another-invoice.pdf",
            b"%PDF-1.7 another",
        )


def test_explicit_snapshot_excludes_documents_added_later(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Exporter")
    first = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf("COMMERCIAL INVOICE\nInvoice Number: INV-1"),
    )

    execution = workflow.run_foundation_workflow(
        case.case_id,
        [first.document_id],
    )

    second = workflow.register_document(
        case.case_id,
        "packing.pdf",
        make_pdf("PACKING LIST\nPacking List Number: PL-1"),
    )
    snapshot = workflow.database.list_workflow_document_extractions(
        execution.workflow_id,
        case.case_id,
    )
    assert {item.source_document_id for item in snapshot} == {first.document_id}
    assert second.document_id not in {
        item.source_document_id for item in snapshot
    }
