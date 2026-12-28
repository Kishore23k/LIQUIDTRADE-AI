"""SQLite repository for shipment cases and document metadata."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from liquidtrade.models import (
    AgentExecutionRecord,
    AgentResult,
    AgentStatus,
    DocumentExtractionResult,
    DocumentRecord,
    ShipmentCase,
    ShipmentStatus,
    WorkflowExecution,
    WorkflowExecutionSummary,
    WorkflowStatus,
)
from liquidtrade.models.identity import (
    AuthenticatedSession,
    Organization,
    OrganizationRole,
    UserAccount,
)
from liquidtrade.models.validation_rule import ValidationRule
from liquidtrade.models.shipment import (
    ShipmentChronologyEvent,
    ShipmentDatePrecision,
    ShipmentEventCertainty,
    ShipmentEventType,
)
from liquidtrade.models.review import (
    HumanReviewCorrection,
    HumanReviewDecision,
    HumanReviewRecord,
    HumanReviewStatus,
)


class Database:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS organizations (
                    organization_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    password_salt TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS organization_memberships (
                    organization_id TEXT NOT NULL REFERENCES organizations(organization_id),
                    user_id TEXT NOT NULL REFERENCES users(user_id),
                    role TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (organization_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    organization_id TEXT REFERENCES organizations(organization_id),
                    user_id TEXT REFERENCES users(user_id),
                    action TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    resource_id TEXT,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_events_organization
                    ON audit_events(organization_id, created_at);
                CREATE TABLE IF NOT EXISTS shipment_cases (
                    case_id TEXT PRIMARY KEY,
                    organization_id TEXT REFERENCES organizations(organization_id),
                    case_reference TEXT NOT NULL UNIQUE,
                    exporter_name TEXT NOT NULL,
                    buyer_name TEXT,
                    commodity TEXT,
                    origin TEXT,
                    destination TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    document_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    original_filename TEXT NOT NULL,
                    stored_filename TEXT NOT NULL UNIQUE,
                    storage_path TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    replaces_document_id TEXT REFERENCES documents(document_id),
                    uploaded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_documents_case_id
                    ON documents(case_id);
                CREATE TABLE IF NOT EXISTS workflow_executions (
                    workflow_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_details TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_workflow_executions_case_id
                    ON workflow_executions(case_id, started_at);
                CREATE TABLE IF NOT EXISTS agent_executions (
                    execution_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    agent_name TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK (sequence >= 0),
                    depends_on_json TEXT NOT NULL,
                    attempt INTEGER NOT NULL CHECK (attempt > 0),
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    output_json TEXT,
                    error_details TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_agent_executions_case_id
                    ON agent_executions(case_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_agent_executions_workflow_id
                    ON agent_executions(workflow_id, started_at);
                CREATE TABLE IF NOT EXISTS document_extractions (
                    extraction_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    document_id TEXT NOT NULL REFERENCES documents(document_id),
                    source_filename TEXT NOT NULL,
                    document_type TEXT NOT NULL,
                    classification_status TEXT NOT NULL,
                    classification_json TEXT NOT NULL,
                    extraction_status TEXT NOT NULL,
                    pdf_status TEXT NOT NULL,
                    page_count INTEGER NOT NULL CHECK (page_count >= 0),
                    structured_document_json TEXT,
                    errors_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    extracted_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_document_extractions_document_id
                    ON document_extractions(document_id, extracted_at);
                CREATE INDEX IF NOT EXISTS idx_document_extractions_case_id
                    ON document_extractions(case_id, extracted_at);
                CREATE TABLE IF NOT EXISTS workflow_documents (
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(document_id),
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    linked_at TEXT NOT NULL,
                    PRIMARY KEY (workflow_id, document_id)
                );
                CREATE INDEX IF NOT EXISTS idx_workflow_documents_document
                    ON workflow_documents(document_id);
                CREATE INDEX IF NOT EXISTS idx_workflow_documents_workflow
                    ON workflow_documents(workflow_id, linked_at);
                CREATE TABLE IF NOT EXISTS workflow_document_extractions (
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    extraction_id TEXT NOT NULL
                        REFERENCES document_extractions(extraction_id) ON DELETE CASCADE,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    document_id TEXT NOT NULL REFERENCES documents(document_id),
                    linked_at TEXT NOT NULL,
                    PRIMARY KEY (workflow_id, extraction_id),
                    UNIQUE (workflow_id, document_id)
                );
                CREATE INDEX IF NOT EXISTS idx_workflow_extractions_workflow
                    ON workflow_document_extractions(workflow_id, linked_at);
                CREATE TABLE IF NOT EXISTS evidence_fields (
                    evidence_id TEXT PRIMARY KEY,
                    extraction_id TEXT NOT NULL
                        REFERENCES document_extractions(extraction_id) ON DELETE CASCADE,
                    source_document_id TEXT NOT NULL REFERENCES documents(document_id),
                    source_filename TEXT NOT NULL,
                    field_name TEXT NOT NULL,
                    extracted_value TEXT,
                    normalized_value TEXT,
                    page_number INTEGER,
                    bounding_box_json TEXT,
                    extraction_method TEXT NOT NULL,
                    confidence_score REAL,
                    verification_status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_evidence_fields_extraction_id
                    ON evidence_fields(extraction_id);
                CREATE INDEX IF NOT EXISTS idx_evidence_fields_source_document
                    ON evidence_fields(source_document_id);
                CREATE TABLE IF NOT EXISTS channel_case_links (
                    link_id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    external_user_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    is_active INTEGER NOT NULL DEFAULT 1
                        CHECK (is_active IN (0, 1)),
                    linked_at TEXT NOT NULL,
                    UNIQUE (channel, external_user_id, conversation_id, case_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_channel_active_case
                    ON channel_case_links(channel, external_user_id, conversation_id)
                    WHERE is_active = 1;
                CREATE TABLE IF NOT EXISTS review_findings (
                    finding_id TEXT PRIMARY KEY,
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    check_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    field_name TEXT,
                    message TEXT NOT NULL,
                    document_ids_json TEXT NOT NULL,
                    evidence_ids_json TEXT NOT NULL,
                    observed_values_json TEXT NOT NULL,
                    token_similarity REAL,
                    rule_id TEXT,
                    rule_version INTEGER,
                    status TEXT NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open', 'resolved')),
                    resolution_note TEXT,
                    resolved_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_review_findings_workflow_id
                    ON review_findings(workflow_id, status);
                CREATE INDEX IF NOT EXISTS idx_review_findings_case_id
                    ON review_findings(case_id, status);
                CREATE TABLE IF NOT EXISTS evidence_reviews (
                    evidence_id TEXT PRIMARY KEY
                        REFERENCES evidence_fields(evidence_id) ON DELETE CASCADE,
                    review_status TEXT NOT NULL
                        CHECK (review_status IN ('confirmed', 'corrected', 'rejected')),
                    corrected_value TEXT,
                    review_note TEXT,
                    reviewed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shipment_events (
                    event_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    date_precision TEXT NOT NULL,
                    certainty TEXT NOT NULL,
                    source_document_id TEXT NOT NULL REFERENCES documents(document_id),
                    evidence_id TEXT NOT NULL REFERENCES evidence_fields(evidence_id),
                    source_filename TEXT NOT NULL,
                    source_page INTEGER,
                    original_source_text TEXT NOT NULL,
                    assessment_explanation TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_shipment_event_snapshot
                    ON shipment_events(workflow_id, event_id);
                CREATE INDEX IF NOT EXISTS idx_shipment_events_workflow
                    ON shipment_events(workflow_id, event_date);
                CREATE TABLE IF NOT EXISTS human_reviews (
                    review_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    status TEXT NOT NULL
                        CHECK (status IN ('pending_review', 'in_review', 'approved',
                            'rejected', 'escalated')),
                    reviewer_identity TEXT,
                    decision TEXT CHECK (
                        decision IS NULL OR decision IN ('approve', 'reject', 'escalate')
                    ),
                    comments TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    decision_at TEXT,
                    CONSTRAINT chk_human_review_status_decision CHECK (
                        (status IN ('pending_review', 'in_review') AND decision IS NULL)
                        OR (status = 'approved' AND decision = 'approve')
                        OR (status = 'rejected' AND decision = 'reject')
                        OR (status = 'escalated' AND decision = 'escalate')
                    )
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_active_human_review
                    ON human_reviews(workflow_id)
                    WHERE status IN ('pending_review', 'in_review');
                CREATE INDEX IF NOT EXISTS idx_human_reviews_workflow
                    ON human_reviews(workflow_id, created_at);
                CREATE TABLE IF NOT EXISTS human_review_corrections (
                    correction_id TEXT PRIMARY KEY,
                    review_id TEXT NOT NULL
                        REFERENCES human_reviews(review_id) ON DELETE CASCADE,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id),
                    workflow_id TEXT NOT NULL
                        REFERENCES workflow_executions(workflow_id) ON DELETE CASCADE,
                    reviewer_identity TEXT NOT NULL,
                    field_name TEXT NOT NULL,
                    original_value TEXT NOT NULL,
                    corrected_value TEXT NOT NULL,
                    evidence_id TEXT,
                    comments TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_human_review_corrections_review
                    ON human_review_corrections(review_id, created_at);
                CREATE TABLE IF NOT EXISTS validation_rules (
                    rule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    rule_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    configuration_json TEXT NOT NULL,
                    version INTEGER NOT NULL CHECK (version > 0),
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS case_comments (
                    comment_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id) ON DELETE CASCADE,
                    user_id TEXT REFERENCES users(user_id),
                    comment_text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS case_tasks (
                    task_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES shipment_cases(case_id) ON DELETE CASCADE,
                    finding_id TEXT REFERENCES review_findings(finding_id),
                    title TEXT NOT NULL,
                    assigned_user_id TEXT REFERENCES users(user_id),
                    due_date TEXT,
                    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'completed')),
                    created_by_user_id TEXT REFERENCES users(user_id),
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_case_tasks_case_id ON case_tasks(case_id, status);
                """
            )
            document_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "is_active" not in document_columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
            if "replaces_document_id" not in document_columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN replaces_document_id TEXT"
                )
            case_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(shipment_cases)").fetchall()
            }
            if "organization_id" not in case_columns:
                connection.execute("ALTER TABLE shipment_cases ADD COLUMN organization_id TEXT")
            finding_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(review_findings)").fetchall()
            }
            if "token_similarity" not in finding_columns:
                connection.execute("ALTER TABLE review_findings ADD COLUMN token_similarity REAL")
            if "rule_id" not in finding_columns:
                connection.execute("ALTER TABLE review_findings ADD COLUMN rule_id TEXT")
            if "rule_version" not in finding_columns:
                connection.execute("ALTER TABLE review_findings ADD COLUMN rule_version INTEGER")
            self._seed_default_validation_rules(connection)

    @staticmethod
    def _seed_default_validation_rules(connection: sqlite3.Connection) -> None:
        now = datetime.now(timezone.utc).isoformat()
        defaults = (
            (
                "required-commercial-invoice-v1",
                "Commercial invoice required",
                "The default export pack requires a commercial invoice.",
                "required_document",
                "warning",
                {"document_type": "commercial_invoice"},
            ),
            (
                "required-packing-list-v1",
                "Packing list required",
                "The default export pack requires a packing list.",
                "required_document",
                "warning",
                {"document_type": "packing_list"},
            ),
            (
                "required-bill-of-lading-v1",
                "Bill of lading required",
                "The default export pack requires a bill of lading.",
                "required_document",
                "warning",
                {"document_type": "bill_of_lading"},
            ),
        )
        for rule_id, name, description, rule_type, severity, configuration in defaults:
            connection.execute(
                """
                INSERT OR IGNORE INTO validation_rules (
                    rule_id, name, description, rule_type, severity,
                    configuration_json, version, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                """,
                (
                    rule_id,
                    name,
                    description,
                    rule_type,
                    severity,
                    json.dumps(configuration),
                    now,
                    now,
                ),
            )

    def list_validation_rules(self) -> list[ValidationRule]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM validation_rules ORDER BY name, rule_id"
            ).fetchall()
        return [
            ValidationRule(
                rule_id=row["rule_id"],
                name=row["name"],
                description=row["description"],
                rule_type=row["rule_type"],
                severity=row["severity"],
                configuration=json.loads(row["configuration_json"]),
                version=row["version"],
                is_active=bool(row["is_active"]),
            )
            for row in rows
        ]

    def create_validation_rule(self, rule: ValidationRule) -> ValidationRule:
        now = datetime.now(timezone.utc).isoformat()
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO validation_rules (
                    rule_id, name, description, rule_type, severity,
                    configuration_json, version, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule.rule_id,
                    rule.name,
                    rule.description,
                    rule.rule_type.value,
                    rule.severity.value,
                    json.dumps(rule.configuration),
                    rule.version,
                    int(rule.is_active),
                    now,
                    now,
                ),
            )
        return rule

    def set_validation_rule_active(self, rule_id: str, is_active: bool) -> bool:
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE validation_rules
                SET is_active = ?, updated_at = ?
                WHERE rule_id = ?
                """,
                (int(is_active), datetime.now(timezone.utc).isoformat(), rule_id),
            )
        return cursor.rowcount == 1

    def has_users(self) -> bool:
        with self._session() as connection:
            return connection.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def create_initial_admin(
        self,
        organization: Organization,
        user: UserAccount,
        password_hash: str,
        password_salt: str,
    ) -> AuthenticatedSession:
        with self._session() as connection:
            if connection.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None:
                raise ValueError("An initial administrator already exists")
            connection.execute(
                "INSERT INTO organizations (organization_id, name, created_at) VALUES (?, ?, ?)",
                (organization.organization_id, organization.name, organization.created_at.isoformat()),
            )
            connection.execute(
                """
                INSERT INTO users (user_id, username, password_hash, password_salt, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user.user_id,
                    user.username,
                    password_hash,
                    password_salt,
                    int(user.is_active),
                    user.created_at.isoformat(),
                ),
            )
            connection.execute(
                """
                INSERT INTO organization_memberships (organization_id, user_id, role, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    organization.organization_id,
                    user.user_id,
                    OrganizationRole.ADMIN.value,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.execute(
                """
                UPDATE shipment_cases
                SET organization_id = ?
                WHERE organization_id IS NULL
                """,
                (organization.organization_id,),
            )
        return AuthenticatedSession(
            user_id=user.user_id,
            username=user.username,
            organization_id=organization.organization_id,
            organization_name=organization.name,
            role=OrganizationRole.ADMIN,
        )

    def get_user_auth_record(self, username: str) -> sqlite3.Row | None:
        with self._session() as connection:
            return connection.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)
            ).fetchone()

    def get_user_session(self, user_id: str) -> AuthenticatedSession | None:
        with self._session() as connection:
            row = connection.execute(
                """
                SELECT u.user_id, u.username, o.organization_id, o.name AS organization_name, m.role
                FROM users u
                JOIN organization_memberships m ON m.user_id = u.user_id
                JOIN organizations o ON o.organization_id = m.organization_id
                WHERE u.user_id = ? AND u.is_active = 1
                ORDER BY m.created_at
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        if row is None:
            return None
        return AuthenticatedSession(
            user_id=row["user_id"],
            username=row["username"],
            organization_id=row["organization_id"],
            organization_name=row["organization_name"],
            role=OrganizationRole(row["role"]),
        )

    def create_organization_member(
        self,
        organization_id: str,
        user: UserAccount,
        password_hash: str,
        password_salt: str,
        role: OrganizationRole,
    ) -> UserAccount:
        with self._session() as connection:
            organization = connection.execute(
                "SELECT 1 FROM organizations WHERE organization_id = ?", (organization_id,)
            ).fetchone()
            if organization is None:
                raise ValueError("Organization not found")
            connection.execute(
                """
                INSERT INTO users (user_id, username, password_hash, password_salt, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user.user_id,
                    user.username,
                    password_hash,
                    password_salt,
                    int(user.is_active),
                    user.created_at.isoformat(),
                ),
            )
            connection.execute(
                """
                INSERT INTO organization_memberships (organization_id, user_id, role, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (organization_id, user.user_id, role.value, datetime.now(timezone.utc).isoformat()),
            )
        return user

    def list_organization_members(self, organization_id: str) -> list[dict[str, object]]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT u.user_id, u.username, u.is_active, u.created_at, m.role
                FROM users u JOIN organization_memberships m ON m.user_id = u.user_id
                WHERE m.organization_id = ? ORDER BY u.username
                """,
                (organization_id,),
            ).fetchall()
        return [
            {
                "user_id": row["user_id"],
                "username": row["username"],
                "is_active": bool(row["is_active"]),
                "role": row["role"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def record_audit_event(
        self,
        organization_id: str | None,
        user_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        details: dict[str, object] | None = None,
    ) -> None:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO audit_events (
                    event_id, organization_id, user_id, action, resource_type,
                    resource_id, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    organization_id,
                    user_id,
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(details or {}),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def add_case_comment(self, case_id: str, user_id: str, comment_text: str) -> None:
        if not comment_text.strip():
            raise ValueError("Comment must not be blank")
        with self._session() as connection:
            connection.execute(
                "INSERT INTO case_comments VALUES (?, ?, ?, ?, ?)",
                (str(uuid4()), case_id, user_id, comment_text.strip(), datetime.now(timezone.utc).isoformat()),
            )

    def list_case_comments(self, case_id: str) -> list[dict[str, str]]:
        with self._session() as connection:
            rows = connection.execute(
                """SELECT c.comment_text, c.created_at, COALESCE(u.username, 'System') AS username
                FROM case_comments c LEFT JOIN users u ON u.user_id = c.user_id
                WHERE c.case_id = ? ORDER BY c.created_at DESC""", (case_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def create_case_task(self, case_id: str, title: str, assigned_user_id: str | None, due_date: str | None, created_by_user_id: str, finding_id: str | None = None) -> None:
        if not title.strip():
            raise ValueError("Task title must not be blank")
        with self._session() as connection:
            connection.execute(
                """INSERT INTO case_tasks (task_id, case_id, finding_id, title, assigned_user_id, due_date, created_by_user_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid4()), case_id, finding_id, title.strip(), assigned_user_id, due_date, created_by_user_id, datetime.now(timezone.utc).isoformat()),
            )

    def list_case_tasks(self, case_id: str) -> list[dict[str, object]]:
        with self._session() as connection:
            rows = connection.execute(
                """SELECT t.*, COALESCE(u.username, 'Unassigned') AS assigned_username
                FROM case_tasks t LEFT JOIN users u ON u.user_id = t.assigned_user_id
                WHERE t.case_id = ? ORDER BY t.status, t.due_date, t.created_at DESC""", (case_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def complete_case_task(self, task_id: str) -> bool:
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE case_tasks SET status = 'completed', completed_at = ? WHERE task_id = ? AND status = 'open'",
                (datetime.now(timezone.utc).isoformat(), task_id),
            )
        return cursor.rowcount == 1

    def create_case(self, case: ShipmentCase) -> ShipmentCase:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO shipment_cases (
                    case_id, organization_id, case_reference, exporter_name, buyer_name,
                    commodity, origin, destination, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case.case_id,
                    case.organization_id,
                    case.case_reference,
                    case.exporter_name,
                    case.buyer_name,
                    case.commodity,
                    case.origin,
                    case.destination,
                    case.status.value,
                    case.created_at.isoformat(),
                    case.updated_at.isoformat(),
                ),
            )
        return case

    def get_case(self, case_id: str) -> ShipmentCase | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM shipment_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        return self._case_from_row(row) if row else None

    def list_cases(self, organization_id: str | None = None) -> list[ShipmentCase]:
        with self._session() as connection:
            if organization_id is None:
                rows = connection.execute(
                    "SELECT * FROM shipment_cases ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM shipment_cases
                    WHERE organization_id = ? ORDER BY created_at DESC
                    """,
                    (organization_id,),
                ).fetchall()
        return [self._case_from_row(row) for row in rows]

    def link_channel_case(
        self,
        channel: str,
        external_user_id: str,
        conversation_id: str,
        case_id: str,
    ) -> None:
        linked_at = datetime.now(timezone.utc).isoformat()
        with self._session() as connection:
            case = connection.execute(
                "SELECT case_id FROM shipment_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if case is None:
                raise ValueError(f"Shipment case not found: {case_id}")
            connection.execute(
                """
                UPDATE channel_case_links SET is_active = 0
                WHERE channel = ? AND external_user_id = ? AND conversation_id = ?
                """,
                (channel, external_user_id, conversation_id),
            )
            connection.execute(
                """
                INSERT INTO channel_case_links (
                    link_id, channel, external_user_id, conversation_id, case_id,
                    is_active, linked_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(channel, external_user_id, conversation_id, case_id)
                DO UPDATE SET is_active = 1, linked_at = excluded.linked_at
                """,
                (
                    str(uuid4()),
                    channel,
                    external_user_id,
                    conversation_id,
                    case_id,
                    linked_at,
                ),
            )

    def get_active_channel_case(
        self, channel: str, external_user_id: str, conversation_id: str
    ) -> ShipmentCase | None:
        with self._session() as connection:
            row = connection.execute(
                """
                SELECT c.* FROM shipment_cases c
                JOIN channel_case_links l ON l.case_id = c.case_id
                WHERE l.channel = ? AND l.external_user_id = ?
                    AND l.conversation_id = ? AND l.is_active = 1
                """,
                (channel, external_user_id, conversation_id),
            ).fetchone()
        return self._case_from_row(row) if row else None

    def select_linked_channel_case(
        self,
        channel: str,
        external_user_id: str,
        conversation_id: str,
        case_reference: str,
    ) -> ShipmentCase | None:
        with self._session() as connection:
            selected = connection.execute(
                """
                SELECT c.* FROM shipment_cases c
                JOIN channel_case_links l ON l.case_id = c.case_id
                WHERE l.channel = ? AND l.external_user_id = ?
                    AND l.conversation_id = ? AND c.case_reference = ?
                """,
                (channel, external_user_id, conversation_id, case_reference),
            ).fetchone()
            if selected is None:
                return None
            connection.execute(
                """
                UPDATE channel_case_links SET is_active = 0
                WHERE channel = ? AND external_user_id = ? AND conversation_id = ?
                """,
                (channel, external_user_id, conversation_id),
            )
            connection.execute(
                """
                UPDATE channel_case_links SET is_active = 1
                WHERE channel = ? AND external_user_id = ?
                    AND conversation_id = ? AND case_id = ?
                """,
                (channel, external_user_id, conversation_id, selected["case_id"]),
            )
        return self._case_from_row(selected)

    def update_case_status(
        self, case_id: str, status: ShipmentStatus, updated_at: datetime
    ) -> bool:
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE shipment_cases
                SET status = ?, updated_at = ?
                WHERE case_id = ?
                """,
                (status.value, updated_at.isoformat(), case_id),
            )
        return cursor.rowcount == 1

    def create_document(self, document: DocumentRecord) -> DocumentRecord:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO documents (
                    document_id, case_id, original_filename, stored_filename,
                    storage_path, content_type, size_bytes, is_active,
                    replaces_document_id, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.document_id,
                    document.case_id,
                    document.original_filename,
                    document.stored_filename,
                    document.storage_path,
                    document.content_type,
                    document.size_bytes,
                    int(document.is_active),
                    document.replaces_document_id,
                    document.uploaded_at.isoformat(),
                ),
            )
        return document

    def get_document(self, document_id: str) -> DocumentRecord | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM documents WHERE document_id = ?", (document_id,)
            ).fetchone()
        return self._document_from_row(row) if row else None

    def replace_document(
        self, original_document_id: str, replacement: DocumentRecord
    ) -> DocumentRecord:
        """Deactivate one active original and atomically register its replacement."""
        with self._session() as connection:
            original = connection.execute(
                "SELECT * FROM documents WHERE document_id = ?", (original_document_id,)
            ).fetchone()
            if original is None:
                raise ValueError(f"Document not found: {original_document_id}")
            if original["case_id"] != replacement.case_id:
                raise ValueError("Replacement document must belong to the same case")
            if not original["is_active"]:
                raise ValueError("Only an active document can be replaced")
            connection.execute(
                "UPDATE documents SET is_active = 0 WHERE document_id = ?",
                (original_document_id,),
            )
            connection.execute(
                """
                INSERT INTO documents (
                    document_id, case_id, original_filename, stored_filename,
                    storage_path, content_type, size_bytes, is_active,
                    replaces_document_id, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    replacement.document_id,
                    replacement.case_id,
                    replacement.original_filename,
                    replacement.stored_filename,
                    replacement.storage_path,
                    replacement.content_type,
                    replacement.size_bytes,
                    original_document_id,
                    replacement.uploaded_at.isoformat(),
                ),
            )
        return replacement

    def list_documents(self, case_id: str) -> list[DocumentRecord]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM documents
                WHERE case_id = ? AND is_active = 1
                ORDER BY uploaded_at DESC
                """,
                (case_id,),
            ).fetchall()
        return [self._document_from_row(row) for row in rows]

    def list_document_history(self, case_id: str) -> list[DocumentRecord]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM documents WHERE case_id = ? ORDER BY uploaded_at DESC",
                (case_id,),
            ).fetchall()
        return [self._document_from_row(row) for row in rows]

    def create_workflow_execution(
        self, execution: WorkflowExecution
    ) -> WorkflowExecution:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO workflow_executions (
                    workflow_id, case_id, status, started_at, finished_at, error_details
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    execution.workflow_id,
                    execution.case_id,
                    execution.status.value,
                    execution.started_at.isoformat(),
                    (
                        execution.finished_at.isoformat()
                        if execution.finished_at
                        else None
                    ),
                    execution.error_details,
                ),
            )
        return execution

    def create_human_review(self, review: HumanReviewRecord) -> HumanReviewRecord:
        with self._session() as connection:
            workflow = connection.execute(
                "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                (review.workflow_id,),
            ).fetchone()
            if workflow is None:
                raise ValueError(f"Workflow not found: {review.workflow_id}")
            if workflow["case_id"] != review.case_id:
                raise ValueError("Workflow case does not match review case")
            connection.execute(
                """
                INSERT INTO human_reviews (
                    review_id, case_id, workflow_id, status, reviewer_identity,
                    decision, comments, created_at, updated_at, decision_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review.review_id, review.case_id, review.workflow_id,
                    review.status.value, review.reviewer_identity,
                    review.decision.value if review.decision else None,
                    review.comments, review.created_at.isoformat(),
                    review.updated_at.isoformat(),
                    review.decision_at.isoformat() if review.decision_at else None,
                ),
            )
        return review

    def update_human_review(self, review: HumanReviewRecord) -> HumanReviewRecord:
        with self._session() as connection:
            existing = connection.execute(
                """
                SELECT status FROM human_reviews
                WHERE review_id=? AND case_id=? AND workflow_id=?
                """,
                (review.review_id, review.case_id, review.workflow_id),
            ).fetchone()
            if existing is None:
                raise ValueError(f"Human review not found: {review.review_id}")
            if existing["status"] in {"approved", "rejected", "escalated"}:
                raise ValueError("Terminal human review decisions are immutable")
            cursor = connection.execute(
                """
                UPDATE human_reviews SET status=?, reviewer_identity=?,
                    decision=?, comments=?, updated_at=?, decision_at=?
                WHERE review_id=? AND case_id=? AND workflow_id=?
                """,
                (
                    review.status.value, review.reviewer_identity,
                    review.decision.value if review.decision else None,
                    review.comments, review.updated_at.isoformat(),
                    review.decision_at.isoformat() if review.decision_at else None,
                    review.review_id, review.case_id, review.workflow_id,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Human review not found: {review.review_id}")
        return review

    def transition_human_review(
        self,
        review_id: str,
        case_id: str,
        workflow_id: str,
        status: HumanReviewStatus,
        reviewer_identity: str,
        decision: HumanReviewDecision,
        comments: str | None,
        decision_at: datetime,
    ) -> HumanReviewRecord:
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE human_reviews
                SET status=?, reviewer_identity=?, decision=?,
                    comments=?, updated_at=?, decision_at=?
                WHERE review_id=? AND case_id=? AND workflow_id=?
                    AND status IN ('pending_review', 'in_review')
                """,
                (
                    status.value,
                    reviewer_identity,
                    decision.value,
                    comments,
                    decision_at.isoformat(),
                    decision_at.isoformat(),
                    review_id,
                    case_id,
                    workflow_id,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "Human review is already decided or no longer active"
                )
            row = connection.execute(
                "SELECT * FROM human_reviews WHERE review_id=?",
                (review_id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("Human review disappeared after decision")
        return self._human_review_from_row(row)

    def get_human_review(self, review_id: str) -> HumanReviewRecord | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM human_reviews WHERE review_id=?", (review_id,)
            ).fetchone()
        return self._human_review_from_row(row) if row else None

    def list_human_reviews(
        self, case_id: str, workflow_id: str | None = None
    ) -> list[HumanReviewRecord]:
        with self._session() as connection:
            if workflow_id is None:
                rows = connection.execute(
                    "SELECT * FROM human_reviews WHERE case_id=? ORDER BY created_at DESC",
                    (case_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM human_reviews WHERE case_id=? AND workflow_id=? ORDER BY created_at DESC",
                    (case_id, workflow_id),
                ).fetchall()
        return [self._human_review_from_row(row) for row in rows]

    def create_human_review_correction(
        self, correction: HumanReviewCorrection
    ) -> HumanReviewCorrection:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO human_review_corrections (
                    correction_id, review_id, case_id, workflow_id,
                    reviewer_identity, field_name, original_value,
                    corrected_value, evidence_id, comments, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    correction.correction_id, correction.review_id,
                    correction.case_id, correction.workflow_id,
                    correction.reviewer_identity, correction.field_name,
                    correction.original_value, correction.corrected_value,
                    correction.evidence_id, correction.comments,
                    correction.created_at.isoformat(),
                ),
            )
        return correction

    def list_human_review_corrections(
        self, review_id: str
    ) -> list[HumanReviewCorrection]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM human_review_corrections WHERE review_id=? ORDER BY created_at",
                (review_id,),
            ).fetchall()
        return [
            HumanReviewCorrection(
                correction_id=row["correction_id"],
                review_id=row["review_id"],
                case_id=row["case_id"],
                workflow_id=row["workflow_id"],
                reviewer_identity=row["reviewer_identity"],
                field_name=row["field_name"],
                original_value=row["original_value"],
                corrected_value=row["corrected_value"],
                evidence_id=row["evidence_id"],
                comments=row["comments"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    @staticmethod
    def _human_review_from_row(row: sqlite3.Row) -> HumanReviewRecord:
        return HumanReviewRecord(
            review_id=row["review_id"],
            case_id=row["case_id"],
            workflow_id=row["workflow_id"],
            status=HumanReviewStatus(row["status"]),
            reviewer_identity=row["reviewer_identity"],
            decision=HumanReviewDecision(row["decision"]) if row["decision"] else None,
            comments=row["comments"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            decision_at=datetime.fromisoformat(row["decision_at"]) if row["decision_at"] else None,
        )

    def claim_unlinked_workflow_documents(
        self,
        workflow_id: str,
        case_id: str,
        document_ids: list[str] | None = None,
    ) -> list[DocumentRecord]:
        """Claim an immutable document snapshot for a workflow."""
        with self._session() as connection:
            workflow = connection.execute(
                "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            if workflow is None:
                raise ValueError(f"Workflow not found: {workflow_id}")
            if workflow["case_id"] != case_id:
                raise ValueError("Workflow does not belong to the requested case")

            if document_ids is None:
                rows = connection.execute(
                    """
                    SELECT d.*
                    FROM documents d
                    WHERE d.case_id = ?
                      AND d.is_active = 1
                      AND NOT EXISTS (
                          SELECT 1 FROM workflow_documents wd
                          WHERE wd.document_id = d.document_id
                      )
                    ORDER BY d.uploaded_at DESC, d.document_id DESC
                    """,
                    (case_id,),
                ).fetchall()
            else:
                unique_ids = list(dict.fromkeys(document_ids))
                if not unique_ids:
                    return []
                placeholders = ",".join("?" for _ in unique_ids)
                rows = connection.execute(
                    f"""
                    SELECT d.*
                    FROM documents d
                    WHERE d.case_id = ?
                      AND d.document_id IN ({placeholders})
                      AND d.is_active = 1
                    ORDER BY d.uploaded_at DESC, d.document_id DESC
                    """,
                    [case_id, *unique_ids],
                ).fetchall()
                found_ids = {row["document_id"] for row in rows}
                missing_ids = set(unique_ids) - found_ids
                if missing_ids:
                    raise ValueError(
                        "Selected active documents not found for this case: "
                        f"{sorted(missing_ids)}"
                    )

            linked_at = datetime.now(timezone.utc).isoformat()
            documents = [self._document_from_row(row) for row in rows]
            for document in documents:
                connection.execute(
                    """
                    INSERT INTO workflow_documents (
                        workflow_id, document_id, case_id, linked_at
                    ) VALUES (?, ?, ?, ?)
                    ON CONFLICT(workflow_id, document_id) DO NOTHING
                    """,
                    (workflow_id, document.document_id, case_id, linked_at),
                )
        return documents

    def finish_workflow_execution(
        self,
        workflow_id: str,
        status: WorkflowStatus,
        finished_at: datetime,
        error_details: str | None = None,
    ) -> bool:
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE workflow_executions
                SET status = ?, finished_at = ?, error_details = ?
                WHERE workflow_id = ?
                """,
                (status.value, finished_at.isoformat(), error_details, workflow_id),
            )
        return cursor.rowcount == 1

    def list_workflow_executions(
        self, case_id: str
    ) -> list[WorkflowExecutionSummary]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT w.*,
                    (SELECT COUNT(*) FROM agent_executions a
                     WHERE a.workflow_id = w.workflow_id) AS execution_count
                FROM workflow_executions w
                WHERE w.case_id = ?
                ORDER BY w.started_at DESC
                """,
                (case_id,),
            ).fetchall()
        return [
            WorkflowExecutionSummary(
                workflow_id=row["workflow_id"],
                case_id=row["case_id"],
                status=WorkflowStatus(row["status"]),
                started_at=datetime.fromisoformat(row["started_at"]),
                finished_at=(
                    datetime.fromisoformat(row["finished_at"])
                    if row["finished_at"]
                    else None
                ),
                error_details=row["error_details"],
                execution_count=row["execution_count"],
            )
            for row in rows
        ]

    def create_agent_execution(
        self, execution: AgentExecutionRecord
    ) -> AgentExecutionRecord:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO agent_executions (
                    execution_id, task_id, workflow_id, case_id, agent_name,
                    sequence, depends_on_json, attempt, status, started_at,
                    finished_at, output_json, error_details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution.execution_id,
                    execution.task_id,
                    execution.workflow_id,
                    execution.case_id,
                    execution.agent_name,
                    execution.sequence,
                    json.dumps(execution.depends_on),
                    execution.attempt,
                    execution.status.value,
                    execution.started_at.isoformat(),
                    (
                        execution.finished_at.isoformat()
                        if execution.finished_at
                        else None
                    ),
                    execution.output.model_dump_json() if execution.output else None,
                    execution.error_details,
                ),
            )
        return execution

    def finish_agent_execution(
        self, execution_id: str, result: AgentResult
    ) -> bool:
        finished_at = result.finished_at or datetime.now(timezone.utc)
        error_details = json.dumps(result.errors) if result.errors else None
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE agent_executions
                SET status = ?, finished_at = ?, output_json = ?, error_details = ?
                WHERE execution_id = ?
                """,
                (
                    result.status.value,
                    finished_at.isoformat(),
                    result.model_dump_json(),
                    error_details,
                    execution_id,
                ),
            )
        return cursor.rowcount == 1

    def list_agent_executions(self, case_id: str) -> list[AgentExecutionRecord]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM agent_executions
                WHERE case_id = ?
                ORDER BY started_at, attempt, agent_name
                """,
                (case_id,),
            ).fetchall()
        return [
            AgentExecutionRecord(
                execution_id=row["execution_id"],
                task_id=row["task_id"],
                workflow_id=row["workflow_id"],
                case_id=row["case_id"],
                agent_name=row["agent_name"],
                sequence=row["sequence"],
                depends_on=json.loads(row["depends_on_json"]),
                attempt=row["attempt"],
                status=AgentStatus(row["status"]),
                started_at=datetime.fromisoformat(row["started_at"]),
                finished_at=(
                    datetime.fromisoformat(row["finished_at"])
                    if row["finished_at"]
                    else None
                ),
                output=(
                    AgentResult.model_validate_json(row["output_json"])
                    if row["output_json"]
                    else None
                ),
                error_details=row["error_details"],
            )
            for row in rows
        ]

    def create_review_findings(
        self, case_id: str, workflow_id: str, findings: list[dict[str, object]]
    ) -> None:
        """Persist auditor findings separately so reviewers can resolve them."""
        created_at = datetime.now(timezone.utc).isoformat()
        with self._session() as connection:
            for finding in findings:
                finding_id = finding.get("finding_id")
                message = finding.get("message")
                check_type = finding.get("check_type")
                severity = finding.get("severity")
                if not all(
                    isinstance(value, str)
                    for value in (finding_id, message, check_type, severity)
                ):
                    raise ValueError("Review findings must contain valid identifiers and text")
                connection.execute(
                    """
                    INSERT INTO review_findings (
                        finding_id, workflow_id, case_id, check_type, severity,
                        field_name, message, document_ids_json, evidence_ids_json,
                        observed_values_json, token_similarity, rule_id, rule_version, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        finding_id,
                        workflow_id,
                        case_id,
                        check_type,
                        severity,
                        finding.get("field_name"),
                        message,
                        json.dumps(finding.get("document_ids", [])),
                        json.dumps(finding.get("evidence_ids", [])),
                        json.dumps(finding.get("observed_values", {})),
                        finding.get("token_similarity"),
                        finding.get("rule_id"),
                        finding.get("rule_version"),
                        created_at,
                    ),
                )

    def list_review_findings(self, workflow_id: str) -> list[dict[str, object]]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM review_findings
                WHERE workflow_id = ?
                ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, created_at, finding_id
                """,
                (workflow_id,),
            ).fetchall()
        return [
            {
                "finding_id": row["finding_id"],
                "check_type": row["check_type"],
                "severity": row["severity"],
                "field_name": row["field_name"],
                "message": row["message"],
                "document_ids": json.loads(row["document_ids_json"]),
                "evidence_ids": json.loads(row["evidence_ids_json"]),
                "observed_values": json.loads(row["observed_values_json"]),
                "token_similarity": row["token_similarity"],
                "rule_id": row["rule_id"],
                "rule_version": row["rule_version"],
                "status": row["status"],
                "resolution_note": row["resolution_note"],
                "resolved_at": row["resolved_at"],
            }
            for row in rows
        ]

    def resolve_review_finding(self, finding_id: str, resolution_note: str) -> bool:
        if not resolution_note.strip():
            raise ValueError("A resolution note is required")
        with self._session() as connection:
            cursor = connection.execute(
                """
                UPDATE review_findings
                SET status = 'resolved', resolution_note = ?, resolved_at = ?
                WHERE finding_id = ? AND status = 'open'
                """,
                (
                    resolution_note.strip(),
                    datetime.now(timezone.utc).isoformat(),
                    finding_id,
                ),
            )
        return cursor.rowcount == 1

    def save_evidence_review(
        self,
        evidence_id: str,
        review_status: str,
        corrected_value: str | None = None,
        review_note: str | None = None,
    ) -> None:
        if review_status not in {"confirmed", "corrected", "rejected"}:
            raise ValueError("Evidence review status is invalid")
        if review_status == "corrected" and not (corrected_value or "").strip():
            raise ValueError("A corrected value is required when correcting evidence")
        with self._session() as connection:
            evidence = connection.execute(
                "SELECT evidence_id FROM evidence_fields WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if evidence is None:
                raise ValueError(f"Evidence not found: {evidence_id}")
            connection.execute(
                """
                INSERT INTO evidence_reviews (
                    evidence_id, review_status, corrected_value, review_note, reviewed_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(evidence_id) DO UPDATE SET
                    review_status = excluded.review_status,
                    corrected_value = excluded.corrected_value,
                    review_note = excluded.review_note,
                    reviewed_at = excluded.reviewed_at
                """,
                (
                    evidence_id,
                    review_status,
                    corrected_value.strip() if corrected_value else None,
                    review_note.strip() if review_note else None,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def list_evidence_reviews(self, evidence_ids: list[str]) -> dict[str, dict[str, str | None]]:
        if not evidence_ids:
            return {}
        placeholders = ", ".join("?" for _ in evidence_ids)
        with self._session() as connection:
            rows = connection.execute(
                f"SELECT * FROM evidence_reviews WHERE evidence_id IN ({placeholders})",
                evidence_ids,
            ).fetchall()
        return {
            row["evidence_id"]: {
                "review_status": row["review_status"],
                "corrected_value": row["corrected_value"],
                "review_note": row["review_note"],
                "reviewed_at": row["reviewed_at"],
            }
            for row in rows
        }

    def save_shipment_event(
        self,
        event: ShipmentChronologyEvent,
    ) -> ShipmentChronologyEvent:
        with self._session() as connection:
            workflow = connection.execute(
                "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                (event.workflow_id,),
            ).fetchone()
            if workflow is None:
                raise ValueError(f"Workflow not found: {event.workflow_id}")
            if workflow["case_id"] != event.case_id:
                raise ValueError("Workflow case does not match shipment event case")
            evidence = connection.execute(
                """
                SELECT ef.evidence_id
                FROM evidence_fields ef
                JOIN workflow_document_extractions wde
                    ON wde.extraction_id = ef.extraction_id
                WHERE ef.evidence_id = ?
                  AND ef.source_document_id = ?
                  AND wde.workflow_id = ?
                  AND wde.case_id = ?
                """,
                (
                    event.evidence_id,
                    event.source_document_id,
                    event.workflow_id,
                    event.case_id,
                ),
            ).fetchone()
            if evidence is None:
                raise ValueError(
                    "Shipment event evidence does not belong to this workflow snapshot"
                )
            existing = connection.execute(
                """
                SELECT * FROM shipment_events
                WHERE workflow_id = ? AND evidence_id = ? AND event_type = ?
                """,
                (event.workflow_id, event.evidence_id, event.event_type.value),
            ).fetchone()
            if existing is not None:
                if (
                    existing["case_id"] != event.case_id
                    or existing["source_document_id"] != event.source_document_id
                    or existing["event_date"] != event.event_date
                    or existing["certainty"] != event.certainty.value
                    or existing["date_precision"] != event.date_precision.value
                ):
                    raise ValueError(
                        "Identical shipment event evidence conflicts with existing history"
                    )
                return event.model_copy(update={"event_id": existing["event_id"]})
            connection.execute(
                """
                INSERT INTO shipment_events (
                    event_id, case_id, workflow_id, event_type,
                    event_date, date_precision, certainty,
                    source_document_id, evidence_id, source_filename,
                    source_page, original_source_text,
                    assessment_explanation, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.case_id,
                    event.workflow_id,
                    event.event_type.value,
                    event.event_date,
                    event.date_precision.value,
                    event.certainty.value,
                    event.source_document_id,
                    event.evidence_id,
                    event.source_filename,
                    event.source_page,
                    event.original_source_text,
                    event.assessment_explanation,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return event

    def list_workflow_shipment_events(
        self,
        workflow_id: str,
        case_id: str | None = None,
    ) -> list[ShipmentChronologyEvent]:
        with self._session() as connection:
            if case_id is not None:
                workflow = connection.execute(
                    "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                    (workflow_id,),
                ).fetchone()
                if workflow is None:
                    raise ValueError(f"Workflow not found: {workflow_id}")
                if workflow["case_id"] != case_id:
                    raise ValueError("Workflow does not belong to the requested case")
            rows = connection.execute(
                """
                SELECT * FROM shipment_events
                WHERE workflow_id = ?
                ORDER BY event_date, event_type, event_id
                """,
                (workflow_id,),
            ).fetchall()
        return [
            ShipmentChronologyEvent(
                event_id=row["event_id"],
                case_id=row["case_id"],
                workflow_id=row["workflow_id"],
                event_type=ShipmentEventType(row["event_type"]),
                event_date=row["event_date"],
                date_precision=ShipmentDatePrecision(row["date_precision"]),
                certainty=ShipmentEventCertainty(row["certainty"]),
                source_document_id=row["source_document_id"],
                evidence_id=row["evidence_id"],
                source_filename=row["source_filename"],
                source_page=row["source_page"],
                original_source_text=row["original_source_text"],
                assessment_explanation=row["assessment_explanation"],
            )
            for row in rows
        ]

    def save_document_extraction(
        self, extraction: DocumentExtractionResult
    ) -> DocumentExtractionResult:
        with self._session() as connection:
            source = connection.execute(
                """
                SELECT case_id, original_filename FROM documents
                WHERE document_id = ?
                """,
                (extraction.source_document_id,),
            ).fetchone()
            if source is None:
                raise ValueError(
                    f"Source document not found: {extraction.source_document_id}"
                )
            if source["case_id"] != extraction.case_id:
                raise ValueError("Extraction case does not match its source document")
            if source["original_filename"] != extraction.source_filename:
                raise ValueError("Extraction filename does not match its source document")

            connection.execute(
                """
                INSERT INTO document_extractions (
                    extraction_id, case_id, document_id, source_filename,
                    document_type, classification_status, classification_json,
                    extraction_status,
                    pdf_status, page_count, structured_document_json, errors_json,
                    warnings_json, extracted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    extraction.extraction_id,
                    extraction.case_id,
                    extraction.source_document_id,
                    extraction.source_filename,
                    extraction.document_type.value,
                    extraction.classification.status.value,
                    extraction.classification.model_dump_json(),
                    extraction.extraction_status.value,
                    extraction.pdf_status.value,
                    extraction.page_count,
                    (
                        extraction.structured_document.model_dump_json()
                        if extraction.structured_document
                        else None
                    ),
                    json.dumps(extraction.errors),
                    json.dumps(extraction.warnings),
                    extraction.extracted_at.isoformat(),
                ),
            )
            for evidence in extraction.evidence_fields:
                if evidence.source_document_id != extraction.source_document_id:
                    raise ValueError(
                        "Evidence source does not match the extracted document"
                    )
                if evidence.source_filename != source["original_filename"]:
                    raise ValueError(
                        "Evidence filename does not match the extracted document"
                    )
                connection.execute(
                    """
                    INSERT INTO evidence_fields (
                        evidence_id, extraction_id, source_document_id,
                        source_filename, field_name, extracted_value,
                        normalized_value, page_number, bounding_box_json,
                        extraction_method, confidence_score,
                        verification_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evidence.evidence_id,
                        extraction.extraction_id,
                        evidence.source_document_id,
                        evidence.source_filename,
                        evidence.field_name,
                        evidence.extracted_value,
                        evidence.normalized_value,
                        evidence.page_number,
                        (
                            json.dumps(evidence.bounding_box)
                            if evidence.bounding_box is not None
                            else None
                        ),
                        evidence.extraction_method.value,
                        evidence.confidence_score,
                        evidence.verification_status.value,
                        evidence.created_at.isoformat(),
                    ),
                )
        return extraction

    def get_latest_document_extraction(
        self, document_id: str
    ) -> DocumentExtractionResult | None:
        with self._session() as connection:
            row = connection.execute(
                """
                SELECT * FROM document_extractions
                WHERE document_id = ?
                ORDER BY extracted_at DESC, extraction_id DESC
                LIMIT 1
                """,
                (document_id,),
            ).fetchone()
            return self._extraction_from_row(connection, row) if row else None

    def link_workflow_extraction(
        self,
        workflow_id: str,
        extraction: DocumentExtractionResult,
    ) -> None:
        with self._session() as connection:
            workflow = connection.execute(
                "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            if workflow is None:
                raise ValueError(f"Workflow not found: {workflow_id}")
            if workflow["case_id"] != extraction.case_id:
                raise ValueError("Workflow case does not match extraction case")

            document = connection.execute(
                "SELECT case_id, original_filename FROM documents WHERE document_id = ?",
                (extraction.source_document_id,),
            ).fetchone()
            if document is None:
                raise ValueError(
                    f"Source document not found: {extraction.source_document_id}"
                )
            if document["case_id"] != extraction.case_id:
                raise ValueError("Extraction document does not match extraction case")
            if document["original_filename"] != extraction.source_filename:
                raise ValueError("Extraction filename does not match source document")

            for evidence in extraction.evidence_fields:
                if evidence.source_document_id != extraction.source_document_id:
                    raise ValueError(
                        "Evidence source does not match the extracted document"
                    )

            selected = connection.execute(
                """
                SELECT 1 FROM workflow_documents
                WHERE workflow_id = ? AND document_id = ? AND case_id = ?
                """,
                (
                    workflow_id,
                    extraction.source_document_id,
                    extraction.case_id,
                ),
            ).fetchone()
            if selected is None:
                raise ValueError(
                    "Extraction document was not selected for this workflow snapshot"
                )

            existing = connection.execute(
                """
                SELECT extraction_id, case_id, document_id
                FROM workflow_document_extractions
                WHERE workflow_id = ? AND document_id = ?
                """,
                (workflow_id, extraction.source_document_id),
            ).fetchone()
            if existing is not None:
                if existing["extraction_id"] != extraction.extraction_id:
                    raise ValueError(
                        "Workflow document extraction association is immutable"
                    )
                if (
                    existing["case_id"] != extraction.case_id
                    or existing["document_id"] != extraction.source_document_id
                ):
                    raise ValueError(
                        "Workflow extraction identity does not match its snapshot"
                    )
                return

            connection.execute(
                """
                INSERT INTO workflow_document_extractions (
                    workflow_id, extraction_id, case_id, document_id, linked_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    workflow_id,
                    extraction.extraction_id,
                    extraction.case_id,
                    extraction.source_document_id,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def list_document_extractions(
        self, case_id: str
    ) -> list[DocumentExtractionResult]:
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT * FROM document_extractions
                WHERE case_id = ?
                ORDER BY extracted_at DESC, extraction_id DESC
                """,
                (case_id,),
            ).fetchall()
            return [self._extraction_from_row(connection, row) for row in rows]

    def list_workflow_document_extractions(
        self,
        workflow_id: str,
        case_id: str | None = None,
    ) -> list[DocumentExtractionResult]:
        with self._session() as connection:
            if case_id is not None:
                workflow = connection.execute(
                    "SELECT case_id FROM workflow_executions WHERE workflow_id = ?",
                    (workflow_id,),
                ).fetchone()
                if workflow is None:
                    raise ValueError(f"Workflow not found: {workflow_id}")
                if workflow["case_id"] != case_id:
                    raise ValueError("Workflow does not belong to the requested case")
            rows = connection.execute(
                """
                SELECT e.*
                FROM document_extractions e
                JOIN workflow_document_extractions w
                    ON w.extraction_id = e.extraction_id
                WHERE w.workflow_id = ?
                ORDER BY e.extracted_at DESC, e.extraction_id DESC
                """,
                (workflow_id,),
            ).fetchall()
            return [self._extraction_from_row(connection, row) for row in rows]

    @staticmethod
    def _extraction_from_row(
        connection: sqlite3.Connection, row: sqlite3.Row
    ) -> DocumentExtractionResult:
        evidence_rows = connection.execute(
            """
            SELECT * FROM evidence_fields
            WHERE extraction_id = ?
            ORDER BY created_at, evidence_id
            """,
            (row["extraction_id"],),
        ).fetchall()
        evidence_fields = [
            {
                "evidence_id": evidence["evidence_id"],
                "field_name": evidence["field_name"],
                "extracted_value": evidence["extracted_value"],
                "normalized_value": evidence["normalized_value"],
                "source_document_id": evidence["source_document_id"],
                "source_filename": evidence["source_filename"],
                "page_number": evidence["page_number"],
                "bounding_box": (
                    json.loads(evidence["bounding_box_json"])
                    if evidence["bounding_box_json"]
                    else None
                ),
                "extraction_method": evidence["extraction_method"],
                "confidence_score": evidence["confidence_score"],
                "verification_status": evidence["verification_status"],
                "created_at": evidence["created_at"],
            }
            for evidence in evidence_rows
        ]
        return DocumentExtractionResult.model_validate(
            {
                "extraction_id": row["extraction_id"],
                "case_id": row["case_id"],
                "source_document_id": row["document_id"],
                "source_filename": row["source_filename"],
                "document_type": row["document_type"],
                "classification": json.loads(row["classification_json"]),
                "extraction_status": row["extraction_status"],
                "pdf_status": row["pdf_status"],
                "page_count": row["page_count"],
                "structured_document": (
                    json.loads(row["structured_document_json"])
                    if row["structured_document_json"]
                    else None
                ),
                "evidence_fields": evidence_fields,
                "errors": json.loads(row["errors_json"]),
                "warnings": json.loads(row["warnings_json"]),
                "extracted_at": row["extracted_at"],
            }
        )
    @staticmethod
    def _case_from_row(row: sqlite3.Row) -> ShipmentCase:
        return ShipmentCase(
            **{
                **dict(row),
                "created_at": datetime.fromisoformat(row["created_at"]),
                "updated_at": datetime.fromisoformat(row["updated_at"]),
            }
        )

    @staticmethod
    def _document_from_row(row: sqlite3.Row) -> DocumentRecord:
        return DocumentRecord(
            **{
                **dict(row),
                "uploaded_at": datetime.fromisoformat(row["uploaded_at"]),
            }
        )
