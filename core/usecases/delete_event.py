"""DeleteEventUseCase — deletes an event and cancels all pending scheduler triggers."""
from __future__ import annotations

from core.ports.event_store import EventStorePort
from core.ports.scheduler import SchedulerPort


class DeleteEventUseCase:
    """Deletes the most recent event for a user and cancels all associated triggers."""

    def __init__(self, event_store: EventStorePort, scheduler: SchedulerPort) -> None:
        self._store = event_store
        self._scheduler = scheduler

    def execute(self, phone_number: str, text: str) -> None:
        """Delete the most recent event for the user and cancel all pending triggers.

        Args:
            phone_number: The user's phone number.
            text: The raw message text (reserved for future event-id extraction).
        """
        events = self._store.list_events(phone_number)
        if not events:
            return

        # Delete the most recently scheduled event (last in ascending order)
        event = events[-1]
        event_id = event.event_id

        # Step 1: delete the event from the store
        self._store.delete_event(event_id)

        # Step 2: cancel all pending scheduler triggers for this event
        trigger_ids = self._scheduler.list_triggers(event_id)
        for trigger_id in trigger_ids:
            self._scheduler.cancel(trigger_id)
