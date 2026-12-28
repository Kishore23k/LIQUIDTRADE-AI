"""Channel-independent inbound messages and structured responses."""

from enum import StrEnum

from pydantic import BaseModel, Field

from liquidtrade.models import AgentStatus


class ChannelIdentity(BaseModel):
    channel: str = Field(min_length=1, max_length=50)
    user_id: str = Field(min_length=1, max_length=200)
    conversation_id: str = Field(min_length=1, max_length=200)


class InboundAttachment(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    content: bytes = Field(min_length=1)


class InboundMessage(BaseModel):
    identity: ChannelIdentity
    text: str = Field(default="", max_length=8192)
    attachments: list[InboundAttachment] = Field(default_factory=list)


class ChannelResponseStatus(StrEnum):
    HELP = "help"
    ACKNOWLEDGED = "acknowledged"
    CASE_CREATED = "case_created"
    CASE_SELECTED = "case_selected"
    DOCUMENT_PROCESSED = "document_processed"
    STATUS = "status"
    ERROR = "error"


class AgentStatusResponse(BaseModel):
    agent_name: str
    status: AgentStatus


class ChannelResponse(BaseModel):
    status: ChannelResponseStatus
    message: str
    case_id: str | None = None
    case_reference: str | None = None
    case_status: str | None = None
    workflow_id: str | None = None
    workflow_status: str | None = None
    review_status: str | None = None
    shipment_summary: str | None = None
    agent_statuses: list[AgentStatusResponse] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
