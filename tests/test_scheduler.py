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
from scheduler import CelebrationScheduler, retry_delay
from scheduler_state import Operation, SchedulerState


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

    def test_partial_birthday_retries_in_order(self) -> None:
        self.save(
            Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25)
        )
        self.bot.send_message.side_effect = [
            ConnectionError(), True, Timeout(), True, True,
        ]
        self.run_through(self.start)
        self.assertEqual(self.bot.send_message.call_count, 1)
        self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 3)
        self.run_through(self.start + 14)

        sends = self.bot.send_message.call_args_list
        gift, gift_retry, main, main_retry, cake = sends
        self.assertEqual(gift, gift_retry)
        self.assertEqual(main, main_retry)
        self.assertEqual(gift.args, (
            GIFT_CHAT_ID,
            'У @friend сегодня день рождения, не забудьте отправить подарки!',
        ))
        self.assertEqual(main.args, (
            MAIN_CHAT_ID,
            'Поздравляю с днём рождения и 25-летием, @friend!',
        ))
        self.assertEqual(cake.args, (MAIN_CHAT_ID, '\U0001F382'))
        self.assertIsNone(cake.kwargs['parse_mode'])
        self.bot.get_chat.assert_called_once_with(7)

        # Move the wall clock back while keeping elapsed time fixed.
        self.now = self.start - 20
        self.run_through(self.start + 60)
        self.assertEqual(self.bot.send_message.call_count, 5)

    def test_new_year_starts_sending_at_midnight(self) -> None:
        due = self.start + 72.25
        self.save(
            Operation('new_year:2027:zone', 'new_year', due, (6, 7), OCCASION)
        )
        times: list[float] = []
        lookups: list[float] = []

        def lookup(user_id: int) -> Mock:
            lookups.append(self.now)
            self.advance(self.now + 1.5)
            if user_id == 6:
                raise ApiTelegramException('getChat', Mock(), {
                    'error_code': 403, 'description': 'Forbidden',
                })
            return Mock(username=None, first_name='A & B')

        def send(*args: object, **kwargs: object) -> bool:
            times.append(self.now)
            return True

        self.bot.get_chat.side_effect = lookup
        self.bot.send_message.side_effect = send
        self.run_through(due + 5)
        self.assertEqual(self.deadlines[:3], [due - 60, due, due + 3])
        self.assertEqual(lookups, [due - 60, due - 58.5])
        self.assertEqual(times, [due, due + 3])
        sends = [entry.args for entry in self.bot.send_message.call_args_list]
        greeting = 'С НОВЫМ ГОДОМ, <a href="tg://user?id=7">A &amp; B</a>!'
        self.assertEqual(sends, [
            (MAIN_CHAT_ID, greeting), (MAIN_CHAT_ID, '\U0001F389'),
        ])

    def test_new_year_runs_first_when_a_birthday_is_also_due(self) -> None:
        due = self.start + 60
        self.save(
            Operation('birthday:7', 'birthday', due, (7,), OCCASION, 25),
            Operation('new_year:2027:zone', 'new_year', due, (7,), OCCASION),
        )
        self.run_through(due)

        sends = self.bot.send_message.call_args_list
        self.assertEqual(
            sends[0].args, (MAIN_CHAT_ID, 'С НОВЫМ ГОДОМ, @friend!')
        )
        self.assertEqual(sends[1].args[0], GIFT_CHAT_ID)

    def test_rechecks_clock_after_adjustment_and_resume(self) -> None:
        due = self.start + 120
        self.save(
            Operation('new_year:2027:zone', 'new_year', due, (7,), OCCASION)
        )
        with SchedulerState(self.path) as state:
            next_operation = Mock(wraps=state.next_operation)
            self.enterContext(
                patch.object(state, 'next_operation', next_operation)
            )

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
        self.save(
            Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25)
        )
        with patch('scheduler.plan_celebrations', side_effect=OSError):
            self.run_through(self.start + 5)
        self.assertEqual(self.bot.send_message.call_count, 3)
        self.assertEqual(self.deadlines, [
            self.start + 3, self.start + 5, self.start + 15,
        ])

    def test_network_failures_back_off_exponentially(self) -> None:
        self.save(
            Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25)
        )
        self.bot.get_chat.side_effect = ConnectionError()
        self.run_through(self.start + 36)
        expected = [self.start + seconds for seconds in (5, 15, 35, 75)]
        self.assertEqual(self.deadlines, expected)
        self.assertEqual(self.bot.get_chat.call_count, 4)
        self.bot.send_message.assert_not_called()
        self.assertEqual(retry_delay(100), 900)

    def test_shared_rate_limit_survives_restart(self) -> None:
        self.save(
            Operation(
                'birthday:7', 'birthday', self.start, (7,), OCCASION, 25
            ),
            Operation(
                'birthday:8', 'birthday', self.start + 1, (8,), OCCASION, 26
            ),
        )
        limited = ApiTelegramException('getChat', Mock(), {
            'error_code': 429,
            'description': 'Too Many Requests',
            'parameters': {'retry_after': 45},
        })
        self.bot.get_chat.side_effect = [
            limited, Mock(username='friend'), Mock(username='friend'),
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
                'gift_ban:7', 'gift_ban', self.start, (7,), occasion, 25,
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
        self.save(Operation(
            'gift_ban:7', 'gift_ban', self.start, (7,), date(2027, 1, 2),
            age=25, expires_at=birthday_at,
        ))
        self.bot.get_chat.side_effect = [Timeout(), Mock(username='friend')]
        self.run_through(self.start)
        self.bot.send_message.assert_not_called()

        self.advance(birthday_at)
        self.run_through(birthday_at)
        self.bot.ban_chat_member.assert_called_once_with(GIFT_CHAT_ID, 7)
        self.bot.send_message.assert_called_once()

    def test_chat_delay_preserves_failure_count(self) -> None:
        self.save(
            Operation('birthday:7', 'birthday', self.start, (7,), OCCASION, 25)
        )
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
                'gift_ban:7', 'gift_ban', ban_at, (7,), OCCASION, 25,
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
            Operation(
                'new_year:2027:zone', 'new_year', self.start, (7,), OCCASION
            )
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
        self.assertEqual(self.bot.send_message.call_args.args[1], '\U0001F389')
