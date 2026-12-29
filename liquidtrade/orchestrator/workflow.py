"""Case workflow coordination and ordered, persisted agent execution."""

from datetime import datetime, timezone
import logging
from uuid import uuid4

from liquidtrade.config import get_settings
from liquidtrade.services.llm_provider import create_llm_provider

from liquidtrade.agents import (
    BaseAgent,
    DocumentAuditor,
    IntakeAgent,
    ShipmentGuardian,
    UnderwritingAgent,
)
from liquidtrade.database.db import Database
from liquidtrade.models import (
    AgentExecutionRecord,
    AgentResult,
    AgentStatus,
    AgentTask,
    DocumentRecord,
    ShipmentCase,
    ShipmentStatus,
    WorkflowExecution,
    WorkflowExecutionSummary,
    WorkflowStatus,
    ValidationRule,
)
from liquidtrade.services.document_intelligence import DocumentIntelligenceService
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.services.ocr import OCRAdapter
from liquidtrade.tools.registry import (
    ToolRegistry,
    create_default_tool_registry,
    register_document_audit_tool,
    register_document_processing_tool,
)

logger = logging.getLogger(__name__)
MAX_AGENT_RETRIES = 3

AGENT_DEPENDENCIES: dict[str, list[str]] = {
    "intake": [],
    "document_auditor": ["intake"],
    "shipment_guardian": ["intake"],
    "underwriting": ["intake", "document_auditor", "shipment_guardian"],
}


