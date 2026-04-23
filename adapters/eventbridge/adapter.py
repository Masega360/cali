"""EventBridge Scheduler adapter implementing SchedulerPort.

Schedule naming convention:
  "{event_id}--{trigger_id}"

This allows list_triggers(event_id) to filter schedules by the event_id prefix
using the EventBridge Scheduler ListSchedules API with a NamePrefix filter.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import boto3

from core.ports.scheduler import SchedulerPort

# Characters allowed in EventBridge Scheduler schedule names: [a-zA-Z0-9_-]
_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]")
_SEPARATOR = "--"


def _sanitise(value: str) -> str:
    """Replace characters not allowed in EventBridge schedule names with '-'."""
    return _SAFE_RE.sub("-", value)


def _schedule_name(trigger_id: str) -> str:
    """Return the EventBridge schedule name for a given trigger_id.

    trigger_id is expected to already be in the form "{event_id}--{suffix}"
    (set by the caller), so we just sanitise it.
    """
    return _sanitise(trigger_id)


def _at_expression(at: datetime) -> str:
    """Convert a datetime to an EventBridge at() schedule expression (UTC)."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    # EventBridge expects: at(yyyy-mm-ddThh:mm:ss)  — no timezone suffix
    return f"at({at.strftime('%Y-%m-%dT%H:%M:%S')})"


class EventBridgeAdapter(SchedulerPort):
    """Concrete SchedulerPort backed by Amazon EventBridge Scheduler."""

    def __init__(
        self,
        lambda_arn: str,
        role_arn: str,
        scheduler_client: Any | None = None,
    ) -> None:
        """
        Args:
            lambda_arn:       ARN of the notification Lambda to invoke.
            role_arn:         IAM role ARN that EventBridge Scheduler assumes
                              to invoke the Lambda.
            scheduler_client: Optional pre-built boto3 scheduler client
                              (useful for testing / dependency injection).
        """
        self._lambda_arn = lambda_arn
        self._role_arn = role_arn
        self._scheduler = scheduler_client or boto3.client("scheduler")

    # ------------------------------------------------------------------
    # SchedulerPort interface
    # ------------------------------------------------------------------

    def schedule(self, trigger_id: str, at: datetime, payload: dict) -> str:
        """Create a one-time EventBridge Scheduler schedule.

        Args:
            trigger_id: Unique identifier for this trigger.  Should be in the
                        form "{event_id}--{suffix}" so that list_triggers can
                        filter by event_id prefix.
            at:         UTC datetime at which the schedule fires.
            payload:    JSON-serialisable dict passed as the Lambda input.

        Returns:
            The schedule ARN returned by EventBridge Scheduler.
        """
        name = _schedule_name(trigger_id)
        self._scheduler.create_schedule(
            Name=name,
            ScheduleExpression=_at_expression(at),
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            Target={
                "Arn": self._lambda_arn,
                "RoleArn": self._role_arn,
                "Input": json.dumps(payload),
            },
            ActionAfterCompletion="DELETE",
        )
        # Retrieve the ARN from a describe call so we always return the real ARN.
        response = self._scheduler.get_schedule(Name=name)
        return response["Arn"]

    def cancel(self, trigger_id: str) -> None:
        """Delete the EventBridge schedule associated with *trigger_id*.

        Silently ignores the case where the schedule does not exist.
        """
        name = _schedule_name(trigger_id)
        try:
            self._scheduler.delete_schedule(Name=name)
        except self._scheduler.exceptions.ResourceNotFoundException:
            pass

    def list_triggers(self, event_id: str) -> list[str]:
        """Return all schedule names whose name starts with the event_id prefix.

        Uses the EventBridge Scheduler ListSchedules API with a NamePrefix
        filter derived from the sanitised event_id.
        """
        prefix = _sanitise(event_id) + _SEPARATOR
        schedule_names: list[str] = []
        paginator_kwargs: dict[str, Any] = {"NamePrefix": prefix}

        while True:
            response = self._scheduler.list_schedules(**paginator_kwargs)
            for item in response.get("Schedules", []):
                schedule_names.append(item["Name"])
            next_token = response.get("NextToken")
            if not next_token:
                break
            paginator_kwargs["NextToken"] = next_token

        return schedule_names
