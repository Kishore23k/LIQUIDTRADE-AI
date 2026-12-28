"""Allow-listed tool registry with schema validation and bounded invocation."""

from dataclasses import dataclass
import math
from queue import Queue
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, Callable, Generic, TypeVar

from pydantic import BaseModel

if TYPE_CHECKING:
    from liquidtrade.services.document_intelligence import (
        DocumentIntelligenceService,
    )

InputModelT = TypeVar("InputModelT", bound=BaseModel)
OutputModelT = TypeVar("OutputModelT", bound=BaseModel)
MAX_TOOL_TIMEOUT_SECONDS = 30.0


class ToolPermissionError(PermissionError):
    """Raised when an agent requests a tool outside its allow-list."""


class ToolTimeoutError(TimeoutError):
    """Raised when a registered tool exceeds its invocation timeout."""


class ToolLimitExceeded(RuntimeError):
    """Raised when an agent exceeds its per-execution tool call limit."""


class ToolExecutionError(RuntimeError):
    """Raised when a registered handler fails."""


@dataclass(frozen=True)
class ToolDefinition(Generic[InputModelT, OutputModelT]):
    name: str
    description: str
    input_model: type[InputModelT]
    output_model: type[OutputModelT]
    handler: Callable[[InputModelT], OutputModelT | dict[str, Any]]
    timeout_seconds: float


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition[Any, Any]] = {}

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def register(
        self,
        name: str,
        description: str,
        input_model: type[InputModelT],
        output_model: type[OutputModelT],
        handler: Callable[[InputModelT], OutputModelT | dict[str, Any]],
        timeout_seconds: float = 5.0,
    ) -> None:
        if not name.strip():
            raise ValueError("Tool name must not be blank")
        if name in self._tools:
            raise ValueError(f"Tool is already registered: {name}")
        if not math.isfinite(timeout_seconds) or not (
            0 < timeout_seconds <= MAX_TOOL_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"Tool timeout must be greater than zero and at most "
                f"{MAX_TOOL_TIMEOUT_SECONDS:g} seconds"
            )
        self._tools[name] = ToolDefinition(
            name=name,
            description=description,
            input_model=input_model,
            output_model=output_model,
            handler=handler,
            timeout_seconds=timeout_seconds,
        )

    def invoke(
        self,
        name: str,
        payload: BaseModel | dict[str, Any],
        *,
        allowed_tools: frozenset[str] | set[str],
        timeout_seconds: float | None = None,
    ) -> BaseModel:
        if name not in allowed_tools:
            raise ToolPermissionError(f"Agent is not allowed to invoke tool: {name}")
        definition = self._tools.get(name)
        if definition is None:
            raise ToolPermissionError(f"Tool is not registered: {name}")

        validated_input = definition.input_model.model_validate(payload)
        timeout = definition.timeout_seconds
        if timeout_seconds is not None:
            if timeout_seconds <= 0:
                raise ToolTimeoutError(f"Tool deadline expired before invocation: {name}")
            timeout = min(timeout, timeout_seconds)

        completed = Event()
        outcome: Queue[tuple[bool, object]] = Queue(maxsize=1)

        def call_handler() -> None:
            try:
                outcome.put((True, definition.handler(validated_input)))
            except Exception as exc:
                outcome.put((False, exc))
            finally:
                completed.set()

        worker = Thread(target=call_handler, name=f"liquidtrade-tool-{name}", daemon=True)
        worker.start()
        if not completed.wait(timeout):
            raise ToolTimeoutError(
                f"Tool {name!r} exceeded its {timeout:.2f}s timeout"
            )

        succeeded, result = outcome.get_nowait()
        if not succeeded:
            if isinstance(result, Exception):
                raise ToolExecutionError(
                    f"Registered tool {name!r} failed"
                ) from result
            raise ToolExecutionError(f"Registered tool {name!r} failed")
        return definition.output_model.model_validate(result)


def register_document_processing_tool(
    registry: ToolRegistry,
    document_intelligence: "DocumentIntelligenceService",
) -> None:
    from liquidtrade.tools.agent_tools import (
        ProcessDocumentsInput,
        ProcessDocumentsOutput,
    )
    if "process_documents" in registry.tool_names:
        return
    registry.register(
        name="process_documents",
        description=(
            "Classify PDF documents and extract labeled fields with source evidence."
        ),
        input_model=ProcessDocumentsInput,
        output_model=ProcessDocumentsOutput,
        handler=lambda payload: ProcessDocumentsOutput(
            extractions=document_intelligence.process_documents(
                payload.documents,
                persist=False if payload.workflow_id is not None else True,
                workflow_id=payload.workflow_id,
            )
        ),
        timeout_seconds=30.0,
    )


