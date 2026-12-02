"""Channel-independent messaging contracts and router."""

from liquidtrade.channels.adapter import ChannelAdapter
from liquidtrade.channels.models import (
    ChannelIdentity,
    ChannelResponse,
    ChannelResponseStatus,
    InboundAttachment,
    InboundMessage,
)
from liquidtrade.channels.router import MessageRouter

__all__ = [
    "ChannelAdapter",
    "ChannelIdentity",
    "ChannelResponse",
    "ChannelResponseStatus",
    "InboundAttachment",
    "InboundMessage",
    "MessageRouter",
]
