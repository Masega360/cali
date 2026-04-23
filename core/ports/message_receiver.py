from abc import ABC, abstractmethod
from core.domain.models import InboundMessage


class MessageReceiverPort(ABC):
    @abstractmethod
    def parse_inbound(self, raw_payload: dict) -> InboundMessage:
        """Parse a raw webhook payload into a normalised InboundMessage."""

    @abstractmethod
    def verify_webhook(self, params: dict) -> str:
        """Validate hub.verify_token; return hub.challenge on success."""
