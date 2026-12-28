"""Telegram Bot API adapter; provider handling remains outside core workflows."""

import logging
import os

from telegram import Update
from telegram.ext import (
    Application,
    ContextTypes,
    MessageHandler,
    filters,
)

from liquidtrade.channels.adapter import ChannelAdapter
from liquidtrade.channels.models import (
    ChannelIdentity,
    ChannelResponse,
    ChannelResponseStatus,
    InboundAttachment,
    InboundMessage,
)
from liquidtrade.channels.router import MessageRouter

logger = logging.getLogger(__name__)
TELEGRAM_MESSAGE_LIMIT = 4000


class TelegramAdapter(ChannelAdapter):
    channel_name = "telegram"

    def __init__(
        self, router: MessageRouter, max_upload_size_bytes: int
    ) -> None:
        self.router = router
        self.max_upload_size_bytes = max_upload_size_bytes

    def create_inbound_message(
        self,
        identity: ChannelIdentity,
        text: str = "",
        attachments: list[InboundAttachment] | None = None,
    ) -> InboundMessage:
        if identity.channel != self.channel_name:
            raise ValueError("Telegram identity must use the telegram channel")
        return InboundMessage(
            identity=identity,
            text=text,
            attachments=attachments or [],
        )

    @staticmethod
    def format_response(response: ChannelResponse) -> str:
        lines = [response.message]
        if response.case_reference:
            lines.append(f"Case: {response.case_reference}")
        if response.case_status:
            lines.append(f"Case status: {response.case_status}")
        if response.workflow_status:
            lines.append(f"Workflow: {response.workflow_status}")
        if response.review_status:
            lines.append(f"Human review: {response.review_status}")
        if response.shipment_summary:
            lines.append(f"Shipment: {response.shipment_summary}")
        for item in response.agent_statuses:
            lines.append(f"{item.agent_name}: {item.status.value}")
        if response.errors:
            lines.append("Issues:")
            lines.extend(f"- {error}" for error in response.errors[:5])
        rendered = "\n".join(lines)
        if len(rendered) > TELEGRAM_MESSAGE_LIMIT:
            return rendered[: TELEGRAM_MESSAGE_LIMIT - 3] + "..."
        return rendered

    def build_application(self, token: str | None = None) -> Application:
        bot_token = token or os.getenv("TELEGRAM_BOT_TOKEN")
        if not bot_token:
            raise ValueError(
                "Set TELEGRAM_BOT_TOKEN in the environment before starting the bot"
            )
        application = Application.builder().token(bot_token).build()
        application.add_handler(
            MessageHandler(filters.TEXT | filters.Document.ALL, self._handle_update)
        )
        return application

    async def _handle_update(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        message = update.effective_message
        chat = update.effective_chat
        user = update.effective_user
        if message is None or chat is None or user is None:
            return
        if chat.type != "private":
            await message.reply_text(
                "For privacy, LiquidTrade AI intake is available only in a private chat."
            )
            return

        identity = ChannelIdentity(
            channel=self.channel_name,
            user_id=str(user.id),
            conversation_id=str(chat.id),
        )
        attachments: list[InboundAttachment] = []
        if message.document is not None:
            document = message.document
            filename = document.file_name or ""
            if not filename.lower().endswith(".pdf"):
                await message.reply_text("Only PDF documents are accepted.")
                return
            if (
                document.file_size is not None
                and document.file_size > self.max_upload_size_bytes
            ):
                await message.reply_text(
                    "The PDF exceeds the configured upload-size limit."
                )
                return
            try:
                telegram_file = await context.bot.get_file(document.file_id)
                content = bytes(await telegram_file.download_as_bytearray())
            except Exception:
                logger.exception("Could not download Telegram document")
                await message.reply_text(
                    "The PDF could not be downloaded. Please try again."
                )
                return
            if len(content) > self.max_upload_size_bytes:
                await message.reply_text(
                    "The PDF exceeds the configured upload-size limit."
                )
                return
            attachments.append(
                InboundAttachment(
                    file_name=filename,
                    content_type="application/pdf",
                    content=content,
                )
            )

        inbound = self.create_inbound_message(
            identity,
            text=message.text or message.caption or "",
            attachments=attachments,
        )
        if attachments:
            await message.reply_text(
                "PDF received. Saving the original and starting the intake workflow."
            )
        try:
            response = self.router.handle(inbound)
        except Exception:
            logger.exception(
                "Telegram message routing failed for user %s", user.id
            )
            response = ChannelResponse(
                status=ChannelResponseStatus.ERROR,
                message="The request could not be processed. Please try again later.",
            )
        await message.reply_text(self.format_response(response))


def build_telegram_application(
    router: MessageRouter,
    max_upload_size_bytes: int,
    token: str | None = None,
) -> Application:
    return TelegramAdapter(router, max_upload_size_bytes).build_application(token)
