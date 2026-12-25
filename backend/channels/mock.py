from .base import Message


class Mock:
    name = "mock"

    def send(self, message: Message) -> str:
        return "mock-" + message.id
