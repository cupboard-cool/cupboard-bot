from html import escape

from telebot import TeleBot
from telebot.apihelper import ApiTelegramException
from telebot.types import ChatFullInfo, User


def _lookup_profile(
    bot: TeleBot, user_id: int, fallback_chat_id: str | None
) -> ChatFullInfo | User | None:
    try:
        return bot.get_chat(user_id)
    except ApiTelegramException as error:
        if fallback_chat_id is None or error.error_code not in (400, 403):
            raise

    # Group members may never have started the bot privately.
    member = bot.get_chat_member(fallback_chat_id, user_id)
    if member.status in ('left', 'kicked') or not getattr(member, 'is_member', True):
        return None
    return member.user


def get_mention(
    bot: TeleBot,
    user_id: int,
    *,
    retry_errors: bool = False,
    parse_mode: str | None = None,
    fallback_chat_id: str | None = None,
) -> str | None:
    """Resolve a username or profile link for a Telegram user."""
    try:
        profile = _lookup_profile(bot, user_id, fallback_chat_id)
    except ApiTelegramException as error:
        missing_user = error.error_code == 400 and (
            fallback_chat_id is not None
            or error.description.lower().endswith(('chat not found', 'user not found'))
        )
        if retry_errors and not (missing_user or error.error_code == 403):
            raise
        return None

    if profile is None:
        return None
    if profile.username:
        return f"@{profile.username}"

    name = profile.first_name
    if not name or parse_mode != 'HTML':
        return name or None
    return f'<a href="tg://user?id={user_id}">{escape(name)}</a>'
