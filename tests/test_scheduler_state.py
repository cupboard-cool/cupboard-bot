import sqlite3
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.bot_test_config import configure_bot

configure_bot()

from scheduler_state import Operation, ScheduledMessage, SchedulerState


class SchedulerStateTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.path = str(Path(directory) / 'scheduler.db')

    def test_schema_upgrade_rolls_back_on_failed_commit(self) -> None:
        db = sqlite3.connect(self.path)
        db.executescript("""
            CREATE TABLE operations (
                key TEXT PRIMARY KEY, kind TEXT, due REAL, user_ids TEXT,
                occasion TEXT, age INTEGER, expires REAL, ready_at REAL,
                step INTEGER, failures INTEGER, messages TEXT, change_time REAL,
                completed INTEGER
            );
            INSERT INTO operations VALUES (
                'a', 'birthday', 100, '[7]', '2027-01-01', 25, NULL, 105,
                0, 1, NULL, NULL, 0
            );
        """)

        commits = []

        def deny_commit(action, statement, *args):
            if action == sqlite3.SQLITE_TRANSACTION and statement == 'COMMIT':
                commits.append(statement)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(deny_commit)
        with patch('scheduler_state.sqlite3.connect', return_value=db):
            with self.assertRaises(sqlite3.DatabaseError):
                SchedulerState(self.path)

        self.assertEqual(commits, ['COMMIT'])
        db = sqlite3.connect(self.path)
        columns = db.execute('PRAGMA table_info(operations)').fetchall()
        db.close()
        self.assertNotIn('failure_reason', [row[1] for row in columns])
        for _ in range(2):
            with SchedulerState(self.path) as state:
                pending = state.next_operation()
                self.assertEqual(pending.failures, 1)
                self.assertEqual(pending.next_attempt_at, 105)

    def test_unknown_payload_is_paused_without_decoding(self) -> None:
        with SchedulerState(self.path) as state:
            state.save_plan(
                [
                    Operation('a', 'future_kind', 100, (7,), date.today()),
                    Operation('b', 'birthday', 101, (8,), date.today()),
                ],
                200,
            )
            state.db.execute(
                "UPDATE operations SET messages = ? WHERE key = 'a'",
                ('[["123", "hello", "HTML", "extra"]]',),
            )
            with self.assertLogs('scheduler_state', level='ERROR'):
                self.assertEqual(state.next_operation().operation.key, 'b')
        with SchedulerState(self.path) as state:
            self.assertEqual(state.next_operation().operation.key, 'b')

    def test_old_reminder_keeps_backoff_without_delaying_greeting(self) -> None:
        with SchedulerState(self.path) as state:
            state.save_plan(
                [Operation('birthday:7', 'birthday', 100, (7,), date.today())], 200
            )
            state.prepare_messages(
                'birthday:7',
                (
                    ScheduledMessage('1', 'gift'),
                    ScheduledMessage('2', 'main'),
                    ScheduledMessage('2', 'cake'),
                ),
            )
            state.retry('birthday:7', 105)
            state.retry('birthday:7', 115)
        with SchedulerState(self.path) as state:
            greeting = state.next_operation()
            self.assertEqual(greeting.next_attempt_at, 100)
            self.assertEqual(greeting.failures, 0)
            self.assertEqual(greeting.messages[0].text, 'main')
            state.checkpoint('birthday:7', 2, complete=True)
        with SchedulerState(self.path) as state:
            reminder = state.next_operation()
            self.assertEqual(reminder.operation.kind, 'gift_reminder')
            self.assertEqual(reminder.next_attempt_at, 115)
            self.assertEqual(reminder.failures, 2)

    def test_bad_prepared_birthday_does_not_block_startup(self) -> None:
        with SchedulerState(self.path) as state:
            state.save_plan(
                [
                    Operation('bad', 'birthday', 100, (7,), date.today()),
                    Operation('valid', 'birthday', 101, (8,), date.today()),
                ],
                200,
            )
            with state.db:
                state.db.execute(
                    "UPDATE operations SET messages = '[' WHERE key = 'bad'"
                )
        with SchedulerState(self.path) as state:
            with self.assertLogs('scheduler_state', level='ERROR'):
                self.assertEqual(state.next_operation().operation.key, 'valid')

    def test_invalid_rows_are_paused_without_blocking_valid_job(self) -> None:
        today = date.today()
        with SchedulerState(self.path) as state:
            state.save_plan(
                [
                    Operation('bad_step', 'birthday', 100, (1,), today),
                    Operation('bad_users', 'birthday', 101, (2,), today),
                    Operation('bad_json', 'birthday', 102, (3,), today),
                    Operation('bad_date', 'birthday', 103, (4,), today),
                    Operation('valid', 'birthday', 104, (5,), today),
                ],
                200,
            )
            with state.db:
                state.db.execute(
                    "UPDATE operations SET messages = '[[\"1\", \"hi\"]]', step = 2 "
                    "WHERE key = 'bad_step'"
                )
                state.db.execute(
                    "UPDATE operations SET user_ids = '[]' WHERE key = 'bad_users'"
                )
                state.db.execute(
                    "UPDATE operations SET user_ids = '{' WHERE key = 'bad_json'"
                )
                state.db.execute(
                    "UPDATE operations SET occasion = 'not-a-date' WHERE key = 'bad_date'"
                )
            with self.assertLogs('scheduler_state', level='ERROR') as logs:
                self.assertEqual(state.next_operation().operation.key, 'valid')
            self.assertEqual(len(logs.records), 4)

    def test_bans_without_unban_matches_by_occasion_and_user_ids(self) -> None:
        occasion = date(2027, 1, 2)
        with SchedulerState(self.path) as state:
            state.save_plan(
                [
                    Operation('ban:legacy', 'gift_ban', 100, (7,), occasion),
                    Operation('unban:custom', 'gift_unban', 200, (7,), occasion),
                    Operation('ban:missing', 'gift_ban', 100, (8,), occasion),
                ],
                300,
            )
            missing = state.bans_without_unban()
            self.assertEqual([op.key for op in missing], ['ban:missing'])

    def test_legacy_birthday_split_skips_in_progress_and_rejected_rows(self) -> None:
        today = date.today()
        messages = (
            ScheduledMessage('1', 'gift'),
            ScheduledMessage('2', 'main'),
            ScheduledMessage('2', 'cake'),
        )
        with SchedulerState(self.path) as state:
            state.save_plan(
                [
                    Operation('in_progress', 'birthday', 100, (1,), today),
                    Operation('rejected', 'birthday', 101, (2,), today),
                    Operation('two_msgs', 'birthday', 102, (3,), today),
                ],
                200,
            )
            state.prepare_messages('in_progress', messages)
            state.checkpoint('in_progress', 1)
            state.prepare_messages('rejected', messages)
            state.reject('rejected', '403: delivery forbidden')
            state.prepare_messages('two_msgs', messages[:2])
        with SchedulerState(self.path) as state:
            reminders = state.db.execute(
                "SELECT COUNT(*) FROM operations WHERE kind = 'gift_reminder'"
            ).fetchone()[0]
            self.assertEqual(reminders, 0)
