"""Outbound message contract and provider-independent validation."""
from dataclasses import dataclass
import re
from typing import Protocol


@dataclass(frozen=True)
class Message:
    id: str
    channel: str
    recipient: str
    subject: str
    body: str


class Channel(Protocol):
    name: str

    def send(self, message: Message) -> str:
        """Return the provider's message identifier after acceptance."""


def destination(channel: str, address: str) -> str:
    address = address.strip()
    if channel == "Email":
        if not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+", address):
            raise ValueError("A valid email address is required.")
        return address
    number = re.sub(r"[\s().-]", "", address)
    if number.startswith("00"):
        number = "+" + number[2:]
    if re.fullmatch(r"03\d{9}", number):
        number = "+92" + number[1:]
    if re.fullmatch(r"923\d{9}", number):
        number = "+" + number
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        raise ValueError("Enter a phone number with its country code.")
    return number
