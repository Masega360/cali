"""DynamoDB adapter implementing EventStorePort.

Single-table design:
  PK=USER#{phone}  SK=EVENT#{event_id}   — event records
  PK=USER#{phone}  SK=NOTIF#{notif_id}   — notification records

GSI: EventId-Index  PK=event_id  — fast lookup of notifications by event.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from core.domain.models import (
    EscalationOutcome,
    Event,
    Notification,
    NotificationStatus,
)
from core.ports.event_store import EventStorePort

TABLE_NAME = "cali-events"
_ISO_FMT = "%Y-%m-%dT%H:%M:%S.%f+00:00"


def _dt_to_str(dt: datetime | None) -> str | None:
    """Serialise a UTC datetime to an ISO-8601 string, or None."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _str_to_dt(s: str | None) -> datetime | None:
    """Deserialise an ISO-8601 string back to a UTC-aware datetime, or None."""
    if s is None:
        return None
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _event_to_item(event: Event) -> dict[str, Any]:
    return {
        "PK": f"USER#{event.phone_number}",
        "SK": f"EVENT#{event.event_id}",
        "event_id": event.event_id,
        "phone_number": event.phone_number,
        "title": event.title,
        "scheduled_at": _dt_to_str(event.scheduled_at),
        "timezone": event.timezone,
        "created_at": _dt_to_str(event.created_at),
        "deleted": event.deleted,
    }


def _item_to_event(item: dict[str, Any]) -> Event:
    return Event(
        event_id=item["event_id"],
        phone_number=item["phone_number"],
        title=item["title"],
        scheduled_at=_str_to_dt(item["scheduled_at"]),
        timezone=item["timezone"],
        created_at=_str_to_dt(item["created_at"]),
        deleted=item.get("deleted", False),
    )


def _notification_to_item(n: Notification) -> dict[str, Any]:
    item: dict[str, Any] = {
        "PK": f"USER#{n.phone_number}",
        "SK": f"NOTIF#{n.notification_id}",
        "notification_id": n.notification_id,
        "event_id": n.event_id,
        "phone_number": n.phone_number,
        "status": n.status.value,
        "retry_count": n.retry_count,
        "sent_at": _dt_to_str(n.sent_at),
        "acknowledged_at": _dt_to_str(n.acknowledged_at),
        "escalated_at": _dt_to_str(n.escalated_at),
        "escalation_outcome": n.escalation_outcome.value if n.escalation_outcome else None,
    }
    return item


def _item_to_notification(item: dict[str, Any]) -> Notification:
    outcome_raw = item.get("escalation_outcome")
    return Notification(
        notification_id=item["notification_id"],
        event_id=item["event_id"],
        phone_number=item["phone_number"],
        status=NotificationStatus(item["status"]),
        retry_count=int(item.get("retry_count", 0)),
        sent_at=_str_to_dt(item.get("sent_at")),
        acknowledged_at=_str_to_dt(item.get("acknowledged_at")),
        escalated_at=_str_to_dt(item.get("escalated_at")),
        escalation_outcome=EscalationOutcome(outcome_raw) if outcome_raw else None,
    )


class DynamoDBAdapter(EventStorePort):
    """Concrete EventStorePort backed by a single DynamoDB table."""

    def __init__(self, table_name: str = TABLE_NAME, resource=None) -> None:
        if resource is None:
            resource = boto3.resource("dynamodb")
        self._table = resource.Table(table_name)

    # ------------------------------------------------------------------
    # Event methods
    # ------------------------------------------------------------------

    def create_event(self, event: Event) -> Event:
        self._table.put_item(Item=_event_to_item(event))
        return event

    def get_event(self, event_id: str) -> Event | None:
        # Query by event_id attribute across all PKs using a scan with filter,
        # or use the GSI if one is defined on event_id.
        # We use a scan with FilterExpression here for simplicity; in production
        # an additional GSI on event_id would be preferred.
        response = self._table.scan(
            FilterExpression=Key("event_id").eq(event_id)
            & Key("SK").begins_with("EVENT#"),
        )
        items = response.get("Items", [])
        if not items:
            return None
        return _item_to_event(items[0])

    def list_events(self, phone_number: str) -> list[Event]:
        """Return all non-deleted events for *phone_number* sorted ascending by scheduled_at."""
        response = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"USER#{phone_number}")
            & Key("SK").begins_with("EVENT#"),
        )
        events = [
            _item_to_event(item)
            for item in response.get("Items", [])
            if not item.get("deleted", False)
        ]
        events.sort(key=lambda e: e.scheduled_at)
        return events

    def delete_event(self, event_id: str) -> None:
        """Soft-delete: set deleted=True on the event item."""
        event = self.get_event(event_id)
        if event is None:
            return
        self._table.update_item(
            Key={
                "PK": f"USER#{event.phone_number}",
                "SK": f"EVENT#{event_id}",
            },
            UpdateExpression="SET deleted = :val",
            ExpressionAttributeValues={":val": True},
        )

    # ------------------------------------------------------------------
    # Notification methods
    # ------------------------------------------------------------------

    def create_notification(self, notification: Notification) -> Notification:
        self._table.put_item(Item=_notification_to_item(notification))
        return notification

    def get_notification(self, notification_id: str) -> Notification | None:
        response = self._table.scan(
            FilterExpression=Key("notification_id").eq(notification_id)
            & Key("SK").begins_with("NOTIF#"),
        )
        items = response.get("Items", [])
        if not items:
            return None
        return _item_to_notification(items[0])

    def update_notification(self, notification: Notification) -> Notification:
        self._table.put_item(Item=_notification_to_item(notification))
        return notification

    def get_pending_notification_for_user(self, phone_number: str) -> Notification | None:
        """Return the most recent PENDING or SENT notification for *phone_number*."""
        response = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"USER#{phone_number}")
            & Key("SK").begins_with("NOTIF#"),
        )
        pending_statuses = {NotificationStatus.PENDING.value, NotificationStatus.SENT.value}
        candidates = [
            _item_to_notification(item)
            for item in response.get("Items", [])
            if item.get("status") in pending_statuses
        ]
        if not candidates:
            return None
        # Return the most recently created notification (highest notification_id lexicographically,
        # or sort by sent_at if available).
        candidates.sort(
            key=lambda n: (n.sent_at or datetime.min.replace(tzinfo=timezone.utc)),
            reverse=True,
        )
        return candidates[0]
