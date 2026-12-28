from datetime import datetime, timezone

import pymupdf
import pytest
import sqlite3
import threading
from pathlib import Path
from liquidtrade.channels.models import ChannelIdentity, InboundMessage
from liquidtrade.channels.router import MessageRouter

from liquidtrade.database.db import Database
from liquidtrade.models import (
    HumanReviewDecision,
    HumanReviewStatus,
    WorkflowStatus,
)
from liquidtrade.models import AgentResult, AgentStatus, AgentTask
from liquidtrade.agents import DocumentAuditor
from liquidtrade.agents.base_agent import AgentExecutionContext
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.services.human_review import HumanReviewService
from liquidtrade.services.reporting import generate_transaction_report


def make_pdf(text: str) -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 550, 750), text, fontsize=11)
    content = pdf.tobytes()
    pdf.close()
    return content


def make_workflow(tmp_path) -> WorkflowOrchestrator:
    workflow = WorkflowOrchestrator(
        Database(tmp_path / "review.db"),
        DocumentStorage(tmp_path / "uploads", 1_000_000),
    )
    workflow.initialize()
    return workflow


def complete_invoice_workflow(tmp_path):
    workflow = make_workflow(tmp_path)
    case = workflow.create_case(
        "Example Exporter",
        buyer_name="Example Buyer",
        destination="UAE",
    )
    document = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: HR-1\n"
            "Invoice Date: 2026-12-01\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nCurrency: USD\n"
            "Quantity: 10\nUnit Price: USD 10.00\n"
            "Subtotal: USD 100.00\nTotal Amount: USD 100.00"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [document.document_id],
    )
    return workflow, case, execution


