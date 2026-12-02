"""Risk assessment data model; this is not a credit decision."""

from typing import Any

from pydantic import BaseModel, Field


class RiskAssessment(BaseModel):
    case_id: str
    indicators: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    requires_human_review: bool = True
    assessment_status: str = "not_assessed"
    explanation: str = (
        "No underwriting assessment has been performed. This record is not a "
        "financing approval or decision."
    )
