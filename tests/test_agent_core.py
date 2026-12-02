import time

import pytest
from pydantic import BaseModel, ValidationError

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import (
    AgentResult,
    AgentStatus,
    AgentTask,
    ShipmentCase,
)
from liquidtrade.tools.registry import (
    ToolPermissionError,
    ToolRegistry,
    ToolTimeoutError,
)


class CountInput(BaseModel):
    value: int


class CountOutput(BaseModel):
    total: int


def task_for(agent_name: str) -> AgentTask:
    case = ShipmentCase(exporter_name="Example Exporter")
    return AgentTask(
        workflow_id="workflow-1",
        case_id=case.case_id,
        agent_name=agent_name,
        sequence=0,
        case=case,
    )


class SuccessfulAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__("test", "Returns a structured result.")

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary="Completed deterministic test work.",
            findings=[{"check": "manifest", "count": 0}],
        )


class FailingAgent(SuccessfulAgent):
    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        raise RuntimeError("controlled failure")


class UnauthorizedAgent(BaseAgent):
    def __init__(self, registry: ToolRegistry) -> None:
        super().__init__("unauthorized", "Must not use the registered tool.", tool_registry=registry)

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        context.invoke_tool("count", {"value": 2})
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary="Unexpectedly ran a restricted tool.",
        )


class ToolLimitAgent(BaseAgent):
    def __init__(self, registry: ToolRegistry) -> None:
        super().__init__(
            "limited",
            "Has no tool-call allowance.",
            allowed_tools={"count"},
            tool_registry=registry,
            max_tool_calls=0,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        context.invoke_tool("count", {"value": 1})
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary="Unexpectedly exceeded the call limit.",
        )


class SlowAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(
            "slow",
            "Sleeps beyond the test timeout.",
            timeout_seconds=0.02,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        time.sleep(0.15)
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary="Finished too late.",
        )


def test_base_agent_stamps_and_validates_structured_result() -> None:
    result = SuccessfulAgent().execute(task_for("test"))

    assert result.status is AgentStatus.COMPLETED
    assert result.findings == [{"check": "manifest", "count": 0}]
    assert result.started_at is not None
    assert result.finished_at is not None
    assert result.execution_timestamp == result.finished_at
    assert result.duration_ms is not None and result.duration_ms >= 0


def test_base_agent_returns_failure_result_for_agent_exception() -> None:
    result = FailingAgent().execute(task_for("test"))

    assert result.status is AgentStatus.FAILED
    assert result.errors == ["controlled failure"]
    assert result.finished_at is not None


def test_agent_timeout_is_bounded_and_retryable() -> None:
    result = SlowAgent().execute(task_for("slow"))

    assert result.status is AgentStatus.TIMED_OUT
    assert result.retryable
    assert result.duration_ms is not None and result.duration_ms < 100


def test_registry_enforces_permissions_and_validates_schemas() -> None:
    registry = ToolRegistry()
    registry.register(
        "count",
        "Return the input value.",
        CountInput,
        CountOutput,
        lambda payload: {"total": payload.value},
    )

    with pytest.raises(ToolPermissionError, match="not allowed"):
        registry.invoke("count", {"value": 2}, allowed_tools=set())
    with pytest.raises(ValidationError):
        registry.invoke("count", {"value": "not-an-integer"}, allowed_tools={"count"})

    output = registry.invoke("count", {"value": 2}, allowed_tools={"count"})

    assert isinstance(output, CountOutput)
    assert output.total == 2
    registry.register(
        "bad-output",
        "Returns output that does not match its contract.",
        CountInput,
        CountOutput,
        lambda payload: {"unexpected": payload.value},
    )
    with pytest.raises(ValidationError):
        registry.invoke(
            "bad-output", {"value": 2}, allowed_tools={"bad-output"}
        )

    denied = UnauthorizedAgent(registry).execute(task_for("unauthorized"))
    assert denied.status is AgentStatus.FAILED
    assert "not allowed" in denied.errors[0]
    limited = ToolLimitAgent(registry).execute(task_for("limited"))
    assert limited.status is AgentStatus.FAILED
    assert "limit of 0 tool calls" in limited.errors[0]


def test_registry_enforces_tool_timeout() -> None:
    registry = ToolRegistry()

    def slow_handler(payload: CountInput) -> dict[str, int]:
        time.sleep(0.1)
        return {"total": payload.value}

    registry.register(
        "slow",
        "Slow test handler.",
        CountInput,
        CountOutput,
        slow_handler,
        timeout_seconds=0.01,
    )

    with pytest.raises(ToolTimeoutError, match="exceeded"):
        registry.invoke("slow", {"value": 1}, allowed_tools={"slow"})
