"""Evidence-linked shipment chronology and exception assessment."""

from collections import defaultdict
from datetime import date

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import (
    AgentResult,
    AgentStatus,
    DocumentType,
    ShipmentAssessmentStatus,
    ShipmentChronologyEvent,
    ShipmentDatePrecision,
    ShipmentEventCertainty,
    ShipmentEventType,
)
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.agent_tools import CaseExtractionsOutput, ShipmentEventsOutput
from liquidtrade.tools.registry import ToolRegistry


class ShipmentGuardian(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        allowed_tools = {"case_extractions"}
        if "persist_shipment_events" in (
            tool_registry.tool_names if tool_registry is not None else set()
        ):
            allowed_tools.add("persist_shipment_events")
        super().__init__(
            name="shipment_guardian",
            description="Models shipment evidence and milestones without live carrier claims.",
            allowed_tools=allowed_tools,
            tool_registry=tool_registry,
        )

    def run(
        self, task: AgentTask, context: AgentExecutionContext
    ) -> AgentResult:
        extractions_output = CaseExtractionsOutput.model_validate(
            context.invoke_tool(
                "case_extractions",
                {
                    "case_id": task.case_id,
                    "workflow_id": task.workflow_id,
                },
            )
        )
        extractions = extractions_output.extractions
        evidence_by_id = {
            evidence.evidence_id: evidence
            for extraction in extractions
            for evidence in extraction.evidence_fields
        }
        evidence_ids = sorted(evidence_by_id)
        events: list[ShipmentChronologyEvent] = []
        findings: list[dict] = []
        missing: list[str] = []

        issue_type_by_document = {
            DocumentType.COMMERCIAL_INVOICE: ShipmentEventType.COMMERCIAL_INVOICE_ISSUE,
            DocumentType.PACKING_LIST: ShipmentEventType.PACKING_LIST_ISSUE,
            DocumentType.BILL_OF_LADING: ShipmentEventType.BILL_OF_LADING_ISSUE,
        }
        field_event_map = {
            "cargo_received_date": ShipmentEventType.CARGO_RECEIVED,
            "vessel_departure_date": ShipmentEventType.VESSEL_DEPARTURE,
            "vessel_arrival_date": ShipmentEventType.VESSEL_ARRIVAL,
            "customs_clearance_date": ShipmentEventType.CUSTOMS_CLEARANCE,
            "delivery_confirmation_date": ShipmentEventType.DELIVERY_CONFIRMATION,
        }

        for extraction in extractions:
            document = extraction.structured_document
            if document is None:
                continue

            issue_type = issue_type_by_document.get(extraction.document_type)
            if issue_type is not None:
                document_date = getattr(document, "document_date", None)
                date_evidence = next(
                    (
                        evidence for evidence in extraction.evidence_fields
                        if evidence.field_name == "document_date"
                        and evidence.normalized_value
                    ),
                    None,
                )
                if document_date is not None and date_evidence is not None:
                    events.append(ShipmentChronologyEvent(
                        case_id=task.case_id,
                        workflow_id=task.workflow_id,
                        event_type=issue_type,
                        event_date=document_date.isoformat(),
                        date_precision=ShipmentDatePrecision.DATE,
                        certainty=ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
                        source_document_id=extraction.source_document_id,
                        evidence_id=date_evidence.evidence_id,
                        source_filename=extraction.source_filename,
                        source_page=date_evidence.page_number,
                        original_source_text=(
                            date_evidence.extracted_value or date_evidence.normalized_value
                        ),
                        assessment_explanation=(
                            f"The document date is documentary evidence that "
                            f"{issue_type.value.replace('_', ' ')} occurred."
                        ),
                    ))

            for field_name, event_type in field_event_map.items():
                date_evidence_items = [
                    evidence for evidence in extraction.evidence_fields
                    if evidence.field_name == field_name
                    and evidence.normalized_value
                ]
                for date_evidence in date_evidence_items:
                    event_date = date_evidence.normalized_value
                    if event_date is None:
                        continue
                    try:
                        date.fromisoformat(event_date)
                    except ValueError:
                        continue
                    certainty = ShipmentEventCertainty.CONFIRMED_DOCUMENTARY
                    raw = (date_evidence.extracted_value or "").lower()
                    if event_type is ShipmentEventType.VESSEL_ARRIVAL and (
                        "eta" in raw or "estimated" in raw
                    ):
                        certainty = ShipmentEventCertainty.ESTIMATED
                    events.append(ShipmentChronologyEvent(
                        case_id=task.case_id,
                        workflow_id=task.workflow_id,
                        event_type=event_type,
                        event_date=event_date,
                        date_precision=ShipmentDatePrecision.DATE,
                        certainty=certainty,
                        source_document_id=extraction.source_document_id,
                        evidence_id=date_evidence.evidence_id,
                        source_filename=extraction.source_filename,
                        source_page=date_evidence.page_number,
                        original_source_text=(
                            date_evidence.extracted_value or date_evidence.normalized_value
                        ),
                        assessment_explanation=(
                            f"The source explicitly labels this as "
                            f"{event_type.value.replace('_', ' ')}."
                        ),
                    ))

        voyage_identifiers: dict[str, set[str]] = defaultdict(set)
        for extraction in extractions:
            document = extraction.structured_document
            if document is None:
                continue
            for field_name in (
                "vessel_name",
                "voyage_number",
                "container_number",
            ):
                value = getattr(document, field_name, None)
                if value:
                    voyage_identifiers[field_name].add(
                        str(value).strip().upper()
                    )
        ambiguous_fields = [
            field_name
            for field_name, values in voyage_identifiers.items()
            if len(values) > 1
        ]

        events_by_type: dict[ShipmentEventType, list[ShipmentChronologyEvent]] = defaultdict(list)
        for event in events:
            events_by_type[event.event_type].append(event)

        for event_type, type_events in events_by_type.items():
            dates = sorted({event.event_date for event in type_events})
            if ambiguous_fields:
                continue
            if len(dates) > 1:
                actual_type_events = [
                    event for event in type_events
                    if event.certainty
                    in {
                        ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
                        ShipmentEventCertainty.CONFLICTING,
                    }
                ]
                estimated_type_events = [
                    event for event in type_events
                    if event.certainty is ShipmentEventCertainty.ESTIMATED
                ]
                if len(actual_type_events) == 1 and estimated_type_events:
                    findings.append({
                        "type": "eta_actual_arrival_disagreement",
                        "severity": "medium",
                        "status": "review",
                        "milestone": event_type.value,
                        "reason": (
                            f"An estimated arrival and a documentary actual arrival "
                            f"disagree: {', '.join(dates)}."
                        ),
                        "recommended_action": (
                            "Review the ETA and actual arrival evidence; do not treat "
                            "the ETA as a confirmed movement."
                        ),
                        "source": [
                            {
                                "document_id": event.source_document_id,
                                "filename": event.source_filename,
                                "page": event.source_page,
                                "evidence_id": event.evidence_id,
                                "value": event.event_date,
                                "certainty": event.certainty.value,
                            }
                            for event in type_events
                        ],
                    })
                    continue
                if estimated_type_events and len(actual_type_events) == 0:
                    continue
                for event in actual_type_events:
                    event.certainty = ShipmentEventCertainty.CONFLICTING
                actual_dates = sorted({
                    event.event_date for event in actual_type_events
                })
                findings.append({
                    "type": "conflicting_milestone_dates",
                    "severity": "high",
                    "status": "conflict",
                    "milestone": event_type.value,
                    "reason": (
                        f"Conflicting dates were found for "
                        f"{event_type.value.replace('_', ' ')}: "
                        f"{', '.join(actual_dates)}."
                    ),
                    "recommended_action": (
                        "Reconcile the source documents and obtain a corrected shipment record."
                    ),
                    "source": [
                        {
                            "document_id": event.source_document_id,
                            "filename": event.source_filename,
                            "page": event.source_page,
                            "evidence_id": event.evidence_id,
                            "value": event.event_date,
                        }
                        for event in actual_type_events
                    ],
                })
            elif len(type_events) > 1:
                if any(
                    event.certainty is ShipmentEventCertainty.ESTIMATED
                    for event in type_events
                ):
                    continue
                findings.append({
                    "type": "duplicate_milestone",
                    "severity": "medium",
                    "status": "duplicate",
                    "milestone": event_type.value,
                    "reason": (
                        f"The same {event_type.value.replace('_', ' ')} is supported "
                        f"by multiple documents."
                    ),
                    "recommended_action": (
                        "Verify that duplicate documentary references describe the same milestone."
                    ),
                    "source": [
                        {
                            "document_id": event.source_document_id,
                            "filename": event.source_filename,
                            "page": event.source_page,
                            "evidence_id": event.evidence_id,
                            "value": event.event_date,
                        }
                        for event in type_events
                    ],
                })

        departures = sorted(
            event.event_date
            for event in events_by_type[ShipmentEventType.VESSEL_DEPARTURE]
            if event.certainty in {
                ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
                ShipmentEventCertainty.CONFLICTING,
            }
        )
        arrivals = sorted(
            event.event_date
            for event in events_by_type[ShipmentEventType.VESSEL_ARRIVAL]
            if event.certainty in {
                ShipmentEventCertainty.CONFIRMED_DOCUMENTARY,
                ShipmentEventCertainty.CONFLICTING,
            }
        )
        if departures and arrivals and not ambiguous_fields:
            if min(arrivals) < min(departures):
                findings.append({
                    "type": "arrival_before_departure",
                    "severity": "critical",
                    "status": "conflict",
                    "milestone": "vessel_arrival",
                    "reason": (
                        f"An actual or documentary arrival date "
                        f"{min(arrivals)} occurs before departure date "
                        f"{min(departures)}."
                    ),
                    "recommended_action": (
                        "Obtain corrected voyage dates or confirm whether the arrival "
                        "field was estimated."
                    ),
                    "source": [
                        {
                            "document_id": event.source_document_id,
                            "filename": event.source_filename,
                            "page": event.source_page,
                            "evidence_id": event.evidence_id,
                            "value": event.event_date,
                        }
                        for event in events
                        if event.event_type in {
                            ShipmentEventType.VESSEL_DEPARTURE,
                            ShipmentEventType.VESSEL_ARRIVAL,
                        }
                    ],
                })

        bol_extractions = [
            extraction for extraction in extractions
            if extraction.document_type is DocumentType.BILL_OF_LADING
        ]
        if not bol_extractions:
            findings.append({
                "type": "missing_milestone",
                "severity": "medium",
                "status": "unverified",
                "milestone": "bill_of_lading",
                "reason": (
                    "No bill of lading evidence is in the supplied package; "
                    "this alone does not establish a shipment failure."
                ),
                "recommended_action": (
                    "Determine whether a bill of lading is expected for this "
                    "transaction before human review."
                ),
                "source": None,
            })
        else:
            if not events_by_type[ShipmentEventType.VESSEL_DEPARTURE]:
                missing.append("vessel_departure")
            if not events_by_type[ShipmentEventType.VESSEL_ARRIVAL]:
                missing.append("vessel_arrival")

        if ambiguous_fields:
            findings.append({
                "type": "ambiguous_multi_shipment",
                "severity": "medium",
                "status": "review",
                "milestone": "shipment_identity",
                "reason": (
                    "Multiple vessel, voyage or container identifiers are present; "
                    "chronology comparison may involve unrelated shipments."
                ),
                "recommended_action": (
                    "Group documents by confirmed shipment identity before "
                    "comparing movement dates."
                ),
                "source": None,
            })

        if "vessel_departure" in missing:
            findings.append({
                "type": "missing_milestone",
                "severity": "medium",
                "status": "missing",
                "milestone": "vessel_departure",
                "reason": "No explicit documentary vessel departure date was extracted.",
                "recommended_action": "Obtain a bill of lading or carrier record with a departure date.",
                "source": None,
            })
        if "vessel_arrival" in missing and bol_extractions:
            findings.append({
                "type": "missing_milestone",
                "severity": "medium",
                "status": "missing",
                "milestone": "vessel_arrival",
                "reason": "No explicit documentary vessel arrival date was extracted.",
                "recommended_action": "Obtain arrival evidence or mark the date as estimated after human verification.",
                "source": None,
            })

        if "persist_shipment_events" in self.allowed_tools:
            persisted = context.invoke_tool(
                "persist_shipment_events",
                {
                    "case_id": task.case_id,
                    "workflow_id": task.workflow_id,
                    "events": events,
                },
            )
            persisted_events = ShipmentEventsOutput.model_validate(persisted).events
        else:
            persisted_events = events

        ordered_events = sorted(
            persisted_events,
            key=lambda event: (
                event.event_date,
                event.event_type.value,
                event.event_id,
            ),
        )
        if any(item["severity"] == "critical" for item in findings) or any(
            item["status"] == "conflict" for item in findings
        ):
            assessment = ShipmentAssessmentStatus.REVIEW_REQUIRED
        elif missing or not ordered_events or not bol_extractions:
            assessment = ShipmentAssessmentStatus.INSUFFICIENT_INFORMATION
        else:
            assessment = ShipmentAssessmentStatus.DOCUMENTARY_PROGRESS_SUPPORTED

        evidence_ids = sorted(set(evidence_ids))
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary=(
                f"{assessment.value}: {len(ordered_events)} documentary "
                f"milestone(s), {len(findings)} chronology finding(s), "
                f"{len(missing)} missing milestone category/categories."
            ),
            findings=[
                {
                    "type": "shipment_assessment",
                    "assessment_status": assessment.value,
                    "ordered_events": [
                        event.model_dump(mode="json") for event in ordered_events
                    ],
                    "chronology_findings": findings,
                    "missing_milestones": sorted(set(missing)),
                    "recommended_human_actions": [
                        finding["recommended_action"]
                        for finding in findings
                        if finding.get("recommended_action")
                    ],
                }
            ],
            evidence_ids=sorted(set(evidence_ids)),
            warnings=[
                "Confirmed means documentary evidence is extracted, not live carrier confirmation.",
                "No carrier, AIS, insurance, or customs integration was used.",
            ],
        )
