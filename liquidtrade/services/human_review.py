"""Backend lifecycle service for persisted human review decisions."""

from datetime import datetime, timezone

from liquidtrade.database.db import Database
from liquidtrade.models import (
    HumanReviewCorrection,
    HumanReviewDecision,
    HumanReviewRecord,
    HumanReviewStatus,
    WorkflowStatus,
)


class HumanReviewService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def start_review(self, case_id: str, workflow_id: str) -> HumanReviewRecord:
        workflows = self.database.list_workflow_executions(case_id)
        workflow = next(
            (item for item in workflows if item.workflow_id == workflow_id),
            None,
        )
        if workflow is None:
            raise ValueError("Workflow does not belong to this case")
        if workflow.status is not WorkflowStatus.COMPLETED:
            raise ValueError("Failed or partial workflows cannot enter human review")

        if self._underwriting_for_workflow(case_id, workflow_id) is None:
            raise ValueError("A completed Underwriting assessment is required")

        existing = self.database.list_human_reviews(case_id, workflow_id)
        if existing:
            latest = existing[0]
            if latest.status in {
                HumanReviewStatus.PENDING_REVIEW,
                HumanReviewStatus.IN_REVIEW,
            }:
                return latest

        now = datetime.now(timezone.utc)
        return self.database.create_human_review(
            HumanReviewRecord(
                case_id=case_id,
                workflow_id=workflow_id,
                status=HumanReviewStatus.PENDING_REVIEW,
                created_at=now,
                updated_at=now,
            )
        )

    def begin_review(
        self,
        case_id: str,
        workflow_id: str,
        reviewer_identity: str,
    ) -> HumanReviewRecord:
        review = self._active_review(case_id, workflow_id)
        identity = self._valid_identity(reviewer_identity)
        now = datetime.now(timezone.utc)
        review.status = HumanReviewStatus.IN_REVIEW
        review.reviewer_identity = identity
        review.updated_at = now
        return self.database.update_human_review(review)

    def approve(
        self,
        case_id: str,
        workflow_id: str,
        reviewer_identity: str,
        comments: str | None = None,
    ) -> HumanReviewRecord:
        review = self._active_review(case_id, workflow_id)
        identity = self._valid_identity(reviewer_identity)
        self._require_approvable_workflow(case_id, workflow_id)
        now = datetime.now(timezone.utc)
        return self.database.transition_human_review(
            review.review_id,
            case_id,
            workflow_id,
            HumanReviewStatus.APPROVED,
            identity,
            HumanReviewDecision.APPROVE,
            self._comments(comments),
            now,
        )

    def reject(
        self,
        case_id: str,
        workflow_id: str,
        reviewer_identity: str,
        reason: str,
    ) -> HumanReviewRecord:
        review = self._active_review(case_id, workflow_id)
        identity = self._valid_identity(reviewer_identity)
        meaningful_reason = self._required_reason(reason)
        now = datetime.now(timezone.utc)
        return self.database.transition_human_review(
            review.review_id,
            case_id,
            workflow_id,
            HumanReviewStatus.REJECTED,
            identity,
            HumanReviewDecision.REJECT,
            meaningful_reason,
            now,
        )

    def escalate(
        self,
        case_id: str,
        workflow_id: str,
        reviewer_identity: str,
        reason: str,
    ) -> HumanReviewRecord:
        meaningful_reason = self._required_reason(reason)
        identity = self._valid_identity(reviewer_identity)
        review = self._active_review(case_id, workflow_id)
        now = datetime.now(timezone.utc)
        return self.database.transition_human_review(
            review.review_id,
            case_id,
            workflow_id,
            HumanReviewStatus.ESCALATED,
            identity,
            HumanReviewDecision.ESCALATE,
            meaningful_reason,
            now,
        )

    def record_correction(
        self,
        case_id: str,
        workflow_id: str,
        reviewer_identity: str,
        field_name: str,
        original_value: str,
        corrected_value: str,
        evidence_id: str | None = None,
        comments: str | None = None,
    ) -> HumanReviewCorrection:
        review = self._active_review(case_id, workflow_id)
        identity = self._valid_identity(reviewer_identity)
        if not field_name.strip():
            raise ValueError("Correction field name is required")
        if not original_value.strip():
            raise ValueError("Original value is required")
        if not corrected_value.strip():
            raise ValueError("Corrected value is required")
        if evidence_id is not None:
            self._require_evidence(case_id, workflow_id, evidence_id)
        return self.database.create_human_review_correction(
            HumanReviewCorrection(
                review_id=review.review_id,
                case_id=case_id,
                workflow_id=workflow_id,
                reviewer_identity=identity,
                field_name=field_name.strip(),
                original_value=original_value.strip(),
                corrected_value=corrected_value.strip(),
                evidence_id=evidence_id,
                comments=self._comments(comments),
            )
        )

    def get_review_history(
        self,
        case_id: str,
        workflow_id: str | None = None,
    ) -> list[HumanReviewRecord]:
        return self.database.list_human_reviews(case_id, workflow_id)

    def get_corrections(self, review_id: str) -> list[HumanReviewCorrection]:
        return self.database.list_human_review_corrections(review_id)

    def _active_review(
        self,
        case_id: str,
        workflow_id: str,
    ) -> HumanReviewRecord:
        reviews = self.database.list_human_reviews(case_id, workflow_id)
        if not reviews:
            raise ValueError("No human review exists for this workflow")
        review = reviews[0]
        if review.status in {
            HumanReviewStatus.APPROVED,
            HumanReviewStatus.REJECTED,
            HumanReviewStatus.ESCALATED,
        }:
            raise ValueError("This human review is already decided")
        return review

    def _require_approvable_workflow(
        self,
        case_id: str,
        workflow_id: str,
    ) -> None:
        workflows = self.database.list_workflow_executions(case_id)
        workflow = next(
            (item for item in workflows if item.workflow_id == workflow_id),
            None,
        )
        if workflow is None:
            raise ValueError("Workflow does not belong to this case")
        if workflow.status is not WorkflowStatus.COMPLETED:
            raise ValueError("Failed or partial workflows cannot be approved")
        underwriting = self._underwriting_for_workflow(case_id, workflow_id)
        if underwriting is None:
            raise ValueError("A completed Underwriting assessment is required")
        dossier = (
            underwriting.findings[0].get("dossier", {})
            if underwriting.findings
            else {}
        )
        if dossier.get("assessment_status") != "READY_FOR_LENDER_REVIEW":
            status = dossier.get("assessment_status", "UNKNOWN")
            raise ValueError(
                f"Only READY_FOR_LENDER_REVIEW workflows can be approved "
                f"(current status: {status})"
            )

    def _underwriting_for_workflow(self, case_id: str, workflow_id: str):
        records = self.database.list_agent_executions(case_id)
        return next(
            (
                record.output
                for record in records
                if record.workflow_id == workflow_id
                and record.agent_name == "underwriting"
                and record.output is not None
            ),
            None,
        )

    def _require_evidence(
        self,
        case_id: str,
        workflow_id: str,
        evidence_id: str,
    ) -> None:
        extractions = self.database.list_workflow_document_extractions(
            workflow_id,
            case_id,
        )
        evidence_ids = {
            evidence.evidence_id
            for extraction in extractions
            for evidence in extraction.evidence_fields
        }
        if evidence_id not in evidence_ids:
            raise ValueError(
                "Correction evidence must belong to this workflow"
            )

    @staticmethod
    def _valid_identity(reviewer_identity: str) -> str:
        identity = reviewer_identity.strip()
        if not identity:
            raise ValueError("Reviewer identity is required")
        return identity

    @staticmethod
    def _required_reason(reason: str) -> str:
        meaningful = reason.strip()
        if not meaningful:
            raise ValueError("A reason or meaningful comment is required")
        return meaningful

    @staticmethod
    def _comments(comments: str | None) -> str | None:
        if comments is None:
            return None
        normalized = comments.strip()
        return normalized or None
