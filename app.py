"""Streamlit entry point for the LiquidTrade AI foundation."""

import logging
from pathlib import Path

import streamlit as st

from liquidtrade.config import configure_logging, get_settings
from liquidtrade.database.db import Database
from liquidtrade.models import ShipmentStatus
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage
from liquidtrade.tools.pdf_extractor import extract_pdf_text

logger = logging.getLogger(__name__)


@st.cache_resource
def get_orchestrator() -> WorkflowOrchestrator:
    settings = get_settings()
    configure_logging(settings.log_level)
    orchestrator = WorkflowOrchestrator(
        Database(settings.database_path),
        DocumentStorage(settings.upload_dir, settings.max_upload_size_bytes),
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
st.subheader("Agent foundation status")
st.caption(
    "Intake reports document metadata only. Cross-document auditing, live shipment "
    "checks, and underwriting remain explicit placeholders."
)
if cases:
    workflow_case = st.selectbox(
        "Case for workflow status",
        options=list(case_by_reference),
        key="workflow_case",
    )
    if st.button("Run foundation workflow"):
        try:
            execution = workflow.run_foundation_workflow(
                case_by_reference[workflow_case].case_id
            )
            st.write(
                f"Workflow status: **{execution.status.value}** "
                f"(ID `{execution.workflow_id}`)"
            )
            for result in execution.agent_results:
                st.write(f"**{result.agent_name}:** {result.status.value} — {result.summary}")
                for warning in result.warnings:
                    st.caption(f"Warning: {warning}")
                for error in result.errors:
                    st.error(error)
        except Exception as exc:
            logger.exception("Could not run foundation workflow")
            st.error(f"Could not run foundation workflow: {exc}")
