import json
import os
import sys
import unittest
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'cupboard-bot'))
os.environ.setdefault('BOT_TOKEN', '123:test')
os.environ.setdefault('MAIN_CHAT_ID', '-1001')
os.environ.setdefault('GIFT_CHAT_ID', '-1002')

import celebration_schedule as calendar
from scheduler_state import SchedulerState


class CalendarTests(unittest.TestCase):
    def test_daily_boundary_is_six_utc(self) -> None:
        before = datetime(2026, 12, 31, 5, 59, 59, 999999, tzinfo=UTC)
        at = datetime(2026, 12, 31, 6, tzinfo=UTC)
        previous = datetime(2026, 12, 30, 6, tzinfo=UTC)
        self.assertEqual(calendar.daily_boundary(before), previous)
        self.assertEqual(calendar.daily_boundary(at), at)

    def test_local_midnights_span_utc_dates_and_offsets(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 2, 6, tzinfo=UTC)
        zones = {
            'Pacific/Kiritimati': [1],
            'Asia/Kathmandu': [2],
            'Etc/UTC': [3],
            'Pacific/Pago_Pago': [4],
        }

        jobs = list(calendar.new_year_operations(zones, start, end))

        deadlines = [datetime.fromtimestamp(job.due, UTC) for job in jobs]
        self.assertEqual(deadlines, [
            datetime(2026, 12, 31, 10, tzinfo=UTC),
            datetime(2026, 12, 31, 18, 15, tzinfo=UTC),
            datetime(2027, 1, 1, 0, tzinfo=UTC),
            datetime(2027, 1, 1, 11, tzinfo=UTC),
        ])
        self.assertTrue(all(job.occasion == date(2027, 1, 1) for job in jobs))

    def test_midnight_gap_and_repeated_midnight(self) -> None:
        self.assertEqual(
            calendar.local_midnight(date(2024, 3, 10), 'America/Havana'),
            datetime(2024, 3, 10, 5, tzinfo=UTC),
        )
        self.assertEqual(
            calendar.local_midnight(date(2024, 11, 3), 'America/Havana'),
            datetime(2024, 11, 3, 4, tzinfo=UTC),
        )

    def test_december_window_includes_next_year_midnight(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2026, 12, 31, 12, tzinfo=UTC)
        zones = {'Pacific/Kiritimati': [7], 'Etc/UTC': [8]}

        jobs = list(calendar.new_year_operations(zones, start, end))

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].occasion, date(2027, 1, 1))
        self.assertEqual(
            datetime.fromtimestamp(jobs[0].due, UTC),
            datetime(2026, 12, 31, 10, tzinfo=UTC),
        )

    def test_birthday_and_gift_window_cross_year_boundary(self) -> None:
        start = datetime(2026, 12, 29, 6, tzinfo=UTC)
        end = datetime(2027, 1, 3, 6, tzinfo=UTC)
        jobs = list(
            calendar.birthday_operations({'2000-01-01': 7}, start, end, 3)
        )

        deadlines = {
            job.kind: datetime.fromtimestamp(job.due, UTC) for job in jobs
        }
        self.assertEqual(deadlines, {
            'gift_ban': datetime(2026, 12, 29, 6, tzinfo=UTC),
            'birthday': datetime(2027, 1, 1, 6, tzinfo=UTC),
            'gift_unban': datetime(2027, 1, 2, 6, tzinfo=UTC),
        })
        self.assertTrue(all(job.age == 27 for job in jobs))
        self.assertEqual(
            calendar.anniversary(date(2000, 2, 29), 2027), date(2027, 2, 28)
        )

    def test_ban_catches_up_during_preparation(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 1, 6, tzinfo=UTC)

        jobs = list(
            calendar.birthday_operations({'2000-01-01': 7}, start, end, 3)
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].kind, 'gift_ban')
        self.assertEqual(jobs[0].due, start.timestamp())
        self.assertEqual(jobs[0].expires, end.timestamp())

    def test_restart_plans_missed_jobs_once(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = str(directory / 'scheduler.sqlite3')
        birthdays = directory / 'birthdays.json'
        birthdays.write_text(json.dumps({'2000-01-01': 7}), encoding='utf-8')
        zones = directory / 'timezones.json'
        zones.write_text(
            json.dumps({'Pacific/Kiritimati': [7]}), encoding='utf-8'
        )
        self.enterContext(
            patch.multiple(
                calendar,
                BIRTHDAYS_DATA_FILE=str(birthdays),
                TIMEZONES_DATA_FILE=str(zones),
                GIFT_PREP_DAYS=3,
            )
        )
        first = datetime(2026, 12, 28, 8, tzinfo=UTC)
        with closing(SchedulerState(path)) as state:
            calendar.plan_celebrations(state, first)
            self.assertIsNone(state.next_operation())

        restarted = datetime(2027, 1, 3, 8, tzinfo=UTC)
        with closing(SchedulerState(path)) as state:
            for kind in ('gift_ban', 'new_year', 'birthday', 'gift_unban'):
                calendar.plan_celebrations(state, restarted)
                pending = state.next_operation()
                self.assertIsNotNone(pending)
                assert pending is not None
                self.assertEqual(pending.operation.kind, kind)
                state.checkpoint(pending.operation.key, 0, complete=True)
            calendar.plan_celebrations(state, first)
            calendar.plan_celebrations(state, restarted)
            self.assertIsNone(state.next_operation())

    def test_daily_boundary_leaves_time_for_midnight_preparation(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        zones = directory / 'timezones.json'
        zones.write_text(
            json.dumps({'America/Chicago': [7]}), encoding='utf-8'
        )
        now = datetime(2026, 12, 31, 6, tzinfo=UTC)
        due = datetime(2027, 1, 1, 6, tzinfo=UTC).timestamp()
        with (
            patch.multiple(
                calendar,
                BIRTHDAYS_DATA_FILE=str(directory / 'birthdays.json'),
                TIMEZONES_DATA_FILE=str(zones),
            ),
            closing(SchedulerState(':memory:')) as state,
        ):
            self.assertEqual(calendar.plan_celebrations(state, now), due)
            pending = state.next_operation()
            assert pending is not None
            self.assertEqual(pending.operation.due, due)
            self.assertEqual(pending.ready_at, due - 60)
