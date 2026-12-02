import asyncio
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from liquidtrade.channels.models import (
    ChannelIdentity,
    ChannelResponse,
    ChannelResponseStatus,
    InboundAttachment,
)
from liquidtrade.channels.router import MessageRouter
from liquidtrade.channels.telegram import TelegramAdapter
from liquidtrade.database.db import Database
from liquidtrade.models import WorkflowStatus
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage


def build_pdf(text: str = "COMMERCIAL INVOICE\nInvoice No: INV-1") -> bytes:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), text)
    content = pdf.tobytes()
    pdf.close()
    return content


def make_router(tmp_path) -> tuple[MessageRouter, WorkflowOrchestrator]:
    database = Database(tmp_path / "test.db")
    workflow = WorkflowOrchestrator(
        database,
        DocumentStorage(tmp_path / "uploads", 1_000_000),
    )
    workflow.initialize()
    return MessageRouter(workflow, database), workflow


def identity(
    user_id: str = "telegram-user-1",
    conversation_id: str = "telegram-chat-1",
) -> ChannelIdentity:
    return ChannelIdentity(
        channel="telegram",
        user_id=user_id,
        conversation_id=conversation_id,
    )


def test_case_links_are_scoped_to_user_and_conversation(tmp_path) -> None:
    router, workflow = make_router(tmp_path)
    first = router.handle(
        TelegramAdapter(router, 1_000_000).create_inbound_message(
            identity(), "/newcase Example Exporter"
        )
    )
    assert first.status is ChannelResponseStatus.CASE_CREATED
    assert first.case_id is not None
    assert first.case_reference is not None

    denied = router.handle(
        TelegramAdapter(router, 1_000_000).create_inbound_message(
            identity(user_id="other-user"), f"/case {first.case_reference}"
        )
    )
    assert denied.status is ChannelResponseStatus.ERROR
    assert "not linked" in denied.message

    new_case = workflow.create_case("Second Exporter")
    workflow.database.link_channel_case(
        "telegram",
        "telegram-user-1",
        "different-chat",
        new_case.case_id,
    )
    status = router.handle(
        TelegramAdapter(router, 1_000_000).create_inbound_message(
            identity(conversation_id="different-chat"), "/status"
        )
    )
    assert status.case_id == new_case.case_id

    selected = router.handle(
        TelegramAdapter(router, 1_000_000).create_inbound_message(
            identity(), f"/case {first.case_reference}"
        )
    )
    assert selected.case_id == first.case_id


def test_pdf_upload_routes_through_intake_and_persists_original(tmp_path) -> None:
    router, workflow = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    created = router.handle(
        adapter.create_inbound_message(identity(), "/newcase Example Exporter")
    )
    pdf_content = build_pdf()

    response = router.handle(
        adapter.create_inbound_message(
            identity(),
            attachments=[
                InboundAttachment(
                    file_name="invoice.pdf",
                    content_type="application/pdf",
                    content=pdf_content,
                )
            ],
        )
    )

    assert response.status is ChannelResponseStatus.DOCUMENT_PROCESSED
    assert response.case_id == created.case_id
    assert response.workflow_status == WorkflowStatus.COMPLETED.value
    assert [item.agent_name for item in response.agent_statuses] == [
        "intake",
        "document_auditor",
        "shipment_guardian",
        "underwriting",
    ]
    documents = workflow.list_documents(created.case_id)
    assert len(documents) == 1
    assert Path(documents[0].storage_path).read_bytes() == pdf_content
    assert len(workflow.database.list_document_extractions(created.case_id)) == 1


