"""Unit tests for DeleteEventUseCase.

Validates: Requirements 4.5
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, call

import pytest

from core.domain.models import Event
from core.usecases.delete_event import DeleteEventUseCase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PHONE = "+1234567890"
EVENT_ID = "evt-99"


def _make_event(event_id: str = EVENT_ID, scheduled_offset: int = 0) -> Event:
    return Event(
        event_id=event_id,
        phone_number=PHONE,
        title="Test Event",
        scheduled_at=datetime(2025, 8, 1, 10, 0, tzinfo=timezone.utc),
        timezone="UTC",
        created_at=datetime(2025, 7, 1, tzinfo=timezone.utc),
    )


def _build_uc(
    *,
    events: list[Event] | None = None,
    triggers: list[str] | None = None,
):
    event_store = MagicMock()
    scheduler = MagicMock()

    event_store.list_events.return_value = events if events is not None else []
    scheduler.list_triggers.return_value = triggers or []

    uc = DeleteEventUseCase(event_store=event_store, scheduler=scheduler)
    return uc, event_store, scheduler


# ---------------------------------------------------------------------------
# Happy path (Requirement 4.5)
# ---------------------------------------------------------------------------

class TestDeleteEvent:
    def test_lists_events_for_user(self):
        """list_events is called with the user's phone number."""
        uc, store, _ = _build_uc(events=[_make_event()])
        uc.execute(PHONE, "delete my event")
        store.list_events.assert_called_once_with(PHONE)

    def test_deletes_most_recent_event(self):
        """delete_event is called with the last event's id (most recent in ascending order)."""
        events = [
            _make_event("evt-1"),
            _make_event("evt-2"),
            _make_event("evt-3"),
        ]
        uc, store, _ = _build_uc(events=events)
        uc.execute(PHONE, "delete")
        store.delete_event.assert_called_once_with("evt-3")

    def test_lists_triggers_for_deleted_event(self):
        """list_triggers is called with the deleted event's id."""
        event = _make_event()
        uc, _, scheduler = _build_uc(events=[event], triggers=["t1"])
        uc.execute(PHONE, "delete")
        scheduler.list_triggers.assert_called_once_with(EVENT_ID)

    def test_cancels_all_triggers(self):
        """Every trigger returned by list_triggers is cancelled. (Req 4.5)"""
        event = _make_event()
        triggers = ["trigger-a", "trigger-b", "trigger-c"]
        uc, _, scheduler = _build_uc(events=[event], triggers=triggers)
        uc.execute(PHONE, "delete")
        assert scheduler.cancel.call_count == len(triggers)
        scheduler.cancel.assert_has_calls([call(t) for t in triggers], any_order=True)

    def test_no_triggers_still_deletes_event(self):
        """delete_event is called even when there are no triggers to cancel."""
        event = _make_event()
        uc, store, scheduler = _build_uc(events=[event], triggers=[])
        uc.execute(PHONE, "delete")
        store.delete_event.assert_called_once_with(EVENT_ID)
        scheduler.cancel.assert_not_called()

    def test_delete_before_cancel(self):
        """delete_event is called before any cancel calls."""
        event = _make_event()
        call_order = []
        event_store = MagicMock()
        scheduler = MagicMock()
        event_store.list_events.return_value = [event]
        scheduler.list_triggers.return_value = ["t1"]
        event_store.delete_event.side_effect = lambda _: call_order.append("delete")
        scheduler.cancel.side_effect = lambda _: call_order.append("cancel")

        uc = DeleteEventUseCase(event_store=event_store, scheduler=scheduler)
        uc.execute(PHONE, "delete")

        assert call_order[0] == "delete"
        assert "cancel" in call_order


# ---------------------------------------------------------------------------
# Edge case: no events
# ---------------------------------------------------------------------------

class TestNoEvents:
    def test_does_nothing_when_no_events(self):
        """If the user has no events, no delete or cancel calls are made."""
        uc, store, scheduler = _build_uc(events=[])
        uc.execute(PHONE, "delete")
        store.delete_event.assert_not_called()
        scheduler.list_triggers.assert_not_called()
        scheduler.cancel.assert_not_called()
