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
from celebration_schedule import (
    daily_boundary,
    greeting_expires_at,
    plan_celebrations,
    recover_unbans,
)
from config import GIFT_CHAT_ID, MAIN_CHAT_ID
from mentions import get_mention
from scheduler_state import (
    Operation,
    PendingOperation,
    ScheduledMessage,
    SchedulerState,
)

logger = getLogger(__name__)
CHAT_INTERVAL_SECONDS = 3.0
REQUEST_TIMEOUT_SECONDS = 15
INITIAL_RETRY_SECONDS = 5
MAX_RETRY_SECONDS = 900
MAX_RETRY_EXPONENT = 8

FORBIDDEN_DELIVERIES = (
    'bot was blocked',
    'bot was kicked',
    'bot is not a member',
    'user is deactivated',
    'bot cannot send messages',
)
INVALID_DELIVERIES = (
    'chat not found',
    "can't parse entities",
    'message is too long',
    'message text is empty',
    'not enough rights to send',
)

# Gift-chat steps are persisted in SQLite.
CHECK_MEMBERSHIP = 0
CHANGE_MEMBERSHIP = 1
ANNOUNCE_CHANGE = 2

GREETING_KINDS = ('birthday', 'gift_reminder', 'new_year')
LATE_AFTER_SECONDS = 64800  # 18 hours (00:00 UTC from the due time at 06:00 UTC)


def retry_delay(failures: int) -> float:
    """Return the delay after this attempt, given earlier failures."""
    exponent = min(failures, MAX_RETRY_EXPONENT)
    return min(MAX_RETRY_SECONDS, INITIAL_RETRY_SECONDS * 2**exponent)


def delivery_failure(error: Exception) -> str | None:
    if not isinstance(error, ApiTelegramException):
        return None
    description = error.description.lower()
    if error.error_code == 403:
        forbidden = any(reason in description for reason in FORBIDDEN_DELIVERIES)
        if description == 'forbidden' or forbidden:
            return '403: delivery forbidden'
    if error.error_code == 400:
        for reason in INVALID_DELIVERIES:
            if reason in description:
                return f'400: {reason}'
    return None


class TelegramOperationRejected(Exception):
    """Signal that Telegram returned an unsuccessful result."""


