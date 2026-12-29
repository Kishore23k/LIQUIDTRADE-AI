"""Channel-independent routing into shipment case and Intake workflows."""

import logging

from liquidtrade.channels.models import (
    AgentStatusResponse,
    ChannelIdentity,
    ChannelResponse,
    ChannelResponseStatus,
    InboundMessage,
)
from liquidtrade.database.db import Database
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator

logger = logging.getLogger(__name__)


class MessageRouter:
    def __init__(
        self, workflow: WorkflowOrchestrator, database: Database
    ) -> None:
        self.workflow = workflow
        self.database = database

    def handle(self, inbound: InboundMessage) -> ChannelResponse:
        text = inbound.text.strip()
        if text in {"/start", "/help"}:
            return self._help()

        command, _, argument = text.partition(" ")
        if command == "/newcase":
            return self._create_case(inbound.identity, argument.strip())
        if command == "/case":
            return self._select_case(inbound.identity, argument.strip())
        if command == "/status":
            return self._status(inbound.identity)

        if inbound.attachments:
            return self._process_documents(inbound)
        return self._acknowledge_text(inbound.identity)

    @staticmethod
    def _help() -> ChannelResponse:
        return ChannelResponse(
            status=ChannelResponseStatus.HELP,
            message=(
                "LiquidTrade AI intake is available. Use /newcase <exporter name> "
                "to create a case, /status to view its workflow, or send a PDF."
            ),
        )

    def _create_case(
        self, identity: ChannelIdentity, exporter_name: str
    ) -> ChannelResponse:
        if not exporter_name:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="Usage: /newcase <exporter name>",
            )
        try:
            case = self.workflow.create_case(exporter_name=exporter_name)
            self.database.link_channel_case(
                identity.channel,
                identity.user_id,
                identity.conversation_id,
                case.case_id,
            )
        except Exception:
            logger.exception("Could not create or link channel shipment case")
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="Could not create or link the shipment case.",
            )
        return ChannelResponse(
            status=ChannelResponseStatus.CASE_CREATED,
            message="Shipment case created. Send PDF documents to begin intake.",
            case_id=case.case_id,
            case_reference=case.case_reference,
        )

    def _select_case(
        self, identity: ChannelIdentity, case_reference: str
    ) -> ChannelResponse:
        if not case_reference:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="Usage: /case <case reference>",
            )
        case = self.database.select_linked_channel_case(
            identity.channel,
            identity.user_id,
            identity.conversation_id,
            case_reference,
        )
        if case is None:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="That case is not linked to this user and conversation.",
            )
        return ChannelResponse(
            status=ChannelResponseStatus.CASE_SELECTED,
            message="Shipment case selected.",
            case_id=case.case_id,
            case_reference=case.case_reference,
        )

    def _status(self, identity: ChannelIdentity) -> ChannelResponse:
        case = self.database.get_active_channel_case(
            identity.channel, identity.user_id, identity.conversation_id
        )
        if case is None:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="No shipment case is linked. Use /newcase <exporter name>.",
            )
        workflows = self.workflow.list_workflow_executions(case.case_id)
        latest = workflows[0] if workflows else None
        agent_statuses: list[AgentStatusResponse] = []
        review_status = None
        shipment_summary = None
        if latest is not None:
            agent_statuses = [
                AgentStatusResponse(
                    agent_name=record.agent_name,
                    status=record.status,
                )
                for record in self.workflow.list_agent_executions(case.case_id)
                if record.workflow_id == latest.workflow_id
            ]
            reviews = self.database.list_human_reviews(
                case.case_id,
                latest.workflow_id,
            )
            if reviews:
                review_status = reviews[0].status.value
            shipment_record = next(
                (
                    record.output for record in self.workflow.list_agent_executions(case.case_id)
                    if record.workflow_id == latest.workflow_id
                    and record.agent_name == "shipment_guardian"
                    and record.output is not None
                ),
                None,
            )
            if shipment_record is not None:
                assessment = next(
                    (
                        finding.get("assessment_status")
                        for finding in shipment_record.findings
                        if finding.get("type") == "shipment_assessment"
                    ),
                    None,
                )
                shipment_summary = (
                    assessment
                    or shipment_record.summary[:300]
                )
        return ChannelResponse(
            status=ChannelResponseStatus.STATUS,
            message="Shipment case status.",
            case_id=case.case_id,
            case_reference=case.case_reference,
            case_status=case.status.value,
            workflow_id=latest.workflow_id if latest else None,
            workflow_status=latest.status.value if latest else None,
            review_status=review_status,
            shipment_summary=shipment_summary,
            agent_statuses=agent_statuses,
        )

    def _process_documents(self, inbound: InboundMessage) -> ChannelResponse:
        identity = inbound.identity
        case = self.database.get_active_channel_case(
            identity.channel, identity.user_id, identity.conversation_id
        )
        if case is None:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="Create a shipment case with /newcase before sending documents.",
            )

        saved_documents = []
        errors: list[str] = []
        for attachment in inbound.attachments:
            if (
                attachment.content_type != "application/pdf"
                or not attachment.file_name.lower().endswith(".pdf")
            ):
                errors.append(
                    f"{attachment.file_name}: only PDF documents are accepted in this channel."
                )
                continue
            try:
                saved_documents.append(
                    self.workflow.register_document(
                        case.case_id,
                        attachment.file_name,
                        attachment.content,
                    )
                )
            except Exception:
                logger.exception(
                    "Could not register channel document %s",
                    attachment.file_name,
                )
                errors.append(
                    f"{attachment.file_name}: could not be saved or validated; "
                    "an administrator can inspect the error."
                )

        if not saved_documents:
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="No documents were accepted.",
                case_id=case.case_id,
                case_reference=case.case_reference,
                errors=errors,
            )

        try:
            execution = self.workflow.run_foundation_workflow(case.case_id)
        except Exception:
            logger.exception(
                "Could not run intake workflow for channel case %s", case.case_id
            )
            return ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message=(
                    "The document was saved, but the intake workflow could not "
                    "complete. An administrator can inspect the case."
                ),
                case_id=case.case_id,
                case_reference=case.case_reference,
                errors=[
                    "The intake workflow failed; an administrator can inspect the case."
                ],
            )
        intake_result = next(
            (
                result
                for result in execution.agent_results
                if result.agent_name == "intake"
            ),
            None,
        )
        if intake_result is not None:
            if intake_result.errors:
                errors.append(
                    "Intake reported processing errors; an administrator can inspect the case."
                )
        extraction_summary = self._document_response_summary(case.case_id)
        message = (
            f"Saved {len(saved_documents)} PDF document(s). "
            f"Intake workflow status: {execution.status.value}. "
            f"{extraction_summary}"
        )
        return ChannelResponse(
            status=ChannelResponseStatus.DOCUMENT_PROCESSED,
            message=message,
            case_id=case.case_id,
            case_reference=case.case_reference,
            workflow_id=execution.workflow_id,
            workflow_status=execution.status.value,
            agent_statuses=[
                AgentStatusResponse(
                    agent_name=result.agent_name,
                    status=result.status,
                )
                for result in execution.agent_results
            ],
            errors=errors,
        )

    def _document_response_summary(self, case_id: str) -> str:
        extractions = self.database.list_document_extractions(case_id)
        if not extractions:
            return "Extraction status: no structured result was available."
        parts = []
        for extraction in extractions[:5]:
            document_type = extraction.document_type.value.replace("_", " ").title()
            status = extraction.extraction_status.value.replace("_", " ")
            key_fields: list[str] = []
            structured = extraction.structured_document
            if structured is not None:
                for field_name in (
                    "document_number",
                    "document_date",
                    "currency",
                    "total_value",
                    "grand_total",
                    "package_count",
                    "gross_weight",
                    "vessel_name",
                ):
                    value = getattr(structured, field_name, None)
                    if value is not None:
                        key_fields.append(f"{field_name.replace('_', ' ')}={value}")
            summary = f"{document_type}: {status}"
            if key_fields:
                summary += "; " + ", ".join(key_fields[:6])
            review_fields = sorted(
                {
                    item.field_name
                    for item in extraction.evidence_fields
                    if item.verification_status.value == "needs_review"
                }
            )
            if review_fields:
                summary += "; review=" + ", ".join(review_fields[:5])
            parts.append(summary)
        return "Extraction: " + " | ".join(parts)

    def _acknowledge_text(self, identity: ChannelIdentity) -> ChannelResponse:
        case = self.database.get_active_channel_case(
            identity.channel, identity.user_id, identity.conversation_id
        )
        if case is None:
            return ChannelResponse(
                status=ChannelResponseStatus.ACKNOWLEDGED,
                message="Message received. Use /newcase <exporter name> to begin.",
            )
        return ChannelResponse(
            status=ChannelResponseStatus.ACKNOWLEDGED,
            message=(
                "Message received. Free-text AI analysis is not enabled. "
                "Send a PDF or use /status."
            ),
            case_id=case.case_id,
            case_reference=case.case_reference,
        )
