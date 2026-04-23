from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class NotificationStatus(Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RETRYING = "RETRYING"
    ESCALATED = "ESCALATED"


class EscalationOutcome(Enum):
    ANSWERED = "answered"
    UNANSWERED = "unanswered"


@dataclass
class Event:
    event_id: str
    phone_number: str
    title: str
    scheduled_at: datetime          # UTC
    timezone: str                   # IANA tz string, e.g. "America/New_York"
    created_at: datetime
    deleted: bool = False


@dataclass
class Notification:
    notification_id: str
    event_id: str
    phone_number: str
    status: NotificationStatus
    retry_count: int = 0
    sent_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = None
    escalated_at: Optional[datetime] = None
    escalation_outcome: Optional[EscalationOutcome] = None


@dataclass
class InboundMessage:
    phone_number: str
    text: str
    timestamp: datetime


@dataclass
class ParseError:
    missing_fields: list[str]
    raw_text: str
