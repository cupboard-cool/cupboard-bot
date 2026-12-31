"""Independent expectations. All boundaries are UTC, never host-local time."""

from dataclasses import dataclass
from datetime import datetime


def utc(value):
    return datetime.fromisoformat(value + "+00:00").timestamp()


@dataclass(frozen=True)
class Event:
    at: float
    main: tuple[str, ...] = ()
    gift: tuple[str, ...] = ()
    membership: str = ""


@dataclass(frozen=True)
class Case:
    name: str
    start: float
    events: tuple[Event, ...]
    born: str = ""
    zone: str = ""
    # Stop at start, then reopen the same database at this virtual instant.
    resume: float | None = None
    restart_after_first: bool = False
    moderate: bool = False


def scenarios(who, second=""):
    birthday = utc("2027-01-01T06:00")
    midnight = utc("2027-01-01T00:00")
    reminder = (f"У {who} сегодня день рождения, не забудьте отправить подарки!",)
    anniversary = (f"Поздравляю с днём рождения и 25-летием, {who}!", "🎂")
    new_year = (f"С НОВЫМ ГОДОМ, {who}!", "🎉")
    pair = (f"С НОВЫМ ГОДОМ, {who}, {second}!", "🎉")
    yield Case("new-year-pair", midnight - 61, (Event(midnight, pair),), zone="UTC")
    born = "2002-01-01"
    normal = Event(birthday, anniversary, reminder)
    yield Case("birthday", birthday - 1, (normal,), born)
    yield Case("restart", birthday - 1, (normal,), born, restart_after_first=True)
    yield Case(
        "simultaneous",
        birthday - 61,
        (Event(birthday, new_year + anniversary, reminder),),
        born,
        "America/Chicago",
    )
    for year, day, age in [(2027, 28, 23), (2028, 29, 24)]:
        at = utc(f"{year}-02-{day}T06:00")
        greeting = (f"С днём рождения, {who}! Тебе уже {age} :)", "🎂")
        yield Case(
            f"leap-{year}", at - 1, (Event(at, greeting, reminder),), "2004-02-29"
        )

    for name, zone, when in [
        ("kiritimati", "Pacific/Kiritimati", "2026-12-31T10:00"),
        ("kathmandu", "Asia/Kathmandu", "2026-12-31T18:15"),
        ("warsaw", "Europe/Warsaw", "2026-12-31T23:00"),
        ("utc", "UTC", "2027-01-01T00:00"),
        ("new-york", "America/New_York", "2027-01-01T05:00"),
    ]:
        at = utc(when)
        yield Case("new-year-" + name, at - 61, (Event(at, new_year),), zone=zone)

    for name, elapsed, expected in [
        ("missed", 3600, Event(birthday + 3600, anniversary, reminder)),
        (
            "late",
            18 * 3600,
            Event(
                birthday + 18 * 3600,
                (f"Немного с опозданием, но с днём рождения и 25-летием, {who}!", "🎂"),
            ),
        ),
        ("expired", 48 * 3600, Event(birthday + 48 * 3600)),
    ]:
        yield Case(
            name + "-birthday",
            birthday - 1,
            (expected,),
            born,
            resume=birthday + elapsed,
        )
    for name, elapsed, expected in [
        ("missed", 3600, new_year),
        ("expired", 86400, ()),
    ]:
        yield Case(
            name + "-new-year",
            midnight - 61,
            (Event(midnight + elapsed, expected),),
            zone="UTC",
            resume=midnight + elapsed,
        )

    ban = utc("2026-12-29T06:00")
    notice = (
        f"Через 3 дня у {who} день рождения (25 лет), поэтому я ЗАБАНИЛ его, "
        "чтобы вы смогли в тайне подготовить подарок. Удачи! :)",
    )
    yield Case(
        "membership",
        ban - 1,
        (
            Event(ban, (), notice, "kicked"),
            Event(utc("2026-12-31T06:00"), membership="kicked"),
            Event(birthday, anniversary, reminder, "kicked"),
            Event(
                utc("2027-01-02T06:00"),
                (),
                (f"{who} отметил день рождения и теперь разбанен.",),
                "left",
            ),
            Event(utc("2027-01-03T06:00"), membership="left"),
        ),
        born,
        moderate=True,
    )
