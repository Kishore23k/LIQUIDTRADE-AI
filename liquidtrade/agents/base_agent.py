"""Structured agent contract and bounded tool invocation context."""

from abc import ABC, abstractmethod
import logging
import math
import time
from datetime import datetime, timezone
from queue import Queue
from threading import Event, Thread
from typing import Any

from pydantic import BaseModel

from liquidtrade.models import AgentResult, AgentStatus, AgentTask
from liquidtrade.tools.registry import (
    ToolLimitExceeded,
    ToolRegistry,
    ToolTimeoutError,
    create_default_tool_registry,
)

logger = logging.getLogger(__name__)
MAX_AGENT_TIMEOUT_SECONDS = 120.0
MAX_AGENT_TOOL_CALLS = 16


class AgentTimeoutError(TimeoutError):
    """Raised when an agent exceeds its execution deadline."""


class AgentExecutionContext:
    def __init__(
        self,
        registry: ToolRegistry,
        allowed_tools: frozenset[str],
        max_tool_calls: int,
        deadline: float,
    ) -> None:
        self._registry = registry
        self._allowed_tools = allowed_tools
        self._max_tool_calls = max_tool_calls
        self._deadline = deadline
        self._tool_calls = 0

    @property
    def tool_calls(self) -> int:
        return self._tool_calls

    def invoke_tool(
        self, name: str, payload: BaseModel | dict[str, Any]
    ) -> BaseModel:
        if self._tool_calls >= self._max_tool_calls:
            raise ToolLimitExceeded(
                f"Agent exceeded its limit of {self._max_tool_calls} tool calls"
            )
        self._tool_calls += 1
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise AgentTimeoutError("Agent execution deadline expired")
        try:
            return self._registry.invoke(
                name,
                payload,
                allowed_tools=self._allowed_tools,
                timeout_seconds=remaining,
            )
        except ToolTimeoutError as exc:
            raise AgentTimeoutError(str(exc)) from exc

    def ensure_time_remaining(self) -> None:
        if time.monotonic() >= self._deadline:
            raise AgentTimeoutError("Agent execution deadline expired")


class BaseAgent(ABC):
    def __init__(
        self,
        name: str,
        description: str,
        allowed_tools: set[str] | frozenset[str] | None = None,
        tool_registry: ToolRegistry | None = None,
        *,
        timeout_seconds: float = 15.0,
        max_tool_calls: int = 8,
    ) -> None:
        if not name.strip():
            raise ValueError("Agent name must not be blank")
        if not math.isfinite(timeout_seconds) or not (
            0 < timeout_seconds <= MAX_AGENT_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"Agent timeout must be greater than zero and at most "
                f"{MAX_AGENT_TIMEOUT_SECONDS:g} seconds"
            )
        if not 0 <= max_tool_calls <= MAX_AGENT_TOOL_CALLS:
            raise ValueError(
                f"Maximum tool calls must be between 0 and {MAX_AGENT_TOOL_CALLS}"
            )

        self.name = name
        self.description = description
        self.allowed_tools = frozenset(allowed_tools or set())
        self.tool_registry = (
            tool_registry
            if tool_registry is not None
            else create_default_tool_registry()
        )
        missing_tools = self.allowed_tools - self.tool_registry.tool_names
        if missing_tools:
            raise ValueError(
                f"Agent {name!r} allows unregistered tools: {sorted(missing_tools)}"
            )
        self.timeout_seconds = timeout_seconds
        self.max_tool_calls = max_tool_calls

    def execute(self, task: AgentTask) -> AgentResult:
        started_at = datetime.now(timezone.utc)
        monotonic_start = time.monotonic()
        try:
            if task.agent_name != self.name:
                raise ValueError(
                    f"Task is for {task.agent_name!r}, not agent {self.name!r}"
                )
            execution_context = AgentExecutionContext(
                registry=self.tool_registry,
                allowed_tools=self.allowed_tools,
                max_tool_calls=self.max_tool_calls,
                deadline=monotonic_start + self.timeout_seconds,
            )
            completed = Event()
            outcome: Queue[tuple[bool, object]] = Queue(maxsize=1)

            def execute_agent() -> None:
                try:
                    outcome.put((True, self.run(task, execution_context)))
                except Exception as exc:
                    outcome.put((False, exc))
                finally:
                    completed.set()

            worker = Thread(
                target=execute_agent,
                name=f"liquidtrade-agent-{self.name}",
                daemon=True,
            )
            worker.start()
            if not completed.wait(self.timeout_seconds):
                raise AgentTimeoutError(
                    f"Agent exceeded its {self.timeout_seconds:.2f}s timeout"
                )
            succeeded, result_value = outcome.get_nowait()
            if not succeeded:
                if isinstance(result_value, Exception):
                    raise result_value
                raise RuntimeError(f"Agent {self.name!r} terminated unexpectedly")
            if not isinstance(result_value, AgentResult):
                raise TypeError(f"Agent {self.name!r} returned an invalid result")
            result = result_value
            if result.agent_name != self.name or result.case_id != task.case_id:
                raise ValueError(
                    "Agent result identity does not match its execution task"
                )
            execution_context.ensure_time_remaining()
        except (AgentTimeoutError, ToolTimeoutError) as exc:
            logger.warning("Agent %s timed out for case %s: %s", self.name, task.case_id, exc)
            result = AgentResult(
                agent_name=self.name,
                status=AgentStatus.TIMED_OUT,
                case_id=task.case_id,
                summary="Agent execution exceeded its time limit",
                errors=[str(exc)],
                retryable=True,
            )
        except Exception as exc:
            logger.exception("Agent %s failed for case %s", self.name, task.case_id)
            result = AgentResult(
                agent_name=self.name,
                status=AgentStatus.FAILED,
                case_id=task.case_id,
                summary="Agent execution failed",
                errors=[str(exc)],
            )

        finished_at = datetime.now(timezone.utc)
        duration_ms = (time.monotonic() - monotonic_start) * 1000
        if result.status is AgentStatus.FAILED:
            logger.error("Agent %s returned a failed result for case %s", self.name, task.case_id)
        else:
            logger.info(
                "Agent %s finished case %s with status %s in %.1f ms",
                self.name,
                task.case_id,
                result.status.value,
                duration_ms,
            )
        return result.model_copy(
            update={
                "execution_timestamp": finished_at,
                "started_at": started_at,
                "finished_at": finished_at,
                "duration_ms": duration_ms,
            }
        )

    @abstractmethod
    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        """Run this agent's deterministic or AI-backed work."""
