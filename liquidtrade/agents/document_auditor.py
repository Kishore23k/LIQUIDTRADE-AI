"""Document auditor interface; cross-document checks are not implemented."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.registry import ToolRegistry


class DocumentAuditor(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        super().__init__(
            name="document_auditor",
            description="Compares export documents; checks are not implemented.",
            tool_registry=tool_registry,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.NOT_IMPLEMENTED,
            case_id=task.case_id,
            summary="Cross-document auditing is not implemented.",
            warnings=["No consistency checks or correction suggestions were produced."],
        )
