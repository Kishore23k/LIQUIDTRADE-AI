from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from liquidtrade.models import (
    AgentResult,
    AgentStatus,
    AgentTask,
    DocumentRecord,
    RiskAssessment,
    ShipmentCase,
    ShipmentStatus,
)


def test_shipment_case_defaults_and_validation() -> None:
    case = ShipmentCase(exporter_name="Example Exporter")

    assert case.status is ShipmentStatus.CREATED
    assert case.case_id
    assert case.case_reference.startswith("LT-")
    with pytest.raises(ValidationError):
        ShipmentCase(exporter_name=" ")


def test_document_and_agent_result_require_valid_data() -> None:
    document = DocumentRecord(
        case_id="case-1",
        original_filename="invoice.pdf",
        stored_filename="unique.pdf",
        storage_path="/tmp/unique.pdf",
        content_type="application/pdf",
        size_bytes=123,
    )
    result = AgentResult(
        agent_name="intake",
        status=AgentStatus.NOT_IMPLEMENTED,
        case_id="case-1",
        summary="Not implemented",
    )

    assert document.uploaded_at.tzinfo == timezone.utc
    assert result.findings == []
    assert result.warnings == []
    assert result.execution_timestamp.tzinfo == timezone.utc
    with pytest.raises(ValidationError):
        AgentResult(
            agent_name="intake",
            status="approved",
            case_id="case-1",
            summary="Invalid status",
        )
    with pytest.raises(ValidationError):
        DocumentRecord(
            case_id="case-1",
            original_filename="invoice.pdf",
            stored_filename="unique.pdf",
            storage_path="/tmp/unique.pdf",
            content_type="application/pdf",
            size_bytes=0,
        )


def test_agent_task_validates_case_and_document_ownership() -> None:
    case = ShipmentCase(exporter_name="Example Exporter")
    task = AgentTask(
        workflow_id="workflow-1",
        case_id=case.case_id,
        agent_name="intake",
        sequence=0,
        case=case,
    )

    assert task.depends_on == []
    with pytest.raises(ValidationError, match="must match"):
        AgentTask(
            workflow_id="workflow-1",
            case_id="other-case",
            agent_name="intake",
            sequence=0,
            case=case,
        )


def test_risk_assessment_is_not_an_approval() -> None:
    assessment = RiskAssessment(
        case_id="case-1",
        evidence=[{"source": "invoice.pdf", "status": "uploaded"}],
    )

    assert assessment.requires_human_review
    assert assessment.assessment_status == "not_assessed"
    assert "not a" in assessment.explanation