def register_document_audit_tool(
    registry: ToolRegistry,
    document_intelligence: "DocumentIntelligenceService",
) -> None:
    """Register an evidence-backed cross-document audit tool."""
    from liquidtrade.services.document_consistency import audit_document_consistency
    from liquidtrade.services.rule_engine import RuleEngine
    from liquidtrade.tools.agent_tools import AuditDocumentsInput, AuditDocumentsOutput

    if "audit_document_consistency" in registry.tool_names:
        return

    def audit_documents(payload: AuditDocumentsInput) -> AuditDocumentsOutput:
        extractions: list = []
        if payload.workflow_id is not None:
            snapshot = document_intelligence.database.list_workflow_document_extractions(
                payload.workflow_id
            )
            snapshot_by_document = {
                extraction.source_document_id: extraction
                for extraction in snapshot
            }
            for document in payload.documents:
                extraction = snapshot_by_document.get(document.document_id)
                if extraction is None:
                    raise RuntimeError(
                        "Missing workflow snapshot extraction for document "
                        f"{document.document_id}; audit will not re-extract"
                    )
                extractions.append(extraction)
        else:
            for document in payload.documents:
                latest = document_intelligence.database.get_latest_document_extraction(
                    document.document_id
                )
                if latest is None:
                    raise RuntimeError(
                        "No persisted extraction is available for document "
                        f"{document.document_id}; audit will not re-extract"
                    )
                extractions.append(latest)
        audit = audit_document_consistency(extractions, required_document_types=())
        rule_findings = RuleEngine().evaluate(
            document_intelligence.database.list_validation_rules(), extractions
        )
        return AuditDocumentsOutput(
            audit=audit.model_copy(update={"checks": audit.checks + rule_findings})
        )

    registry.register(
        name="audit_document_consistency",
        description=(
            "Check invoice, packing-list, and bill-of-lading fields for missing "
            "documents and exact-value discrepancies."
        ),
        input_model=AuditDocumentsInput,
        output_model=AuditDocumentsOutput,
        handler=audit_documents,
        timeout_seconds=30.0,
    )

def create_default_tool_registry(
    document_intelligence: "DocumentIntelligenceService | None" = None,
) -> ToolRegistry:
    from liquidtrade.tools.agent_tools import (
        DocumentManifestInput,
        DocumentManifestOutput,
        build_document_manifest,
    )

    registry = ToolRegistry()
    registry.register(
        name="document_manifest",
        description="Count uploaded file metadata; does not inspect or classify contents.",
        input_model=DocumentManifestInput,
        output_model=DocumentManifestOutput,
        handler=build_document_manifest,
        timeout_seconds=2.0,
    )
    if document_intelligence is not None:
        register_document_processing_tool(registry, document_intelligence)
        register_document_audit_tool(registry, document_intelligence)
        from liquidtrade.tools.agent_tools import (
            ShipmentEventsInput,
            ShipmentEventsOutput,
        )
        registry.register(
            name="persist_shipment_events",
            description="Persist evidence-linked shipment chronology events for one workflow.",
            input_model=ShipmentEventsInput,
            output_model=ShipmentEventsOutput,
            handler=lambda payload: ShipmentEventsOutput(
                events=[
                    document_intelligence.database.save_shipment_event(event)
                    for event in payload.events
                ]
            ),
            timeout_seconds=5.0,
        )
        from liquidtrade.tools.agent_tools import (
            CaseExtractionsInput,
            CaseExtractionsOutput,
        )
        registry.register(
            name="case_extractions",
            description="Read persisted extractions for the current workflow snapshot.",
            input_model=CaseExtractionsInput,
            output_model=CaseExtractionsOutput,
            handler=lambda payload: CaseExtractionsOutput(
                extractions=document_intelligence.database.list_workflow_document_extractions(
                    payload.workflow_id,
                    payload.case_id,
                )
            ),
            timeout_seconds=5.0,
        )
    return registry
