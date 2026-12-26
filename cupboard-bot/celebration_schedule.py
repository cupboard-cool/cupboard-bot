"""Plan birthday and New Year jobs for the celebration scheduler."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from itertools import chain
from logging import getLogger
from typing import Any

from pytz import (
    AmbiguousTimeError,
    NonExistentTimeError,
    UnknownTimeZoneError,
    timezone,
)

from config import BIRTHDAYS_DATA_FILE, GIFT_PREP_DAYS, TIMEZONES_DATA_FILE
from scheduler_state import (
    NEW_YEAR_PREP_SECONDS,
    Operation,
    OperationKind,
    SchedulerState,
)

logger = getLogger(__name__)
DAILY_TIME = time(6, tzinfo=UTC)
DAY = timedelta(days=1)
NEW_YEAR_LOOKAHEAD = timedelta(seconds=NEW_YEAR_PREP_SECONDS)


def plan_celebrations(state: SchedulerState, now: datetime) -> float:
    """Save jobs for the current window and any missed time.

    Return the UTC timestamp of the next daily check.
    """
    daily_check = daily_boundary(now)
    next_check = daily_check + DAY
    next_check_timestamp = next_check.timestamp()

    start = daily_check
    planned_until = state.planned_until()
    if planned_until is not None:
        start = min(start, datetime.fromtimestamp(planned_until, UTC))

    birthdays: dict[str, int] = _load_calendar(BIRTHDAYS_DATA_FILE)
    timezones: dict[str, list[int]] = _load_calendar(TIMEZONES_DATA_FILE)

    birthday_jobs = birthday_operations(
        birthdays, start, next_check, GIFT_PREP_DAYS
    )
    new_year_jobs = new_year_operations(
        timezones, start, next_check + NEW_YEAR_LOOKAHEAD
    )
    state.save_plan(chain(birthday_jobs, new_year_jobs), next_check_timestamp)
    return next_check_timestamp


def daily_boundary(now: datetime) -> datetime:
    """Return the most recent 06:00 UTC check at or before now."""
    now = now.astimezone(UTC)
    boundary = datetime.combine(now.date(), DAILY_TIME)
    if now < boundary:
        return boundary - DAY
    return boundary


def anniversary(born: date, year: int) -> date:
    """Return the birthday in the given year.

    A February 29 birthday falls on February 28 in non-leap years.
    """
    try:
        return born.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def birthday_operations(
    birthdays: dict[str, int],
    start: datetime,
    end: datetime,
    prep_days: int,
) -> Iterator[Operation]:
    """Yield birthdays and gift-chat changes due in the planning window."""
    prep_window = timedelta(days=prep_days)

    for born_iso, user_id in birthdays.items():
        born = date.fromisoformat(born_iso)
        # A nearby birthday can have its ban or unban inside the window.
        earliest_birthday = start - DAY
        latest_birthday = end + prep_window
        first_year = max(born.year, earliest_birthday.year)
        last_year = latest_birthday.year

        for year in range(first_year, last_year + 1):
            yield from _birthday_jobs_for_year(
                born, user_id, year, start, end, prep_window
            )


def _birthday_jobs_for_year(
    born: date,
    user_id: int,
    year: int,
    start: datetime,
    end: datetime,
    prep_window: timedelta,
) -> Iterator[Operation]:
    birthday = anniversary(born, year)
    greeting_at = datetime.combine(birthday, DAILY_TIME)

    def make_job(
        kind: OperationKind,
        due: datetime,
        expires: datetime | None = None,
    ) -> Operation:
        return Operation(
            key=f'{kind}:{birthday}:{user_id}',
            kind=kind,
            due_at=due.timestamp(),
            user_ids=(user_id,),
            occasion=birthday,
            age=year - born.year,
            expires_at=expires.timestamp() if expires is not None else None,
        )

    if start <= greeting_at < end:
        yield make_job('birthday', greeting_at)

    ban_at = greeting_at - prep_window
    if prep_window.days > 0 and ban_at < end and start < greeting_at:
        yield make_job('gift_ban', max(start, ban_at), expires=greeting_at)

    unban_at = greeting_at + DAY
    if start <= unban_at < end:
        next_birthday = anniversary(born, year + 1)
        next_ban_at = datetime.combine(next_birthday, DAILY_TIME) - prep_window
        unban_expires = max(unban_at + DAY, next_ban_at)
        yield make_job('gift_unban', unban_at, expires=unban_expires)


def new_year_operations(
    timezones: dict[str, list[int]],
    start: datetime,
    end: datetime,
) -> Iterator[Operation]:
    """Yield one greeting per local New Year midnight in the window."""
    # January 1 in an eastern time zone can fall on December 31 UTC.
    last_candidate_year = end.year + 1

    for zone_name, user_ids in timezones.items():
        if not user_ids:
            continue

        for year in range(start.year, last_candidate_year + 1):
            occasion = date(year, 1, 1)
            try:
                due = local_midnight(occasion, zone_name)
            except UnknownTimeZoneError:
                logger.warning('Unknown New Year time zone %s', zone_name)
                break

            if start <= due < end:
                yield Operation(
                    key=f'new_year:{year}:{zone_name}',
                    kind='new_year',
                    due_at=due.timestamp(),
                    user_ids=tuple(user_ids),
                    occasion=occasion,
                )


def local_midnight(occasion: date, zone_name: str) -> datetime:
    """Return local midnight in UTC, resolving repeats and gaps."""
    zone = timezone(zone_name)
    midnight = datetime.combine(occasion, time.min)
    try:
        return zone.localize(midnight, is_dst=None).astimezone(UTC)
    except AmbiguousTimeError:
        daylight_midnight = zone.localize(midnight, is_dst=True)
        standard_midnight = zone.localize(midnight, is_dst=False)
        return min(daylight_midnight, standard_midnight).astimezone(UTC)
    except NonExistentTimeError:
        before, after = sorted(
            int(zone.localize(midnight, is_dst=use_daylight_time).timestamp())
            for use_daylight_time in (True, False)
        )

        while after - before > 1:
            midpoint = (before + after) // 2
            midpoint_local = datetime.fromtimestamp(midpoint, zone)
            if midpoint_local.replace(tzinfo=None) < midnight:
                before = midpoint
            else:
                after = midpoint

        return datetime.fromtimestamp(after, UTC)


def _load_calendar(path: str) -> dict[str, Any]:
    """Read one JSON calendar, treating a missing file as empty."""
    try:
        with open(path, encoding='utf-8') as file:
            calendar = json.load(file)
    except FileNotFoundError:
        return {}

    if not isinstance(calendar, dict):
        raise ValueError(f'Expected a JSON object in {path}')

    return calendar
