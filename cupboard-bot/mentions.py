from html import escape

import telebot


def get_mention(
    bot: telebot.TeleBot,
    user_id: int,
    *,
    retry_errors: bool = False,
    parse_mode: str | None = None,
) -> str | None:
    """Resolve a username or profile link for a Telegram user."""
    try:
        chat_info = bot.get_chat(user_id)
        username = chat_info.username

        if username:
            return f"@{username}"

        name = chat_info.first_name
        if not name or parse_mode != 'HTML':
            return name or None
        name = escape(name)
        return f'<a href="tg://user?id={user_id}">{name}</a>'
    except telebot.apihelper.ApiTelegramException as error:
        missing_user = (
            error.error_code == 400
            and error.description.lower().endswith(
                ('chat not found', 'user not found')
            )
        )
        if retry_errors and not (missing_user or error.error_code == 403):
            raise
        return None
