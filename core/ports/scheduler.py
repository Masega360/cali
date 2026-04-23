from abc import ABC, abstractmethod
from datetime import datetime


class SchedulerPort(ABC):
    @abstractmethod
    def schedule(self, trigger_id: str, at: datetime, payload: dict) -> str: ...

    @abstractmethod
    def cancel(self, trigger_id: str) -> None: ...

    @abstractmethod
    def list_triggers(self, event_id: str) -> list[str]: ...
