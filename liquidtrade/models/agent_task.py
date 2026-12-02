"""Structured inputs and dependency metadata for one agent task."""

from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from liquidtrade.models.agent_result import AgentResult
from liquidtrade.models.document import DocumentRecord
from liquidtrade.models.shipment import ShipmentCase


class AgentTask(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid4()))
    workflow_id: str
    case_id: str
    agent_name: str
    sequence: int = Field(ge=0)
    depends_on: list[str] = Field(default_factory=list)
    attempt: int = Field(default=1, ge=1)
    case: ShipmentCase
    documents: list[DocumentRecord] = Field(default_factory=list)
    prior_results: list[AgentResult] = Field(default_factory=list)

    @model_validator(mode="after")
    def case_id_must_match_case(self) -> "AgentTask":
        if self.case.case_id != self.case_id:
            raise ValueError("Task case_id must match the shipment case")
        for document in self.documents:
            if document.case_id != self.case_id:
                raise ValueError("All task documents must belong to its shipment case")
        for result in self.prior_results:
            if result.case_id != self.case_id:
                raise ValueError("All prior results must belong to its shipment case")
        return self
