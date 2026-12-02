"""Channel adapter contract; provider SDK objects stay outside core services."""

from typing import Protocol

from liquidtrade.channels.models import (
    ChannelIdentity,
    ChannelResponse,
    InboundAttachment,
    InboundMessage,
)


class ChannelAdapter(Protocol):
    channel_name: str

    def create_inbound_message(
        self,
        identity: ChannelIdentity,
        text: str = "",
        attachments: list[InboundAttachment] | None = None,
    ) -> InboundMessage:
        """Normalize provider data into the channel-independent message model."""

    def format_response(self, response: ChannelResponse) -> str:
        """Format a core response for a provider's user-facing message."""
