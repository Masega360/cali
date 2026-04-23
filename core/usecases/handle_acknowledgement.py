"""HandleAcknowledgementUseCase — marks a pending notification as acknowledged."""
from __future__ import annotations

from datetime import datetime, timezone

from core.domain.models import NotificationStatus
from core.ports.event_store import EventStorePort
from core.ports.notifier import NotifierPort
from core.ports.scheduler import SchedulerPort

_ACK_MESSAGE = "Got it! I'll stop reminding you about this event."


class HandleAcknowledgementUseCase:
    """Acknowledges a pending notification and cancels all related scheduler triggers."""

    def __init__(
        self,
        event_store: EventStorePort,
        scheduler: SchedulerPort,
        notifier: NotifierPort,
    ) -> None:
        self._store = event_store
        self._scheduler = scheduler
        self._notifier = notifier

    def execute(self, phone_number: str) -> None:
        """Process an acknowledgement from the given phone number.

        Steps:
        1. Look up the pending notification for the user.
        2. Record acknowledged_at and set status to ACKNOWLEDGED.
        3. Cancel all scheduler triggers for the event.
        4. Send a confirmation message to the user.

        If no pending notification exists, do nothing.
        """
        # Step 1: find pending notification
        notification = self._store.get_pending_notification_for_user(phone_number)
        if notification is None:
            return

        # Step 2: mark as acknowledged
        notification.acknowledged_at = datetime.now(tz=timezone.utc)
        notification.status = NotificationStatus.ACKNOWLEDGED
        self._store.update_notification(notification)

        # Step 3: cancel all scheduler triggers for this event
        triggers = self._scheduler.list_triggers(notification.event_id)
        for trigger_id in triggers:
            self._scheduler.cancel(trigger_id)

        # Step 4: confirm to user
        self._notifier.send_message(phone_number, _ACK_MESSAGE)
