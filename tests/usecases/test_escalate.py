"""Unit tests for EscalateUseCase."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from core.domain.models import (
    EscalationOutcome,
    Event,
    Notification,
    NotificationStatus,
)
from core.usecases.escalate import EscalateUseCase


def _make_event(event_id: str = "evt-1") -> Event:
    return Event(
        event_id=event_id,
        phone_number="+1234567890",
        title="Doctor Appointment",
        scheduled_at=datetime(2025, 7, 10, 9, 30, tzinfo=timezone.utc),
        timezone="UTC",
        created_at=datetime(2025, 7, 1, 8, 0, tzinfo=timezone.utc),
    )


def _make_notification(event_id: str = "evt-1", notification_id: str = "notif-1") -> Notification:
    return Notification(
        notification_id=notification_id,
        event_id=event_id,
        phone_number="+1234567890",
        status=NotificationStatus.SENT,
        retry_count=2,
    )


def _make_ports(event: Event | None, notification: Notification | None, call_outcome: str = "answered"):
    store = MagicMock()
    store.get_event.return_value = event
    store.get_notification.return_value = notification
    store.update_notification.side_effect = lambda n: n
    notifier = MagicMock()
    notifier.place_call.return_value = call_outcome
    return store, notifier


class TestEscalateAnswered:
    """Voice call is answered — notification should be marked ESCALATED/ANSWERED."""

    def test_places_call_with_event_details(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="answered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        notifier.place_call.assert_called_once()
        phone, message = notifier.place_call.call_args[0]
        assert phone == event.phone_number
        assert "Doctor Appointment" in message
        assert "2025-07-10" in message

    def test_updates_notification_status_to_escalated(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="answered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        store.update_notification.assert_called_once()
        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.status == NotificationStatus.ESCALATED

    def test_records_answered_outcome(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="answered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.escalation_outcome == EscalationOutcome.ANSWERED

    def test_records_escalated_at_timestamp(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="answered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.escalated_at is not None
        assert updated.escalated_at.tzinfo is not None


class TestEscalateUnanswered:
    """Voice call is unanswered — should still record outcome, no further calls."""

    def test_records_unanswered_outcome(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="unanswered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.escalation_outcome == EscalationOutcome.UNANSWERED
        assert updated.status == NotificationStatus.ESCALATED

    def test_places_only_one_call_when_unanswered(self):
        event = _make_event()
        notif = _make_notification()
        store, notifier = _make_ports(event, notif, call_outcome="unanswered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "notif-1")

        assert notifier.place_call.call_count == 1


class TestEscalateEdgeCases:
    """Edge cases: missing event or notification."""

    def test_does_nothing_when_event_not_found(self):
        store, notifier = _make_ports(event=None, notification=None)
        uc = EscalateUseCase(store, notifier)

        uc.execute("missing-evt", "notif-1")

        notifier.place_call.assert_not_called()
        store.update_notification.assert_not_called()

    def test_does_not_update_when_notification_not_found(self):
        event = _make_event()
        store, notifier = _make_ports(event=event, notification=None, call_outcome="answered")
        uc = EscalateUseCase(store, notifier)

        uc.execute("evt-1", "missing-notif")

        notifier.place_call.assert_called_once()
        store.update_notification.assert_not_called()
