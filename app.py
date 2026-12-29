"""Streamlit entry point for the LiquidTrade AI foundation."""

import logging
from pathlib import Path
from uuid import uuid4

import streamlit as st

from liquidtrade.config import configure_logging, get_settings
from liquidtrade.database.db import Database
from liquidtrade.models import (
    AuthenticatedSession,
    DocumentType,
    OrganizationRole,
    RuleSeverity,
    RuleType,
    ShipmentStatus,
    ValidationRule,
)
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.services.evidence_preview import render_evidence_preview
from liquidtrade.services.document_checklist import build_case_document_checklist
from liquidtrade.services.ocr import create_ocr_adapter
from liquidtrade.services.precheck_report import build_precheck_csv, build_precheck_pdf
from liquidtrade.services.auth import AuthService
from liquidtrade.tools.pdf_extractor import extract_pdf_text

logger = logging.getLogger(__name__)


@st.cache_resource
def get_orchestrator() -> WorkflowOrchestrator:
    settings = get_settings()
    configure_logging(settings.log_level)
    orchestrator = WorkflowOrchestrator(
        Database(settings.database_path),
        DocumentStorage(settings.upload_dir, settings.max_upload_size_bytes),
        ocr_adapter=create_ocr_adapter(settings.ocr_engine, settings.tesseract_cmd),
    )
    orchestrator.initialize()
    return orchestrator


st.set_page_config(
    page_title="LiquidTrade AI",
    page_icon="🌐",
    layout="wide",
)

st.title("LiquidTrade AI")
st.caption("Trade-finance intelligence foundation · India ↔ UAE")
st.info(
    "This app stores cases and original documents. Gemini extraction is optional "
    "and clearly labelled; auditing, live shipment verification, and financing "
    "decisions remain placeholders."
)

try:
    workflow = get_orchestrator()
    auth_service = AuthService(workflow.database)
except Exception as exc:
    logger.exception("Could not initialize the application")
    st.error(f"Could not initialize LiquidTrade AI: {exc}")
    st.stop()

if not auth_service.has_users():
    st.subheader("Set up your organization administrator")
    st.caption("Create the first local administrator before accessing shipment data.")
    with st.form("initial_admin_setup"):
        setup_organization = st.text_input("Organization name *")
        setup_username = st.text_input("Administrator username *")
        setup_password = st.text_input(
            "Administrator password *", type="password", help="At least 12 characters."
        )
        setup_submitted = st.form_submit_button("Create organization and administrator")
    if setup_submitted:
        try:
            session = auth_service.create_initial_admin(
                setup_organization, setup_username, setup_password
            )
            st.session_state["auth_session"] = session.model_dump(mode="json")
            st.rerun()
        except Exception as exc:
            st.error(f"Could not create administrator: {exc}")
    st.stop()

session_data = st.session_state.get("auth_session")
if not session_data:
    st.subheader("Sign in")
    with st.form("login_form"):
        login_username = st.text_input("Username")
        login_password = st.text_input("Password", type="password")
        login_submitted = st.form_submit_button("Sign in", type="primary")
    if login_submitted:
        session = auth_service.authenticate(login_username, login_password)
        if session is None:
            st.error("Invalid username or password.")
        else:
            st.session_state["auth_session"] = session.model_dump(mode="json")
            st.rerun()
    st.stop()

authenticated_session = AuthenticatedSession.model_validate(session_data)
st.sidebar.caption(
    f"Signed in as **{authenticated_session.username}**\n\n"
    f"{authenticated_session.organization_name} · {authenticated_session.role.value}"
)
if st.sidebar.button("Sign out"):
    st.session_state.pop("auth_session", None)
    st.rerun()

