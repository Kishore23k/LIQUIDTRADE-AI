"""Professional, non-binding transaction intelligence reports."""

from liquidtrade.database.db import Database
from liquidtrade.models import ShipmentCase


def generate_transaction_report(
    database: Database,
    case: ShipmentCase,
    workflow_id: str | None = None,
) -> str:
    workflow_history = database.list_workflow_executions(case.case_id)
    selected_workflow = None
    if workflow_id is None:
        selected_workflow = workflow_history[0] if workflow_history else None
    else:
        selected_workflow = next(
            (
                workflow for workflow in workflow_history
                if workflow.workflow_id == workflow_id
            ),
            None,
        )
        if selected_workflow is None:
            raise ValueError(
                f"Workflow {workflow_id} does not belong to case {case.case_id}"
            )

    selected_workflow_id = (
        selected_workflow.workflow_id if selected_workflow else None
    )
    extractions = (
        database.list_workflow_document_extractions(
            selected_workflow_id,
            case.case_id,
        )
        if selected_workflow_id is not None
        else []
    )
    executions = database.list_agent_executions(case.case_id)
    current = [
        record for record in executions
        if selected_workflow_id is not None
        and record.workflow_id == selected_workflow_id
    ]
    by_agent = {
        record.agent_name: record.output
        for record in current
        if record.output is not None
    }
    reviews = (
        database.list_human_reviews(case.case_id, selected_workflow_id)
        if selected_workflow_id is not None
        else []
    )

    lines = [
        "# LiquidTrade AI Transaction Intelligence Report",
        "",
        "## Transaction summary",
        f"- Case: {case.case_reference}",
        f"- Exporter: {case.exporter_name}",
        f"- Buyer: {case.buyer_name or 'Not supplied'}",
        f"- Commodity: {case.commodity or 'Not supplied'}",
        f"- Origin: {case.origin or 'Not supplied'}",
        f"- Destination: {case.destination or 'Not supplied'}",
        f"- Status: {case.status.value}",
        f"- Workflow ID: `{selected_workflow_id or 'Unavailable'}`",
        (
            f"- Workflow status: "
            f"{selected_workflow.status.value if selected_workflow else 'Unavailable'}"
        ),
    ]
    if selected_workflow is not None and selected_workflow.status.value in {
        "failed",
        "partial_failure",
    }:
        lines.extend([
            "",
            "## Report reliability",
            "- This workflow is incomplete or failed.",
            "- The report must not be interpreted as a completed transaction assessment.",
        ])
    lines.extend([
        "",
        "## Extracted document fields",
    ])
    if not extractions:
        lines.append("- No extraction evidence is currently persisted.")
    for extraction in extractions:
        lines.extend([
            f"### {extraction.document_type.value.replace('_', ' ').title()}",
            f"- Source: {extraction.source_filename} (document ID `{extraction.source_document_id}`)",
            f"- Extraction status: {extraction.extraction_status.value}",
        ])
        if extraction.structured_document is not None:
            for name, value in extraction.structured_document.model_dump(exclude={"document_type"}).items():
                if value is not None:
                    lines.append(f"- {name}: {value}")
        lines.append("- Evidence:")
        evidence = [
            evidence for evidence in extraction.evidence_fields
            if evidence.verification_status.value != "missing"
        ]
        if evidence:
            for item in evidence:
                location = f", page {item.page_number}" if item.page_number else ""
                lines.append(
                    f"  - {item.field_name}: `{item.normalized_value or item.extracted_value}`"
                    f" ({item.verification_status.value}{location}; evidence `{item.evidence_id}`)"
                )
        else:
            lines.append("  - No confirmed field evidence.")

    def append_agent_section(name: str, title: str) -> None:
        result = by_agent.get(name)
        lines.extend(["", f"## {title}", f"- Status: {result.status.value}" if result else "- Status: unavailable"])
        if result:
            lines.append(f"- Summary: {result.summary}")
            for finding in result.findings:
                lines.append(
                    "- Finding: "
                    + ", ".join(f"{key}={value}" for key, value in finding.items())
                )
            for warning in result.warnings:
                lines.append(f"- Warning: {warning}")
            for error in result.errors:
                lines.append(f"- Error: {error}")

    append_agent_section("document_auditor", "Audit findings")
    append_agent_section("shipment_guardian", "Shipment assessment")
    shipment_result = by_agent.get("shipment_guardian")
    if shipment_result:
        assessment_finding = next(
            (
                finding for finding in shipment_result.findings
                if finding.get("type") == "shipment_assessment"
            ),
            None,
        )
        if assessment_finding:
            lines.extend([
                "",
                "## Shipment chronology",
                f"- Overall shipment assessment: "
                f"{assessment_finding['assessment_status']}",
            ])
            for event in assessment_finding.get("ordered_events", []):
                lines.append(
                    f"- {event['event_type']}: {event['event_date']} "
                    f"({event['certainty']}; "
                    f"document `{event['source_document_id']}`, "
                    f"evidence `{event['evidence_id']}`, "
                    f"{event['source_filename']}"
                    f"{', page ' + str(event['source_page']) if event['source_page'] else ''})"
                )
            for finding in assessment_finding.get("chronology_findings", []):
                lines.append(
                    f"- Finding ({finding['severity']}): "
                    f"{finding['reason']} Recommended action: "
                    f"{finding['recommended_action']}"
                )
            if assessment_finding.get("missing_milestones"):
                lines.append(
                    "- Missing milestones: "
                    + ", ".join(assessment_finding["missing_milestones"])
                )
    append_agent_section("underwriting", "Underwriting dossier")

    lines.extend(["", "## Human review"])
    if not reviews:
        lines.append("- Status: no persisted human review")
        lines.append("- Human decision: none")
        lines.append("- Approval status: not approved")
    else:
        for review in reviews:
            lines.extend([
                f"- Review ID: `{review.review_id}`",
                f"- Status: {review.status.value}",
                f"- Reviewer: {review.reviewer_identity or 'Not supplied'}",
                f"- Decision: {review.decision.value if review.decision else 'none'}",
                f"- Human decision: "
                f"{review.decision.value if review.decision else 'none'}",
                f"- Decision timestamp: "
                f"{review.decision_at.isoformat() if review.decision_at else 'none'}",
                f"- Comments: {review.comments or 'None'}",
            ])
            corrections = database.list_human_review_corrections(review.review_id)
            if corrections:
                lines.append("- Corrections:")
                for correction in corrections:
                    evidence = (
                        f", evidence `{correction.evidence_id}`"
                        if correction.evidence_id
                        else ""
                    )
                    lines.append(
                        f"  - {correction.field_name}: "
                        f"`{correction.original_value}` -> "
                        f"`{correction.corrected_value}` "
                        f"(reviewer `{correction.reviewer_identity}`"
                        f", recorded {correction.created_at.isoformat()}{evidence})"
                    )

    lines.extend([
        "",
        "## Recommended next actions",
        "- Resolve missing fields and all critical or high-severity findings.",
        "- Confirm importer, consignee, buyer, and destination roles.",
        "- Independently verify shipment milestones and source documents.",
        "- Conduct normal authorized lender-policy and human review.",
        "",
        "## Limitations",
        "- This report is not a credit decision, financing approval, or binding promise.",
        "- It contains only deterministic evidence extracted from supplied documents.",
        "- Live carrier, customs, AIS, and lending-policy integrations were not used.",
    ])
    return "\n".join(lines)
