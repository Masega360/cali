"""Unit tests for TriggerNotificationUseCase."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, call

import pytest

from core.domain.models import Event, Notification, NotificationStatus
from core.usecases.trigger_notification import TriggerNotificationUseCase


def _make_event(event_id: str = "evt-1") -> Event:
    return Event(
        event_id=event_id,
        phone_number="+1234567890",
        title="Team Standup",
        scheduled_at=datetime(2025, 6, 15, 14, 0, tzinfo=timezone.utc),
        timezone="UTC",
        created_at=datetime(2025, 6, 1, 10, 0, tzinfo=timezone.utc),
    )


def _make_ports(event: Event | None = None):
    store = MagicMock()
    store.get_event.return_value = event
    store.create_notification.side_effect = lambda n: n
    scheduler = MagicMock()
    notifier = MagicMock()
    return store, scheduler, notifier


class TestTriggerNotificationFirstAttempt:
    """retry_count=0 — should send message and schedule a retry."""

    def test_sends_reminder_message(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        uc = TriggerNotificationUseCase(store, scheduler, notifier, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--0", retry_count=0)

        notifier.send_message.assert_called_once()
        args = notifier.send_message.call_args
        assert event.phone_number == args[0][0]
        assert "Team Standup" in args[0][1]

    def test_creates_notification_record_with_sent_status(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        uc = TriggerNotificationUseCase(store, scheduler, notifier, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--0", retry_count=0)

        store.create_notification.assert_called_once()
        notif: Notification = store.create_notification.call_args[0][0]
        assert notif.notification_id == "evt-1--notif--0"
        assert notif.event_id == "evt-1"
        assert notif.phone_number == event.phone_number
        assert notif.status == NotificationStatus.SENT
        assert notif.retry_count == 0
        assert notif.sent_at is not None

    def test_schedules_retry_with_incremented_count(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        uc = TriggerNotificationUseCase(store, scheduler, notifier, max_retries=2, retry_window_minutes=10)

        uc.execute("evt-1", "evt-1--notif--0", retry_count=0)

        scheduler.schedule.assert_called_once()
        kwargs = scheduler.schedule.call_args[1] if scheduler.schedule.call_args[1] else {}
        args = scheduler.schedule.call_args[0]
        # Support both positional and keyword call styles
        trigger_id = kwargs.get("trigger_id", args[0] if args else None)
        payload = kwargs.get("payload", args[2] if len(args) > 2 else None)

        assert trigger_id == "evt-1--retry--1"
        assert payload["type"] == "RETRY"
        assert payload["retry_count"] == 1
        assert payload["event_id"] == "evt-1"

    def test_does_not_escalate_on_first_attempt(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        escalate_uc = MagicMock()
        uc = TriggerNotificationUseCase(store, scheduler, notifier, escalate_use_case=escalate_uc, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--0", retry_count=0)

        escalate_uc.execute.assert_not_called()


class TestTriggerNotificationFinalRetry:
    """retry_count == max_retries — should escalate instead of scheduling another retry."""

    def test_escalates_when_max_retries_reached(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        escalate_uc = MagicMock()
        uc = TriggerNotificationUseCase(store, scheduler, notifier, escalate_use_case=escalate_uc, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--2", retry_count=2)

        escalate_uc.execute.assert_called_once()
        args = escalate_uc.execute.call_args[0]
        assert args[0] == "evt-1"

    def test_does_not_schedule_retry_when_max_retries_reached(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        escalate_uc = MagicMock()
        uc = TriggerNotificationUseCase(store, scheduler, notifier, escalate_use_case=escalate_uc, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--2", retry_count=2)

        scheduler.schedule.assert_not_called()

    def test_still_sends_reminder_before_escalating(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        escalate_uc = MagicMock()
        uc = TriggerNotificationUseCase(store, scheduler, notifier, escalate_use_case=escalate_uc, max_retries=2)

        uc.execute("evt-1", "evt-1--notif--2", retry_count=2)

        notifier.send_message.assert_called_once()


class TestTriggerNotificationEdgeCases:
    """Edge cases: missing event, no escalate_uc wired."""

    def test_does_nothing_when_event_not_found(self):
        store, scheduler, notifier = _make_ports(event=None)
        uc = TriggerNotificationUseCase(store, scheduler, notifier)

        uc.execute("missing-evt", "missing-evt--notif--0", retry_count=0)

        store.create_notification.assert_not_called()
        notifier.send_message.assert_not_called()
        scheduler.schedule.assert_not_called()

    def test_no_escalate_uc_does_not_raise(self):
        event = _make_event()
        store, scheduler, notifier = _make_ports(event)
        uc = TriggerNotificationUseCase(store, scheduler, notifier, escalate_use_case=None, max_retries=2)

        # Should not raise even without escalate_uc wired
        uc.execute("evt-1", "evt-1--notif--2", retry_count=2)

        scheduler.schedule.assert_not_called()
