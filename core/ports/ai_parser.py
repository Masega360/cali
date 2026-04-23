from abc import ABC, abstractmethod
from datetime import datetime

from core.domain.models import Event, ParseError


class AIParserPort(ABC):
    @abstractmethod
    def parse(self, text: str, now: datetime, user_tz: str) -> Event | ParseError:
        """Extract a structured Event from natural language text."""

    @abstractmethod
    def format_event(self, event: Event) -> str:
        """Format a structured Event into a human-readable string (Pretty_Printer)."""

    @abstractmethod
    def classify_intent(self, text: str) -> str:
        """Classify the intent of a message: 'new_event', 'acknowledgement', or 'delete'."""
