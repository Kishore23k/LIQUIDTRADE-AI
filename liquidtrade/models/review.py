"""Persisted human review and correction records."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HumanReviewStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"


class HumanReviewDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    ESCALATE = "escalate"


class HumanReviewRecord(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    review_id: str = Field(default_factory=lambda: str(uuid4()))
    case_id: str
    workflow_id: str
    status: HumanReviewStatus = HumanReviewStatus.PENDING_REVIEW
    reviewer_identity: str | None = Field(default=None, max_length=200)
    decision: HumanReviewDecision | None = None
    comments: str | None = Field(default=None, max_length=5000)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    decision_at: datetime | None = None

    @field_validator("reviewer_identity")
    @classmethod
    def reviewer_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Reviewer identity must not be blank")
        return normalized


class HumanReviewCorrection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    correction_id: str = Field(default_factory=lambda: str(uuid4()))
    review_id: str
    case_id: str
    workflow_id: str
    reviewer_identity: str = Field(min_length=1, max_length=200)
    field_name: str = Field(min_length=1, max_length=200)
    original_value: str
    corrected_value: str
    evidence_id: str | None = None
    comments: str | None = Field(default=None, max_length=5000)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
