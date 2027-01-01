import sqlite3
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, call, patch

from requests.exceptions import ConnectionError, Timeout
from telebot.apihelper import ApiTelegramException

from tests.bot_test_config import configure_bot

configure_bot()

import celebration_schedule
from config import GIFT_CHAT_ID, MAIN_CHAT_ID
from scheduler import (
    CelebrationScheduler,
    LATE_AFTER_SECONDS,
    retry_delay,
)
from scheduler_state import Operation, ScheduledMessage, SchedulerState


OCCASION = date(2027, 1, 1)
DAY_SECONDS = 86400


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = str(directory / 'scheduler.sqlite3')
        self.enterContext(
            patch.multiple(
                celebration_schedule,
                BIRTHDAYS_DATA_FILE=str(directory / 'birthdays.json'),
                TIMEZONES_DATA_FILE=str(directory / 'timezones.json'),
            )
        )
        self.bot = Mock()
        self.bot.get_chat.return_value = Mock(username='friend')
        self.bot.get_chat_member.return_value = Mock(status='member')
        self.start = datetime(2027, 1, 1, 6, tzinfo=UTC).timestamp()
        self.now = self.start
        self.elapsed = 0.0
        self.deadlines: list[float] = []
        self.stopped = Event()
        self.enterContext(patch('scheduler.logger'))

    def advance(self, timestamp: float) -> None:
        self.elapsed += timestamp - self.now
        self.now = timestamp

    def run_through(self, timestamp: float) -> None:
        def wait(deadline: float) -> bool:
            self.deadlines.append(deadline)
            self.assertGreater(deadline, self.now)
            self.advance(min(deadline, timestamp))
            return deadline > timestamp

        with SchedulerState(self.path) as state:
            self.make_scheduler(state).run(wait, self.stopped.is_set)

    def make_scheduler(self, state: SchedulerState) -> CelebrationScheduler:
        return CelebrationScheduler(
            self.bot,
            state,
            wall_clock=lambda: self.now,
            monotonic_clock=lambda: self.elapsed,
        )

    def save(self, *operations: Operation) -> None:
        with SchedulerState(self.path) as state:
            state.save_plan(operations, self.start + DAY_SECONDS)

    def test_birthday_deliveries_retry_independently(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25))
        self.bot.send_message.side_effect = [
            ConnectionError(),
            Timeout(),
            True,
            True,
            True,
        ]
        self.run_through(self.start)
        self.assertEqual(self.bot.send_message.call_count, 2)
        self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 4)
        self.run_through(self.start + 14)

        sends = self.bot.send_message.call_args_list
        gift, main, gift_retry, main_retry, cake = sends
        self.assertEqual(gift, gift_retry)
        self.assertEqual(main, main_retry)
        self.assertEqual(
            gift.args,
            (
                GIFT_CHAT_ID,
                'У @friend сегодня день рождения, не забудьте отправить подарки!',
            ),
        )
        self.assertEqual(
            main.args,
            (
                MAIN_CHAT_ID,
                'Поздравляю с днём рождения и 25-летием, @friend!',
            ),
        )
        self.assertEqual(cake.args, (MAIN_CHAT_ID, '\U0001f382'))
        self.assertIsNone(cake.kwargs['parse_mode'])
        self.bot.get_chat.assert_called_once_with(7)

        # Move the wall clock back while keeping elapsed time fixed.
        self.now = self.start - 20
        self.run_through(self.start + 60)
        self.assertEqual(self.bot.send_message.call_count, 5)

    def test_new_year_starts_sending_at_midnight(self) -> None:
        due = self.start + 72.25
        self.save(Operation('new_year:2027:zone', 'new_year', due, (6, 7), OCCASION))
        times: list[float] = []
        lookups: list[float] = []

        def lookup(user_id: int) -> Mock:
            lookups.append(self.now)
            self.advance(self.now + 1.5)
            if user_id == 6:
                raise ApiTelegramException(
                    'getChat',
                    Mock(),
                    {
                        'error_code': 403,
                        'description': 'Forbidden',
                    },
                )
            return Mock(username=None, first_name='A & B')

        def send(*args: object, **kwargs: object) -> bool:
            times.append(self.now)
            return True

        self.bot.get_chat.side_effect = lookup
        self.bot.get_chat_member.return_value = Mock(status='left')
        self.bot.send_message.side_effect = send
        self.run_through(due + 5)
        self.assertEqual(self.deadlines[:3], [due - 60, due, due + 3])
        self.assertEqual(lookups, [due - 60, due - 58.5])
        self.assertEqual(times, [due, due + 3])
        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        greeting = 'С НОВЫМ ГОДОМ, <a href="tg://user?id=7">A &amp; B</a>!'
        self.assertEqual(
            sends,
            [
                (MAIN_CHAT_ID, greeting),
                (MAIN_CHAT_ID, '\U0001f389'),
            ],
        )

    def test_new_year_runs_first_when_a_birthday_is_also_due(self) -> None:
        due = self.start + 60
        self.save(
            Operation('birthday:7', 'birthday', due, (7,), OCCASION, 25),
            Operation('new_year:2027:zone', 'new_year', due, (7,), OCCASION),
        )
        self.run_through(due)

        sends = self.bot.send_message.call_args_list
        self.assertEqual(sends[0].args, (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ, @friend!'))
        self.assertEqual(sends[1].args[0], GIFT_CHAT_ID)

    def test_rechecks_clock_after_adjustment_and_resume(self) -> None:
        due = self.start + 120
        self.save(Operation('new_year:2027:zone', 'new_year', due, (7,), OCCASION))
        with SchedulerState(self.path) as state:
            next_operation = Mock(wraps=state.next_operation)
            self.enterContext(patch.object(state, 'next_operation', next_operation))

            def wait(deadline: float) -> bool:
                self.deadlines.append(deadline)
                if len(self.deadlines) == 1:
                    self.now = self.start - 10
                    return False
                if len(self.deadlines) == 2:
                    self.assertEqual(next_operation.call_count, 2)
                    self.bot.send_message.assert_not_called()
                    self.now = due + 600
                    return False
                return True

            self.make_scheduler(state).run(wait, self.stopped.is_set)
        self.assertEqual(self.deadlines, [due - 60, due - 60, due + 603])
        self.assertEqual(self.bot.send_message.call_count, 1)

    def test_calendar_retries_do_not_delay_saved_messages(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25))
        with patch('scheduler.plan_celebrations', side_effect=OSError):
            self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 3)
        self.assertEqual(
            self.deadlines,
            [
                self.start + 3,
                self.start + 5,
                self.start + 15,
            ],
        )

    def test_network_failures_back_off_exponentially(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25))
        self.bot.get_chat.side_effect = ConnectionError()
        self.run_through(self.start + 36)
        expected = [self.start + seconds for seconds in (5, 15, 35, 75)]
        self.assertEqual(self.deadlines, expected)
        self.assertEqual(self.bot.get_chat.call_count, 4)
        self.bot.send_message.assert_not_called()
        self.assertEqual(retry_delay(100), 900)

    def test_shared_rate_limit_survives_restart(self) -> None:
        self.save(
            Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25),
            Operation('birthday:8', 'birthday', self.start + 1, (8,), OCCASION, 26),
        )
        limited = ApiTelegramException(
            'getChat',
            Mock(),
            {
                'error_code': 429,
                'description': 'Too Many Requests',
                'parameters': {'retry_after': 45},
            },
        )
        self.bot.get_chat.side_effect = [
            limited,
            Mock(username='friend'),
            Mock(username='friend'),
        ]
        self.run_through(self.start + 10)
        self.run_through(self.start + 44)
        self.bot.get_chat.assert_called_once_with(7)
        self.bot.send_message.assert_not_called()
        self.run_through(self.start + 45)
        lookups = self.bot.get_chat.call_args_list
        self.assertEqual(lookups, [call(7), call(8), call(7)])
        first_send = self.bot.send_message.call_args_list[0]
        self.assertEqual(first_send.args[0], GIFT_CHAT_ID)

    def test_restart_recovers_ban_notice_and_following_unban(self) -> None:
        occasion = date(2027, 1, 2)
        birthday_at = self.start + DAY_SECONDS
        unban_at = self.start + 2 * DAY_SECONDS
        self.save(
            Operation(
                'gift_ban:7',
                'gift_ban',
                self.start,
                (7,),
                occasion,
                25,
                expires_at=birthday_at,
            ),
            Operation('gift_unban:7', 'gift_unban', unban_at, (7,), occasion),
        )
        self.bot.send_message.side_effect = [Timeout(), True, Timeout(), True]
        self.run_through(self.start)
        self.bot.ban_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)
        self.run_through(self.start + 5)
        self.bot.ban_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)
        self.assertIn('Через 1 дня', self.bot.send_message.call_args.args[1])

        self.bot.get_chat_member.return_value.status = 'kicked'
        self.bot.unban_chat_member.side_effect = [False, True]
        self.advance(unban_at)
        self.run_through(unban_at)
        self.assertEqual(self.bot.send_message.call_count, 2)
        self.run_through(unban_at + 5)
        self.assertEqual(
            self.bot.unban_chat_member.call_args_list,
            [call(GIFT_CHAT_ID, 7, only_if_banned=True)] * 2,
        )
        self.run_through(unban_at + 10)
        self.assertEqual(self.bot.unban_chat_member.call_count, 2)
        announcement = self.bot.send_message.call_args.args[1]
        self.assertIn('теперь разбанен', announcement)

    def test_completed_ban_still_announces_after_expiry(self) -> None:
        birthday_at = self.start + DAY_SECONDS
        self.save(
            Operation(
                'gift_ban:7',
                'gift_ban',
                self.start,
                (7,),
                date(2027, 1, 2),
                age=25,
                expires_at=birthday_at,
            )
        )
        self.bot.get_chat.side_effect = [Timeout(), Mock(username='friend')]
        self.run_through(self.start)
        self.bot.send_message.assert_not_called()

        self.advance(birthday_at)
        self.run_through(birthday_at)
        self.bot.ban_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)
        self.bot.send_message.assert_called_once()

    def test_chat_delay_preserves_failure_count(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25))
        with SchedulerState(self.path) as state:
            state.retry('birthday:7', self.start + 5)
            state.defer('birthday:7', self.start + 10)
            pending = state.next_operation()
            self.assertEqual(pending.failures, 1)
            self.assertEqual(pending.next_attempt_at, self.start + 10)

    def test_resume_skips_expired_ban_and_recovers_due_unban(self) -> None:
        ban_at = self.start - DAY_SECONDS
        unban_at = self.start + DAY_SECONDS
        self.save(
            Operation(
                'gift_ban:7',
                'gift_ban',
                ban_at,
                (7,),
                OCCASION,
                25,
                expires_at=self.start,
            ),
            Operation('gift_unban:7', 'gift_unban', unban_at, (7,), OCCASION),
        )
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.advance(self.start + 3 * DAY_SECONDS)
        self.run_through(self.now)
        self.bot.ban_chat_member.assert_not_called()
        self.bot.get_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)
        self.bot.unban_chat_member.assert_called_once_with(
            GIFT_CHAT_ID, 7, only_if_banned=True
        )

    def test_shutdown_checkpoints_current_message(self) -> None:
        self.save(
            Operation('new_year:2027:zone', 'new_year', self.start, (7,), OCCASION)
        )

        def send_and_stop(*args: object, **kwargs: object) -> bool:
            self.stopped.set()
            return True

        self.bot.send_message.side_effect = send_and_stop
        self.run_through(self.start)
        self.assertEqual(self.bot.send_message.call_count, 1)
        self.bot.send_message.side_effect = None
        self.stopped.clear()
        self.run_through(self.start + 2)
        self.assertEqual(self.bot.send_message.call_count, 1)
        self.run_through(self.start + 3)
        self.assertEqual(self.bot.send_message.call_count, 2)
        self.assertEqual(self.bot.send_message.call_args.args[1], '\U0001f389')

    def test_missing_calendar_after_ban_still_unbans(self) -> None:
        path = Path(celebration_schedule.BIRTHDAYS_DATA_FILE)
        path.write_text('{"2000-01-04": 7}', encoding='utf-8')
        self.run_through(self.start)
        with SchedulerState(self.path) as state:
            self.assertEqual(state.planned_until(), self.start + DAY_SECONDS)
            self.assertEqual(state.next_operation().operation.kind, 'gift_unban')
        path.unlink()
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.advance(self.start + 4 * DAY_SECONDS)
        self.run_through(self.now)
        self.bot.unban_chat_member.assert_called_once_with(
            GIFT_CHAT_ID, 7, only_if_banned=True
        )

    def test_recovers_old_completed_ban_without_calendar(self) -> None:
        key = 'gift_ban:2027-01-02:7'
        self.save(Operation(key, 'gift_ban', self.start, (7,), date(2027, 1, 2)))
        with SchedulerState(self.path) as state:
            state.checkpoint(key, 1, complete=True)
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.advance(self.start + 2 * DAY_SECONDS)
        self.run_through(self.now)
        self.run_through(self.now + 1)
        self.bot.unban_chat_member.assert_called_once()

    def test_unknown_jobs_are_rejected_once_before_delivery(self) -> None:
        self.save(
            Operation('a', 'unknown', self.start, (7,), OCCASION),
            Operation('b', 'unknown', self.start, (7,), OCCASION),
            Operation('c', 'birthday', self.start, (8,), OCCASION),
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages('b', (ScheduledMessage('bad', 'bad'),))
        with patch('scheduler_state.logger') as log:
            self.run_through(self.start)
            self.run_through(self.start + 5)
            self.assertEqual(log.error.call_count, 2)
        self.bot.get_chat_member.assert_not_called()
        self.assertEqual(self.bot.send_message.call_count, 3)

    def test_failed_reminder_cannot_block_main_chat(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION))

        def send(chat_id, text, **kwargs):
            if chat_id == GIFT_CHAT_ID:
                raise ApiTelegramException(
                    'sendMessage',
                    Mock(),
                    {
                        'error_code': 403,
                        'description': 'Forbidden',
                    },
                )
            return True

        self.bot.send_message.side_effect = send
        self.run_through(self.start + 10)
        self.run_through(self.start + 20)
        self.assertEqual(
            [c.args[0] for c in self.bot.send_message.call_args_list],
            [GIFT_CHAT_ID, MAIN_CHAT_ID, MAIN_CHAT_ID],
        )
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())
            state.db.execute('UPDATE operations SET failure_reason = NULL')
            state.db.commit()
        self.bot.send_message.side_effect = None
        self.run_through(self.start + 21)
        self.assertEqual(self.bot.send_message.call_args.args[0], GIFT_CHAT_ID)

    def test_legacy_birthday_resumes_without_duplicate_messages(self) -> None:
        messages = (
            ScheduledMessage(GIFT_CHAT_ID, 'gift'),
            ScheduledMessage(MAIN_CHAT_ID, 'main'),
            ScheduledMessage(MAIN_CHAT_ID, 'cake'),
        )
        for index in range(4):
            with self.subTest(index=index):
                key = f'birthday:{index}'
                self.save(Operation(key, 'birthday', self.now, (7,), OCCASION))
                with SchedulerState(self.path) as state:
                    state.prepare_messages(key, messages)
                    state.checkpoint(key, index, complete=index == 3)
                self.bot.reset_mock()
                self.run_through(self.now + 15)
                self.run_through(self.now + 15)
                sends = self.bot.send_message.call_args_list
                self.assertEqual(
                    [c.args[1] for c in sends], [m.text for m in messages[index:]]
                )

    def test_unban_retries_permission_error_after_restart(self) -> None:
        self.save(Operation('gift_unban:7', 'gift_unban', self.start, (7,), OCCASION))
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.bot.unban_chat_member.side_effect = [
            ApiTelegramException(
                'unbanChatMember',
                Mock(),
                {
                    'error_code': 403,
                    'description': 'Forbidden',
                },
            ),
            True,
        ]
        self.run_through(self.start)
        self.run_through(self.start + 5)
        self.assertEqual(self.bot.unban_chat_member.call_count, 2)
        self.bot.send_message.assert_called_once()

    def test_unknown_delivery_error_retries(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION))
        self.bot.send_message.side_effect = [
            ApiTelegramException(
                'sendMessage',
                Mock(),
                {
                    'error_code': 403,
                    'description': 'Unexpected response',
                },
            ),
            True,
            True,
            True,
        ]
        self.run_through(self.start + 6)
        self.assertEqual(self.bot.send_message.call_count, 4)

    def test_missing_user_keeps_birthday_greetings_readable(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION))
        self.bot.get_chat.side_effect = ApiTelegramException(
            'getChat',
            Mock(),
            {
                'error_code': 400,
                'description': 'Bad Request: chat not found',
            },
        )
        self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 3)
        for sent in self.bot.send_message.call_args_list:
            self.assertNotIn('None', sent.args[1])

    def test_manual_ban_is_lifted_even_with_preparation_disabled(self) -> None:
        path = Path(celebration_schedule.BIRTHDAYS_DATA_FILE)
        path.write_text('{"2000-01-01": 7}', encoding='utf-8')
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.advance(self.start + DAY_SECONDS)
        with patch.object(celebration_schedule, 'GIFT_PREP_DAYS', 0):
            self.run_through(self.now)
        self.bot.ban_chat_member.assert_not_called()
        self.bot.unban_chat_member.assert_called_once_with(
            GIFT_CHAT_ID, 7, only_if_banned=True
        )

    def test_recovery_skips_expired_unban(self) -> None:
        key = 'gift_ban:2026-01-02:7'
        self.save(Operation(key, 'gift_ban', self.start, (7,), date(2026, 1, 2)))
        with SchedulerState(self.path) as state:
            state.checkpoint(key, 1, complete=True)
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.run_through(self.start)
        self.bot.get_chat_member.assert_not_called()
        self.bot.unban_chat_member.assert_not_called()

    def test_reminder_and_main_messages_commit_together(self) -> None:
        key = 'birthday:7'
        self.save(Operation(key, 'birthday', self.start, (7,), OCCASION))
        with SchedulerState(self.path) as state:
            state.db.execute('''
                CREATE TEMP TRIGGER fail_prepare BEFORE UPDATE ON operations
                BEGIN SELECT RAISE(ABORT, 'failed preparation'); END
            ''')
            with self.assertRaises(sqlite3.IntegrityError):
                state.prepare_messages(
                    key,
                    (ScheduledMessage(MAIN_CHAT_ID, 'hello'),),
                    reminder=ScheduledMessage(GIFT_CHAT_ID, 'gift'),
                )
            self.assertIsNone(state.next_operation().messages)
            count = state.db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]
            self.assertEqual(count, 1)

    def test_corrected_birthday_supersedes_earlier_unban(self) -> None:
        path = Path(celebration_schedule.BIRTHDAYS_DATA_FILE)
        path.write_text('{"2000-01-04": 7}', encoding='utf-8')
        self.run_through(self.start)
        self.bot.get_chat_member.return_value.status = 'kicked'
        path.write_text('{"2000-01-06": 7}', encoding='utf-8')
        self.run_through(self.start + 2 * DAY_SECONDS)
        self.run_through(self.start + 5 * DAY_SECONDS)
        self.bot.unban_chat_member.assert_not_called()
        self.run_through(self.start + 6 * DAY_SECONDS)
        self.bot.unban_chat_member.assert_called_once_with(
            GIFT_CHAT_ID, 7, only_if_banned=True
        )

    def test_recovered_leap_birthday_uses_original_birth_date(self) -> None:
        path = Path(celebration_schedule.BIRTHDAYS_DATA_FILE)
        path.write_text('{"2000-02-29": 7}', encoding='utf-8')
        key = 'gift_ban:2027-02-28:7'
        self.save(Operation(key, 'gift_ban', self.start, (7,), date(2027, 2, 28), 27))
        with SchedulerState(self.path) as state:
            state.checkpoint(key, 1, complete=True)
            celebration_schedule.recover_unbans(state, self.start)
            expected = datetime(2028, 2, 26, 6, tzinfo=UTC).timestamp()
            self.assertEqual(state.next_operation().operation.expires_at, expected)

    def test_late_birthday_skips_gift_reminder(self) -> None:
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + DAY_SECONDS,
            )
        )
        self.advance(self.start + 64800)
        self.run_through(self.now + 3)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(
            sends,
            [
                (
                    MAIN_CHAT_ID,
                    'Немного с опозданием, но с днём рождения и 25-летием, @friend!',
                ),
                (MAIN_CHAT_ID, '\U0001f382'),
            ],
        )
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())

    def test_prepared_gift_reminder_is_skipped_when_late(self) -> None:
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + DAY_SECONDS,
            )
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages(
                'birthday:7',
                (ScheduledMessage(MAIN_CHAT_ID, 'greeting'),),
                reminder=ScheduledMessage(GIFT_CHAT_ID, 'gift'),
            )
        self.advance(self.start + 64800)
        self.run_through(self.now)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(sends, [(MAIN_CHAT_ID, 'greeting')])
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())

    def test_birthday_on_time_boundary_sends_normal_greeting_and_reminder(self) -> None:
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + DAY_SECONDS,
            )
        )
        self.advance(self.start + LATE_AFTER_SECONDS - 1)
        self.run_through(self.now + 3)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(
            sends,
            [
                (
                    GIFT_CHAT_ID,
                    'У @friend сегодня день рождения, не забудьте отправить подарки!',
                ),
                (
                    MAIN_CHAT_ID,
                    'Поздравляю с днём рождения и 25-летием, @friend!',
                ),
                (MAIN_CHAT_ID, '\U0001f382'),
            ],
        )

    def test_late_birthday_without_mention_is_readable(self) -> None:
        self.bot.get_chat.side_effect = ApiTelegramException(
            'getChat',
            Mock(),
            {
                'error_code': 400,
                'description': 'Bad Request: chat not found',
            },
        )
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + DAY_SECONDS,
            )
        )
        self.advance(self.start + DAY_SECONDS - 1)
        self.run_through(self.now + 3)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(
            sends,
            [
                (MAIN_CHAT_ID, 'Немного с опозданием, но с днём рождения! 🎉'),
                (MAIN_CHAT_ID, '\U0001f382'),
            ],
        )

    def test_expired_greetings_are_skipped_with_explicit_and_legacy_expiry(
        self,
    ) -> None:
        self.save(
            Operation(
                'birthday:explicit',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + 2 * DAY_SECONDS,
            ),
            Operation(
                'birthday:legacy',
                'birthday',
                self.start,
                (8,),
                OCCASION,
                26,
            ),
            Operation(
                'new_year:explicit',
                'new_year',
                self.start + DAY_SECONDS,
                (7,),
                OCCASION,
                expires_at=self.start + 2 * DAY_SECONDS,
            ),
            Operation(
                'new_year:legacy',
                'new_year',
                self.start + DAY_SECONDS,
                (7,),
                OCCASION,
            ),
        )
        self.advance(self.start + 2 * DAY_SECONDS)
        self.run_through(self.now)

        self.bot.get_chat.assert_not_called()
        self.bot.send_message.assert_not_called()
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())

    def test_birthday_still_sends_late_between_one_and_two_days(self) -> None:
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
            ),
            Operation(
                'new_year:2027:zone',
                'new_year',
                self.start,
                (7,),
                OCCASION,
            ),
        )
        # At 2d - 1s: New Year (1d expiry) is skipped, birthday (2d expiry) sends late.
        self.advance(self.start + 2 * DAY_SECONDS - 1)
        self.run_through(self.now + 3)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(
            sends,
            [
                (
                    MAIN_CHAT_ID,
                    'Немного с опозданием, но с днём рождения и 25-летием, @friend!',
                ),
                (MAIN_CHAT_ID, '\U0001f382'),
            ],
        )
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())

    def test_cake_still_sends_after_expiry_once_greeting_was_sent(self) -> None:
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=self.start + DAY_SECONDS,
            )
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages(
                'birthday:7',
                (
                    ScheduledMessage(MAIN_CHAT_ID, 'greeting'),
                    ScheduledMessage(MAIN_CHAT_ID, '\U0001f382'),
                ),
            )
            state.checkpoint('birthday:7', 1)
        self.advance(self.start + DAY_SECONDS + 10)
        self.run_through(self.now)

        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(sends, [(MAIN_CHAT_ID, '\U0001f382')])

    def test_gift_reminder_inherits_birthday_expiry(self) -> None:
        expires = self.start + DAY_SECONDS
        self.save(
            Operation(
                'birthday:7',
                'birthday',
                self.start,
                (7,),
                OCCASION,
                25,
                expires_at=expires,
            )
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages(
                'birthday:7',
                (ScheduledMessage(MAIN_CHAT_ID, 'greeting'),),
                reminder=ScheduledMessage(GIFT_CHAT_ID, 'gift'),
            )
            reminder = state.next_operation()
            assert reminder is not None
            self.assertEqual(reminder.operation.kind, 'gift_reminder')
            self.assertEqual(reminder.operation.expires_at, expires)

    def test_chat_limit_persists_across_restart_without_blocking_other_chat(
        self,
    ) -> None:
        self.save(
            Operation('a', 'new_year', self.start, (7,), OCCASION),
            Operation('b', 'new_year', self.start + 0.1, (7,), OCCASION),
            Operation('c', 'gift_unban', self.start + 0.2, (7,), OCCASION),
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages('a', (ScheduledMessage(MAIN_CHAT_ID, 'a'),))
            state.prepare_messages('b', (ScheduledMessage(MAIN_CHAT_ID, 'b'),))
            state.prepare_messages('c', (ScheduledMessage(GIFT_CHAT_ID, 'c'),))

        self.run_through(self.start + 1)
        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        self.assertEqual(
            sends,
            [
                (MAIN_CHAT_ID, 'a'),
                (GIFT_CHAT_ID, 'c'),
            ],
        )
        self.run_through(self.start + 3)
        self.assertEqual(
            self.bot.send_message.call_args_list[-1].args,
            (MAIN_CHAT_ID, 'b'),
        )

    def test_rate_limit_without_retry_after_and_backward_clock_jump(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION))
        limited = ApiTelegramException(
            'getChat',
            Mock(),
            {
                'error_code': 429,
                'description': 'Too Many Requests',
            },
        )
        self.bot.get_chat.side_effect = [limited, Mock(username='friend')]
        self.run_through(self.start)
        # Backward wall-clock jump must not shorten the active 5s backoff.
        self.now = self.start - 30
        self.elapsed += 2
        self.run_through(self.now)
        self.assertEqual(self.bot.get_chat.call_count, 1)
        self.elapsed += 3
        self.now = self.start + 5
        self.run_through(self.now)
        self.assertEqual(self.bot.get_chat.call_count, 2)

    def test_permanent_400_and_403_delivery_errors_stop_retrying(self) -> None:
        for description, code in (
            ("Bad Request: can't parse entities", 400),
            ('Bad Request: chat not found', 400),
            ('Forbidden: bot was blocked by the user', 403),
        ):
            with self.subTest(code=code, description=description):
                key = f'job:{code}:{description}'
                self.save(Operation(key, 'birthday', self.now, (7,), OCCASION))
                with SchedulerState(self.path) as state:
                    state.prepare_messages(
                        key, (ScheduledMessage(MAIN_CHAT_ID, 'hello'),)
                    )
                self.bot.reset_mock()
                self.bot.send_message.side_effect = ApiTelegramException(
                    'sendMessage',
                    Mock(),
                    {'error_code': code, 'description': description},
                )
                self.run_through(self.now + 60)
                self.assertEqual(self.bot.send_message.call_count, 1)
                with SchedulerState(self.path) as state:
                    self.assertIsNone(state.next_operation())

    def test_falsy_send_message_result_retries(self) -> None:
        self.save(Operation('birthday:7', 'birthday', self.start, (7,), OCCASION))
        with SchedulerState(self.path) as state:
            state.prepare_messages(
                'birthday:7', (ScheduledMessage(MAIN_CHAT_ID, 'hello'),)
            )
        self.bot.send_message.side_effect = [False, True]
        self.run_through(self.start)
        self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 2)

    def test_gift_membership_noops_when_already_in_target_state(self) -> None:
        self.save(Operation('gift_ban:7', 'gift_ban', self.start, (7,), OCCASION))
        self.bot.get_chat_member.return_value.status = 'kicked'
        self.run_through(self.start)
        self.bot.ban_chat_member.assert_not_called()
        self.bot.send_message.assert_not_called()

        self.bot.reset_mock()
        self.save(Operation('gift_unban:8', 'gift_unban', self.start, (8,), OCCASION))
        self.bot.get_chat_member.return_value.status = 'member'
        self.run_through(self.start)
        self.bot.unban_chat_member.assert_not_called()
        self.bot.send_message.assert_not_called()

    def test_ban_notice_uses_membership_change_time_not_current_time(self) -> None:
        occasion = date(2027, 1, 4)
        self.save(
            Operation(
                'gift_ban:7',
                'gift_ban',
                self.start,
                (7,),
                occasion,
                25,
                expires_at=self.start + 3 * DAY_SECONDS,
            )
        )
        self.bot.get_chat.side_effect = [Timeout(), Mock(username='friend')]
        self.run_through(self.start)
        self.bot.ban_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)

        self.advance(self.start + DAY_SECONDS)
        self.run_through(self.now)
        self.assertIn('Через 3 дня', self.bot.send_message.call_args.args[1])

    def test_recover_unbans_skips_corrupt_gift_ban_row(self) -> None:
        with SchedulerState(self.path) as state:
            state.save_plan(
                [Operation('gift_ban:bad', 'gift_ban', self.start, (7,), OCCASION)],
                self.start + DAY_SECONDS,
            )
            with state.db:
                state.db.execute(
                    "UPDATE operations SET user_ids = '[]' WHERE key = 'gift_ban:bad'"
                )
        with self.assertLogs('scheduler_state', level='ERROR'):
            self.run_through(self.start)

    def test_shutdown_during_new_year_mention_lookup_leaves_job_unprepared(
        self,
    ) -> None:
        self.save(
            Operation('new_year:2027:zone', 'new_year', self.start, (6, 7), OCCASION)
        )

        def lookup_and_stop(user_id: int) -> Mock:
            self.stopped.set()
            return Mock(username='first')

        self.bot.get_chat.side_effect = lookup_and_stop
        self.run_through(self.start)
        self.bot.send_message.assert_not_called()
        with SchedulerState(self.path) as state:
            pending = state.next_operation()
            assert pending is not None
            self.assertIsNone(pending.messages)

    def test_new_year_looks_up_missing_private_chats_in_main_group(self) -> None:
        self.save(
            Operation('new_year:2027:zone', 'new_year', self.start, (6, 7, 8), OCCASION)
        )
        self.bot.get_chat.side_effect = [
            ApiTelegramException(
                'getChat',
                Mock(),
                {'error_code': 400, 'description': 'Bad Request: chat not found'},
            ),
            Mock(username='friend'),
            ApiTelegramException(
                'getChat', Mock(), {'error_code': 403, 'description': 'Forbidden'}
            ),
        ]
        self.bot.get_chat_member.side_effect = [
            Mock(status='member', user=Mock(username=None, first_name='A & B')),
            Mock(status='administrator', user=Mock(username='other')),
        ]
        self.run_through(self.start + 3)

        self.assertEqual(
            self.bot.get_chat_member.call_args_list,
            [call(MAIN_CHAT_ID, 6), call(MAIN_CHAT_ID, 8)],
        )
        greeting, emoji = self.bot.send_message.call_args_list
        self.assertEqual(
            greeting.args,
            (
                MAIN_CHAT_ID,
                'С НОВЫМ ГОДОМ, <a href="tg://user?id=6">A &amp; B</a>, @friend, @other!',
            ),
        )
        self.assertEqual(greeting.kwargs['parse_mode'], 'HTML')
        self.assertEqual(emoji.args, (MAIN_CHAT_ID, '🎉'))

    def test_new_year_bad_user_does_not_block_other_recipients(self) -> None:
        self.save(
            Operation('new_year:2027:zone', 'new_year', self.start, (6, 7), OCCASION)
        )
        self.bot.get_chat.side_effect = [
            ApiTelegramException(
                'getChat',
                Mock(),
                {'error_code': 400, 'description': 'Bad Request: USER_ID_INVALID'},
            ),
            Mock(username='friend'),
        ]
        self.bot.get_chat_member.side_effect = ApiTelegramException(
            'getChatMember',
            Mock(),
            {'error_code': 400, 'description': 'Bad Request: user not found'},
        )
        self.run_through(self.start + 3)
        greeting, emoji = self.bot.send_message.call_args_list
        self.assertEqual(greeting.args, (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ, @friend!'))
        self.assertEqual(emoji.args, (MAIN_CHAT_ID, '🎉'))

    def test_new_year_with_all_missing_users_sends_plain_greeting_once(self) -> None:
        self.save(
            Operation('new_year:2027:zone', 'new_year', self.start, (6, 7), OCCASION)
        )
        self.bot.get_chat.side_effect = ApiTelegramException(
            'getChat', Mock(), {'error_code': 403, 'description': 'Forbidden'}
        )
        self.bot.get_chat_member.side_effect = ApiTelegramException(
            'getChatMember', Mock(), {'error_code': 403, 'description': 'Forbidden'}
        )
        self.run_through(self.start)
        self.run_through(self.start + 3)
        self.run_through(self.start + 60)
        greeting, emoji = self.bot.send_message.call_args_list
        self.assertEqual(greeting.args, (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ!'))
        self.assertEqual(emoji.args, (MAIN_CHAT_ID, '🎉'))
        with SchedulerState(self.path) as state:
            self.assertIsNone(state.next_operation())

    def test_new_year_member_rate_limit_retries_after_restart(self) -> None:
        self.save(Operation('new_year:zone', 'new_year', self.start, (7,), OCCASION))
        self.bot.get_chat.side_effect = ApiTelegramException(
            'getChat',
            Mock(),
            {'error_code': 400, 'description': 'Bad Request: chat not found'},
        )
        self.bot.get_chat_member.side_effect = [
            ApiTelegramException(
                'getChatMember',
                Mock(),
                {
                    'error_code': 429,
                    'description': 'Too Many Requests',
                    'parameters': {'retry_after': 30},
                },
            ),
            Mock(status='member', user=Mock(username='friend')),
        ]
        self.run_through(self.start + 29)
        self.bot.send_message.assert_not_called()
        self.run_through(self.start + 30)
        self.assertEqual(
            self.bot.send_message.call_args.args,
            (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ, @friend!'),
        )

    def test_restart_recovers_only_unexpired_empty_new_year_jobs(self) -> None:
        self.save(
            Operation(
                'missed',
                'new_year',
                self.start - 60,
                (7,),
                OCCASION,
                expires_at=self.start - 60 + DAY_SECONDS,
            ),
            Operation('expired', 'new_year', self.start - DAY_SECONDS, (8,), OCCASION),
            Operation('sent', 'new_year', self.start - 120, (9,), OCCASION),
        )
        with SchedulerState(self.path) as state:
            state.prepare_messages('missed', ())
            state.prepare_messages('expired', ())
            state.prepare_messages('sent', (ScheduledMessage(MAIN_CHAT_ID, 'sent'),))
            state.checkpoint('sent', 1, complete=True)

        with self.assertLogs('scheduler_state', level='WARNING') as logs:
            self.run_through(self.start + 10)
        self.assertIn('Requeued unsent New Year greetings (count=1)', logs.output[0])
        self.run_through(self.start + 60)
        self.bot.get_chat.assert_called_once_with(7)
        greeting, emoji = self.bot.send_message.call_args_list
        self.assertEqual(greeting.args, (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ, @friend!'))
        self.assertEqual(emoji.args, (MAIN_CHAT_ID, '🎉'))
