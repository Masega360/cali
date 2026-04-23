"""Unit tests for HandleAcknowledgementUseCase.

Validates: Requirements 5.1, 5.2, 5.3, 5.4
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, call

import pytest

from core.domain.models import Notification, NotificationStatus
from core.usecases.handle_acknowledgement import HandleAcknowledgementUseCase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PHONE = "+1234567890"
EVENT_ID = "evt-42"
NOTIF_ID = "notif-1"


def _make_notification(status: NotificationStatus = NotificationStatus.PENDING) -> Notification:
    return Notification(
        notification_id=NOTIF_ID,
        event_id=EVENT_ID,
        phone_number=PHONE,
        status=status,
    )


def _build_uc(
    *,
    pending: Notification | None = None,
    triggers: list[str] | None = None,
):
    event_store = MagicMock()
    scheduler = MagicMock()
    notifier = MagicMock()

    event_store.get_pending_notification_for_user.return_value = pending
    scheduler.list_triggers.return_value = triggers or []

    uc = HandleAcknowledgementUseCase(
        event_store=event_store,
        scheduler=scheduler,
        notifier=notifier,
    )
    return uc, event_store, scheduler, notifier


# ---------------------------------------------------------------------------
# Happy path (Requirements 5.1 – 5.4)
# ---------------------------------------------------------------------------

class TestHappyPath:
    def test_looks_up_pending_notification_by_phone(self):
        """Req 5.1 — retrieves the pending notification for the user."""
        uc, store, _, _ = _build_uc(pending=_make_notification())
        uc.execute(PHONE)
        store.get_pending_notification_for_user.assert_called_once_with(PHONE)

    def test_sets_status_to_acknowledged(self):
        """Req 5.2 — notification status is updated to ACKNOWLEDGED."""
        notif = _make_notification()
        uc, store, _, _ = _build_uc(pending=notif)
        uc.execute(PHONE)
        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.status == NotificationStatus.ACKNOWLEDGED

    def test_records_acknowledged_at_timestamp(self):
        """Req 5.2 — acknowledged_at is set to a UTC datetime."""
        notif = _make_notification()
        uc, store, _, _ = _build_uc(pending=notif)
        before = datetime.now(tz=timezone.utc)
        uc.execute(PHONE)
        after = datetime.now(tz=timezone.utc)
        updated: Notification = store.update_notification.call_args[0][0]
        assert updated.acknowledged_at is not None
        assert before <= updated.acknowledged_at <= after

    def test_calls_update_notification(self):
        """Req 5.2 — update_notification is called exactly once."""
        notif = _make_notification()
        uc, store, _, _ = _build_uc(pending=notif)
        uc.execute(PHONE)
        store.update_notification.assert_called_once()

    def test_lists_triggers_for_event(self):
        """Req 5.3 — list_triggers is called with the event_id."""
        notif = _make_notification()
        uc, _, scheduler, _ = _build_uc(pending=notif, triggers=["t1"])
        uc.execute(PHONE)
        scheduler.list_triggers.assert_called_once_with(EVENT_ID)

    def test_cancels_all_triggers(self):
        """Req 5.3 — every trigger returned is cancelled."""
        notif = _make_notification()
        triggers = ["trigger-a", "trigger-b", "trigger-c"]
        uc, _, scheduler, _ = _build_uc(pending=notif, triggers=triggers)
        uc.execute(PHONE)
        assert scheduler.cancel.call_count == len(triggers)
        scheduler.cancel.assert_has_calls([call(t) for t in triggers], any_order=True)

    def test_sends_confirmation_message(self):
        """Req 5.4 — confirmation message is sent to the user."""
        notif = _make_notification()
        uc, _, _, notifier = _build_uc(pending=notif)
        uc.execute(PHONE)
        notifier.send_message.assert_called_once()
        phone, text = notifier.send_message.call_args[0]
        assert phone == PHONE
        assert "stop reminding" in text.lower() or "got it" in text.lower()

    def test_no_triggers_still_sends_message(self):
        """Req 5.4 — confirmation is sent even when there are no triggers to cancel."""
        notif = _make_notification()
        uc, _, scheduler, notifier = _build_uc(pending=notif, triggers=[])
        uc.execute(PHONE)
        scheduler.cancel.assert_not_called()
        notifier.send_message.assert_called_once()


# ---------------------------------------------------------------------------
# Edge case: no pending notification
# ---------------------------------------------------------------------------

class TestNoPendingNotification:
    def test_does_nothing_when_no_pending_notification(self):
        """If no pending notification exists, no side effects occur."""
        uc, store, scheduler, notifier = _build_uc(pending=None)
        uc.execute(PHONE)
        store.update_notification.assert_not_called()
        scheduler.list_triggers.assert_not_called()
        scheduler.cancel.assert_not_called()
        notifier.send_message.assert_not_called()
