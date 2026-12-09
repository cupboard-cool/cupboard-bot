"""Run scheduled Telegram operations and save their progress."""

from collections.abc import Callable
from datetime import UTC, datetime
from logging import getLogger
from time import monotonic, time

from requests.exceptions import RequestException
from telebot import TeleBot
from telebot.apihelper import ApiException, ApiTelegramException

import birthday
import new_year
from celebration_schedule import daily_boundary, plan_celebrations
from config import GIFT_CHAT_ID
from functions import get_mention
from scheduler_state import (
    Message,
    Operation,
    PendingOperation,
    SchedulerState,
)

logger = getLogger(__name__)
CHAT_INTERVAL_SECONDS = 3.0
REQUEST_TIMEOUT_SECONDS = 15
INITIAL_RETRY_SECONDS = 5
MAX_RETRY_SECONDS = 900
MAX_RETRY_EXPONENT = 8

# Gift-chat steps are persisted in SQLite.
CHECK_MEMBERSHIP = 0
CHANGE_MEMBERSHIP = 1
ANNOUNCE_CHANGE = 2


def retry_delay(failures: int) -> float:
    """Return the delay after this attempt, given earlier failures."""
    exponent = min(failures, MAX_RETRY_EXPONENT)
    return min(MAX_RETRY_SECONDS, INITIAL_RETRY_SECONDS * 2**exponent)


class TelegramOperationRejected(Exception):
    """Signal that Telegram returned an unsuccessful result."""