def complete_ready_workflow(tmp_path):
    workflow = make_workflow(tmp_path)
    case = workflow.create_case(
        "Example Exporter",
        buyer_name="Example Buyer",
        destination="UAE",
    )
    invoice = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: READY-1\n"
            "Invoice Date: 2026-12-01\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nCurrency: USD\n"
            "Description of Goods: Cotton garments\nQuantity: 10\n"
            "Unit of Measure: PCS\nTotal Amount: USD 100.00"
        ),
    )
    packing_list = workflow.register_document(
        case.case_id,
        "packing-list.pdf",
        make_pdf(
            "PACKING LIST\nPacking List No: READY-PL-1\n"
            "Document Date: 2026-12-01\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nDescription of Goods: Cotton garments\n"
            "Quantity: 10\nUnit of Measure: PCS\nGross Weight: 100\n"
            "Package Count: 10"
        ),
    )
    bill = workflow.register_document(
        case.case_id,
        "bill-of-lading.pdf",
        make_pdf(
            "BILL OF LADING\nBill of Lading No: READY-BL-1\n"
            "Document Date: 2026-12-02\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nDescription of Goods: Cotton garments\n"
            "Quantity: 10\nUnit of Measure: PCS\n"
            "Port of Loading: Mumbai\nPort of Discharge: Jebel Ali\n"
            "Vessel Name: MV Example\n"
            "Vessel Departure Date: 2026-12-03\n"
            "Vessel Arrival Date: 2026-12-10"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [
            invoice.document_id,
            packing_list.document_id,
            bill.document_id,
        ],
    )

    underwriting = next(
        result
        for result in execution.agent_results
        if result.agent_name == "underwriting"
    )
    assert underwriting.findings[0]["dossier"]["assessment_status"] == (
        "READY_FOR_LENDER_REVIEW"
    )
    return workflow, case, execution


def test_completed_workflow_starts_review_without_approval(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    service = HumanReviewService(workflow.database)

    review = service.start_review(case.case_id, execution.workflow_id)

    assert execution.status is WorkflowStatus.COMPLETED
    assert review.status is HumanReviewStatus.PENDING_REVIEW
    assert review.decision is None
    assert service.get_review_history(case.case_id, execution.workflow_id)


def test_failed_and_partial_workflows_cannot_be_approved(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    corrupt = workflow.register_document(
        case.case_id,
        "corrupt.pdf",
        b"%PDF-1.7 corrupt",
    )
    failed = workflow.run_foundation_workflow(
        case.case_id,
        [corrupt.document_id],
    )
    service = HumanReviewService(workflow.database)

    with pytest.raises(ValueError, match="cannot enter human review"):
        service.start_review(case.case_id, failed.workflow_id)

    partial = workflow.database.create_workflow_execution
    assert failed.status in {
        WorkflowStatus.FAILED,
        WorkflowStatus.PARTIAL_FAILURE,
    }


def test_valid_rejection_and_escalation_require_reason(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    service.start_review(case.case_id, execution.workflow_id)

    with pytest.raises(ValueError, match="reason"):
        service.reject(case.case_id, execution.workflow_id, "reviewer-1", " ")

    rejected = service.reject(
        case.case_id,
        execution.workflow_id,
        "reviewer-1",
        "Documents require secondary verification.",
    )
    assert rejected.status is HumanReviewStatus.REJECTED
    assert rejected.decision is HumanReviewDecision.REJECT
    assert rejected.reviewer_identity == "reviewer-1"
    assert rejected.decision_at is not None

    escalated_review = service.start_review(case.case_id, execution.workflow_id)
    with pytest.raises(ValueError, match="reason"):
        service.escalate(
            case.case_id,
            execution.workflow_id,
            "reviewer-2",
            "",
        )
    escalated = service.escalate(
        case.case_id,
        execution.workflow_id,
        "reviewer-2",
        "Policy exception requires senior review.",
    )
    assert escalated.status is HumanReviewStatus.ESCALATED
    assert escalated.decision is HumanReviewDecision.ESCALATE
    history = service.get_review_history(
        case.case_id,
        execution.workflow_id,
    )
    assert len(history) >= 2


def test_approval_persists_and_duplicate_decision_is_rejected(tmp_path) -> None:
    workflow, case, execution = complete_ready_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    service.start_review(case.case_id, execution.workflow_id)

    approved = service.approve(
        case.case_id,
        execution.workflow_id,
        "reviewer-authorized",
        "Evidence reviewed and acceptable.",
    )

    assert approved.status is HumanReviewStatus.APPROVED
    assert approved.decision is HumanReviewDecision.APPROVE
    assert approved.reviewer_identity == "reviewer-authorized"
    assert approved.decision_at is not None
    with pytest.raises(ValueError, match="already decided"):
        service.approve(
            case.case_id,
            execution.workflow_id,
            "reviewer-authorized",
        )


def test_correction_preserves_original_and_records_reviewer(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    review = service.start_review(case.case_id, execution.workflow_id)
    extractions = workflow.database.list_workflow_document_extractions(
        execution.workflow_id,
        case.case_id,
    )
    evidence = extractions[0].evidence_fields[0]

    correction = service.record_correction(
        case.case_id,
        execution.workflow_id,
        "reviewer-1",
        evidence.field_name,
        evidence.normalized_value or evidence.extracted_value or "",
        "reviewer-corrected-value",
        evidence.evidence_id,
        "Confirmed with source packet.",
    )

    assert correction.review_id == review.review_id
    assert correction.original_value
    assert correction.corrected_value == "reviewer-corrected-value"
    assert correction.reviewer_identity == "reviewer-1"
    assert correction.created_at <= datetime.now(timezone.utc)
    assert service.get_corrections(review.review_id) == [correction]


def test_workflow_isolation_and_report_human_separation(tmp_path) -> None:
    workflow, case, execution_a = complete_ready_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    review_a = service.start_review(case.case_id, execution_a.workflow_id)
    service.approve(
        case.case_id,
        execution_a.workflow_id,
        "reviewer-a",
    )

    document = workflow.database.list_documents(case.case_id)[0]
    execution_b = workflow.run_foundation_workflow(
        case.case_id,
        [document.document_id],
    )

    reviews_b = service.get_review_history(case.case_id, execution_b.workflow_id)
    assert reviews_b == []
    report_a = generate_transaction_report(
        workflow.database,
        case,
        execution_a.workflow_id,
    )
    report_b = generate_transaction_report(
        workflow.database,
        case,
        execution_b.workflow_id,
    )
    assert "Human decision: approve" in report_a
    assert "Human decision: none" in report_b
    assert "APPROVED" not in report_b
    assert review_a.workflow_id == execution_a.workflow_id


def test_review_required_workflow_cannot_be_approved(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case(
        "Example Exporter",
        buyer_name="Example Buyer",
        destination="UAE",
    )
    invoice = workflow.register_document(
        case.case_id,
        "invoice.pdf",
        make_pdf(
            "COMMERCIAL INVOICE\nInvoice No: REVIEW-1\n"
            "Invoice Date: 2026-12-01\nExporter: Example Exporter\n"
            "Importer: Example Buyer\nCurrency: USD\n"
            "Description of Goods: Cotton garments\nQuantity: 10\n"
            "Unit of Measure: PCS\nTotal Amount: USD 100.00"
        ),
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [invoice.document_id],
    )
    underwriting = next(
        result
        for result in execution.agent_results
        if result.agent_name == "underwriting"
    )
    assert underwriting.findings[0]["dossier"]["assessment_status"] == (
        "REVIEW_REQUIRED"
    )

    service = HumanReviewService(workflow.database)
    service.start_review(case.case_id, execution.workflow_id)
    with pytest.raises(ValueError, match="READY_FOR_LENDER_REVIEW"):
        service.approve(
            case.case_id,
            execution.workflow_id,
            "reviewer-authorized",
        )


def test_insufficient_information_workflow_cannot_be_approved(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    case = workflow.create_case("Example Exporter")
    corrupt = workflow.register_document(
        case.case_id,
        "insufficient.pdf",
        b"%PDF-1.7 corrupt",
    )
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [corrupt.document_id],
    )
    service = HumanReviewService(workflow.database)

    with pytest.raises(ValueError, match="cannot enter human review"):
        service.start_review(case.case_id, execution.workflow_id)


def test_telegram_approval_command_cannot_create_a_decision(tmp_path) -> None:
    workflow = make_workflow(tmp_path)
    database = workflow.database
    router = MessageRouter(workflow, database)
    identity = ChannelIdentity(
        channel="telegram",
        user_id="untrusted-user",
        conversation_id="chat-1",
    )

    response = router.handle(
        InboundMessage(
            identity=identity,
            text="/approve",
        )
    )

    assert response.case_id is None


def test_direct_approved_to_rejected_is_rejected(tmp_path) -> None:
    workflow, case, execution = complete_ready_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    review = service.start_review(case.case_id, execution.workflow_id)
    approved = service.approve(
        case.case_id,
        execution.workflow_id,
        "reviewer-1",
    )

    conflicting = approved.model_copy(
        update={
            "status": HumanReviewStatus.REJECTED,
            "decision": HumanReviewDecision.REJECT,
            "reviewer_identity": "reviewer-2",
            "comments": "attempted overwrite",
            "decision_at": datetime.now(timezone.utc),
        }
    )
    with pytest.raises(ValueError, match="immutable|already decided"):
        workflow.database.update_human_review(conflicting)

    assert workflow.database.get_human_review(review.review_id).status is (
        HumanReviewStatus.APPROVED
    )


def test_direct_rejected_to_approved_is_rejected(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    review = service.start_review(case.case_id, execution.workflow_id)
    rejected = service.reject(
        case.case_id,
        execution.workflow_id,
        "reviewer-1",
        "Evidence requires review.",
    )

    conflicting = rejected.model_copy(
        update={
            "status": HumanReviewStatus.APPROVED,
            "decision": HumanReviewDecision.APPROVE,
            "reviewer_identity": "reviewer-2",
            "comments": "attempted overwrite",
            "decision_at": datetime.now(timezone.utc),
        }
    )
    with pytest.raises(ValueError, match="immutable|already decided"):
        workflow.database.update_human_review(conflicting)

    assert workflow.database.get_human_review(review.review_id).status is (
        HumanReviewStatus.REJECTED
    )


def test_invalid_status_decision_combinations_are_rejected_by_database(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    database_path = workflow.database.database_path
    connection = sqlite3.connect(database_path)
    connection.execute("PRAGMA foreign_keys = ON")

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO human_reviews (
                review_id, case_id, workflow_id, status,
                reviewer_identity, decision, comments,
                created_at, updated_at, decision_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "invalid-approved",
                case.case_id,
                execution.workflow_id,
                "approved",
                "reviewer-1",
                "reject",
                "invalid",
                now,
                now,
                now,
            ),
        )
    connection.close()


def test_concurrent_two_approvals_have_exactly_one_success(tmp_path) -> None:
    workflow, case, execution = complete_ready_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    service.start_review(case.case_id, execution.workflow_id)
    second_service = HumanReviewService(Database(workflow.database.database_path))
    barrier = threading.Barrier(3)
    results = []
    lock = threading.Lock()

    def attempt(name: str, service_instance: HumanReviewService) -> None:
        barrier.wait()
        try:
            service_instance.approve(
                case.case_id,
                execution.workflow_id,
                name,
            )
            outcome = "success"
        except Exception as exc:
            outcome = f"error:{exc}"
        with lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=attempt, args=("reviewer-1", service)),
        threading.Thread(
            target=attempt,
            args=("reviewer-2", second_service),
        ),
    ]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert sum(result == "success" for result in results) == 1


def test_concurrent_approve_reject_have_exactly_one_success(tmp_path) -> None:
    workflow, case, execution = complete_ready_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    service.start_review(case.case_id, execution.workflow_id)
    second_service = HumanReviewService(Database(workflow.database.database_path))
    barrier = threading.Barrier(3)
    results = []
    lock = threading.Lock()

    def approve() -> None:
        barrier.wait()
        try:
            service.approve(
                case.case_id,
                execution.workflow_id,
                "reviewer-1",
            )
            outcome = "success"
        except Exception as exc:
            outcome = f"error:{exc}"
        with lock:
            results.append(outcome)

    def reject() -> None:
        barrier.wait()
        try:
            second_service.reject(
                case.case_id,
                execution.workflow_id,
                "reviewer-2",
                "Secondary evidence required.",
            )
            outcome = "success"
        except Exception as exc:
            outcome = f"error:{exc}"
        with lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=approve),
        threading.Thread(target=reject),
    ]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert sum(result == "success" for result in results) == 1


def test_reopening_creates_distinct_review_and_preserves_previous(tmp_path) -> None:
    workflow, case, execution = complete_invoice_workflow(tmp_path)
    service = HumanReviewService(workflow.database)
    first = service.start_review(case.case_id, execution.workflow_id)
    rejected = service.reject(
        case.case_id,
        execution.workflow_id,
        "reviewer-1",
        "Reopen for corrected evidence.",
    )

    reopened = service.start_review(case.case_id, execution.workflow_id)

    assert reopened.review_id != first.review_id
    assert reopened.review_id != rejected.review_id
    history = service.get_review_history(case.case_id, execution.workflow_id)
    assert len(history) == 2
    assert history[0].review_id == reopened.review_id
    assert rejected.review_id in {item.review_id for item in history}


def test_genuine_partial_workflow_cannot_be_approved(tmp_path) -> None:
    workflow = make_workflow(tmp_path)

    class BrokenAuditor(DocumentAuditor):
        def run(
            self,
            task: AgentTask,
            context: AgentExecutionContext,
        ) -> AgentResult:
            raise RuntimeError("controlled partial failure")

    case = workflow.create_case("Example Exporter")
    document = workflow.register_document(
        case.case_id,
        "partial.pdf",
        make_pdf("COMMERCIAL INVOICE\nInvoice No: PARTIAL-1"),
    )
    workflow.agents[1] = BrokenAuditor(workflow.tool_registry)
    execution = workflow.run_foundation_workflow(
        case.case_id,
        [document.document_id],
    )
    service = HumanReviewService(workflow.database)

    assert execution.status is WorkflowStatus.PARTIAL_FAILURE
    with pytest.raises(ValueError, match="cannot enter human review"):
        service.start_review(case.case_id, execution.workflow_id)


def test_human_review_sidebar_is_not_in_create_transaction_branch(tmp_path) -> None:
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    source = app_path.read_text(encoding="utf-8")

    create_section = source[
        source.index('with create_tab:'):
        source.index('if not cases:')
    ]
    assert "Human review" not in create_section
    assert "HumanReviewService" not in create_section
