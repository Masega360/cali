"""Unit tests for BedrockAdapter — Requirements 2.1, 2.2, 2.3, 2.4."""
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from adapters.bedrock.adapter import BedrockAdapter
from core.domain.models import Event, ParseError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PHONE = "+15550001234"
USER_TZ = "America/New_York"
NOW = datetime(2025, 7, 14, 12, 0, 0, tzinfo=timezone.utc)  # Monday 14 July 2025 12:00 UTC


def _make_adapter(claude_response: str) -> BedrockAdapter:
    """Return a BedrockAdapter whose boto3 client is mocked to return *claude_response*."""
    mock_client = MagicMock()
    mock_client.converse.return_value = {
        "output": {
            "message": {
                "content": [{"text": claude_response}]
            }
        }
    }
    return BedrockAdapter(phone_number=PHONE, client=mock_client)


# ---------------------------------------------------------------------------
# parse — complete event
# ---------------------------------------------------------------------------

class TestParseCompleteEvent:
    def test_returns_event_with_correct_fields(self):
        """Validates Requirement 2.1 — parser extracts title and scheduled_at."""
        response = json.dumps({
            "title": "Team meeting",
            "scheduled_at": "2025-07-15T14:00:00Z",
        })
        adapter = _make_adapter(response)

        result = adapter.parse("Team meeting tomorrow at 10am", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, Event)
        assert result.title == "Team meeting"
        assert result.scheduled_at == datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc)
        assert result.phone_number == PHONE

    def test_event_has_unique_id_and_created_at(self):
        """Each parsed event gets a unique event_id and a created_at timestamp."""
        response = json.dumps({
            "title": "Dentist",
            "scheduled_at": "2025-07-20T09:00:00Z",
        })
        adapter = _make_adapter(response)

        result = adapter.parse("Dentist next Sunday at 9am", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, Event)
        assert result.event_id  # non-empty
        assert result.created_at is not None

    def test_prompt_includes_now_and_timezone(self):
        """Validates Requirement 2.2 — the prompt sent to Claude contains now and user_tz."""
        response = json.dumps({"title": "Lunch", "scheduled_at": "2025-07-15T17:00:00Z"})
        mock_client = MagicMock()
        mock_client.converse.return_value = {
            "output": {"message": {"content": [{"text": response}]}}
        }
        adapter = BedrockAdapter(phone_number=PHONE, client=mock_client)

        adapter.parse("Lunch tomorrow", now=NOW, user_tz=USER_TZ)

        call_kwargs = mock_client.converse.call_args
        messages = call_kwargs.kwargs.get("messages") or call_kwargs.args[0]
        # Grab the user message text from the converse call
        user_text = call_kwargs.kwargs["messages"][0]["content"][0]["text"]
        assert NOW.isoformat() in user_text
        assert USER_TZ in user_text


# ---------------------------------------------------------------------------
# parse — relative date
# ---------------------------------------------------------------------------

class TestParseRelativeDate:
    def test_relative_date_resolved_by_claude(self):
        """Validates Requirement 2.2 — relative dates are resolved to absolute ISO datetimes."""
        # Claude resolves "tomorrow" given the now/tz context we pass
        response = json.dumps({
            "title": "Doctor appointment",
            "scheduled_at": "2025-07-15T15:00:00Z",
        })
        adapter = _make_adapter(response)

        result = adapter.parse("Doctor appointment tomorrow at 11am", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, Event)
        assert result.scheduled_at.year == 2025
        assert result.scheduled_at.month == 7
        assert result.scheduled_at.day == 15


# ---------------------------------------------------------------------------
# parse — missing date/time
# ---------------------------------------------------------------------------

class TestParseMissingFields:
    def test_missing_date_and_time_returns_parse_error(self):
        """Validates Requirement 2.3 — missing date/time yields ParseError with missing_fields."""
        response = json.dumps({
            "error": True,
            "missing_fields": ["date", "time"],
        })
        adapter = _make_adapter(response)

        result = adapter.parse("I have a meeting", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, ParseError)
        assert "date" in result.missing_fields or "time" in result.missing_fields
        assert result.raw_text == "I have a meeting"

    def test_missing_only_time_returns_parse_error(self):
        """Validates Requirement 2.3 — missing time only is captured in missing_fields."""
        response = json.dumps({
            "error": True,
            "missing_fields": ["time"],
        })
        adapter = _make_adapter(response)

        result = adapter.parse("Meeting on Monday", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, ParseError)
        assert result.missing_fields == ["time"]

    def test_unparseable_claude_response_returns_parse_error(self):
        """Validates Requirement 2.3 — non-JSON response from Claude yields ParseError."""
        adapter = _make_adapter("Sorry, I could not understand that.")

        result = adapter.parse("???", now=NOW, user_tz=USER_TZ)

        assert isinstance(result, ParseError)


# ---------------------------------------------------------------------------
# format_event (Pretty_Printer)
# ---------------------------------------------------------------------------

class TestFormatEvent:
    def _make_event(self, title: str, scheduled_at: datetime, tz: str = "America/New_York") -> Event:
        return Event(
            event_id="evt-1",
            phone_number=PHONE,
            title=title,
            scheduled_at=scheduled_at,
            timezone=tz,
            created_at=NOW,
        )

    def test_format_produces_human_readable_string(self):
        """Validates Requirement 2.4 — format_event returns a readable summary."""
        # 2025-07-15 14:00 UTC = 2025-07-15 10:00 AM EDT (America/New_York, UTC-4 in summer)
        event = self._make_event(
            title="Team meeting",
            scheduled_at=datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc),
            tz="America/New_York",
        )
        adapter = _make_adapter("{}")  # client not used for format_event

        result = adapter.format_event(event)

        assert "Team meeting" in result
        assert "Tuesday" in result
        assert "15" in result
        assert "July" in result
        assert "10:00 AM" in result

    def test_format_matches_expected_pattern(self):
        """Validates Requirement 2.4 — output matches '<title> on <Day> <D> <Month> at <H:MM AM/PM>'."""
        event = self._make_event(
            title="Dentist",
            scheduled_at=datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc),
            tz="America/New_York",
        )
        adapter = _make_adapter("{}")

        result = adapter.format_event(event)

        assert result == "Dentist on Tuesday 15 July at 10:00 AM"

    def test_format_uses_event_timezone(self):
        """Validates Requirement 2.4 — time is rendered in the event's stored timezone."""
        # 14:00 UTC = 15:00 in Europe/Paris (UTC+1 in winter, but July is UTC+2 → 16:00)
        event = self._make_event(
            title="Call",
            scheduled_at=datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc),
            tz="Europe/Paris",
        )
        adapter = _make_adapter("{}")

        result = adapter.format_event(event)

        # 14:00 UTC in Europe/Paris (CEST, UTC+2) = 16:00
        assert "4:00 PM" in result
