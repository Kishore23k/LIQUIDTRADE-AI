"""Underwriting interface; no risk decision or lender dossier is generated."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.registry import ToolRegistry


class UnderwritingAgent(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        super().__init__(
            name="underwriting",
            description="Consolidates agent evidence; underwriting logic is not implemented.",
            tool_registry=tool_registry,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.NOT_IMPLEMENTED,
            case_id=task.case_id,
            summary="Underwriting analysis and dossier generation are not implemented.",
            warnings=[
                "No lender policy or risk rules were applied; no financing decision was made."
            ],
        )