can_edit_cases = auth_service.can_edit_cases(authenticated_session.role)
can_review = auth_service.can_review(authenticated_session.role)
can_manage_rules = auth_service.can_manage_rules(authenticated_session.role)
if authenticated_session.role.value == "admin":
    with st.sidebar.expander("Organization members"):
        st.dataframe(
            auth_service.database.list_organization_members(
                authenticated_session.organization_id
            ),
            use_container_width=True,
            hide_index=True,
        )
        with st.form("add_organization_member"):
            member_username = st.text_input("New username")
            member_password = st.text_input("Temporary password", type="password")
            member_role = st.selectbox("Role", options=list(OrganizationRole))
            add_member = st.form_submit_button("Add member")
        if add_member:
            try:
                auth_service.create_organization_member(
                    authenticated_session.organization_id,
                    member_username,
                    member_password,
                    member_role,
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Could not add member: {exc}")
cases = workflow.list_cases(authenticated_session.organization_id)

flash_message = st.session_state.pop("flash_message", None)
if flash_message:
    st.success(flash_message)

total_documents = sum(len(workflow.list_documents(case.case_id)) for case in cases)
overview_col1, overview_col2, overview_col3 = st.columns(3)
overview_col1.metric("Shipment cases", len(cases))
overview_col2.metric("Uploaded documents", total_documents)
overview_col3.metric(
    "Cases with documents",
    sum(case.status != ShipmentStatus.CREATED for case in cases),
)

create_tab, cases_tab = st.tabs(["Create New Shipment Case", "Shipment Cases"])

with create_tab:
    st.subheader("Create a shipment case")
    with st.form("create_case_form", clear_on_submit=True):
        exporter_name = st.text_input("Exporter name *")
        buyer_name = st.text_input("Buyer name")
        commodity = st.text_input("Commodity")
        origin = st.text_input("Origin")
        destination = st.text_input("Destination")
        submitted = st.form_submit_button(
            "Create case", type="primary", disabled=not can_edit_cases
        )
    if submitted:
        if not exporter_name.strip():
            st.error("Exporter name is required.")
        else:
            try:
                new_case = workflow.create_case(
                    exporter_name=exporter_name,
                    buyer_name=buyer_name.strip() or None,
                    commodity=commodity.strip() or None,
                    origin=origin.strip() or None,
                    destination=destination.strip() or None,
                    organization_id=authenticated_session.organization_id,
                )
                st.session_state["flash_message"] = (
                    f"Created case {new_case.case_reference}"
                )
                st.rerun()
            except Exception as exc:
                logger.exception("Could not create shipment case")
                st.error(f"Could not create shipment case: {exc}")

with cases_tab:
    st.subheader("Shipment cases")
    if not cases:
        st.caption("No shipment cases yet. Create one to get started.")
    else:
        for case in cases:
            with st.container(border=True):
                title_col, status_col = st.columns([4, 1])
                title_col.markdown(f"### {case.case_reference}")
                status_col.markdown(f"**Status:** {case.status.value.replace('_', ' ').title()}")
                detail_col1, detail_col2, detail_col3 = st.columns(3)
                detail_col1.write(f"**Exporter:** {case.exporter_name}")
                detail_col2.write(f"**Buyer:** {case.buyer_name or '—'}")
                detail_col3.write(f"**Commodity:** {case.commodity or '—'}")
                st.caption(
                    f"Route: {case.origin or '—'} → {case.destination or '—'} · "
                    f"Created {case.created_at.strftime('%Y-%m-%d %H:%M UTC')}"
                )
                documents = workflow.list_documents(case.case_id)
                st.write(f"Documents: {len(documents)}")

st.divider()
st.subheader("Upload export documents")
if not cases:
    st.caption("Create a shipment case before uploading documents.")
else:
    case_by_reference = {case.case_reference: case for case in cases}
    selected_reference = st.selectbox(
        "Select shipment case",
        options=list(case_by_reference),
        key="upload_case",
    )
    selected_case = case_by_reference[selected_reference]
    uploads = st.file_uploader(
        "Select PDF or image documents",
        type=["pdf", "png", "jpg", "jpeg", "tif", "tiff"],
        accept_multiple_files=True,
        help="Supported types: PDF, PNG, JPEG, TIFF. Maximum size is set in .env.",
    )
    if st.button("Save uploaded documents", disabled=(not uploads) or not can_edit_cases):
        saved_count = 0
        had_errors = False
        for uploaded in uploads or []:
            try:
                document = workflow.register_document(
                    selected_case.case_id,
                    uploaded.name,
                    uploaded.getvalue(),
                )
                saved_count += 1
                st.success(
                    f"Saved {document.original_filename} "
                    f"({document.size_bytes:,} bytes)"
                )
            except Exception as exc:
                logger.exception(
                    "Could not register uploaded document for case %s",
                    selected_case.case_id,
                )
                st.error(f"Could not save {uploaded.name}: {exc}")
                had_errors = True
        if saved_count and not had_errors:
            st.session_state["flash_message"] = (
                f"Saved {saved_count} document(s) to {selected_reference}"
            )
            st.rerun()

    documents = workflow.list_documents(selected_case.case_id)
    if documents:
        st.markdown(f"**Documents for {selected_reference}**")
        for document in documents:
            st.write(
                f"- {document.original_filename} · {document.content_type} · "
                f"{document.size_bytes:,} bytes · "
                f"{document.uploaded_at.strftime('%Y-%m-%d %H:%M UTC')}"
            )
        pdf_documents = [
            document for document in documents if document.content_type == "application/pdf"
        ]
        if pdf_documents:
            selected_document_name = st.selectbox(
                "PDF to extract",
                options=[document.original_filename for document in pdf_documents],
            )
            selected_document = next(
                document
                for document in pdf_documents
                if document.original_filename == selected_document_name
            )
            if st.button("Extract PDF text"):
                try:
                    extracted_text = extract_pdf_text(Path(selected_document.storage_path))
                    if extracted_text.strip():
                        st.text_area("Extracted text", extracted_text, height=240)
                    else:
                        st.warning("No selectable text was found in this PDF.")
                except Exception as exc:
                    logger.exception("Could not extract PDF text")
                    st.error(f"Could not extract PDF text: {exc}")

st.divider()
st.subheader("Case review")
st.caption(
    "Review the latest document extraction and consistency checks before submitting "
    "a shipment pack. This is an operational pre-check, not a financing decision."
)
if not cases:
    st.caption("Create a shipment case to review its documents and checks.")
else:
    review_reference = st.selectbox(
        "Select shipment case to review",
        options=list(case_by_reference),
        key="review_case",
    )
    review_case = case_by_reference[review_reference]
    review_documents = workflow.list_documents(review_case.case_id)
    workflow_history = workflow.list_workflow_executions(review_case.case_id)
    latest_workflow = workflow_history[0] if workflow_history else None

    if st.button("Run document pre-check", type="primary", disabled=not can_review):
        try:
            workflow.run_foundation_workflow(review_case.case_id)
            st.rerun()
        except Exception as exc:
            logger.exception("Could not run foundation workflow")
            st.error(f"Could not run document pre-check: {exc}")

    latest_extractions_by_document = {}
    for extraction in workflow.list_document_extractions(review_case.case_id):
        latest_extractions_by_document.setdefault(extraction.source_document_id, extraction)

    audit_findings = []
    agent_results = []
    if latest_workflow is not None:
        agent_results = [
            record.output
            for record in workflow.list_agent_executions(review_case.case_id)
            if record.workflow_id == latest_workflow.workflow_id and record.output is not None
        ]
        audit_findings = workflow.list_review_findings(latest_workflow.workflow_id)

    open_findings = [finding for finding in audit_findings if finding.get("status") == "open"]
    critical_findings = [
        finding for finding in open_findings if finding.get("severity") == "critical"
    ]
    warning_findings = [
        finding for finding in open_findings if finding.get("severity") == "warning"
    ]
    readiness = max(0, 100 - (25 * len(critical_findings)) - (10 * len(warning_findings)))
    case_checklist = build_case_document_checklist(
        workflow.list_validation_rules(),
        list(latest_extractions_by_document.values()),
        len(critical_findings),
    )
    review_col1, review_col2, review_col3, review_col4 = st.columns(4)
    review_col1.metric("Documents", len(review_documents))
    review_col2.metric("Critical issues", len(critical_findings))
    review_col3.metric("Warnings", len(warning_findings))
    review_col4.metric("Pre-check readiness", f"{readiness}%")

    st.markdown("#### Submission checklist")
    checklist_col1, checklist_col2, checklist_col3, checklist_col4 = st.columns(4)
    checklist_col1.metric("Required", case_checklist.required_count)
    checklist_col2.metric("Uploaded", case_checklist.uploaded_count)
    checklist_col3.metric("Validated", case_checklist.validated_count)
    checklist_col4.metric("Missing", case_checklist.missing_count)
    if case_checklist.ready_for_submission:
        st.success("Document checklist is complete and has no open critical findings.")
    elif latest_workflow is not None:
        st.warning("Document checklist is not ready for submission. Review missing items and open critical findings.")
    if case_checklist.items:
        st.dataframe(
            [
                {
                    "Document type": item.document_type.value.replace("_", " ").title(),
                    "Status": item.status.value.replace("_", " ").title(),
                    "Required by": "; ".join(item.sources),
                }
                for item in case_checklist.items
            ],
            use_container_width=True,
            hide_index=True,
        )

    with st.expander("Case collaboration"):
        comments = workflow.list_case_comments(review_case.case_id)
        st.markdown("##### Team comments")
        for comment in comments:
            st.caption(f"**{comment['username']}** · {comment['created_at']}")
            st.write(comment["comment_text"])
        with st.form("add_case_comment"):
            new_comment = st.text_area("Add comment")
            add_comment = st.form_submit_button("Post comment", disabled=not can_review)
        if add_comment:
            try:
                workflow.add_case_comment(review_case.case_id, authenticated_session.user_id, new_comment)
                st.rerun()
            except Exception as exc:
                st.error(f"Could not post comment: {exc}")

        st.markdown("##### Follow-up tasks")
        members = auth_service.database.list_organization_members(authenticated_session.organization_id)
        member_by_id = {member["user_id"]: member for member in members if member["is_active"]}
        with st.form("create_case_task"):
            task_title = st.text_input("Task")
            assigned_user_id = st.selectbox(
                "Assign to",
                options=[None, *member_by_id],
                format_func=lambda user_id: "Unassigned" if user_id is None else member_by_id[user_id]["username"],
            )
            due_date = st.date_input("Due date", value=None)
            create_task = st.form_submit_button("Create task", disabled=not can_review)
        if create_task:
            try:
                workflow.create_case_task(
                    review_case.case_id,
                    task_title,
                    assigned_user_id,
                    due_date.isoformat() if due_date else None,
                    authenticated_session.user_id,
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Could not create task: {exc}")
        tasks = workflow.list_case_tasks(review_case.case_id)
        for task in tasks:
            st.write(f"**{task['title']}** — {task['assigned_username']} · {task['status']}")
            if task["due_date"]:
                st.caption(f"Due: {task['due_date']}")
            if task["status"] == "open" and st.button(
                f"Complete task: {task['title']}", key=f"complete_task_{task['task_id']}", disabled=not can_review
            ):
                workflow.complete_case_task(task["task_id"])
                st.rerun()

    if latest_workflow is None:
        st.info("No document pre-check has been run for this case yet.")
    else:
        st.caption(
            f"Latest workflow: {latest_workflow.status.value} · "
            f"started {latest_workflow.started_at.strftime('%Y-%m-%d %H:%M UTC')}"
        )
        if critical_findings:
            st.error("This document pack has critical discrepancies and needs review.")
        elif warning_findings:
            st.warning("This document pack has completeness warnings to review.")
        else:
            st.success("No document-pack discrepancies were reported by the latest pre-check.")

    st.markdown("#### Document status")
    if not review_documents:
        st.caption("No documents have been uploaded for this case.")
    else:
        document_rows = []
        for document in review_documents:
            extraction = latest_extractions_by_document.get(document.document_id)
            document_rows.append(
                {
                    "Filename": document.original_filename,
                    "File type": document.content_type,
                    "Document type": (
                        extraction.document_type.value.replace("_", " ").title()
                        if extraction is not None
                        else "Not processed"
                    ),
                    "Extraction status": (
                        extraction.extraction_status.value.replace("_", " ").title()
                        if extraction is not None
                        else "Not processed"
                    ),
                    "Pages": extraction.page_count if extraction is not None else "—",
                }
            )
        st.dataframe(document_rows, use_container_width=True, hide_index=True)
        with st.expander("Replace an active document"):
            st.caption(
                "The current file will stay in the case history. The replacement becomes "
                "the active document used by the next pre-check."
            )
            document_by_id = {document.document_id: document for document in review_documents}
            document_to_replace_id = st.selectbox(
                "Document to replace",
                options=list(document_by_id),
                format_func=lambda document_id: document_by_id[
                    document_id
                ].original_filename,
                key="replacement_document",
            )
            replacement_upload = st.file_uploader(
                "Corrected replacement file",
                type=["pdf", "png", "jpg", "jpeg", "tif", "tiff"],
                key="replacement_upload",
            )
            if st.button(
                "Save replacement document",
                disabled=replacement_upload is None or not can_edit_cases,
            ):
                try:
                    replacement = workflow.replace_document(
                        review_case.case_id,
                        document_to_replace_id,
                        replacement_upload.name,
                        replacement_upload.getvalue(),
                    )
                    st.session_state["flash_message"] = (
                        f"Saved {replacement.original_filename} as the active replacement. "
                        "Run the document pre-check again to validate it."
                    )
                    st.rerun()
                except Exception as exc:
                    logger.exception("Could not replace document")
                    st.error(f"Could not save replacement document: {exc}")
        with st.expander("Document version history"):
            history_rows = [
                {
                    "Filename": document.original_filename,
                    "State": "Active" if document.is_active else "Replaced",
                    "Replaces document ID": document.replaces_document_id or "—",
                    "Uploaded": document.uploaded_at.strftime("%Y-%m-%d %H:%M UTC"),
                }
                for document in workflow.list_document_history(review_case.case_id)
            ]
            st.dataframe(history_rows, use_container_width=True, hide_index=True)

        active_extractions = list(latest_extractions_by_document.values())
        evidence_by_id = {
            evidence.evidence_id
            for extraction in active_extractions
            for evidence in extraction.evidence_fields
        }
        evidence_lookup = {
            evidence.evidence_id: evidence
            for extraction in active_extractions
            for evidence in extraction.evidence_fields
        }
        evidence_reviews = workflow.list_evidence_reviews(sorted(evidence_by_id))
        with st.expander("Review extracted field evidence"):
            st.caption(
                "Original extracted values are retained. Reviewer corrections are stored "
                "separately and do not alter the uploaded document."
            )
            if not evidence_lookup:
                st.caption("Run the document pre-check to generate reviewable field evidence.")
            else:
                evidence_rows = [
                    {
                        "Field": evidence.field_name.replace("_", " ").title(),
                        "Extracted value": evidence.extracted_value or "—",
                        "Evidence quality": (
                            "OCR — verify"
                            if evidence.extraction_method.value == "ocr"
                            else "Direct PDF text"
                        ),
                        "Verification": evidence.verification_status.value.replace("_", " ").title(),
                        "Source": (
                            f"{evidence.source_filename}, page {evidence.page_number}"
                            if evidence.page_number
                            else evidence.source_filename
                        ),
                        "Reviewer status": evidence_reviews.get(
                            evidence.evidence_id, {}
                        ).get("review_status", "Not reviewed").title(),
                    }
                    for evidence in evidence_lookup.values()
                ]
                st.dataframe(evidence_rows, use_container_width=True, hide_index=True)
                selected_evidence_id = st.selectbox(
                    "Evidence field to inspect",
                    options=sorted(evidence_lookup),
                    format_func=lambda evidence_id: (
                        f"{evidence_lookup[evidence_id].field_name.replace('_', ' ').title()} · "
                        f"{evidence_lookup[evidence_id].source_filename}"
                    ),
                    key="selected_evidence",
                )
                selected_evidence = evidence_lookup[selected_evidence_id]
                source_document = document_by_id.get(selected_evidence.source_document_id)
                if source_document is not None and source_document.content_type == "application/pdf":
                    preview = render_evidence_preview(
                        Path(source_document.storage_path), selected_evidence
                    )
                    if preview is not None:
                        st.image(preview, caption="Red box shows the source evidence location.")
                    else:
                        st.caption("A visual highlight is unavailable for this evidence location.")
                review = evidence_reviews.get(selected_evidence_id, {})
                with st.form(f"review_evidence_{selected_evidence_id}"):
                    review_status = st.selectbox(
                        "Review decision",
                        options=["confirmed", "corrected", "rejected"],
                        index=["confirmed", "corrected", "rejected"].index(
                            review.get("review_status", "confirmed")
                        ),
                    )
                    corrected_value = st.text_input(
                        "Corrected value (required only for corrected)",
                        value=review.get("corrected_value") or "",
                    )
                    review_note = st.text_area(
                        "Reviewer note", value=review.get("review_note") or ""
                    )
                    saved_review = st.form_submit_button(
                        "Save evidence review", disabled=not can_review
                    )
                if saved_review:
                    try:
                        workflow.save_evidence_review(
                            selected_evidence_id,
                            review_status,
                            corrected_value,
                            review_note,
                        )
                        st.session_state["flash_message"] = "Evidence review saved."
                        st.rerun()
                    except Exception as exc:
                        logger.exception("Could not save evidence review")
                        st.error(f"Could not save evidence review: {exc}")

    st.markdown("#### Document-pack findings")
    if audit_findings:
        finding_rows = [
            {
                "Severity": finding.get("severity", "info").title(),
                "Check": finding.get("check_type", "check").replace("_", " ").title(),
                "Rule": finding.get("rule_id") or "—",
                "Field": (finding.get("field_name") or "—").replace("_", " ").title(),
                "Status": finding.get("status", "open").title(),
                "Finding": finding.get("message", ""),
                "Token similarity": (
                    f"{finding['token_similarity']:.0%}"
                    if finding.get("token_similarity") is not None
                    else "—"
                ),
                "Observed values": "; ".join(
                    f"{filename}: {value}"
                    for filename, value in finding.get("observed_values", {}).items()
                ) or "—",
            }
            for finding in audit_findings
        ]
        st.dataframe(finding_rows, use_container_width=True, hide_index=True)
        if open_findings:
            st.markdown("##### Resolve open findings")
            for finding in open_findings:
                field_label = (finding.get("field_name") or "document pack").replace(
                    "_", " "
                )
                with st.expander(
                    f"Resolve {finding.get('severity', 'review')} finding: {field_label}"
                ):
                    st.write(finding.get("message", ""))
                    observed_values = finding.get("observed_values", {})
                    if observed_values:
                        st.json(observed_values)
                    with st.form(f"resolve_finding_{finding['finding_id']}"):
                        resolution_note = st.text_area(
                            "Resolution note *",
                            placeholder=(
                                "Explain the correction or why this discrepancy is acceptable."
                            ),
                        )
                        resolved = st.form_submit_button(
                            "Mark as resolved", disabled=not can_review
                        )
                    if resolved:
                        try:
                            if workflow.resolve_review_finding(
                                finding["finding_id"], resolution_note
                            ):
                                st.session_state["flash_message"] = "Finding marked as resolved."
                                st.rerun()
                            st.warning("This finding was already resolved or is unavailable.")
                        except Exception as exc:
                            logger.exception("Could not resolve review finding")
                            st.error(f"Could not resolve finding: {exc}")
    elif latest_workflow is not None:
        st.success("No missing default documents or exact-value mismatches were found.")

    if latest_workflow is not None:
        st.markdown("#### Export pre-check report")
        report_col1, report_col2 = st.columns(2)
        report_col1.download_button(
            "Download PDF report",
            data=build_precheck_pdf(review_case, review_documents, audit_findings),
            file_name=f"{review_case.case_reference}-precheck-report.pdf",
            mime="application/pdf",
        )
        report_col2.download_button(
            "Download Excel-compatible CSV",
            data=build_precheck_csv(review_case, review_documents, audit_findings),
            file_name=f"{review_case.case_reference}-precheck-report.csv",
            mime="text/csv",
        )

    with st.expander("Pre-check rule configuration"):
        st.caption(
            "Rules apply to every new document pre-check in this local deployment. "
            "Rule changes do not alter completed workflow history."
        )
        validation_rules = workflow.list_validation_rules()
        st.dataframe(
            [
                {
                    "Name": rule.name,
                    "Type": rule.rule_type.value.replace("_", " ").title(),
                    "Severity": rule.severity.value.title(),
                    "Version": rule.version,
                    "Active": rule.is_active,
                    "Configuration": rule.configuration,
                }
                for rule in validation_rules
            ],
            use_container_width=True,
            hide_index=True,
        )
        for rule in validation_rules:
            action = "Disable" if rule.is_active else "Enable"
            if st.button(
                f"{action}: {rule.name}",
                key=f"rule_toggle_{rule.rule_id}",
                disabled=not can_manage_rules,
            ):
                try:
                    workflow.set_validation_rule_active(rule.rule_id, not rule.is_active)
                    st.rerun()
                except Exception as exc:
                    logger.exception("Could not update validation rule")
                    st.error(f"Could not update rule: {exc}")
        with st.form("add_required_document_rule"):
            st.markdown("##### Add required-document rule")
            rule_name = st.text_input("Rule name", key="required_rule_name")
            rule_description = st.text_input("Rule description", key="required_rule_description")
            required_document_type = st.selectbox(
                "Required document type",
                options=[
                    document_type
                    for document_type in DocumentType
                    if document_type is not DocumentType.UNKNOWN
                ],
                format_func=lambda document_type: document_type.value.replace("_", " ").title(),
                key="required_rule_document_type",
            )
            required_severity = st.selectbox(
                "Severity",
                options=list(RuleSeverity),
                format_func=lambda severity: severity.value.title(),
                key="required_rule_severity",
            )
            add_required_rule = st.form_submit_button(
                "Add required-document rule", disabled=not can_manage_rules
            )
        if add_required_rule:
            try:
                workflow.create_validation_rule(
                    ValidationRule(
                        rule_id=f"custom-{uuid4().hex}",
                        name=rule_name.strip(),
                        description=rule_description.strip() or rule_name.strip(),
                        rule_type=RuleType.REQUIRED_DOCUMENT,
                        severity=required_severity,
                        configuration={"document_type": required_document_type.value},
                    )
                )
                st.rerun()
            except Exception as exc:
                logger.exception("Could not create required-document rule")
                st.error(f"Could not create rule: {exc}")
        with st.form("add_insurance_coverage_rule"):
            st.markdown("##### Add insurance-coverage rule")
            coverage_name = st.text_input(
                "Rule name", value="Insurance cover threshold", key="coverage_rule_name"
            )
            minimum_coverage = st.number_input(
                "Minimum insurance cover as a percentage of invoice value",
                min_value=1.0,
                value=110.0,
                step=1.0,
                key="coverage_rule_ratio",
            )
            coverage_severity = st.selectbox(
                "Severity",
                options=list(RuleSeverity),
                format_func=lambda severity: severity.value.title(),
                key="coverage_rule_severity",
            )
            add_coverage_rule = st.form_submit_button(
                "Add insurance-coverage rule", disabled=not can_manage_rules
            )
        if add_coverage_rule:
            try:
                workflow.create_validation_rule(
                    ValidationRule(
                        rule_id=f"custom-{uuid4().hex}",
                        name=coverage_name.strip(),
                        description=(
                            "Checks insurance insured value against commercial invoice total value."
                        ),
                        rule_type=RuleType.MINIMUM_FIELD_RATIO,
                        severity=coverage_severity,
                        configuration={
                            "numerator_document_type": DocumentType.INSURANCE_CERTIFICATE.value,
                            "numerator_field": "insured_value",
                            "denominator_document_type": DocumentType.COMMERCIAL_INVOICE.value,
                            "denominator_field": "total_value",
                            "minimum_ratio": minimum_coverage / 100,
                        },
                    )
                )
                st.rerun()
            except Exception as exc:
                logger.exception("Could not create insurance-coverage rule")
                st.error(f"Could not create rule: {exc}")

    if agent_results:
        with st.expander("Workflow agent details"):
            for result in agent_results:
                st.write(
                    f"**{result.agent_name}:** {result.status.value} — {result.summary}"
                )
                for warning in result.warnings:
                    st.caption(f"Warning: {warning}")
                for error in result.errors:
                    st.error(error)
