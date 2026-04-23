"""Unit tests for EventBridgeAdapter — implements SchedulerPort."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, call

import pytest

from adapters.eventbridge.adapter import EventBridgeAdapter, _at_expression, _sanitise


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

LAMBDA_ARN = "arn:aws:lambda:us-east-1:123456789012:function:cali-notify"
ROLE_ARN = "arn:aws:iam::123456789012:role/cali-scheduler-role"
EVENT_ID = "evt-abc123"
TRIGGER_ID = f"{EVENT_ID}--notif-1"
AT = datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc)
PAYLOAD = {"event_id": EVENT_ID, "phone": "+15550001234"}


def _make_adapter() -> tuple[EventBridgeAdapter, MagicMock]:
    mock_client = MagicMock()
    # Default get_schedule response
    mock_client.get_schedule.return_value = {
        "Arn": "arn:aws:scheduler:us-east-1:123456789012:schedule/default/evt-abc123--notif-1"
    }
    adapter = EventBridgeAdapter(
        lambda_arn=LAMBDA_ARN,
        role_arn=ROLE_ARN,
        scheduler_client=mock_client,
    )
    return adapter, mock_client


# ---------------------------------------------------------------------------
# Helper function tests
# ---------------------------------------------------------------------------

class TestHelpers:
    def test_at_expression_formats_correctly(self):
        dt = datetime(2025, 7, 15, 14, 0, 0, tzinfo=timezone.utc)
        assert _at_expression(dt) == "at(2025-07-15T14:00:00)"

    def test_at_expression_naive_datetime(self):
        """Naive datetimes are treated as UTC."""
        dt = datetime(2025, 7, 15, 14, 0, 0)
        assert _at_expression(dt) == "at(2025-07-15T14:00:00)"

    def test_sanitise_replaces_invalid_chars(self):
        assert _sanitise("evt:123/foo") == "evt-123-foo"

    def test_sanitise_keeps_valid_chars(self):
        assert _sanitise("evt-abc_123") == "evt-abc_123"


# ---------------------------------------------------------------------------
# schedule()
# ---------------------------------------------------------------------------

class TestSchedule:
    def test_schedule_calls_create_schedule(self):
        """schedule() calls create_schedule with correct parameters."""
        adapter, mock_client = _make_adapter()

        adapter.schedule(TRIGGER_ID, AT, PAYLOAD)

        mock_client.create_schedule.assert_called_once()
        kwargs = mock_client.create_schedule.call_args.kwargs
        assert kwargs["Name"] == TRIGGER_ID
        assert kwargs["ScheduleExpression"] == "at(2025-07-15T14:00:00)"
        assert kwargs["ScheduleExpressionTimezone"] == "UTC"
        assert kwargs["FlexibleTimeWindow"] == {"Mode": "OFF"}

    def test_schedule_sets_lambda_target(self):
        """schedule() sets the Lambda ARN and role ARN on the target."""
        adapter, mock_client = _make_adapter()

        adapter.schedule(TRIGGER_ID, AT, PAYLOAD)

        kwargs = mock_client.create_schedule.call_args.kwargs
        target = kwargs["Target"]
        assert target["Arn"] == LAMBDA_ARN
        assert target["RoleArn"] == ROLE_ARN

    def test_schedule_serialises_payload_as_json(self):
        """schedule() passes the payload as a JSON string in Target.Input."""
        import json
        adapter, mock_client = _make_adapter()

        adapter.schedule(TRIGGER_ID, AT, PAYLOAD)

        kwargs = mock_client.create_schedule.call_args.kwargs
        assert json.loads(kwargs["Target"]["Input"]) == PAYLOAD

    def test_schedule_returns_arn(self):
        """schedule() returns the ARN from get_schedule."""
        adapter, mock_client = _make_adapter()
        expected_arn = "arn:aws:scheduler:us-east-1:123456789012:schedule/default/evt-abc123--notif-1"
        mock_client.get_schedule.return_value = {"Arn": expected_arn}

        result = adapter.schedule(TRIGGER_ID, AT, PAYLOAD)

        assert result == expected_arn

    def test_schedule_sanitises_trigger_id(self):
        """Trigger IDs with invalid characters are sanitised for the schedule name."""
        adapter, mock_client = _make_adapter()
        dirty_trigger_id = "evt:123/notif:1"

        adapter.schedule(dirty_trigger_id, AT, PAYLOAD)

        kwargs = mock_client.create_schedule.call_args.kwargs
        assert kwargs["Name"] == "evt-123-notif-1"

    def test_schedule_sets_action_after_completion_delete(self):
        """schedule() sets ActionAfterCompletion=DELETE for one-time schedules."""
        adapter, mock_client = _make_adapter()

        adapter.schedule(TRIGGER_ID, AT, PAYLOAD)

        kwargs = mock_client.create_schedule.call_args.kwargs
        assert kwargs["ActionAfterCompletion"] == "DELETE"


# ---------------------------------------------------------------------------
# cancel()
# ---------------------------------------------------------------------------

class TestCancel:
    def test_cancel_deletes_schedule(self):
        """cancel() calls delete_schedule with the correct name."""
        adapter, mock_client = _make_adapter()

        adapter.cancel(TRIGGER_ID)

        mock_client.delete_schedule.assert_called_once_with(Name=TRIGGER_ID)

    def test_cancel_ignores_not_found(self):
        """cancel() does not raise when the schedule does not exist."""
        adapter, mock_client = _make_adapter()
        not_found = mock_client.exceptions.ResourceNotFoundException
        mock_client.delete_schedule.side_effect = not_found()

        # Should not raise
        adapter.cancel("nonexistent-trigger")

    def test_cancel_sanitises_trigger_id(self):
        """cancel() sanitises the trigger_id before deleting."""
        adapter, mock_client = _make_adapter()

        adapter.cancel("evt:123/notif:1")

        mock_client.delete_schedule.assert_called_once_with(Name="evt-123-notif-1")


# ---------------------------------------------------------------------------
# list_triggers()
# ---------------------------------------------------------------------------

class TestListTriggers:
    def test_list_triggers_returns_schedule_names(self):
        """list_triggers() returns names of schedules matching the event_id prefix."""
        adapter, mock_client = _make_adapter()
        mock_client.list_schedules.return_value = {
            "Schedules": [
                {"Name": f"{EVENT_ID}--notif-1"},
                {"Name": f"{EVENT_ID}--notif-2"},
            ]
        }

        result = adapter.list_triggers(EVENT_ID)

        assert result == [f"{EVENT_ID}--notif-1", f"{EVENT_ID}--notif-2"]

    def test_list_triggers_uses_name_prefix(self):
        """list_triggers() passes the correct NamePrefix to list_schedules."""
        adapter, mock_client = _make_adapter()
        mock_client.list_schedules.return_value = {"Schedules": []}

        adapter.list_triggers(EVENT_ID)

        kwargs = mock_client.list_schedules.call_args.kwargs
        assert kwargs["NamePrefix"] == f"{EVENT_ID}--"

    def test_list_triggers_paginates(self):
        """list_triggers() follows NextToken pagination."""
        adapter, mock_client = _make_adapter()
        mock_client.list_schedules.side_effect = [
            {
                "Schedules": [{"Name": f"{EVENT_ID}--notif-1"}],
                "NextToken": "token-abc",
            },
            {
                "Schedules": [{"Name": f"{EVENT_ID}--notif-2"}],
            },
        ]

        result = adapter.list_triggers(EVENT_ID)

        assert result == [f"{EVENT_ID}--notif-1", f"{EVENT_ID}--notif-2"]
        assert mock_client.list_schedules.call_count == 2
        # Second call should include the NextToken
        second_call_kwargs = mock_client.list_schedules.call_args_list[1].kwargs
        assert second_call_kwargs["NextToken"] == "token-abc"

    def test_list_triggers_returns_empty_when_none_found(self):
        """list_triggers() returns an empty list when no schedules match."""
        adapter, mock_client = _make_adapter()
        mock_client.list_schedules.return_value = {"Schedules": []}

        result = adapter.list_triggers("unknown-event")

        assert result == []

    def test_list_triggers_sanitises_event_id(self):
        """list_triggers() sanitises the event_id before building the prefix."""
        adapter, mock_client = _make_adapter()
        mock_client.list_schedules.return_value = {"Schedules": []}

        adapter.list_triggers("evt:123/foo")

        kwargs = mock_client.list_schedules.call_args.kwargs
        assert kwargs["NamePrefix"] == "evt-123-foo--"
