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
                CREATE TABLE IF NOT EXISTS shipment_cases (
                    case_id TEXT PRIMARY KEY,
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
            finding_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(review_findings)").fetchall()
            }
            if "token_similarity" not in finding_columns:
                connection.execute("ALTER TABLE review_findings ADD COLUMN token_similarity REAL")

    def create_case(self, case: ShipmentCase) -> ShipmentCase:
        with self._session() as connection:
            connection.execute(
                """
                INSERT INTO shipment_cases (
                    case_id, case_reference, exporter_name, buyer_name,
                    commodity, origin, destination, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case.case_id,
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

    def list_cases(self) -> list[ShipmentCase]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM shipment_cases ORDER BY created_at DESC"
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
                        observed_values_json, token_similarity, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
