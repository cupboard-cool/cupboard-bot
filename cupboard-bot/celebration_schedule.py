"""Plan birthday and New Year jobs for the celebration scheduler."""

import json
from calendar import isleap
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
BIRTHDAY_EXPIRY_DAYS = 2


def greeting_expires_at(operation: Operation) -> float:
    """Return a greeting job's expiry, using per-kind defaults when unset."""
    if operation.expires_at is not None:
        return operation.expires_at
    expiry = DAY * BIRTHDAY_EXPIRY_DAYS if operation.kind != 'new_year' else DAY
    return operation.due_at + expiry.total_seconds()


def _is_still_valid(job: Operation, now_ts: float) -> bool:
    """Drop greetings that already expired before being planned."""
    if job.kind in ('birthday', 'new_year'):
        return greeting_expires_at(job) > now_ts
    return True


def plan_celebrations(state: SchedulerState, now: datetime) -> float:
    """Save jobs for the current window and any missed time.

    Return the UTC timestamp of the next daily check.
    """
    now_ts = now.astimezone(UTC).timestamp()
    daily_check = daily_boundary(now)
    next_check = daily_check + DAY
    next_check_timestamp = next_check.timestamp()

    start = daily_check
    planned_until = state.planned_until()
    if planned_until is not None:
        start = min(start, datetime.fromtimestamp(planned_until, UTC))

    birthdays: dict[str, int] = _load_calendar(BIRTHDAYS_DATA_FILE)
    timezones: dict[str, list[int]] = _load_calendar(TIMEZONES_DATA_FILE)

    birthday_jobs = birthday_operations(birthdays, start, next_check, GIFT_PREP_DAYS)
    new_year_jobs = new_year_operations(
        timezones, start, next_check + NEW_YEAR_LOOKAHEAD
    )
    jobs = (
        job
        for job in chain(birthday_jobs, new_year_jobs)
        if _is_still_valid(job, now_ts)
    )
    state.save_plan(jobs, next_check_timestamp)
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


def _valid_user_id(value: object) -> bool:
    return type(value) is int and value > 0


def birthday_operations(
    birthdays: dict[str, int],
    start: datetime,
    end: datetime,
    prep_days: int,
) -> Iterator[Operation]:
    """Yield birthdays and gift-chat changes due in the planning window."""
    prep_window = timedelta(days=prep_days)

    for born_iso, user_id in birthdays.items():
        try:
            born = date.fromisoformat(born_iso)
        except ValueError:
            logger.warning('%s: invalid birthday %r', BIRTHDAYS_DATA_FILE, born_iso)
            continue
        if not _valid_user_id(user_id):
            logger.warning('%s: invalid user ID for %s', BIRTHDAYS_DATA_FILE, born_iso)
            continue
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
        yield make_job(
            'birthday', greeting_at, expires=greeting_at + (DAY * BIRTHDAY_EXPIRY_DAYS)
        )

    ban_at = greeting_at - prep_window
    plan_ban = prep_window.days > 0 and ban_at < end and start < greeting_at
    if plan_ban:
        yield make_job('gift_ban', max(start, ban_at), expires=greeting_at)

    unban_at = greeting_at + DAY
    if plan_ban or start <= unban_at < end:
        expiry = _unban_expiry(born, unban_at, prep_window)
        yield make_job('gift_unban', unban_at, expires=expiry)


def _unban_expiry(born: date, unban_at: datetime, prep_window: timedelta) -> datetime:
    next_birthday = anniversary(born, (unban_at - DAY).year + 1)
    next_ban = datetime.combine(next_birthday, DAILY_TIME) - prep_window
    return max(unban_at + DAY, next_ban)


def recover_unbans(state: SchedulerState, now: float) -> None:
    """Older plans saved the ban before the unban entered the daily window."""
    bans = state.bans_without_unban()
    if not bans:
        return

    try:
        birthdays = _load_calendar(BIRTHDAYS_DATA_FILE)
    except (OSError, ValueError):
        birthdays = {}

    missing = []
    for ban in bans:
        due = datetime.combine(ban.occasion, DAILY_TIME) + DAY
        born = ban.occasion
        # A February 29 birthday appears as February 28 in non-leap years.
        birth_year = born.year - ban.age
        if (born.month, born.day) == (2, 28) and isleap(birth_year):
            leap_date = f'{birth_year:04d}-02-29'
            if birthdays.get(leap_date) == ban.user_ids[0]:
                born = date(birth_year, 2, 29)
        expiry = _unban_expiry(born, due, timedelta(days=GIFT_PREP_DAYS))
        if expiry.timestamp() > now:
            missing.append(
                Operation(
                    key=f'gift_unban:{ban.occasion}:{ban.user_ids[0]}',
                    kind='gift_unban',
                    due_at=due.timestamp(),
                    user_ids=ban.user_ids,
                    occasion=ban.occasion,
                    age=ban.age,
                    expires_at=expiry.timestamp(),
                )
            )
    if missing:
        state.save_plan(missing)


def new_year_operations(
    timezones: dict[str, list[int]],
    start: datetime,
    end: datetime,
) -> Iterator[Operation]:
    """Yield one greeting per local New Year midnight in the window."""
    # January 1 in an eastern time zone can fall on December 31 UTC.
    last_candidate_year = end.year + 1

    for zone_name, user_ids in timezones.items():
        if not isinstance(user_ids, list):
            logger.warning('%s: expected a list for %r', TIMEZONES_DATA_FILE, zone_name)
            continue
        recipients = []
        for index, user_id in enumerate(user_ids):
            if _valid_user_id(user_id):
                recipients.append(user_id)
            else:
                logger.warning(
                    '%s: invalid user ID at %s[%d]',
                    TIMEZONES_DATA_FILE,
                    zone_name,
                    index,
                )
        if not recipients:
            continue

        for year in range(start.year, last_candidate_year + 1):
            occasion = date(year, 1, 1)
            try:
                due = local_midnight(occasion, zone_name)
            except UnknownTimeZoneError:
                logger.warning('%s: unknown zone %r', TIMEZONES_DATA_FILE, zone_name)
                break

            if start <= due < end:
                yield Operation(
                    key=f'new_year:{year}:{zone_name}',
                    kind='new_year',
                    due_at=due.timestamp(),
                    user_ids=tuple(recipients),
                    occasion=occasion,
                    expires_at=(due + DAY).timestamp(),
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
