"""Unit tests for ReceiveMessageUseCase.

Validates: Requirements 2.3, 3.2, 3.3
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from core.domain.models import Event, InboundMessage, ParseError
from core.usecases.receive_message import ReceiveMessageUseCase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_event(event_id: str = "evt-1") -> Event:
    return Event(
        event_id=event_id,
        phone_number="+1234567890",
        title="Team meeting",
        scheduled_at=datetime(2099, 6, 15, 14, 0, tzinfo=timezone.utc),
        timezone="UTC",
        created_at=datetime(2099, 6, 1, 9, 0, tzinfo=timezone.utc),
    )


def _make_inbound(text: str = "Meeting tomorrow at 10am") -> InboundMessage:
    return InboundMessage(
        phone_number="+1234567890",
        text=text,
        timestamp=datetime(2099, 6, 1, 9, 0, tzinfo=timezone.utc),
    )


def _build_uc(
    *,
    inbound: InboundMessage | None = None,
    parse_result=None,
    intent: str = "new_event",
    store_raises: bool = False,
    ack_uc=None,
    delete_uc=None,
):
    receiver = MagicMock()
    ai_parser = MagicMock()
    event_store = MagicMock()
    scheduler = MagicMock()
    notifier = MagicMock()

    receiver.parse_inbound.return_value = inbound or _make_inbound()
    ai_parser.classify_intent.return_value = intent

    if parse_result is not None:
        ai_parser.parse.return_value = parse_result

    if store_raises:
        event_store.create_event.side_effect = Exception("DynamoDB error")
    else:
        saved = _make_event()
        event_store.create_event.return_value = saved
        ai_parser.format_event.return_value = "Team meeting on Sunday 15 June 2099 at 2:00 PM"

    uc = ReceiveMessageUseCase(
        message_receiver=receiver,
        ai_parser=ai_parser,
        event_store=event_store,
        scheduler=scheduler,
        notifier=notifier,
        handle_acknowledgement_use_case=ack_uc,
        delete_event_use_case=delete_uc,
    )
    return uc, receiver, ai_parser, event_store, scheduler, notifier


# ---------------------------------------------------------------------------
# Happy path: new event
# ---------------------------------------------------------------------------

class TestNewEventHappyPath:
    def test_parses_inbound_message(self):
        event = _make_event()
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({"raw": "payload"})
        receiver.parse_inbound.assert_called_once_with({"raw": "payload"})

    def test_classifies_intent(self):
        event = _make_event()
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({})
        ai_parser.classify_intent.assert_called_once()

    def test_calls_ai_parse(self):
        event = _make_event()
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({})
        ai_parser.parse.assert_called_once()

    def test_persists_event(self):
        event = _make_event()
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({})
        event_store.create_event.assert_called_once_with(event)

    def test_schedules_notification_with_correct_trigger_id(self):
        event = _make_event("evt-1")
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({})
        scheduler.schedule.assert_called_once()
        call = scheduler.schedule.call_args
        trigger_id = call[1].get("trigger_id") if call[1] else call[0][0]
        assert trigger_id == "evt-1--notification"

    def test_sends_confirmation_containing_event_title(self):
        event = _make_event()
        uc, receiver, ai_parser, event_store, scheduler, notifier = _build_uc(parse_result=event)
        uc.execute({})
        notifier.send_message.assert_called_once()
        phone, text = notifier.send_message.call_args[0]
        assert phone == "+1234567890"
        assert "Team meeting" in text

    def test_notification_scheduled_before_event(self):
        event = _make_event()
        uc, _, _, _, scheduler, _ = _build_uc(parse_result=event)
        uc.execute({})
        call = scheduler.schedule.call_args
        at = call[1].get("at") if call[1] else call[0][1]
        assert at < event.scheduled_at


# ---------------------------------------------------------------------------
# Parse error path (Requirement 2.3)
# ---------------------------------------------------------------------------

class TestParseErrorPath:
    def test_sends_error_hint_mentioning_missing_fields(self):
        parse_error = ParseError(missing_fields=["date", "time"], raw_text="meeting")
        uc, _, _, event_store, scheduler, notifier = _build_uc(parse_result=parse_error)
        uc.execute({})
        notifier.send_message.assert_called_once()
        phone, text = notifier.send_message.call_args[0]
        assert phone == "+1234567890"
        assert "date" in text or "time" in text

    def test_does_not_persist_on_parse_error(self):
        parse_error = ParseError(missing_fields=["time"], raw_text="meeting")
        uc, _, _, event_store, scheduler, notifier = _build_uc(parse_result=parse_error)
        uc.execute({})
        event_store.create_event.assert_not_called()

    def test_does_not_schedule_on_parse_error(self):
        parse_error = ParseError(missing_fields=["time"], raw_text="meeting")
        uc, _, _, event_store, scheduler, notifier = _build_uc(parse_result=parse_error)
        uc.execute({})
        scheduler.schedule.assert_not_called()


# ---------------------------------------------------------------------------
# Store failure path (Requirement 3.3)
# ---------------------------------------------------------------------------

class TestStoreFailurePath:
    def test_sends_failure_message_on_store_error(self):
        event = _make_event()
        uc, _, ai_parser, _, scheduler, notifier = _build_uc(
            parse_result=event, store_raises=True
        )
        ai_parser.parse.return_value = event
        uc.execute({})
        notifier.send_message.assert_called_once()

    def test_does_not_schedule_on_store_error(self):
        event = _make_event()
        uc, _, ai_parser, _, scheduler, notifier = _build_uc(
            parse_result=event, store_raises=True
        )
        ai_parser.parse.return_value = event
        uc.execute({})
        scheduler.schedule.assert_not_called()


# ---------------------------------------------------------------------------
# Intent routing
# ---------------------------------------------------------------------------

class TestIntentRouting:
    def test_routes_acknowledgement_to_ack_use_case(self):
        ack_uc = MagicMock()
        uc, _, _, _, _, _ = _build_uc(intent="acknowledgement", ack_uc=ack_uc)
        uc.execute({})
        ack_uc.execute.assert_called_once_with("+1234567890")

    def test_routes_delete_to_delete_use_case(self):
        delete_uc = MagicMock()
        uc, _, _, _, _, _ = _build_uc(intent="delete", delete_uc=delete_uc)
        uc.execute({})
        delete_uc.execute.assert_called_once()

    def test_acknowledgement_does_not_call_ai_parse(self):
        ack_uc = MagicMock()
        uc, _, ai_parser, _, _, _ = _build_uc(intent="acknowledgement", ack_uc=ack_uc)
        uc.execute({})
        ai_parser.parse.assert_not_called()
