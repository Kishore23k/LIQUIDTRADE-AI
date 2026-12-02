"""Shipment guardian interface; no live tracking checks are implemented."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.registry import ToolRegistry


class ShipmentGuardian(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        super().__init__(
            name="shipment_guardian",
            description="Checks shipment and collateral evidence; integrations are not configured.",
            tool_registry=tool_registry,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.NOT_IMPLEMENTED,
            case_id=task.case_id,
            summary="Shipment and collateral monitoring is not implemented; no live checks were performed.",
            warnings=[
                "No carrier, AIS, insurance, or pledge integrations are configured."
            ],
        )
