"""ReceiveMessageUseCase — routes inbound WhatsApp messages to the right handler."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from core.domain.models import ParseError
from core.ports.ai_parser import AIParserPort
from core.ports.event_store import EventStorePort
from core.ports.message_receiver import MessageReceiverPort
from core.ports.notifier import NotifierPort
from core.ports.scheduler import SchedulerPort

if TYPE_CHECKING:
    from core.usecases.handle_acknowledgement import HandleAcknowledgementUseCase
    from core.usecases.delete_event import DeleteEventUseCase

# Scheduler constraints
_MIN_LEAD_SECONDS = 60          # 1 minute
_MAX_LEAD_SECONDS = 30 * 24 * 3600  # 30 days
_DEFAULT_OFFSET_MINUTES = 30


class ReceiveMessageUseCase:
    """Orchestrates inbound message handling: parse → classify → act."""

    def __init__(
        self,
        message_receiver: MessageReceiverPort,
        ai_parser: AIParserPort,
        event_store: EventStorePort,
        scheduler: SchedulerPort,
        notifier: NotifierPort,
        handle_acknowledgement_use_case: "HandleAcknowledgementUseCase | None" = None,
        delete_event_use_case: "DeleteEventUseCase | None" = None,
        notification_offset_minutes: int = _DEFAULT_OFFSET_MINUTES,
    ) -> None:
        self._receiver = message_receiver
        self._parser = ai_parser
        self._store = event_store
        self._scheduler = scheduler
        self._notifier = notifier
        self._ack_uc = handle_acknowledgement_use_case
        self._delete_uc = delete_event_use_case
        self._offset_minutes = notification_offset_minutes

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def execute(self, raw_payload: dict) -> None:
        """Process a raw inbound webhook payload end-to-end."""
        # Step 1: parse inbound message
        message = self._receiver.parse_inbound(raw_payload)

        # Step 2: classify intent
        intent = self._parser.classify_intent(message.text)

        if intent == "acknowledgement":
            # Step 4: delegate to HandleAcknowledgementUseCase
            if self._ack_uc is not None:
                self._ack_uc.execute(message.phone_number)
            return

        if intent == "delete":
            # Step 5: delegate to DeleteEventUseCase
            if self._delete_uc is not None:
                self._delete_uc.execute(message.phone_number, message.text)
            return

        # Step 3: new_event intent
        self._handle_new_event(message)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _handle_new_event(self, message) -> None:
        now = datetime.now(tz=timezone.utc)
        user_tz = "UTC"

        # Step 3a: parse natural language into Event
        result = self._parser.parse(message.text, now, user_tz)

        if isinstance(result, ParseError):
            # Step 3b: inform user about missing fields
            missing = ", ".join(result.missing_fields) if result.missing_fields else "date/time"
            self._notifier.send_message(
                message.phone_number,
                f"I couldn't create your event — I'm missing: {missing}. "
                "Could you provide more details?",
            )
            return

        event = result

        # Step 3a: persist event
        try:
            saved_event = self._store.create_event(event)
        except Exception:
            # Step 3c: store failure — notify user, do NOT schedule
            self._notifier.send_message(
                message.phone_number,
                "Sorry, I couldn't save your event due to a storage error. Please try again.",
            )
            return

        # Step 3a: schedule notification
        trigger_id = f"{saved_event.event_id}--notification"
        notify_at = self._compute_notify_time(saved_event.scheduled_at, now)
        self._scheduler.schedule(
            trigger_id=trigger_id,
            at=notify_at,
            payload={
                "type": "NOTIFICATION",
                "event_id": saved_event.event_id,
                "notification_id": trigger_id,
                "retry_count": 0,
            },
        )

        # Step 3a: send confirmation
        summary = self._parser.format_event(saved_event)
        self._notifier.send_message(
            message.phone_number,
            f"Got it! I've saved your event: {summary}",
        )

    def _compute_notify_time(self, scheduled_at: datetime, now: datetime) -> datetime:
        """Return the notification fire time, clamped to [now+1min, now+30days]."""
        offset = timedelta(minutes=self._offset_minutes)
        desired = scheduled_at - offset

        min_time = now + timedelta(seconds=_MIN_LEAD_SECONDS)
        max_time = now + timedelta(seconds=_MAX_LEAD_SECONDS)

        if desired < min_time:
            return min_time
        if desired > max_time:
            return max_time
        return desired
