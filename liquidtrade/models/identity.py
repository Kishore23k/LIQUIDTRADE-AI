"""Organization, membership, and authenticated-session models."""

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class OrganizationRole(StrEnum):
    ADMIN = "admin"
    MANAGER = "manager"
    PREPARER = "preparer"
    REVIEWER = "reviewer"
    AUDITOR = "auditor"


class Organization(BaseModel):
    organization_id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(min_length=1, max_length=200)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class UserAccount(BaseModel):
    user_id: str = Field(default_factory=lambda: str(uuid4()))
    username: str = Field(min_length=3, max_length=100)
    is_active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuthenticatedSession(BaseModel):
    user_id: str
    username: str
    organization_id: str
    organization_name: str
    role: OrganizationRole
