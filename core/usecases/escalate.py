"""EscalateUseCase — places a voice call to escalate an unacknowledged reminder."""
from __future__ import annotations

from datetime import datetime, timezone

from core.domain.models import EscalationOutcome, NotificationStatus
from core.ports.event_store import EventStorePort
from core.ports.notifier import NotifierPort


class EscalateUseCase:
    """Places a voice call for an event and records the escalation outcome."""

    def __init__(self, event_store: EventStorePort, notifier: NotifierPort) -> None:
        self._store = event_store
        self._notifier = notifier

    def execute(self, event_id: str, notification_id: str) -> None:
        """Escalate a notification by placing a voice call.

        Steps:
        1. Load the Event to get phone number and details.
        2. Place a voice call with a message including title and scheduled time.
        3. Load the Notification record.
        4. Update the notification with escalation outcome and ESCALATED status.
        """
        # Step 1: load event
        event = self._store.get_event(event_id)
        if event is None:
            return

        # Step 2: place voice call
        scheduled_str = event.scheduled_at.strftime("%Y-%m-%d %H:%M UTC")
        message = f"Escalation: {event.title} is scheduled for {scheduled_str}."
        outcome = self._notifier.place_call(event.phone_number, message)

        # Step 3: load notification
        notification = self._store.get_notification(notification_id)
        if notification is None:
            return

        # Step 4: update notification with escalation details
        now = datetime.now(tz=timezone.utc)
        notification.escalated_at = now
        notification.escalation_outcome = (
            EscalationOutcome.ANSWERED
            if outcome == "answered"
            else EscalationOutcome.UNANSWERED
        )
        notification.status = NotificationStatus.ESCALATED
        self._store.update_notification(notification)
