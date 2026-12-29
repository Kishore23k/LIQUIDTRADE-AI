"""Persistable workflow execution state."""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field

from liquidtrade.models.agent_result import AgentResult, AgentStatus


class WorkflowStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    PARTIAL_FAILURE = "partial_failure"
    FAILED = "failed"


class WorkflowExecution(BaseModel):
    workflow_id: str
    case_id: str
    status: WorkflowStatus
    started_at: datetime
    finished_at: datetime | None = None
    agent_results: list[AgentResult] = Field(default_factory=list)
    error_details: str | None = None


class AgentExecutionRecord(BaseModel):
    execution_id: str = Field(default_factory=lambda: str(uuid4()))
    task_id: str
    workflow_id: str
    case_id: str
    agent_name: str
    sequence: int = Field(ge=0)
    depends_on: list[str] = Field(default_factory=list)
    attempt: int = Field(ge=1)
    status: AgentStatus
    started_at: datetime
    finished_at: datetime | None = None
    output: AgentResult | None = None
    error_details: str | None = None


class WorkflowExecutionSummary(BaseModel):
    """Workflow metadata returned from SQLite without loading agent outputs."""

    workflow_id: str
    case_id: str
    status: WorkflowStatus
    started_at: datetime
    finished_at: datetime | None = None
    error_details: str | None = None
    execution_count: int = 0
