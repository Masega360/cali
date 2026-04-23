"""BedrockAdapter — AIParserPort implementation using AWS Bedrock (Claude).

Requirements: 2.1, 2.2, 2.3, 2.4
"""
import json
import uuid
from datetime import datetime, timezone

import boto3

from core.domain.models import Event, ParseError
from core.ports.ai_parser import AIParserPort

_MODEL_ID = "anthropic.claude-3-5-sonnet-20241022-v2:0"

_SYSTEM_PROMPT = """\
You are a calendar assistant. Extract event information from the user's message.

Respond ONLY with a JSON object — no prose, no markdown fences.

If you can extract a complete event, respond with:
{
  "title": "<event title>",
  "scheduled_at": "<ISO 8601 datetime in UTC, e.g. 2025-07-15T14:00:00Z>"
}

If the message is missing the date or time, respond with:
{
  "error": true,
  "missing_fields": ["date", "time"]   // include only the fields that are missing
}

Rules:
- Resolve relative dates (e.g. "tomorrow", "next Monday") using the current datetime and timezone provided.
- Always output scheduled_at in UTC.
- The title should be a short, human-readable description of the event.
- Only include "date" and/or "time" in missing_fields.
"""


class BedrockAdapter(AIParserPort):
    """Invokes Claude via AWS Bedrock to parse natural language into Events."""

    def __init__(
        self,
        phone_number: str,
        model_id: str = _MODEL_ID,
        region_name: str = "us-east-1",
        client=None,
    ) -> None:
        """
        Args:
            phone_number: The user's phone number (used when constructing Event objects).
            model_id: Bedrock model ID to invoke.
            region_name: AWS region for the Bedrock runtime client.
            client: Optional pre-built boto3 bedrock-runtime client (for testing).
        """
        self._phone_number = phone_number
        self._model_id = model_id
        self._client = client or boto3.client("bedrock-runtime", region_name=region_name)

    # ------------------------------------------------------------------
    # AIParserPort
    # ------------------------------------------------------------------

    def classify_intent(self, text: str) -> str:
        """Classify the intent of a message: 'new_event', 'acknowledgement', or 'delete'.

        Uses Claude to determine whether the user is creating an event,
        acknowledging a reminder, or requesting a deletion.
        """
        _INTENT_SYSTEM = (
            "You are a message classifier. Classify the user's message into exactly one of:\n"
            "- new_event: the user wants to create or schedule a calendar event\n"
            "- acknowledgement: the user is confirming, acknowledging, or replying 'ok'/'yes'/'got it' to a reminder\n"
            "- delete: the user wants to cancel or delete an event\n\n"
            "Respond with ONLY the intent label, nothing else."
        )
        response = self._client.converse(
            modelId=self._model_id,
            system=[{"text": _INTENT_SYSTEM}],
            messages=[{"role": "user", "content": [{"text": text}]}],
            inferenceConfig={"maxTokens": 16, "temperature": 0},
        )
        intent = response["output"]["message"]["content"][0]["text"].strip().lower()
        if intent in ("new_event", "acknowledgement", "delete"):
            return intent
        return "new_event"

    def parse(self, text: str, now: datetime, user_tz: str) -> Event | ParseError:
        """Extract a structured Event from natural language text.

        Invokes Claude with the message text, current ISO datetime, and user
        timezone. Parses the JSON response into an Event or ParseError.
        """
        user_message = (
            f"Current datetime (ISO 8601, UTC): {now.isoformat()}\n"
            f"User timezone: {user_tz}\n\n"
            f"Message: {text}"
        )

        response_text = self._invoke_claude(user_message)
        return self._parse_response(response_text, text)

    def format_event(self, event: Event) -> str:
        """Format a structured Event into a human-readable string (Pretty_Printer).

        Example output: "Meeting on Tuesday 15 July at 10:00 AM"
        The datetime is rendered in the event's stored timezone.
        """
        import zoneinfo

        try:
            tz = zoneinfo.ZoneInfo(event.timezone)
            local_dt = event.scheduled_at.astimezone(tz)
        except Exception:
            local_dt = event.scheduled_at

        day_name = local_dt.strftime("%A")       # e.g. "Tuesday"
        day_num = str(local_dt.day)              # e.g. "15"  (no leading zero)
        month_name = local_dt.strftime("%B")     # e.g. "July"
        # %I gives zero-padded 12-hour hour; strip leading zero manually
        hour = local_dt.strftime("%I").lstrip("0") or "12"
        minute = local_dt.strftime("%M")
        ampm = local_dt.strftime("%p")
        time_str = f"{hour}:{minute} {ampm}"

        return f"{event.title} on {day_name} {day_num} {month_name} at {time_str}"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _invoke_claude(self, user_message: str) -> str:
        """Call Bedrock converse API and return the assistant's text response."""
        response = self._client.converse(
            modelId=self._model_id,
            system=[{"text": _SYSTEM_PROMPT}],
            messages=[
                {
                    "role": "user",
                    "content": [{"text": user_message}],
                }
            ],
            inferenceConfig={"maxTokens": 256, "temperature": 0},
        )
        return response["output"]["message"]["content"][0]["text"]

    def _parse_response(self, response_text: str, raw_text: str) -> Event | ParseError:
        """Parse Claude's JSON response into an Event or ParseError."""
        try:
            data = json.loads(response_text.strip())
        except json.JSONDecodeError:
            # Treat unparseable response as missing both fields
            return ParseError(missing_fields=["date", "time"], raw_text=raw_text)

        if data.get("error"):
            missing = data.get("missing_fields", ["date", "time"])
            return ParseError(missing_fields=missing, raw_text=raw_text)

        title = data.get("title")
        scheduled_at_str = data.get("scheduled_at")

        missing_fields = []
        if not title:
            missing_fields.append("title")
        if not scheduled_at_str:
            missing_fields.append("date")

        if missing_fields:
            return ParseError(missing_fields=missing_fields, raw_text=raw_text)

        try:
            scheduled_at = datetime.fromisoformat(
                scheduled_at_str.replace("Z", "+00:00")
            )
        except ValueError:
            return ParseError(missing_fields=["date"], raw_text=raw_text)

        return Event(
            event_id=str(uuid.uuid4()),
            phone_number=self._phone_number,
            title=title,
            scheduled_at=scheduled_at,
            timezone="UTC",  # stored timezone; caller may override after parsing
            created_at=datetime.now(timezone.utc),
        )
