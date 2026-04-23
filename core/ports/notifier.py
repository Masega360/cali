from abc import ABC, abstractmethod


class NotifierPort(ABC):
    @abstractmethod
    def send_message(self, phone_number: str, text: str) -> None: ...

    @abstractmethod
    def place_call(self, phone_number: str, message: str) -> str:
        """Place a voice call; return outcome: 'answered' | 'unanswered'."""
