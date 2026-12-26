"""Build the New Year greeting and its separate emoji message."""

from config import MAIN_CHAT_ID
from scheduler_state import ScheduledMessage


def greeting_messages(mentions: list[str]) -> tuple[ScheduledMessage, ...]:
    """Return the greeting and emoji in send order."""
    if not mentions:
        return ()

    message = f"С НОВЫМ ГОДОМ, {', '.join(mentions)}!"
    return (
        ScheduledMessage(MAIN_CHAT_ID, message, "HTML"),
        ScheduledMessage(MAIN_CHAT_ID, "\U0001F389"),
    )
