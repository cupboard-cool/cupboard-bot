import json
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.bot_test_config import configure_bot

configure_bot()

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

        deadlines = [datetime.fromtimestamp(job.due_at, UTC) for job in jobs]
        self.assertEqual(
            deadlines,
            [
                datetime(2026, 12, 31, 10, tzinfo=UTC),
                datetime(2026, 12, 31, 18, 15, tzinfo=UTC),
                datetime(2027, 1, 1, 0, tzinfo=UTC),
                datetime(2027, 1, 1, 11, tzinfo=UTC),
            ],
        )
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
            datetime.fromtimestamp(jobs[0].due_at, UTC),
            datetime(2026, 12, 31, 10, tzinfo=UTC),
        )

    def test_birthday_and_gift_window_cross_year_boundary(self) -> None:
        start = datetime(2026, 12, 29, 6, tzinfo=UTC)
        end = datetime(2027, 1, 3, 6, tzinfo=UTC)
        jobs = list(calendar.birthday_operations({'2000-01-01': 7}, start, end, 3))

        deadlines = {job.kind: datetime.fromtimestamp(job.due_at, UTC) for job in jobs}
        self.assertEqual(
            deadlines,
            {
                'gift_ban': datetime(2026, 12, 29, 6, tzinfo=UTC),
                'birthday': datetime(2027, 1, 1, 6, tzinfo=UTC),
                'gift_unban': datetime(2027, 1, 2, 6, tzinfo=UTC),
            },
        )
        by_kind = {job.kind: job for job in jobs}
        self.assertEqual(
            by_kind['birthday'].expires_at,
            datetime(2027, 1, 3, 6, tzinfo=UTC).timestamp(),
        )
        self.assertTrue(all(job.age == 27 for job in jobs))
        self.assertEqual(
            calendar.anniversary(date(2000, 2, 29), 2027), date(2027, 2, 28)
        )

    def test_ban_catches_up_during_preparation(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 1, 6, tzinfo=UTC)

        jobs = list(calendar.birthday_operations({'2000-01-01': 7}, start, end, 3))

        self.assertEqual([job.kind for job in jobs], ['gift_ban', 'gift_unban'])
        self.assertEqual(jobs[1].due_at, end.timestamp() + 86400)
        self.assertEqual(jobs[0].due_at, start.timestamp())
        self.assertEqual(jobs[0].expires_at, end.timestamp())

    def test_restart_plans_missed_jobs_once(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = str(directory / 'scheduler.sqlite3')
        birthdays = directory / 'birthdays.json'
        birthdays.write_text(json.dumps({'2000-01-01': 7}), encoding='utf-8')
        zones = directory / 'timezones.json'
        zones.write_text(json.dumps({'Pacific/Kiritimati': [7]}), encoding='utf-8')
        self.enterContext(
            patch.multiple(
                calendar,
                BIRTHDAYS_DATA_FILE=str(birthdays),
                TIMEZONES_DATA_FILE=str(zones),
                GIFT_PREP_DAYS=3,
            )
        )
        first = datetime(2026, 12, 28, 8, tzinfo=UTC)
        with SchedulerState(path) as state:
            calendar.plan_celebrations(state, first)
            self.assertIsNone(state.next_operation())

        restarted = datetime(2027, 1, 3, 8, tzinfo=UTC)
        with SchedulerState(path) as state:
            for kind in ('gift_ban', 'gift_unban'):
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
        zones.write_text(json.dumps({'America/Chicago': [7]}), encoding='utf-8')
        now = datetime(2026, 12, 31, 6, tzinfo=UTC)
        due = datetime(2027, 1, 1, 6, tzinfo=UTC).timestamp()
        with (
            patch.multiple(
                calendar,
                BIRTHDAYS_DATA_FILE=str(directory / 'birthdays.json'),
                TIMEZONES_DATA_FILE=str(zones),
            ),
            SchedulerState(':memory:') as state,
        ):
            self.assertEqual(calendar.plan_celebrations(state, now), due)
            pending = state.next_operation()
            assert pending is not None
            self.assertEqual(pending.operation.due_at, due)
            self.assertEqual(pending.next_attempt_at, due - 60)

    def test_bad_entries_do_not_block_valid_events(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 3, 6, tzinfo=UTC)
        birthdays = {'oops': 1, '2000-01-01': True, '2001-01-01': 7}
        zones = {'Bad/Zone': [9], 'GMT': '123', 'UTC': [True, None, '8', 8]}
        with self.assertLogs(calendar.logger, level='WARNING'):
            jobs = list(calendar.birthday_operations(birthdays, start, end, 0))
            greetings = list(calendar.new_year_operations(zones, start, end))
        self.assertEqual(
            [(job.kind, job.user_ids) for job in jobs],
            [
                ('birthday', (7,)),
                ('gift_unban', (7,)),
            ],
        )
        self.assertEqual([job.user_ids for job in greetings], [(8,)])

    def test_plan_write_rolls_back_both_membership_jobs(self) -> None:
        start = datetime(2027, 1, 1, 6, tzinfo=UTC)
        end = datetime(2027, 1, 2, 6, tzinfo=UTC)

        def broken_plan():
            yield from calendar.birthday_operations({'2000-01-04': 7}, start, end, 3)
            raise ValueError('incomplete plan')

        with SchedulerState(':memory:') as state:
            with self.assertRaises(ValueError):
                state.save_plan(broken_plan(), end.timestamp())
            self.assertIsNone(state.next_operation())
            self.assertIsNone(state.planned_until())

    def test_leap_day_birthday_jobs_across_non_leap_and_leap_years(self) -> None:
        non_leap_jobs = list(
            calendar.birthday_operations(
                {'2000-02-29': 7},
                datetime(2027, 2, 24, 6, tzinfo=UTC),
                datetime(2027, 3, 2, 6, tzinfo=UTC),
                3,
            )
        )
        self.assertEqual(
            {
                job.kind: datetime.fromtimestamp(job.due_at, UTC)
                for job in non_leap_jobs
            },
            {
                'gift_ban': datetime(2027, 2, 25, 6, tzinfo=UTC),
                'birthday': datetime(2027, 2, 28, 6, tzinfo=UTC),
                'gift_unban': datetime(2027, 3, 1, 6, tzinfo=UTC),
            },
        )
        self.assertTrue(all(job.age == 27 for job in non_leap_jobs))

        leap_jobs = list(
            calendar.birthday_operations(
                {'2000-02-29': 7},
                datetime(2028, 2, 25, 6, tzinfo=UTC),
                datetime(2028, 3, 2, 6, tzinfo=UTC),
                3,
            )
        )
        self.assertEqual(
            {job.kind: datetime.fromtimestamp(job.due_at, UTC) for job in leap_jobs},
            {
                'gift_ban': datetime(2028, 2, 26, 6, tzinfo=UTC),
                'birthday': datetime(2028, 2, 29, 6, tzinfo=UTC),
                'gift_unban': datetime(2028, 3, 1, 6, tzinfo=UTC),
            },
        )
        self.assertTrue(all(job.age == 28 for job in leap_jobs))

    def test_non_positive_user_ids_are_ignored(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 3, 6, tzinfo=UTC)
        birthdays = {'2000-01-01': 0, '2001-01-01': -5, '2002-01-01': 7}
        zones = {'UTC': [0, -2, 8]}
        with self.assertLogs(calendar.logger, level='WARNING'):
            jobs = list(calendar.birthday_operations(birthdays, start, end, 0))
            greetings = list(calendar.new_year_operations(zones, start, end))
        self.assertEqual(
            [(job.kind, job.user_ids) for job in jobs],
            [('birthday', (7,)), ('gift_unban', (7,))],
        )
        self.assertEqual([job.user_ids for job in greetings], [(8,)])

    def test_new_year_lookahead_boundary_is_exclusive(self) -> None:
        start = datetime(2026, 12, 31, 6, tzinfo=UTC)
        end = datetime(2027, 1, 1, 0, tzinfo=UTC) + calendar.NEW_YEAR_LOOKAHEAD
        # Etc/UTC midnight (2027-01-01 00:00) is 60s before end -> included.
        # Same end minus 1 second -> excluded.
        included = list(calendar.new_year_operations({'Etc/UTC': [7]}, start, end))
        self.assertEqual(len(included), 1)
        self.assertEqual(
            included[0].expires_at,
            datetime(2027, 1, 2, 0, tzinfo=UTC).timestamp(),
        )
        excluded = list(
            calendar.new_year_operations(
                {'Etc/UTC': [7]}, start, datetime(2027, 1, 1, 0, tzinfo=UTC)
            )
        )
        self.assertEqual(excluded, [])

    def test_plan_celebrations_skips_already_expired_greetings(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = str(directory / 'scheduler.sqlite3')
        birthdays = directory / 'birthdays.json'
        birthdays.write_text(
            json.dumps({'2000-01-01': 7, '2000-01-02': 8}), encoding='utf-8'
        )
        zones = directory / 'timezones.json'
        zones.write_text(json.dumps({'Etc/UTC': [7]}), encoding='utf-8')
        self.enterContext(
            patch.multiple(
                calendar,
                BIRTHDAYS_DATA_FILE=str(birthdays),
                TIMEZONES_DATA_FILE=str(zones),
                GIFT_PREP_DAYS=0,
            )
        )
        first = datetime(2026, 12, 30, 8, tzinfo=UTC)
        # On 2027-01-03 08:00 UTC:
        # - Jan 1 00:00 New Year expired Jan 2 00:00 (1 day) -> skipped
        # - Jan 1 06:00 birthday expired Jan 3 06:00 (2 days) -> skipped
        # - Jan 2 06:00 birthday expires Jan 4 06:00 (2 days) -> kept
        restarted = datetime(2027, 1, 3, 8, tzinfo=UTC)
        with SchedulerState(path) as state:
            calendar.plan_celebrations(state, first)
            calendar.plan_celebrations(state, restarted)
            rows = state.db.execute(
                'SELECT key FROM operations ORDER BY key'
            ).fetchall()
            keys = [row['key'] for row in rows]
        self.assertNotIn('new_year:2027:Etc/UTC', keys)
        self.assertNotIn('birthday:2027-01-01:7', keys)
        self.assertIn('birthday:2027-01-02:8', keys)
        self.assertIn('gift_unban:2027-01-01:7', keys)
