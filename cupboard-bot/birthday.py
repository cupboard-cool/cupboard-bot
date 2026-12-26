"""Build the messages for birthdays and gift-chat changes."""

from config import GIFT_CHAT_ID, MAIN_CHAT_ID
from scheduler_state import ScheduledMessage


def greeting_messages(
    mention: str | None, years: int
) -> tuple[ScheduledMessage, ...]:
    """Return the gift reminder, main greeting, and cake in send order."""
    gift_chat_message = (
        f"У {mention} сегодня день рождения, не забудьте отправить подарки!"
    )

    if years % 5 == 0:
        main_chat_message = (
            f"Поздравляю с днём рождения и {years}-летием, {mention}!"
        )
    else:
        main_chat_message = f"С днём рождения, {mention}! Тебе уже {years} :)"

    return (
        ScheduledMessage(GIFT_CHAT_ID, gift_chat_message, "HTML"),
        ScheduledMessage(MAIN_CHAT_ID, main_chat_message, "HTML"),
        ScheduledMessage(MAIN_CHAT_ID, "\U0001F382"),
    )


def ban_message(mention: str | None, prep_days: int, years: int) -> ScheduledMessage:
    """Return the gift-chat announcement for a completed ban."""
    message = (
        f"Через {prep_days} дня у {mention} день рождения ({years} лет), "
        "поэтому я ЗАБАНИЛ его, чтобы вы смогли в тайне подготовить подарок. "
        "Удачи! :)"
    )
    return ScheduledMessage(GIFT_CHAT_ID, message, "HTML")


def unban_message(mention: str | None) -> ScheduledMessage:
    """Return the gift-chat announcement for a completed unban."""
    message = f"{mention} отметил день рождения и теперь разбанен."
    return ScheduledMessage(GIFT_CHAT_ID, message, "HTML")
