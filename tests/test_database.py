from datetime import datetime, timezone

from liquidtrade.database.db import Database
from liquidtrade.models import (
    AgentExecutionRecord,
    AgentResult,
    AgentStatus,
    DocumentRecord,
    ShipmentCase,
    ShipmentStatus,
    WorkflowExecution,
    WorkflowStatus,
)


def test_case_and_document_round_trip(tmp_path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case(ShipmentCase(exporter_name="Example Exporter"))
    document = DocumentRecord(
        case_id=case.case_id,
        original_filename="invoice.pdf",
        stored_filename="unique.pdf",
        storage_path=str(tmp_path / "unique.pdf"),
        content_type="application/pdf",
        size_bytes=123,
    )
    database.create_document(document)

    loaded_case = database.get_case(case.case_id)
    loaded_documents = database.list_documents(case.case_id)

    assert loaded_case == case
    assert loaded_documents == [document]
    assert database.list_cases() == [case]


def test_status_update_and_missing_case(tmp_path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case(ShipmentCase(exporter_name="Example Exporter"))
    timestamp = datetime.now(timezone.utc)

    assert database.update_case_status(
        case.case_id, ShipmentStatus.IN_REVIEW, timestamp
    )
    assert database.get_case(case.case_id).status is ShipmentStatus.IN_REVIEW
    assert not database.update_case_status(
        "missing", ShipmentStatus.COMPLETED, timestamp
    )


def test_default_validation_rules_are_seeded_and_can_be_disabled(tmp_path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()

    rules = database.list_validation_rules()

    assert {rule.rule_id for rule in rules} >= {
        "required-commercial-invoice-v1",
        "required-packing-list-v1",
        "required-bill-of-lading-v1",
    }
    assert database.set_validation_rule_active("required-bill-of-lading-v1", False)
    disabled = next(
        rule
        for rule in database.list_validation_rules()
        if rule.rule_id == "required-bill-of-lading-v1"
    )
    assert not disabled.is_active


def test_workflow_and_agent_execution_history_round_trip(tmp_path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    case = database.create_case(ShipmentCase(exporter_name="Example Exporter"))
    workflow = database.create_workflow_execution(
        WorkflowExecution(
            workflow_id="workflow-1",
            case_id=case.case_id,
            status=WorkflowStatus.RUNNING,
            started_at=datetime.now(timezone.utc),
        )
    )
    agent_execution = database.create_agent_execution(
        AgentExecutionRecord(
            task_id="task-1",
            workflow_id=workflow.workflow_id,
            case_id=case.case_id,
            agent_name="intake",
            sequence=0,
            attempt=1,
            status=AgentStatus.RUNNING,
            started_at=datetime.now(timezone.utc),
        )
    )
    result = AgentResult(
        agent_name="intake",
        status=AgentStatus.COMPLETED,
        case_id=case.case_id,
        summary="Manifest recorded.",
        warnings=["Classification is not implemented."],
    )

    assert database.finish_agent_execution(agent_execution.execution_id, result)
    assert database.finish_workflow_execution(
        workflow.workflow_id,
        WorkflowStatus.COMPLETED,
        datetime.now(timezone.utc),
    )

    saved_agent_execution = database.list_agent_executions(case.case_id)[0]
    saved_workflow = database.list_workflow_executions(case.case_id)[0]
    assert saved_agent_execution.output.status is AgentStatus.COMPLETED
    assert saved_agent_execution.output.warnings == result.warnings
    assert saved_agent_execution.finished_at is not None
    assert saved_agent_execution.status is AgentStatus.COMPLETED
    assert saved_workflow.status is WorkflowStatus.COMPLETED
    assert saved_workflow.execution_count == 1
