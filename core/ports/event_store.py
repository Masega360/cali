from abc import ABC, abstractmethod
from core.domain.models import Event, Notification


class EventStorePort(ABC):
    @abstractmethod
    def create_event(self, event: Event) -> Event: ...

    @abstractmethod
    def get_event(self, event_id: str) -> Event | None: ...

    @abstractmethod
    def list_events(self, phone_number: str) -> list[Event]: ...

    @abstractmethod
    def delete_event(self, event_id: str) -> None: ...

    @abstractmethod
    def create_notification(self, notification: Notification) -> Notification: ...

    @abstractmethod
    def get_notification(self, notification_id: str) -> Notification | None: ...

    @abstractmethod
    def update_notification(self, notification: Notification) -> Notification: ...

    @abstractmethod
    def get_pending_notification_for_user(self, phone_number: str) -> Notification | None: ...
