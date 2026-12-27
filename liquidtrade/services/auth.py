"""Local password authentication and role checks for the Streamlit deployment."""

import hashlib
import hmac
import secrets

from liquidtrade.database.db import Database
from liquidtrade.models.identity import (
    AuthenticatedSession,
    Organization,
    OrganizationRole,
    UserAccount,
)

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


class AuthService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def has_users(self) -> bool:
        return self.database.has_users()

    def create_initial_admin(
        self, organization_name: str, username: str, password: str
    ) -> AuthenticatedSession:
        organization_name = organization_name.strip()
        username = username.strip()
        self._validate_password(password)
        if not organization_name:
            raise ValueError("Organization name is required")
        if len(username) < 3:
            raise ValueError("Username must have at least 3 characters")
        salt = secrets.token_bytes(16)
        password_hash = self._hash_password(password, salt)
        session = self.database.create_initial_admin(
            Organization(name=organization_name),
            UserAccount(username=username),
            password_hash.hex(),
            salt.hex(),
        )
        self.database.record_audit_event(
            session.organization_id,
            session.user_id,
            "initial_admin_created",
            "user",
            session.user_id,
            {"username": session.username},
        )
        return session

    def authenticate(self, username: str, password: str) -> AuthenticatedSession | None:
        record = self.database.get_user_auth_record(username.strip())
        if record is None or not record["is_active"]:
            return None
        try:
            supplied_hash = self._hash_password(password, bytes.fromhex(record["password_salt"]))
        except ValueError:
            return None
        if not hmac.compare_digest(supplied_hash.hex(), record["password_hash"]):
            return None
        session = self.database.get_user_session(record["user_id"])
        if session is not None:
            self.database.record_audit_event(
                session.organization_id,
                session.user_id,
                "login",
                "user",
                session.user_id,
            )
        return session

    def create_organization_member(
        self,
        organization_id: str,
        username: str,
        password: str,
        role: OrganizationRole,
    ) -> UserAccount:
        username = username.strip()
        self._validate_password(password)
        if len(username) < 3:
            raise ValueError("Username must have at least 3 characters")
        salt = secrets.token_bytes(16)
        user = self.database.create_organization_member(
            organization_id,
            UserAccount(username=username),
            self._hash_password(password, salt).hex(),
            salt.hex(),
            role,
        )
        self.database.record_audit_event(
            organization_id,
            None,
            "organization_member_created",
            "user",
            user.user_id,
            {"username": user.username, "role": role.value},
        )
        return user

    @staticmethod
    def can_manage_rules(role: OrganizationRole) -> bool:
        return role in {OrganizationRole.ADMIN, OrganizationRole.MANAGER}

    @staticmethod
    def can_edit_cases(role: OrganizationRole) -> bool:
        return role in {
            OrganizationRole.ADMIN,
            OrganizationRole.MANAGER,
            OrganizationRole.PREPARER,
        }

    @staticmethod
    def can_review(role: OrganizationRole) -> bool:
        return role in {
            OrganizationRole.ADMIN,
            OrganizationRole.MANAGER,
            OrganizationRole.REVIEWER,
        }

    @staticmethod
    def _hash_password(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=32,
        )

    @staticmethod
    def _validate_password(password: str) -> None:
        if len(password) < 12:
            raise ValueError("Password must have at least 12 characters")
