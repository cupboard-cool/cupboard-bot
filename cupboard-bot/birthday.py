"""Build the messages for birthdays and gift-chat changes."""

from config import GIFT_CHAT_ID, MAIN_CHAT_ID
from scheduler_state import ScheduledMessage


def greeting_messages(
    mention: str | None, years: int, late: bool = False
) -> tuple[ScheduledMessage | None, ScheduledMessage, ScheduledMessage]:
    """Return the optional gift reminder, main greeting, and cake in send order."""
    if late:
        if not mention:
            main_chat_message = 'Немного с опозданием, но с днём рождения! 🎉'
        elif years % 5 == 0:
            main_chat_message = (
                f"Немного с опозданием, но с днём рождения и {years}-летием, {mention}!"
            )
        else:
            main_chat_message = f"Немного с опозданием, но с днём рождения, {mention}! Тебе уже {years} :)"

        reminder = None
    else:
        recipient = mention or 'нашего друга'
        gift_chat_message = (
            f"У {recipient} сегодня день рождения, не забудьте отправить подарки!"
        )
        reminder = ScheduledMessage(GIFT_CHAT_ID, gift_chat_message, "HTML")

        if not mention:
            main_chat_message = 'С днём рождения! 🎉'
        elif years % 5 == 0:
            main_chat_message = (
                f"Поздравляю с днём рождения и {years}-летием, {mention}!"
            )
        else:
            main_chat_message = f"С днём рождения, {mention}! Тебе уже {years} :)"

    return (
        reminder,
        ScheduledMessage(MAIN_CHAT_ID, main_chat_message, "HTML"),
        ScheduledMessage(MAIN_CHAT_ID, "\U0001f382"),
    )


def ban_message(mention: str | None, prep_days: int, years: int) -> ScheduledMessage:
    """Return the gift-chat announcement for a completed ban."""
    mention = mention or 'нашего друга'
    message = (
        f"Через {prep_days} дня у {mention} день рождения ({years} лет), "
        "поэтому я ЗАБАНИЛ его, чтобы вы смогли в тайне подготовить подарок. "
        "Удачи! :)"
    )
    return ScheduledMessage(GIFT_CHAT_ID, message, "HTML")


def unban_message(mention: str | None) -> ScheduledMessage:
    """Return the gift-chat announcement for a completed unban."""
    mention = mention or 'Наш друг'
    message = f"{mention} отметил день рождения и теперь разбанен."
    return ScheduledMessage(GIFT_CHAT_ID, message, "HTML")
