"""Load Telegram credentials and local data paths from the environment."""

import os

from dotenv import load_dotenv


def getenv_typed(key: str) -> str:
    """Return a required environment setting."""
    value = os.getenv(key)
    if value is not None:
        return value
    raise ValueError(f"{key} is not specified.")


load_dotenv()

BOT_TOKEN = getenv_typed("BOT_TOKEN")
MAIN_CHAT_ID = getenv_typed("MAIN_CHAT_ID")
GIFT_CHAT_ID = getenv_typed("GIFT_CHAT_ID")

FOLLOWERS_DATA_FILE = os.getenv("FOLLOWERS_DATA_FILE", "/data/followers.json")
BIRTHDAYS_DATA_FILE = os.getenv("BIRTHDAYS_DATA_FILE", "/data/birthdays.json")
TIMEZONES_DATA_FILE = os.getenv("TIMEZONES_DATA_FILE", "/data/timezones.json")
SCHEDULER_DATA_FILE = os.getenv(
    "SCHEDULER_DATA_FILE", "/data/scheduler.sqlite3"
)

GIFT_PREP_DAYS = int(os.getenv("GIFT_PREP_DAYS", "3"))
