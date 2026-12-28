"""Evidence-backed checks across the default export document pack."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.agent_tools import AuditDocumentsOutput
from liquidtrade.tools.registry import ToolRegistry, create_default_tool_registry


class DocumentAuditor(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        registry = (
            tool_registry
            if tool_registry is not None
            else create_default_tool_registry()
        )
        allowed_tools = set()
        if "audit_document_consistency" in registry.tool_names:
            allowed_tools.add("audit_document_consistency")
        super().__init__(
            name="document_auditor",
            description="Checks core export documents for completeness and mismatches.",
            allowed_tools=allowed_tools,
            tool_registry=registry,
            timeout_seconds=60.0,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        if "audit_document_consistency" not in self.allowed_tools:
            return AgentResult(
                agent_name=self.name,
                status=AgentStatus.NOT_IMPLEMENTED,
                case_id=task.case_id,
                summary="Document consistency checking is not configured.",
                warnings=["No document-audit tool is available in this deployment."],
            )

        audit = AuditDocumentsOutput.model_validate(
            context.invoke_tool(
                "audit_document_consistency",
                {
                    "documents": task.documents,
                    "workflow_id": task.workflow_id,
                },
            )
        ).audit
        critical_checks = [check for check in audit.checks if check.severity == "critical"]
        warnings = [check.message for check in audit.checks if check.severity == "warning"]
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary=(
                f"Compared {audit.compared_field_count} field(s) across the export "
                f"document pack and found {len(critical_checks)} critical discrepancy "
                f"or discrepancies."
            ),
            findings=[check.model_dump(mode="json") for check in audit.checks],
            evidence_ids=[
                evidence_id for check in audit.checks for evidence_id in check.evidence_ids
            ],
            warnings=warnings,
        )
