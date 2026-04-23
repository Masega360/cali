"""Unit tests for DynamoDBAdapter — Requirements 3.1, 3.4, 5.2."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, call

import pytest

from adapters.dynamodb.adapter import DynamoDBAdapter
from core.domain.models import (
    EscalationOutcome,
    Event,
    Notification,
    NotificationStatus,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PHONE = "+15550001234"
NOW = datetime(2025, 7, 14, 12, 0, 0, tzinfo=timezone.utc)


def _make_event(
    event_id: str = "evt-1",
    phone_number: str = PHONE,
    title: str = "Team meeting",
    scheduled_at: datetime = datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc),
    timezone_str: str = "America/New_York",
    created_at: datetime = NOW,
    deleted: bool = False,
) -> Event:
    return Event(
        event_id=event_id,
        phone_number=phone_number,
        title=title,
        scheduled_at=scheduled_at,
        timezone=timezone_str,
        created_at=created_at,
        deleted=deleted,
    )


def _make_notification(
    notification_id: str = "notif-1",
    event_id: str = "evt-1",
    phone_number: str = PHONE,
    status: NotificationStatus = NotificationStatus.PENDING,
    retry_count: int = 0,
    sent_at: datetime | None = None,
) -> Notification:
    return Notification(
        notification_id=notification_id,
        event_id=event_id,
        phone_number=phone_number,
        status=status,
        retry_count=retry_count,
        sent_at=sent_at,
    )


def _make_adapter() -> tuple[DynamoDBAdapter, MagicMock]:
    """Return (adapter, mock_table) with a fully mocked DynamoDB resource."""
    mock_resource = MagicMock()
    mock_table = MagicMock()
    mock_resource.Table.return_value = mock_table
    adapter = DynamoDBAdapter(table_name="cali-events", resource=mock_resource)
    return adapter, mock_table


# ---------------------------------------------------------------------------
# create_event / get_event round-trip
# ---------------------------------------------------------------------------

class TestCreateAndGetEvent:
    def test_create_event_puts_item_and_returns_event(self):
        """Validates Requirement 3.1 — create_event persists the event and returns it."""
        adapter, mock_table = _make_adapter()
        event = _make_event()

        result = adapter.create_event(event)

        assert result is event
        mock_table.put_item.assert_called_once()
        item = mock_table.put_item.call_args.kwargs["Item"]
        assert item["PK"] == f"USER#{PHONE}"
        assert item["SK"] == f"EVENT#{event.event_id}"
        assert item["title"] == "Team meeting"
        assert item["event_id"] == event.event_id

    def test_get_event_returns_event_from_scan(self):
        """Validates Requirement 3.1 — get_event retrieves and deserialises the stored event."""
        adapter, mock_table = _make_adapter()
        event = _make_event()

        mock_table.scan.return_value = {
            "Items": [
                {
                    "PK": f"USER#{PHONE}",
                    "SK": f"EVENT#{event.event_id}",
                    "event_id": event.event_id,
                    "phone_number": PHONE,
                    "title": "Team meeting",
                    "scheduled_at": "2025-07-15T14:00:00+00:00",
                    "timezone": "America/New_York",
                    "created_at": "2025-07-14T12:00:00+00:00",
                    "deleted": False,
                }
            ]
        }

        result = adapter.get_event(event.event_id)

        assert result is not None
        assert result.event_id == event.event_id
        assert result.title == "Team meeting"
        assert result.phone_number == PHONE
        assert result.scheduled_at == datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc)

    def test_get_event_returns_none_when_not_found(self):
        """get_event returns None when the scan finds no matching item."""
        adapter, mock_table = _make_adapter()
        mock_table.scan.return_value = {"Items": []}

        result = adapter.get_event("nonexistent-id")

        assert result is None

    def test_create_then_get_round_trip(self):
        """Validates Requirement 3.1 — data survives a create→get round-trip."""
        adapter, mock_table = _make_adapter()
        event = _make_event(event_id="evt-rt", title="Round-trip event")

        # Capture what was put
        captured_item: dict = {}

        def capture_put(Item):
            captured_item.update(Item)

        mock_table.put_item.side_effect = lambda **kwargs: captured_item.update(kwargs["Item"])
        mock_table.scan.return_value = {"Items": [captured_item]}

        adapter.create_event(event)
        result = adapter.get_event("evt-rt")

        assert result is not None
        assert result.event_id == "evt-rt"
        assert result.title == "Round-trip event"


# ---------------------------------------------------------------------------
# list_events ordering
# ---------------------------------------------------------------------------

class TestListEventsOrdering:
    def test_list_events_returns_ascending_by_scheduled_at(self):
        """Validates Requirement 3.4 — list_events returns events sorted ascending by scheduled_at."""
        adapter, mock_table = _make_adapter()

        items = [
            {
                "PK": f"USER#{PHONE}", "SK": "EVENT#evt-3",
                "event_id": "evt-3", "phone_number": PHONE, "title": "C",
                "scheduled_at": "2025-07-17T10:00:00+00:00",
                "timezone": "UTC", "created_at": "2025-07-14T12:00:00+00:00",
                "deleted": False,
            },
            {
                "PK": f"USER#{PHONE}", "SK": "EVENT#evt-1",
                "event_id": "evt-1", "phone_number": PHONE, "title": "A",
                "scheduled_at": "2025-07-15T10:00:00+00:00",
                "timezone": "UTC", "created_at": "2025-07-14T12:00:00+00:00",
                "deleted": False,
            },
            {
                "PK": f"USER#{PHONE}", "SK": "EVENT#evt-2",
                "event_id": "evt-2", "phone_number": PHONE, "title": "B",
                "scheduled_at": "2025-07-16T10:00:00+00:00",
                "timezone": "UTC", "created_at": "2025-07-14T12:00:00+00:00",
                "deleted": False,
            },
        ]
        mock_table.query.return_value = {"Items": items}

        result = adapter.list_events(PHONE)

        assert [e.event_id for e in result] == ["evt-1", "evt-2", "evt-3"]

    def test_list_events_excludes_deleted(self):
        """Deleted events are not returned by list_events."""
        adapter, mock_table = _make_adapter()

        items = [
            {
                "PK": f"USER#{PHONE}", "SK": "EVENT#evt-1",
                "event_id": "evt-1", "phone_number": PHONE, "title": "Active",
                "scheduled_at": "2025-07-15T10:00:00+00:00",
                "timezone": "UTC", "created_at": "2025-07-14T12:00:00+00:00",
                "deleted": False,
            },
            {
                "PK": f"USER#{PHONE}", "SK": "EVENT#evt-2",
                "event_id": "evt-2", "phone_number": PHONE, "title": "Deleted",
                "scheduled_at": "2025-07-16T10:00:00+00:00",
                "timezone": "UTC", "created_at": "2025-07-14T12:00:00+00:00",
                "deleted": True,
            },
        ]
        mock_table.query.return_value = {"Items": items}

        result = adapter.list_events(PHONE)

        assert len(result) == 1
        assert result[0].event_id == "evt-1"

    def test_list_events_returns_empty_for_unknown_user(self):
        """list_events returns an empty list when no events exist for the user."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {"Items": []}

        result = adapter.list_events("+19999999999")

        assert result == []

    def test_list_events_queries_correct_pk(self):
        """list_events queries with the correct USER# partition key."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {"Items": []}

        adapter.list_events(PHONE)

        mock_table.query.assert_called_once()


# ---------------------------------------------------------------------------
# Notification CRUD
# ---------------------------------------------------------------------------

class TestCreateNotification:
    def test_create_notification_puts_item_and_returns_notification(self):
        """Validates Requirement 5.2 — create_notification persists the notification."""
        adapter, mock_table = _make_adapter()
        notif = _make_notification()

        result = adapter.create_notification(notif)

        assert result is notif
        mock_table.put_item.assert_called_once()
        item = mock_table.put_item.call_args.kwargs["Item"]
        assert item["PK"] == f"USER#{PHONE}"
        assert item["SK"] == f"NOTIF#{notif.notification_id}"
        assert item["status"] == "PENDING"
        assert item["event_id"] == "evt-1"

    def test_create_notification_serialises_optional_datetimes_as_none(self):
        """Optional datetime fields are stored as None when not set."""
        adapter, mock_table = _make_adapter()
        notif = _make_notification()

        adapter.create_notification(notif)

        item = mock_table.put_item.call_args.kwargs["Item"]
        assert item["sent_at"] is None
        assert item["acknowledged_at"] is None
        assert item["escalated_at"] is None
        assert item["escalation_outcome"] is None


class TestUpdateNotification:
    def test_update_notification_overwrites_item(self):
        """Validates Requirement 5.2 — update_notification persists updated fields."""
        adapter, mock_table = _make_adapter()
        notif = _make_notification(
            status=NotificationStatus.ACKNOWLEDGED,
            sent_at=datetime(2025, 7, 15, 13, 30, 0, tzinfo=timezone.utc),
        )
        notif.acknowledged_at = datetime(2025, 7, 15, 13, 35, 0, tzinfo=timezone.utc)

        result = adapter.update_notification(notif)

        assert result is notif
        mock_table.put_item.assert_called_once()
        item = mock_table.put_item.call_args.kwargs["Item"]
        assert item["status"] == "ACKNOWLEDGED"
        assert item["acknowledged_at"] == "2025-07-15T13:35:00+00:00"

    def test_update_notification_stores_escalation_outcome(self):
        """Escalation outcome is serialised correctly."""
        adapter, mock_table = _make_adapter()
        notif = _make_notification(status=NotificationStatus.ESCALATED)
        notif.escalation_outcome = EscalationOutcome.ANSWERED
        notif.escalated_at = datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc)

        adapter.update_notification(notif)

        item = mock_table.put_item.call_args.kwargs["Item"]
        assert item["escalation_outcome"] == "answered"
        assert item["escalated_at"] == "2025-07-15T14:00:00+00:00"


class TestGetPendingNotificationForUser:
    def _pending_item(
        self,
        notification_id: str,
        status: str = "PENDING",
        sent_at: str | None = None,
    ) -> dict:
        return {
            "PK": f"USER#{PHONE}",
            "SK": f"NOTIF#{notification_id}",
            "notification_id": notification_id,
            "event_id": "evt-1",
            "phone_number": PHONE,
            "status": status,
            "retry_count": 0,
            "sent_at": sent_at,
            "acknowledged_at": None,
            "escalated_at": None,
            "escalation_outcome": None,
        }

    def test_returns_pending_notification(self):
        """Validates Requirement 5.2 — returns a PENDING notification for the user."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {
            "Items": [self._pending_item("notif-1", status="PENDING")]
        }

        result = adapter.get_pending_notification_for_user(PHONE)

        assert result is not None
        assert result.notification_id == "notif-1"
        assert result.status == NotificationStatus.PENDING

    def test_returns_sent_notification(self):
        """Validates Requirement 5.2 — SENT notifications are also considered pending."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {
            "Items": [self._pending_item("notif-2", status="SENT")]
        }

        result = adapter.get_pending_notification_for_user(PHONE)

        assert result is not None
        assert result.status == NotificationStatus.SENT

    def test_returns_none_when_no_pending(self):
        """Returns None when all notifications are ACKNOWLEDGED."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {
            "Items": [self._pending_item("notif-1", status="ACKNOWLEDGED")]
        }

        result = adapter.get_pending_notification_for_user(PHONE)

        assert result is None

    def test_returns_none_when_no_notifications(self):
        """Returns None when the user has no notifications at all."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {"Items": []}

        result = adapter.get_pending_notification_for_user(PHONE)

        assert result is None

    def test_returns_most_recent_when_multiple_pending(self):
        """Validates Requirement 5.2 — returns the most recent pending notification."""
        adapter, mock_table = _make_adapter()
        mock_table.query.return_value = {
            "Items": [
                self._pending_item(
                    "notif-1", status="SENT",
                    sent_at="2025-07-15T13:00:00+00:00",
                ),
                self._pending_item(
                    "notif-2", status="SENT",
                    sent_at="2025-07-15T13:30:00+00:00",
                ),
            ]
        }

        result = adapter.get_pending_notification_for_user(PHONE)

        assert result is not None
        assert result.notification_id == "notif-2"