class CelebrationScheduler:
    """Wait for due jobs and perform one saved step at a time."""

    def __init__(
        self,
        bot: TeleBot,
        state: SchedulerState,
        wall_clock: Callable[[], float] = time,
        monotonic_clock: Callable[[], float] = monotonic,
    ) -> None:
        self.bot = bot
        self.state = state
        self.wall_clock = wall_clock
        self.monotonic_clock = monotonic_clock

        now = wall_clock()
        monotonic_now = monotonic_clock()
        # Restore the saved UTC limits on the process's elapsed-time clock.
        self.chat_deadlines = {
            chat_id: monotonic_now + (available_at - now)
            for chat_id, available_at in state.chat_limits(now).items()
        }
        self.rate_limited_until = state.rate_limited_until()
        rate_limit_remaining = max(0, self.rate_limited_until - now)
        self.rate_limit_deadline = monotonic_now + rate_limit_remaining

    def run(
        self,
        wait: Callable[[float], bool],
        stopped: Callable[[], bool],
    ) -> None:
        """Plan or advance due work, then wait for a deadline or stop."""
        next_refresh_at = self.wall_clock()
        self.state.recover_empty_new_year_jobs(next_refresh_at)
        recover_unbans(self.state, next_refresh_at)
        planning_failures = 0
        pending = self.state.next_operation()

        while not stopped():
            now = self.wall_clock()
            if now >= next_refresh_at:
                next_refresh_at, planning_failures = self._refresh_calendar(
                    now, planning_failures
                )
                pending = self.state.next_operation()
                continue

            deadline = next_refresh_at
            if pending is not None:
                attempt_at = self._next_attempt_at(pending, now)
                if attempt_at <= now:
                    self._attempt_step(pending, stopped)
                    pending = self.state.next_operation()
                    continue
                deadline = min(deadline, attempt_at)

            if wait(deadline):
                return

    def _refresh_calendar(self, now: float, failures: int) -> tuple[float, int]:
        """Return the next refresh time and consecutive planning failures."""
        try:
            now_utc = datetime.fromtimestamp(now, UTC)
            next_check = plan_celebrations(self.state, now_utc)
        except (OSError, ValueError, TypeError) as error:
            retry_at = self.wall_clock() + retry_delay(failures)
            logger.error('Cannot plan celebrations yet: %s', error)
            return retry_at, failures + 1
        return next_check, 0

    def _next_attempt_at(self, pending: PendingOperation, now: float) -> float:
        # A wall-clock jump must not shorten Telegram's retry interval.
        remaining = max(0, self.rate_limit_deadline - self.monotonic_clock())
        return max(pending.next_attempt_at, self.rate_limited_until, now + remaining)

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
            reason = delivery_failure(error) if pending.messages else None
            if reason:
                self._reject(pending, reason)
            else:
                self._schedule_retry(pending, error)

    def _reject(self, pending: PendingOperation, reason: str) -> None:
        key = pending.operation.key
        self.state.reject(key, reason)
        logger.error('Stopped job %s at step %d: %s', key, pending.step, reason)

    def _schedule_retry(
        self,
        pending: PendingOperation,
        error: Exception,
    ) -> None:
        delay = retry_delay(pending.failures)
        now = self.wall_clock()
        shared_limit = None
        error_code = None

        if isinstance(error, ApiTelegramException):
            error_code = error.error_code
            if error_code == 429:
                parameters = error.result_json.get('parameters', {})
                delay = max(delay, parameters.get('retry_after', 0))
                shared_limit = now + delay
                self.rate_limited_until = shared_limit
                self.rate_limit_deadline = self.monotonic_clock() + delay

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

        if operation.kind in GREETING_KINDS and pending.step == 0:
            now = self.wall_clock()
            late_reminder = (
                operation.kind == 'gift_reminder'
                and now - operation.due_at >= LATE_AFTER_SECONDS
            )
            if now >= greeting_expires_at(operation) or late_reminder:
                self.state.checkpoint(operation.key, pending.step, complete=True)
                logger.info('Skipped expired job %s', operation.key)
                return

        if pending.messages is not None:
            self._send_next_message(pending)
        elif operation.kind == 'gift_reminder':
            self._reject(pending, 'Missing prepared reminder')
        elif operation.kind == 'birthday':
            self._prepare_birthday_messages(operation)
        elif operation.kind == 'new_year':
            self._prepare_new_year_messages(operation, stopped)
        elif operation.kind in ('gift_ban', 'gift_unban'):
            self._advance_gift_change(pending)

    def _send_next_message(self, pending: PendingOperation) -> None:
        messages = pending.messages
        assert messages is not None
        message_index = pending.step
        message = messages[message_index]
        key = pending.operation.key
        chat_ready = self.chat_deadlines.get(message.chat_id, 0)
        remaining = chat_ready - self.monotonic_clock()
        if remaining > 0:
            self.state.defer(key, self.wall_clock() + remaining)
            return

        sent = self.bot.send_message(
            message.chat_id,
            message.text,
            parse_mode=message.parse_mode,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if not sent:
            raise TelegramOperationRejected('send_message failed')

        next_index = message_index + 1
        self.chat_deadlines[message.chat_id] = (
            self.monotonic_clock() + CHAT_INTERVAL_SECONDS
        )
        self.state.checkpoint(
            key,
            next_index,
            complete=next_index == len(messages),
            chat_limit=(
                message.chat_id,
                self.wall_clock() + CHAT_INTERVAL_SECONDS,
            ),
        )

    def _prepare_birthday_messages(self, operation: Operation) -> None:
        mention = self._get_greeting_mention(operation.user_ids[0])
        late = self.wall_clock() - operation.due_at >= LATE_AFTER_SECONDS
        reminder, greeting, cake = birthday.greeting_messages(
            mention, operation.age, late=late
        )
        self.state.prepare_messages(
            operation.key, (greeting, cake), reminder=None if late else reminder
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
            mention = self._get_greeting_mention(user_id, fallback_chat_id=MAIN_CHAT_ID)
            if mention is not None:
                mentions.append(mention)

        if len(mentions) < len(operation.user_ids):
            logger.warning(
                'Resolved %d of %d mentions for %s',
                len(mentions),
                len(operation.user_ids),
                operation.key,
            )
        messages = new_year.greeting_messages(mentions)
        self.state.prepare_messages(operation.key, messages)

    def _get_greeting_mention(
        self, user_id: int, *, fallback_chat_id: str | None = None
    ) -> str | None:
        return get_mention(
            self.bot,
            user_id,
            retry_errors=True,
            parse_mode='HTML',
            fallback_chat_id=fallback_chat_id,
        )

    def _advance_gift_change(self, pending: PendingOperation) -> None:
        operation = pending.operation
        user_id = operation.user_ids[0]
        should_ban = operation.kind == 'gift_ban'

        membership_stage = pending.step
        if membership_stage < ANNOUNCE_CHANGE:
            now = self.wall_clock()
            expired = operation.expires_at is not None and now >= operation.expires_at
            superseded = not should_ban and self.state.has_later_gift_window(
                operation, now
            )
            if expired or superseded:
                self.state.checkpoint(operation.key, membership_stage, complete=True)
                return

        if membership_stage == CHECK_MEMBERSHIP:
            member = self.bot.get_chat_member(GIFT_CHAT_ID, user_id)
            is_banned = member.status == 'kicked'
            self.state.checkpoint(
                operation.key,
                CHANGE_MEMBERSHIP,
                complete=is_banned == should_ban,
            )
            return

        if membership_stage == CHANGE_MEMBERSHIP:
            changed_at = self.wall_clock()
            self._change_membership(user_id, should_ban)
            self.state.checkpoint(
                operation.key,
                ANNOUNCE_CHANGE,
                membership_changed_at=changed_at,
            )
            return

        notice = self._membership_notice(pending)
        self.state.prepare_messages(operation.key, (notice,))

    def _change_membership(self, user_id: int, should_ban: bool) -> None:
        if should_ban:
            changed = self.bot.ban_chat_member(GIFT_CHAT_ID, user_id)
        else:
            changed = self.bot.unban_chat_member(
                GIFT_CHAT_ID,
                user_id,
                only_if_banned=True,
            )

        if not changed:
            raise TelegramOperationRejected('gift-chat membership change failed')

    def _membership_notice(self, pending: PendingOperation) -> ScheduledMessage:
        operation = pending.operation
        mention = self._get_greeting_mention(operation.user_ids[0])
        if operation.kind == 'gift_ban':
            assert pending.membership_changed_at is not None
            changed_at = datetime.fromtimestamp(pending.membership_changed_at, UTC)
            change_day = daily_boundary(changed_at).date()
            prep_days = (operation.occasion - change_day).days
            return birthday.ban_message(mention, prep_days, operation.age)

        return birthday.unban_message(mention)
