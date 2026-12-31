"""Build the New Year greeting and its separate emoji message."""

from config import MAIN_CHAT_ID
from scheduler_state import ScheduledMessage


def greeting_messages(mentions: list[str]) -> tuple[ScheduledMessage, ...]:
    """Return the greeting and emoji in send order."""
    recipients = f", {', '.join(mentions)}" if mentions else ""
    message = f"С НОВЫМ ГОДОМ{recipients}!"
    return (
        ScheduledMessage(MAIN_CHAT_ID, message, "HTML"),
        ScheduledMessage(MAIN_CHAT_ID, "\U0001f389"),
    )
