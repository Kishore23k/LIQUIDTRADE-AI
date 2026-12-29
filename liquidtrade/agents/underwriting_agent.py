"""Non-binding lender-review dossier consolidation."""

from liquidtrade.agents.base_agent import AgentExecutionContext, BaseAgent
from liquidtrade.models import AgentResult, AgentStatus
from liquidtrade.models.agent_task import AgentTask
from liquidtrade.tools.agent_tools import CaseExtractionsOutput
from liquidtrade.tools.registry import ToolRegistry


class UnderwritingAgent(BaseAgent):
    def __init__(self, tool_registry: ToolRegistry | None = None) -> None:
        super().__init__(
            name="underwriting",
            description="Consolidates evidence into a non-binding lender-review dossier.",
            allowed_tools={"case_extractions"},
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
        prior_by_name = {
            result.agent_name: result for result in task.prior_results
        }
        upstream_failures = [
            result.agent_name
            for result in task.prior_results
            if result.status in {
                AgentStatus.FAILED,
                AgentStatus.TIMED_OUT,
                AgentStatus.NOT_IMPLEMENTED,
            }
        ]

        unresolved = []
        evidence_ids = []
        for extraction in extractions:
            evidence_ids.extend(
                evidence.evidence_id for evidence in extraction.evidence_fields
            )
            unresolved.extend(extraction.errors)
            unresolved.extend(
                warning
                for warning in extraction.warnings
                if not warning.startswith("AI extraction unavailable:")
            )

        auditor = prior_by_name.get("document_auditor")
        shipment = prior_by_name.get("shipment_guardian")
        critical_or_high = []
        missing_count = 0
        if auditor is not None:
            for finding in auditor.findings:
                evidence_ids.extend(auditor.evidence_ids)
                if finding.get("severity") in {"critical", "high"}:
                    critical_or_high.append(finding)
                if finding.get("status") == "missing":
                    unresolved.append(str(finding.get("reason", "Missing document evidence")))
                    missing_count += 1
        if shipment is not None:
            evidence_ids.extend(shipment.evidence_ids)
            for finding in shipment.findings:
                if finding.get("type") == "shipment_assessment":
                    shipment_status = finding.get("assessment_status")
                    if shipment_status in {
                        "REVIEW_REQUIRED",
                        "INSUFFICIENT_INFORMATION",
                    }:
                        unresolved.append(
                            f"Shipment assessment: {shipment_status}"
                        )
                    missing_milestones = finding.get("missing_milestones", [])
                    for milestone in missing_milestones:
                        unresolved.append(
                            f"Missing shipment milestone: {milestone}"
                        )
                        missing_count += 1
                    for chronology_finding in finding.get(
                        "chronology_findings", []
                    ):
                        if chronology_finding.get("severity") in {
                            "critical",
                            "high",
                        }:
                            critical_or_high.append(chronology_finding)
                        unresolved.append(
                            str(chronology_finding.get(
                                "reason",
                                "Shipment chronology requires review",
                            ))
                        )
                elif finding.get("status") == "missing":
                    unresolved.append(str(finding.get("reason", "Missing shipment milestone")))
                    missing_count += 1

        missing_importer = any(
            extraction.structured_document is not None
            and getattr(extraction.structured_document, "importer_name", None) is None
            for extraction in extractions
            if extraction.document_type.value in {
                "commercial_invoice",
                "packing_list",
                "bill_of_lading",
            }
        )
        if missing_importer:
            unresolved.append("Importer or consignee information is missing from one or more export documents.")
            missing_count += 1

        if upstream_failures:
            status = "INSUFFICIENT_INFORMATION"
            explanation = (
                "The dossier is incomplete because required upstream agent output is "
                f"unavailable: {', '.join(sorted(upstream_failures))}."
            )
        elif critical_or_high or unresolved or missing_count:
            status = "REVIEW_REQUIRED"
            explanation = (
                "The dossier contains unresolved discrepancies, missing evidence, or "
                "human-review items and is not ready for lender review."
            )
        else:
            status = "READY_FOR_LENDER_REVIEW"
            explanation = (
                "The available transaction evidence is internally consistent and complete "
                "for a lender-review handoff."
            )

        dossier = {
            "case_id": task.case_id,
            "assessment_status": status,
            "readiness": explanation,
            "transaction_summary": {
                "exporter": task.case.exporter_name,
                "buyer": task.case.buyer_name,
                "commodity": task.case.commodity,
                "origin": task.case.origin,
                "destination": task.case.destination,
            },
            "document_count": len(extractions),
            "shipment_assessment": (
                (
                    shipment.findings[0].get("assessment_status")
                    if shipment is not None
                    and shipment.findings
                    and shipment.findings[0].get("type") == "shipment_assessment"
                    else "INSUFFICIENT_INFORMATION"
                )
            ),
            "unresolved_discrepancies": sorted(set(unresolved)),
            "missing_information_count": missing_count,
            "human_review_required": status != "READY_FOR_LENDER_REVIEW",
            "limitations": [
                "This is an evidence-readiness assessment, not a lending decision.",
                "No credit limit, interest rate, approval, or financing promise is generated.",
                "Shipment milestones are documentary only and require independent verification.",
            ],
            "recommended_next_actions": [
                "Resolve all critical and high-severity document findings.",
                "Verify importer, consignee, buyer, and destination distinctions.",
                "Confirm shipment milestones with authorized records.",
                "Obtain final lender-policy review before any financing action.",
            ],
        }
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.COMPLETED,
            case_id=task.case_id,
            summary=f"{status}: {explanation}",
            findings=[{"type": "lender_review_dossier", "dossier": dossier}],
            evidence_ids=sorted(set(evidence_ids)),
            warnings=["Non-binding evidence-readiness assessment only."],
        )
