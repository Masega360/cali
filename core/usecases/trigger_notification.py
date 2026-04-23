"""TriggerNotificationUseCase — fires a reminder and manages retry/escalation."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from core.domain.models import Notification, NotificationStatus
from core.ports.event_store import EventStorePort
from core.ports.notifier import NotifierPort
from core.ports.scheduler import SchedulerPort

if TYPE_CHECKING:
    from core.usecases.escalate import EscalateUseCase

_DEFAULT_MAX_RETRIES = 2
_DEFAULT_RETRY_WINDOW_MINUTES = 10


class TriggerNotificationUseCase:
    """Sends a reminder for an event and schedules retries or escalates."""

    def __init__(
        self,
        event_store: EventStorePort,
        scheduler: SchedulerPort,
        notifier: NotifierPort,
        escalate_use_case: "EscalateUseCase | None" = None,
        max_retries: int = _DEFAULT_MAX_RETRIES,
        retry_window_minutes: int = _DEFAULT_RETRY_WINDOW_MINUTES,
    ) -> None:
        self._store = event_store
        self._scheduler = scheduler
        self._notifier = notifier
        self._escalate_uc = escalate_use_case
        self._max_retries = max_retries
        self._retry_window_minutes = retry_window_minutes

    def execute(self, event_id: str, notification_id: str, retry_count: int) -> None:
        """Fire a notification for the given event.

        Steps:
        1. Load the Event from the store.
        2. Create a Notification record with status SENT.
        3. Send a reminder message to the user.
        4. If retry_count < max_retries, schedule a retry.
        5. If retry_count >= max_retries, delegate to EscalateUseCase.
        """
        # Step 1: load event
        event = self._store.get_event(event_id)
        if event is None:
            return

        now = datetime.now(tz=timezone.utc)

        # Step 2: create notification record
        new_notification_id = f"{event_id}--notif--{retry_count}"
        notification = Notification(
            notification_id=new_notification_id,
            event_id=event_id,
            phone_number=event.phone_number,
            status=NotificationStatus.SENT,
            retry_count=retry_count,
            sent_at=now,
        )
        self._store.create_notification(notification)

        # Step 3: send reminder
        scheduled_str = event.scheduled_at.strftime("%Y-%m-%d %H:%M UTC")
        text = f"Reminder: {event.title} is scheduled for {scheduled_str}."
        self._notifier.send_message(event.phone_number, text)

        # Step 4 / Step 5: retry or escalate
        if retry_count < self._max_retries:
            retry_trigger_id = f"{event_id}--retry--{retry_count + 1}"
            retry_at = now + timedelta(minutes=self._retry_window_minutes)
            self._scheduler.schedule(
                trigger_id=retry_trigger_id,
                at=retry_at,
                payload={
                    "type": "RETRY",
                    "event_id": event_id,
                    "notification_id": new_notification_id,
                    "retry_count": retry_count + 1,
                },
            )
        else:
            if self._escalate_uc is not None:
                self._escalate_uc.execute(event_id, new_notification_id)
