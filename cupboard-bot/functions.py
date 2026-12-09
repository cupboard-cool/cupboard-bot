"""Support chat commands, mentions, and follower storage."""

import json
import os
from difflib import get_close_matches
from html import escape
from pathlib import Path
from random import getrandbits
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Optional, TypedDict

import telebot

import messages
from config import FOLLOWERS_DATA_FILE


class Follower(TypedDict, total=False):
    user_id: str | int
    chat_id: str | int


class FollowerData(TypedDict):
    followers: list[Follower]


_followers_lock = Lock()


def try_todo(action: Optional[str]) -> bool:
    for exception in messages.exceptions_list:
        if action == exception['text']:
            return exception['answer']

    return bool(getrandbits(1))


def _read_followers(path: Path) -> FollowerData:
    try:
        with path.open(encoding='utf-8') as file:
            data: FollowerData = json.load(file)
    except FileNotFoundError:
        return {'followers': []}

    data.setdefault('followers', [])
    return data


def _write_followers(path: Path, data: FollowerData) -> None:
    """Write a complete temporary file before replacing the live file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(
        mode='w',
        encoding='utf-8',
        dir=path.parent,
        delete=False,
    )
    temporary_path = Path(file.name)
    try:
        with file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _follower_user_id(follower: Follower) -> str:
    return str(follower.get('user_id', follower.get('chat_id')))


def follow_notifications(user_id: str) -> str:
    """Subscribe a user and return the bot's reply."""
    with _followers_lock:
        path = Path(FOLLOWERS_DATA_FILE)
        data = _read_followers(path)
        followers = data['followers']
        already_following = any(
            _follower_user_id(follower) == user_id for follower in followers
        )
        if already_following:
            return messages.error_follow_response

        followers.append({'user_id': user_id})
        _write_followers(path, data)
    return messages.successful_follow_response


def unfollow_notifications(user_id: str) -> str:
    """Remove a user's subscription and return the bot's reply."""
    with _followers_lock:
        path = Path(FOLLOWERS_DATA_FILE)
        data = _read_followers(path)
        followers = data['followers']
        remaining = [
            follower for follower in followers
            if _follower_user_id(follower) != user_id
        ]
        if len(remaining) == len(followers):
            return messages.error_unfollow_response

        data['followers'] = remaining
        _write_followers(path, data)
    return messages.successful_unfollow_response


def get_mention(
    bot: telebot.TeleBot,
    user_id: int,
    *,
    retry_errors: bool = False,
    parse_mode: str | None = None,
) -> Optional[str]:
    """Resolve a username or profile link for a Telegram user."""
    try:
        chat_info = bot.get_chat(user_id)
        username = chat_info.username

        if username:
            return f"@{username}"

        name = str(chat_info.first_name)
        if parse_mode == 'HTML':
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


def notify_followers(bot: telebot.TeleBot, message: str) -> None:
    """Send a message to the current snapshot of subscribers."""
    with _followers_lock:
        followers = _read_followers(Path(FOLLOWERS_DATA_FILE))['followers']
    if followers:
        for follower in followers:
            chat_id = follower.get('chat_id', follower.get('user_id'))
            if chat_id is not None:
                bot.send_message(chat_id, message)
    else:
        print('No followers')


def include_name_trigger(message: telebot.types.Message) -> bool:
    if message.text is None:
        return False

    message_words = message.text.split()

    return any(
        trigger in message_words or get_close_matches(trigger, message_words)
        for trigger in messages.name_triggers
    )
