"""Only read explicit test settings. Never inherit production bot configuration."""

import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from telethon.sessions import StringSession
from telethon.sync import TelegramClient

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".e2e"
ENV = ROOT / ".env.e2e"
if not ENV.is_file() and (PRIVATE / ".env.e2e").is_file():
    ENV = PRIVATE / ".env.e2e"
SESSION = PRIVATE / "observer.session"


class Failure(Exception):
    """A message safe to display without exposing credentials."""


def check(condition, message):
    if not condition:
        raise Failure(message)


def settings():
    check(not os.getenv("CI"), "Live E2E is local only.")
    check(ENV.is_file(), "Copy .env.e2e.example to .env.e2e (Docker: .e2e/.env.e2e).")
    return dotenv_values(ENV, interpolate=False)


def required(values, key):
    value = values.get("E2E_" + key)
    check(value, f"Set E2E_{key} in .env.e2e.")
    return value


def number(values, key, *, group=False):
    value = required(values, key)
    check(
        value.isascii()
        and value.removeprefix("-").isdigit()
        and (int(value) < 0 if group else int(value) > 0),
        f"Invalid E2E_{key}.",
    )
    return int(value)


def client(values, *, setup=False, string=False):
    api_id = number(values, "TELEGRAM_API_ID")
    api_hash = required(values, "TELEGRAM_API_HASH")
    saved = values.get("E2E_OBSERVER_SESSION")
    if string or saved:
        session = StringSession(saved or None)
    else:
        check(
            setup or SESSION.is_file(), "Authenticate with python -m e2e.setup first."
        )
        PRIVATE.mkdir(mode=0o700, exist_ok=True)
        session = str(SESSION)
    return TelegramClient(
        session,
        api_id,
        api_hash,
        flood_sleep_threshold=0,
        request_retries=1,
        connection_retries=1,
        receive_updates=False,
    )


def configure(values, folder):
    token = required(values, "BOT_TOKEN")
    bot_id = number(values, "BOT_ID")
    main = number(values, "MAIN_CHAT_ID", group=True)
    gift = number(values, "GIFT_CHAT_ID", group=True)
    user = number(values, "TEST_USER_ID")
    observer = number(values, "OBSERVER_ID")
    check(
        token.startswith(f"{bot_id}:")
        and token.count(":") == 1
        and not token.endswith(":")
        and not any(c.isspace() for c in token)
        and len({bot_id, user, observer}) == 3,
        "Check the bot token and three distinct account IDs.",
    )
    check(main != gift, "Use two different test supergroups.")
    check("config" not in sys.modules, "Run E2E in a fresh Python process.")
    os.environ.update(
        PYTHON_DOTENV_DISABLED="1",
        BOT_TOKEN=token,
        MAIN_CHAT_ID=str(main),
        GIFT_CHAT_ID=str(gift),
        GIFT_PREP_DAYS="0",
        BIRTHDAYS_DATA_FILE=str(folder / "birthdays.json"),
        TIMEZONES_DATA_FILE=str(folder / "timezones.json"),
        SCHEDULER_DATA_FILE=str(folder / "state.db"),
        FOLLOWERS_DATA_FILE=str(folder / "followers.json"),
    )
    sys.path.insert(0, str(ROOT / "cupboard-bot"))


def cli(main):
    try:
        main()
    except Failure as error:
        sys.exit(f"FAIL: {error}")
    except Exception as error:
        # Bot API exceptions may include the token-bearing request URL.
        sys.exit(
            f"FAIL: {type(error).__name__}. Check test credentials, permissions and connectivity."
        )
