"""Intake agent runs deterministic document-manifest and extraction tools."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.agent_tools import (
    DocumentManifestOutput,
    ProcessDocumentsOutput,
)
from liquidtrade.tools.registry import ToolRegistry, create_default_tool_registry


class IntakeAgent(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        registry = (
            tool_registry
            if tool_registry is not None
            else create_default_tool_registry()
        )
        allowed_tools = {"document_manifest"}
        if "process_documents" in registry.tool_names:
            allowed_tools.add("process_documents")
        super().__init__(
            name="intake",
            description=(
                "Summarizes uploaded metadata and runs configured deterministic "
                "document extraction."
            ),
            allowed_tools=allowed_tools,
            tool_registry=registry,
            timeout_seconds=60.0,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        manifest = DocumentManifestOutput.model_validate(
            context.invoke_tool("document_manifest", {"documents": task.documents})
        )
        extractions = []
        if "process_documents" in self.allowed_tools:
            processed = ProcessDocumentsOutput.model_validate(
                context.invoke_tool(
                    "process_documents",
                    {
                        "documents": task.documents,
                        "workflow_id": task.workflow_id,
                    },
                )
            )
            extractions = processed.extractions

        findings = [
            {
                "type": "document_manifest",
                "document_count": manifest.document_count,
                "pdf_count": manifest.pdf_count,
                "image_count": manifest.image_count,
                "total_bytes": manifest.total_bytes,
            }
        ]
        warnings = [
            "LLM-based extraction is not implemented; only deterministic labeled fields are extracted."
        ]
        if "process_documents" not in self.allowed_tools:
            warnings.append(
                "Document intelligence service is not configured; no document field extraction was performed."
            )
        evidence_ids = list(manifest.evidence_ids)
        errors: list[str] = []
        failed_extractions: list[str] = []
        for extraction in extractions:
            findings.append(
                {
                    "type": "document_extraction",
                    "document_id": extraction.source_document_id,
                    "document_type": extraction.document_type.value,
                    "status": extraction.extraction_status.value,
                    "evidence_field_count": len(extraction.evidence_fields),
                    "error_count": len(extraction.errors),
                }
            )
            evidence_ids.extend(
                evidence.evidence_id for evidence in extraction.evidence_fields
            )
            warnings.extend(extraction.warnings)
            errors.extend(extraction.errors)
            if extraction.extraction_status.value == "failed":
                failed_extractions.append(
                    f"{extraction.source_filename}: {', '.join(extraction.errors) or 'PDF extraction failed'}"
                )

        status = (
            AgentStatus.FAILED
            if failed_extractions
            else AgentStatus.COMPLETED
        )
        return AgentResult(
            agent_name=self.name,
            status=status,
            case_id=task.case_id,
            summary=(
                f"Recorded metadata for {manifest.document_count} document(s) and "
                f"processed {len(extractions)} extraction result(s)."
                if not failed_extractions
                else (
                    f"Recorded metadata for {manifest.document_count} document(s), but "
                    f"{len(failed_extractions)} extraction(s) failed."
                )
            ),
            findings=findings,
            evidence_ids=evidence_ids,
            warnings=warnings,
            errors=errors,
        )