class CelebrationScheduler:
    """Wait for due jobs and perform one saved step at a time."""

    def __init__(
        self,
        bot: TeleBot,
        state: SchedulerState,
        clock: Callable[[], float] = time,
        elapsed: Callable[[], float] = monotonic,
    ) -> None:
        self.bot = bot
        self.state = state
        self.clock = clock
        self.elapsed = elapsed

        now = clock()
        elapsed_now = elapsed()
        # Restore the saved UTC limits on the process's elapsed-time clock.
        self.chat_ready_elapsed = {
            chat_id: elapsed_now + (available_at - now)
            for chat_id, available_at in state.chat_limits(now).items()
        }
        self.rate_limited_until = state.rate_limited_until()
        rate_limit_remaining = max(0, self.rate_limited_until - now)
        self.rate_limit_elapsed = elapsed_now + rate_limit_remaining

    def run(
        self,
        wait: Callable[[float], bool],
        stopped: Callable[[], bool],
    ) -> None:
        """Plan or advance due work, then wait for a deadline or stop."""
        next_plan_at = self.clock()
        planning_failures = 0
        pending = self.state.next_operation()

        while not stopped():
            now = self.clock()
            if now >= next_plan_at:
                try:
                    now_utc = datetime.fromtimestamp(now, UTC)
                    next_plan_at = plan_celebrations(self.state, now_utc)
                except (OSError, ValueError, TypeError) as error:
                    delay = retry_delay(planning_failures)
                    next_plan_at = self.clock() + delay
                    planning_failures += 1
                    logger.error('Cannot plan celebrations yet: %s', error)
                else:
                    planning_failures = 0
                pending = self.state.next_operation()
                continue

            next_deadline = next_plan_at
            if pending is not None:
                elapsed_now = self.elapsed()
                rate_remaining = max(0, self.rate_limit_elapsed - elapsed_now)
                ready_at = max(
                    pending.ready_at,
                    self.rate_limited_until,
                    now + rate_remaining,
                )
                if ready_at <= now:
                    self._attempt_step(pending, stopped)
                    pending = self.state.next_operation()
                    continue
                next_deadline = min(next_deadline, ready_at)

            if wait(next_deadline):
                return

    def _attempt_step(
        self,
        pending: PendingOperation,
        stopped: Callable[[], bool],
    ) -> None:
        try:
            self._advance_step(pending, stopped)
        except (
            ApiException,
            RequestException,
            TelegramOperationRejected,
        ) as error:
            self._schedule_retry(pending, error)

    def _schedule_retry(
        self,
        pending: PendingOperation,
        error: Exception,
    ) -> None:
        delay = retry_delay(pending.failures)
        now = self.clock()
        shared_limit = None
        error_code = None

        if isinstance(error, ApiTelegramException):
            error_code = error.error_code
            if error_code == 429:
                parameters = error.result_json.get('parameters', {})
                delay = max(delay, parameters.get('retry_after', 0))
                shared_limit = now + delay
                self.rate_limited_until = shared_limit
                self.rate_limit_elapsed = self.elapsed() + delay

        key = pending.operation.key
        self.state.retry(key, now + delay, shared_limit)
        logger.warning(
            'Scheduled operation %s failed (%s), retrying in %g seconds',
            key,
            error_code or type(error).__name__,
            delay,
        )

    def _advance_step(
        self,
        pending: PendingOperation,
        stopped: Callable[[], bool],
    ) -> None:
        operation = pending.operation
        if pending.messages is not None:
            self._send_next_message(pending, pending.messages)
        elif operation.kind == 'new_year':
            self._prepare_new_year_messages(operation, stopped)
        elif operation.kind == 'birthday':
            user_id = operation.user_ids[0]
            mention = self._get_greeting_mention(user_id)
            messages = birthday.greeting_messages(mention, operation.age)
            self.state.prepare_messages(operation.key, messages)
        else:
            self._advance_gift_change(pending)

    def _send_next_message(
        self,
        pending: PendingOperation,
        messages: tuple[Message, ...],
    ) -> None:
        message = messages[pending.step]
        key = pending.operation.key
        chat_ready = self.chat_ready_elapsed.get(message.chat_id, 0)
        remaining = chat_ready - self.elapsed()
        if remaining > 0:
            self.state.defer(key, self.clock() + remaining)
            return

        sent = self.bot.send_message(
            message.chat_id,
            message.text,
            parse_mode=message.parse_mode,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if not sent:
            raise TelegramOperationRejected('send_message failed')

        next_step = pending.step + 1
        self.chat_ready_elapsed[message.chat_id] = (
            self.elapsed() + CHAT_INTERVAL_SECONDS
        )
        self.state.checkpoint(
            key,
            next_step,
            complete=next_step == len(messages),
            chat_limit=(
                message.chat_id,
                self.clock() + CHAT_INTERVAL_SECONDS,
            ),
        )

    def _prepare_new_year_messages(
        self,
        operation: Operation,
        stopped: Callable[[], bool],
    ) -> None:
        mentions: list[str] = []
        for user_id in operation.user_ids:
            if stopped():
                return
            mention = self._get_greeting_mention(user_id)
            if mention is not None:
                mentions.append(mention)

        messages = new_year.greeting_messages(mentions)
        self.state.prepare_messages(operation.key, messages)

    def _get_greeting_mention(self, user_id: int) -> str | None:
        return get_mention(
            self.bot,
            user_id,
            retry_errors=True,
            parse_mode='HTML',
        )

    def _advance_gift_change(self, pending: PendingOperation) -> None:
        operation = pending.operation
        user_id = operation.user_ids[0]
        should_ban = operation.kind == 'gift_ban'

        change_expired = (
            pending.step < ANNOUNCE_CHANGE
            and operation.expires is not None
            and self.clock() >= operation.expires
        )
        if change_expired:
            self.state.checkpoint(operation.key, pending.step, complete=True)
            return

        if pending.step == CHECK_MEMBERSHIP:
            member = self.bot.get_chat_member(GIFT_CHAT_ID, user_id)
            is_banned = member.status == 'kicked'
            # Save the intent before making a request we may have to retry.
            self.state.checkpoint(
                operation.key,
                CHANGE_MEMBERSHIP,
                complete=is_banned == should_ban,
            )
            return

        if pending.step == CHANGE_MEMBERSHIP:
            change_time = self.clock()
            if should_ban:
                changed = self.bot.ban_chat_member(GIFT_CHAT_ID, user_id)
            else:
                changed = self.bot.unban_chat_member(
                    GIFT_CHAT_ID,
                    user_id,
                    only_if_banned=True,
                )

            if not changed:
                raise TelegramOperationRejected(
                    'gift-chat membership change failed'
                )
            self.state.checkpoint(
                operation.key,
                ANNOUNCE_CHANGE,
                change_time=change_time,
            )
            return

        mention = self._get_greeting_mention(user_id)
        if should_ban:
            assert pending.change_time is not None
            changed_at = datetime.fromtimestamp(pending.change_time, UTC)
            change_day = daily_boundary(changed_at).date()
            prep_days = (operation.occasion - change_day).days
            message = birthday.ban_message(mention, prep_days, operation.age)
        else:
            message = birthday.unban_message(mention)
        self.state.prepare_messages(operation.key, (message,))
