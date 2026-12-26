"""Streamlit entry point for the LiquidTrade AI foundation."""

import logging
from pathlib import Path

import streamlit as st

from liquidtrade.config import configure_logging, get_settings
from liquidtrade.database.db import Database
from liquidtrade.models import ShipmentStatus
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.services.evidence_preview import render_evidence_preview
from liquidtrade.services.ocr import create_ocr_adapter
from liquidtrade.services.precheck_report import build_precheck_csv, build_precheck_pdf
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
    "This local foundation stores cases and original documents. Agent intelligence, "
    "live shipment verification, and financing decisions are not implemented."
)

try:
    workflow = get_orchestrator()
    cases = workflow.list_cases()
except Exception as exc:
    logger.exception("Could not initialize the application")
    st.error(f"Could not initialize LiquidTrade AI: {exc}")
    st.stop()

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
        submitted = st.form_submit_button("Create case", type="primary")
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
    if st.button("Save uploaded documents", disabled=not uploads):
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

    if st.button("Run document pre-check", type="primary"):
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
    review_col1, review_col2, review_col3, review_col4 = st.columns(4)
    review_col1.metric("Documents", len(review_documents))
    review_col2.metric("Critical issues", len(critical_findings))
    review_col3.metric("Warnings", len(warning_findings))
    review_col4.metric("Pre-check readiness", f"{readiness}%")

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
            if st.button("Save replacement document", disabled=replacement_upload is None):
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
                    saved_review = st.form_submit_button("Save evidence review")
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
                        resolved = st.form_submit_button("Mark as resolved")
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