def test_unlinked_upload_and_non_pdf_are_rejected(tmp_path) -> None:
    router, _ = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    unlinked = router.handle(
        adapter.create_inbound_message(
            identity(),
            attachments=[
                InboundAttachment(
                    file_name="invoice.pdf",
                    content_type="application/pdf",
                    content=build_pdf(),
                )
            ],
        )
    )
    assert unlinked.status is ChannelResponseStatus.ERROR
    assert "Create a shipment case" in unlinked.message

    router.handle(
        adapter.create_inbound_message(identity(), "/newcase Example Exporter")
    )
    rejected = router.handle(
        adapter.create_inbound_message(
            identity(),
            attachments=[
                InboundAttachment(
                    file_name="invoice.txt",
                    content_type="text/plain",
                    content=b"not a document",
                )
            ],
        )
    )
    assert rejected.status is ChannelResponseStatus.ERROR
    assert "No documents were accepted" in rejected.message


def test_telegram_update_handler_downloads_pdf_and_replies(tmp_path) -> None:
    router, workflow = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    created = router.handle(
        adapter.create_inbound_message(
            identity(user_id="101", conversation_id="101"),
            "/newcase Example Exporter",
        )
    )
    pdf_content = build_pdf()
    replies: list[str] = []

    class FakeMessage:
        text = None
        caption = None
        document = SimpleNamespace(
            file_name="invoice.pdf",
            file_size=len(pdf_content),
            file_id="telegram-file-id",
        )

        async def reply_text(self, text: str) -> None:
            replies.append(text)

    class FakeFile:
        async def download_as_bytearray(self) -> bytearray:
            return bytearray(pdf_content)

    class FakeBot:
        async def get_file(self, file_id: str) -> FakeFile:
            assert file_id == "telegram-file-id"
            return FakeFile()

    update = SimpleNamespace(
        effective_message=FakeMessage(),
        effective_chat=SimpleNamespace(type="private", id=101),
        effective_user=SimpleNamespace(id=101),
    )
    context = SimpleNamespace(bot=FakeBot())

    asyncio.run(adapter._handle_update(update, context))

    assert len(replies) == 2
    assert "starting the intake workflow" in replies[0]
    assert "Workflow: completed" in replies[1]
    assert workflow.list_documents(created.case_id)[0].original_filename == "invoice.pdf"


def test_telegram_adapter_uses_environment_token_without_live_connection(
    tmp_path, monkeypatch
) -> None:
    router, _ = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    try:
        adapter.build_application()
    except ValueError as exc:
        assert "TELEGRAM_BOT_TOKEN" in str(exc)
    else:
        raise AssertionError("The adapter must require an environment token")

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test-token")
    application = adapter.build_application()
    assert application.handlers
    assert application.bot.token == "123456:test-token"


def test_telegram_adapter_rejects_group_messages(tmp_path) -> None:
    router, _ = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    replies: list[str] = []

    class FakeMessage:
        text = "/newcase Example Exporter"
        caption = None
        document = None

        async def reply_text(self, text: str) -> None:
            replies.append(text)

    update = SimpleNamespace(
        effective_message=FakeMessage(),
        effective_chat=SimpleNamespace(type="group", id=-200),
        effective_user=SimpleNamespace(id=101),
    )
    asyncio.run(adapter._handle_update(update, SimpleNamespace(bot=None)))

    assert replies == [
        "For privacy, LiquidTrade AI intake is available only in a private chat."
    ]
    assert router.workflow.list_cases() == []


def test_telegram_adapter_contract_and_response_formatting(tmp_path) -> None:
    router, _ = make_router(tmp_path)
    adapter = TelegramAdapter(router, 1_000_000)
    message = adapter.create_inbound_message(identity(), "/help")

    assert message.identity.channel == adapter.channel_name
    assert message.text == "/help"
    assert "LiquidTrade AI" in adapter.format_response(
        ChannelResponse(
            status=ChannelResponseStatus.HELP,
            message="LiquidTrade AI help",
        )
    )
    try:
        adapter.create_inbound_message(
            ChannelIdentity(
                channel="whatsapp",
                user_id="same-user",
                conversation_id="same-chat",
            )
        )
    except ValueError as exc:
        assert "telegram" in str(exc)
    else:
        raise AssertionError("Telegram adapter must reject another channel identity")