class WorkflowOrchestrator:
    def __init__(
        self,
        database: Database,
        storage: DocumentStorage,
        *,
        tool_registry: ToolRegistry | None = None,
        max_agent_retries: int = 1,
        ocr_adapter: OCRAdapter | None = None,
    ) -> None:
        if not 0 <= max_agent_retries <= MAX_AGENT_RETRIES:
            raise ValueError(
                f"Maximum agent retries must be between 0 and {MAX_AGENT_RETRIES}"
            )
        self.database = database
        self.storage = storage
        settings = get_settings()

        llm_provider = create_llm_provider(
            llm_provider=settings.llm_provider,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            groq_api_key=settings.groq_api_key,
            groq_model=settings.groq_model,
        )

        logger.info("Active LLM provider: %s", llm_provider.name)

        self.document_intelligence = DocumentIntelligenceService(
            database,
            ocr_adapter=ocr_adapter,
            llm_provider=llm_provider,
            llm_timeout_seconds=settings.llm_timeout_seconds,
        )
        self.tool_registry = (
            tool_registry
            if tool_registry is not None
            else create_default_tool_registry(self.document_intelligence)
        )
        if "process_documents" not in self.tool_registry.tool_names:
            register_document_processing_tool(
                self.tool_registry, self.document_intelligence
            )
        if "audit_document_consistency" not in self.tool_registry.tool_names:
            register_document_audit_tool(self.tool_registry, self.document_intelligence)
        if "case_extractions" not in self.tool_registry.tool_names:
            from liquidtrade.tools.agent_tools import (
                CaseExtractionsInput,
                CaseExtractionsOutput,
            )
            self.tool_registry.register(
                name="case_extractions",
                description="Read persisted extractions for the current workflow snapshot.",
                input_model=CaseExtractionsInput,
                output_model=CaseExtractionsOutput,
                handler=lambda payload: CaseExtractionsOutput(
                    extractions=self.database.list_workflow_document_extractions(
                        payload.workflow_id,
                        payload.case_id,
                    )
                ),
                timeout_seconds=5.0,
            )
        self.max_agent_retries = max_agent_retries
        self.agents = [
            IntakeAgent(self.tool_registry),
            DocumentAuditor(self.tool_registry),
            ShipmentGuardian(self.tool_registry),
            UnderwritingAgent(self.tool_registry),
        ]

    def initialize(self) -> None:
        self.database.initialize()

    def create_case(
        self,
        exporter_name: str,
        buyer_name: str | None = None,
        commodity: str | None = None,
        origin: str | None = None,
        destination: str | None = None,
        organization_id: str | None = None,
    ) -> ShipmentCase:
        case = ShipmentCase(
            organization_id=organization_id,
            exporter_name=exporter_name.strip(),
            buyer_name=buyer_name or None,
            commodity=commodity or None,
            origin=origin or None,
            destination=destination or None,
        )
        logger.info("Creating shipment case %s", case.case_reference)
        return self.database.create_case(case)

    def register_document(
        self, case_id: str, original_filename: str, content: bytes
    ) -> DocumentRecord:
        if self.database.get_case(case_id) is None:
            raise ValueError(f"Shipment case not found: {case_id}")
        document = self.storage.save(case_id, original_filename, content)
        try:
            self.database.create_document(document)
        except Exception:
            self.storage.remove(document)
            raise

        self.database.update_case_status(
            case_id, ShipmentStatus.DOCUMENTS_RECEIVED, datetime.now(timezone.utc)
        )
        logger.info("Registered document %s for case %s", document.document_id, case_id)
        return document

    def replace_document(
        self,
        case_id: str,
        original_document_id: str,
        original_filename: str,
        content: bytes,
    ) -> DocumentRecord:
        """Store a corrected original and retain the previous version as history."""
        original = self.database.get_document(original_document_id)
        if original is None or original.case_id != case_id:
            raise ValueError(f"Document not found for shipment case: {original_document_id}")
        if not original.is_active:
            raise ValueError("Only an active document can be replaced")
        replacement = self.storage.save(case_id, original_filename, content).model_copy(
            update={"replaces_document_id": original_document_id}
        )
        try:
            self.database.replace_document(original_document_id, replacement)
        except Exception:
            self.storage.remove(replacement)
            raise
        self.database.update_case_status(
            case_id, ShipmentStatus.DOCUMENTS_RECEIVED, datetime.now(timezone.utc)
        )
        logger.info(
            "Replaced document %s with %s for case %s",
            original_document_id,
            replacement.document_id,
            case_id,
        )
        return replacement

    def list_cases(self, organization_id: str | None = None) -> list[ShipmentCase]:
        return self.database.list_cases(organization_id)

    def add_case_comment(self, case_id: str, user_id: str, comment_text: str) -> None:
        self.database.add_case_comment(case_id, user_id, comment_text)

    def list_case_comments(self, case_id: str) -> list[dict[str, str]]:
        return self.database.list_case_comments(case_id)

    def create_case_task(self, case_id: str, title: str, assigned_user_id: str | None, due_date: str | None, created_by_user_id: str, finding_id: str | None = None) -> None:
        self.database.create_case_task(case_id, title, assigned_user_id, due_date, created_by_user_id, finding_id)

    def list_case_tasks(self, case_id: str) -> list[dict[str, object]]:
        return self.database.list_case_tasks(case_id)

    def complete_case_task(self, task_id: str) -> bool:
        return self.database.complete_case_task(task_id)

    def list_validation_rules(self) -> list[ValidationRule]:
        return self.database.list_validation_rules()

    def create_validation_rule(self, rule: ValidationRule) -> ValidationRule:
        return self.database.create_validation_rule(rule)

    def set_validation_rule_active(self, rule_id: str, is_active: bool) -> bool:
        return self.database.set_validation_rule_active(rule_id, is_active)

    def list_documents(self, case_id: str) -> list[DocumentRecord]:
        return self.database.list_documents(case_id)

    def list_document_history(self, case_id: str) -> list[DocumentRecord]:
        return self.database.list_document_history(case_id)

    def list_document_extractions(self, case_id: str):
        """Return persisted extraction runs for use in case-review interfaces."""
        return self.database.list_document_extractions(case_id)

    def list_review_findings(self, workflow_id: str) -> list[dict[str, object]]:
        return self.database.list_review_findings(workflow_id)

    def resolve_review_finding(self, finding_id: str, resolution_note: str) -> bool:
        return self.database.resolve_review_finding(finding_id, resolution_note)

    def save_evidence_review(
        self,
        evidence_id: str,
        review_status: str,
        corrected_value: str | None = None,
        review_note: str | None = None,
    ) -> None:
        self.database.save_evidence_review(
            evidence_id, review_status, corrected_value, review_note
        )

    def list_evidence_reviews(self, evidence_ids: list[str]) -> dict[str, dict[str, str | None]]:
        return self.database.list_evidence_reviews(evidence_ids)

    def list_agent_executions(self, case_id: str) -> list[AgentExecutionRecord]:
        return self.database.list_agent_executions(case_id)

    def list_workflow_executions(
        self, case_id: str
    ) -> list[WorkflowExecutionSummary]:
        return self.database.list_workflow_executions(case_id)

    def set_case_status(self, case_id: str, status: ShipmentStatus) -> ShipmentCase:
        updated_at = datetime.now(timezone.utc)
        if not self.database.update_case_status(case_id, status, updated_at):
            raise ValueError(f"Shipment case not found: {case_id}")
        case = self.database.get_case(case_id)
        if case is None:
            raise RuntimeError(f"Shipment case disappeared after status update: {case_id}")
        return case

    def run_foundation_workflow(
        self,
        case_id: str,
        document_ids: list[str] | None = None,
    ) -> WorkflowExecution:
        case = self.database.get_case(case_id)
        if case is None:
            raise ValueError(f"Shipment case not found: {case_id}")
        self.set_case_status(case_id, ShipmentStatus.IN_REVIEW)

        workflow = WorkflowExecution(
            workflow_id=str(uuid4()),
            case_id=case_id,
            status=WorkflowStatus.RUNNING,
            started_at=datetime.now(timezone.utc),
        )
        self.database.create_workflow_execution(workflow)
        results: list[AgentResult] = []
        intake_flushed = False

        try:
            documents = self.database.claim_unlinked_workflow_documents(
                workflow.workflow_id,
                case_id,
                document_ids,
            )
            self.document_intelligence.start_extraction_lifecycle(
                workflow.workflow_id
            )
            tasks = self._create_tasks(workflow.workflow_id, case, documents)
            agents_by_name = {agent.name: agent for agent in self.agents}
            for task in tasks:
                agent = agents_by_name.get(task.agent_name)
                if agent is None:
                    raise ValueError(f"No agent registered for task: {task.agent_name}")
                results_by_agent = {result.agent_name: result for result in results}
                missing_results = set(task.depends_on) - results_by_agent.keys()
                if missing_results:
                    raise RuntimeError(
                        f"Dependencies have no results for {task.agent_name!r}: "
                        f"{sorted(missing_results)}"
                    )
                task_with_results = task.model_copy(
                    update={
                        "prior_results": [
                            results_by_agent[name] for name in task.depends_on
                        ]
                    }
                )
                result = self._execute_task(agent, task_with_results)
                if task.agent_name == "intake":
                    if result.status is AgentStatus.COMPLETED:
                        flushed = self.document_intelligence.flush_pending_extractions(
                            workflow.workflow_id,
                            documents,
                        )
                        if len(flushed) != len(documents):
                            raise RuntimeError(
                                "Intake did not produce all workflow snapshot extractions"
                            )
                        intake_flushed = True
                    else:
                        self.document_intelligence.discard_pending_extractions(
                            workflow.workflow_id
                        )
                results.append(result)

            if any(
                result.status in {AgentStatus.FAILED, AgentStatus.TIMED_OUT}
                for result in results
            ):
                final_status = WorkflowStatus.PARTIAL_FAILURE

            elif any(
                result.status is AgentStatus.NOT_IMPLEMENTED
                for result in results
            ):
                final_status = WorkflowStatus.PARTIALLY_COMPLETED

            else:
                final_status = WorkflowStatus.COMPLETED
            if not intake_flushed:
                self.document_intelligence.discard_pending_extractions(
                    workflow.workflow_id
                )
            finished_at = datetime.now(timezone.utc)
            if not self.database.finish_workflow_execution(
                workflow.workflow_id, final_status, finished_at
            ):
                raise RuntimeError("Could not save final workflow status")
            return workflow.model_copy(
                update={
                    "status": final_status,
                    "finished_at": finished_at,
                    "agent_results": results,
                }
            )
        except Exception as exc:
            self.document_intelligence.discard_pending_extractions(
                workflow.workflow_id
            )
            logger.exception(
                "Workflow %s failed while coordinating case %s",
                workflow.workflow_id,
                case_id,
            )
            try:
                updated = self.database.finish_workflow_execution(
                    workflow.workflow_id,
                    WorkflowStatus.FAILED,
                    datetime.now(timezone.utc),
                    error_details=str(exc),
                )
                if not updated:
                    logger.error(
                        "Workflow status row was missing while marking %s failed",
                        workflow.workflow_id,
                    )
            except Exception:
                logger.exception(
                    "Could not persist failed workflow status for %s",
                    workflow.workflow_id,
                )
            raise

    def _create_tasks(
        self,
        workflow_id: str,
        case: ShipmentCase,
        documents: list[DocumentRecord],
    ) -> list[AgentTask]:
        tasks: list[AgentTask] = []
        scheduled_agents: set[str] = set()
        for sequence, agent in enumerate(self.agents):
            dependencies = AGENT_DEPENDENCIES.get(agent.name, [])
            missing_dependencies = set(dependencies) - scheduled_agents
            if missing_dependencies:
                raise ValueError(
                    f"Agent {agent.name!r} is scheduled before dependencies: "
                    f"{sorted(missing_dependencies)}"
                )
            task = AgentTask(
                workflow_id=workflow_id,
                case_id=case.case_id,
                agent_name=agent.name,
                sequence=sequence,
                depends_on=dependencies,
                case=case,
                documents=documents,
            )
            tasks.append(task)
            scheduled_agents.add(agent.name)
        return tasks

    def _execute_task(self, agent: BaseAgent, task: AgentTask) -> AgentResult:
        for attempt in range(1, self.max_agent_retries + 2):
            current_task = task.model_copy(update={"attempt": attempt})
            started_at = datetime.now(timezone.utc)
            execution = AgentExecutionRecord(
                execution_id=str(uuid4()),
                task_id=task.task_id,
                workflow_id=task.workflow_id,
                case_id=task.case_id,
                agent_name=agent.name,
                sequence=task.sequence,
                depends_on=list(task.depends_on),
                attempt=attempt,
                status=AgentStatus.RUNNING,
                started_at=started_at,
            )
            self.database.create_agent_execution(execution)
            result = agent.execute(current_task)
            if not self.database.finish_agent_execution(
                execution.execution_id, result
            ):
                raise RuntimeError(
                    f"Could not persist result for agent execution {execution.execution_id}"
                )
            if agent.name == "document_auditor" and result.findings:
                self.database.create_review_findings(
                    task.case_id, task.workflow_id, result.findings
                )
            if (
                result.status is AgentStatus.TIMED_OUT
                and result.retryable
                and attempt <= self.max_agent_retries
            ):
                logger.warning(
                    "Retrying timed-out agent %s for case %s (attempt %s/%s)",
                    agent.name,
                    task.case_id,
                    attempt + 1,
                    self.max_agent_retries + 1,
                )
                continue
            return result
        raise RuntimeError(f"Agent task {task.task_id} exhausted its retry limit")
