from liquidtrade.database.db import Database
from liquidtrade.models import OrganizationRole
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.auth import AuthService
from liquidtrade.services.document_storage import DocumentStorage


def test_initial_admin_authentication_and_organization_case_scoping(tmp_path) -> None:
    database = Database(tmp_path / "test.db")
    database.initialize()
    auth = AuthService(database)

    session = auth.create_initial_admin("Example Exports", "admin", "secure-password-1")

    assert session.role is OrganizationRole.ADMIN
    assert auth.has_users()
    assert auth.authenticate("admin", "incorrect") is None
    authenticated = auth.authenticate("ADMIN", "secure-password-1")
    assert authenticated is not None
    assert authenticated.organization_id == session.organization_id

    workflow = WorkflowOrchestrator(
        database, DocumentStorage(tmp_path / "uploads", 1_000_000)
    )
    workflow.initialize()
    case = workflow.create_case(
        "Example Exporter", organization_id=session.organization_id
    )

    assert workflow.list_cases(session.organization_id) == [case]
    assert workflow.list_cases("another-organization") == []
    assert auth.can_manage_rules(session.role)
    assert auth.can_edit_cases(session.role)
    assert auth.can_review(session.role)

    member = auth.create_organization_member(
        session.organization_id,
        "reviewer",
        "another-secure-password",
        OrganizationRole.REVIEWER,
    )
    reviewer_session = auth.authenticate("reviewer", "another-secure-password")
    assert reviewer_session is not None
    assert reviewer_session.role is OrganizationRole.REVIEWER
    assert not auth.can_edit_cases(reviewer_session.role)
    assert auth.can_review(reviewer_session.role)
    assert member.username == "reviewer"

    workflow.add_case_comment(case.case_id, session.user_id, "Please correct the packing list.")
    assert workflow.list_case_comments(case.case_id)[0]["comment_text"] == "Please correct the packing list."
    workflow.create_case_task(
        case.case_id,
        "Replace packing list",
        member.user_id,
        "2026-12-31",
        session.user_id,
    )
    task = workflow.list_case_tasks(case.case_id)[0]
    assert task["assigned_username"] == "reviewer"
    assert workflow.complete_case_task(task["task_id"])
