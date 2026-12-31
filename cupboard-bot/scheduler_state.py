"""Store planned celebrations and delivery checkpoints in SQLite."""

import json
import os
import sqlite3
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from logging import getLogger
from pathlib import Path
from types import TracebackType
from typing import Literal, NamedTuple, Self, get_args

logger = getLogger(__name__)

OperationKind = Literal[
    'birthday', 'gift_ban', 'gift_unban', 'new_year', 'gift_reminder'
]
NEW_YEAR_PREP_SECONDS = 60
SCHEMA_FILE = Path(__file__).with_name('scheduler_schema.sql')


@contextmanager
def scheduler_lock(path: str) -> Generator[None, None, None]:
    """Hold the database lock until this bot process shuts down."""
    database = Path(path).resolve()
    lock_path = database.with_name(f'{database.name}.lock')
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a+b') as file:
        try:
            if os.name == 'nt':
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError(
                f'Cannot lock {lock_path}. Use one bot process per scheduler database.'
            ) from error
        yield


@dataclass(frozen=True)
class Operation:
    """Describe a celebration job and its original deadline."""

    key: str
    kind: OperationKind
    due_at: float
    user_ids: tuple[int, ...]
    occasion: date
    age: int = 0
    expires_at: float | None = None

    @property
    def first_attempt_at(self) -> float:
        """Return when the scheduler can begin the job."""
        if self.kind == 'new_year':
            return self.due_at - NEW_YEAR_PREP_SECONDS
        return self.due_at


class ScheduledMessage(NamedTuple):
    """Describe one Telegram message in a job's ordered sequence."""

    chat_id: str
    text: str
    parse_mode: str | None = None


@dataclass(frozen=True)
class PendingOperation:
    """Describe where the scheduler should resume an unfinished job."""

    operation: Operation
    next_attempt_at: float
    step: int
    failures: int
    messages: tuple[ScheduledMessage, ...] | None
    membership_changed_at: float | None


def _read_operation(row: sqlite3.Row) -> Operation:
    user_ids = tuple(json.loads(row['user_ids']))
    if not user_ids:
        raise ValueError('Missing recipients')
    return Operation(
        key=row['key'],
        kind=row['kind'],
        due_at=row['due'],
        user_ids=user_ids,
        occasion=date.fromisoformat(row['occasion']),
        age=row['age'],
        expires_at=row['expires'],
    )


def _decode_messages(stored: str) -> tuple[ScheduledMessage, ...]:
    return tuple(ScheduledMessage(*item) for item in json.loads(stored))


def _read_pending_operation(row: sqlite3.Row) -> PendingOperation:
    stored = row['messages']
    messages = _decode_messages(stored) if stored is not None else None
    if messages is not None and not 0 <= row['step'] < len(messages):
        raise ValueError('Invalid message index')

    return PendingOperation(
        operation=_read_operation(row),
        next_attempt_at=row['ready_at'],
        step=row['step'],
        failures=row['failures'],
        messages=messages,
        membership_changed_at=row['change_time'],
    )


class SchedulerState:
    """Read and update the database used by the scheduler worker."""

    def __init__(self, path: str) -> None:
        schema = SCHEMA_FILE.read_text(encoding='utf-8')
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        try:
            with self.db:
                self.db.executescript('BEGIN;\n' + schema)
                columns = self.db.execute('PRAGMA table_info(operations)')
                if 'failure_reason' not in {row['name'] for row in columns}:
                    self.db.execute(
                        'ALTER TABLE operations ADD COLUMN failure_reason TEXT'
                    )
                self._split_legacy_birthdays()
        except BaseException:
            self.close()
            raise

    def _split_legacy_birthdays(self) -> None:
        """Only the reminder can have outstanding retries at legacy index zero."""
        rows = self.db.execute(
            """
            SELECT key, messages, failures FROM operations
            WHERE kind = 'birthday' AND completed = 0 AND failure_reason IS NULL
                AND step = 0 AND messages IS NOT NULL
            """
        ).fetchall()
        for row in rows:
            try:
                messages = _decode_messages(row['messages'])
            except (TypeError, ValueError):
                # Selection pauses malformed rows outside the upgrade transaction.
                continue
            if len(messages) != 3:
                continue
            self._insert_gift_reminder(row['key'], messages[0], row['failures'])
            self.db.execute(
                """
                UPDATE operations
                SET messages = ?, failures = 0, ready_at = due
                WHERE key = ?
                """,
                (json.dumps(messages[1:], ensure_ascii=False), row['key']),
            )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the worker's database connection."""
        self.db.close()

    def planned_until(self) -> float | None:
        """Return the end of the last saved calendar window."""
        row = self.db.execute(
            'SELECT planned_until FROM scheduler WHERE id = 1'
        ).fetchone()
        return row['planned_until']

    def rate_limited_until(self) -> float:
        """Return the saved expiry of the shared Telegram rate limit."""
        row = self.db.execute(
            'SELECT rate_limited_until FROM scheduler WHERE id = 1'
        ).fetchone()
        return row['rate_limited_until']

    def chat_limits(self, now: float) -> dict[str, float]:
        """Return the send deadlines that still apply to individual chats."""
        rows = self.db.execute(
            """
            SELECT chat_id, available_at
            FROM chat_limits
            WHERE available_at > ?
            """,
            (now,),
        )
        return dict(rows)

    def recover_empty_new_year_jobs(self, now: float) -> None:
        """Older versions completed jobs without sending when no names resolved."""
        with self.db:
            result = self.db.execute(
                """
                UPDATE operations
                SET completed = 0, messages = NULL, ready_at = due - ?
                WHERE kind = 'new_year' AND completed = 1 AND step = 0
                    AND messages = '[]' AND failure_reason IS NULL
                    AND COALESCE(expires, due + 86400) > ?
                """,
                (NEW_YEAR_PREP_SECONDS, now),
            )
        if result.rowcount:
            logger.warning(
                'Requeued unsent New Year greetings (count=%d)', result.rowcount
            )

    def bans_without_unban(self) -> list[Operation]:
        rows = self.db.execute(
            """
            SELECT * FROM operations AS ban
            WHERE ban.kind = 'gift_ban' AND NOT EXISTS (
                SELECT 1 FROM operations
                WHERE kind = 'gift_unban' AND occasion = ban.occasion
                    AND user_ids = ban.user_ids
            )
            """
        )
        bans = []
        for row in rows:
            try:
                bans.append(_read_operation(row))
            except (TypeError, ValueError):
                logger.error('Cannot recover invalid gift ban %s', row['key'])
        return bans

    def has_later_gift_window(self, unban: Operation, now: float) -> bool:
        """A completed ban still protects the chat until its paired unban."""
        row = self.db.execute(
            """
            SELECT 1 FROM operations AS ban
            JOIN operations AS release
                ON release.user_ids = ban.user_ids AND release.occasion = ban.occasion
            WHERE ban.kind = 'gift_ban' AND release.kind = 'gift_unban'
                AND ban.user_ids = ? AND ban.occasion > ?
                AND ban.due <= ? AND release.due > ?
            LIMIT 1
            """,
            (json.dumps(unban.user_ids), unban.occasion.isoformat(), now, now),
        ).fetchone()
        return row is not None

    def reject(self, key: str, reason: str) -> None:
        with self.db:
            self.db.execute(
                'UPDATE operations SET failure_reason = ? WHERE key = ?',
                (reason, key),
            )

    def save_plan(
        self, operations: Iterable[Operation], until: float | None = None
    ) -> None:
        """Save new jobs and advance calendar coverage atomically."""
        rows = (
            {
                'key': operation.key,
                'kind': operation.kind,
                'due': operation.due_at,
                'user_ids': json.dumps(operation.user_ids),
                'occasion': operation.occasion.isoformat(),
                'age': operation.age,
                'expires': operation.expires_at,
                'ready_at': operation.first_attempt_at,
            }
            for operation in operations
        )

        with self.db:
            self.db.executemany(
                """
                INSERT INTO operations (
                    key, kind, due, user_ids, occasion, age, expires, ready_at
                )
                VALUES (
                    :key, :kind, :due, :user_ids, :occasion, :age, :expires,
                    :ready_at
                )
                ON CONFLICT (key) DO NOTHING
                """,
                rows,
            )
            if until is None:
                return
            self.db.execute(
                """
                UPDATE scheduler
                SET planned_until = MAX(
                    COALESCE(planned_until, :until), :until
                )
                WHERE id = 1
                """,
                {'until': until},
            )

    def next_operation(self) -> PendingOperation | None:
        """Return the unfinished job with the earliest next attempt."""
        while True:
            row = self.db.execute(
                """
                SELECT *
                FROM operations
                WHERE completed = 0 AND failure_reason IS NULL
                ORDER BY ready_at, due, kind != 'new_year', kind != 'gift_reminder', key
                LIMIT 1
                """,
            ).fetchone()
            if row is None:
                return None

            if row['kind'] not in get_args(OperationKind):
                reason = f"Unsupported operation: {row['kind']}"
            else:
                try:
                    return _read_pending_operation(row)
                except (ValueError, TypeError):
                    reason = 'Invalid stored operation data'

            self.reject(row['key'], reason)
            logger.error(
                'Stopped job %s at step %d: %s', row['key'], row['step'], reason
            )

    def checkpoint(
        self,
        key: str,
        step: int,
        *,
        complete: bool = False,
        membership_changed_at: float | None = None,
        chat_limit: tuple[str, float] | None = None,
    ) -> None:
        """Save a successful step and any resulting per-chat limit."""
        with self.db:
            self.db.execute(
                """
                UPDATE operations
                SET step = :step,
                    failures = 0,
                    completed = :complete,
                    change_time = COALESCE(:change_time, change_time)
                WHERE key = :key
                """,
                {
                    'key': key,
                    'step': step,
                    'complete': complete,
                    'change_time': membership_changed_at,
                },
            )

            if chat_limit is not None:
                self.db.execute(
                    """
                    INSERT INTO chat_limits (chat_id, available_at)
                    VALUES (?, ?)
                    ON CONFLICT (chat_id) DO UPDATE
                    SET available_at = excluded.available_at
                    """,
                    chat_limit,
                )

    def _insert_gift_reminder(
        self, key: str, reminder: ScheduledMessage, failures: int = 0
    ) -> None:
        self.db.execute(
            """
            INSERT INTO operations (
                key, kind, due, user_ids, occasion, age, expires, ready_at, failures, messages
            )
            SELECT 'gift_reminder:' || key, 'gift_reminder', due, user_ids,
                   occasion, age, expires, MAX(ready_at, due), ?, ?
            FROM operations WHERE key = ?
            ON CONFLICT (key) DO NOTHING
            """,
            (failures, json.dumps([reminder], ensure_ascii=False), key),
        )

    def prepare_messages(
        self,
        key: str,
        messages: tuple[ScheduledMessage, ...],
        *,
        reminder: ScheduledMessage | None = None,
    ) -> None:
        """Save the sequence and optional independent reminder atomically."""
        with self.db:
            if reminder is not None:
                self._insert_gift_reminder(key, reminder)
            self.db.execute(
                """
                UPDATE operations
                SET messages = :messages,
                    step = 0,
                    failures = 0,
                    completed = :complete,
                    ready_at = MAX(ready_at, due)
                WHERE key = :key
                """,
                {
                    'key': key,
                    'messages': json.dumps(messages, ensure_ascii=False),
                    'complete': not messages,
                },
            )

    def defer(self, key: str, until: float) -> None:
        """Delay a job without recording a failed attempt."""
        with self.db:
            self.db.execute(
                'UPDATE operations SET ready_at = ? WHERE key = ?',
                (until, key),
            )

    def retry(
        self,
        key: str,
        until: float,
        rate_limited_until: float | None = None,
    ) -> None:
        """Record a failure and save the next attempt and shared limit."""
        with self.db:
            self.db.execute(
                """
                UPDATE operations
                SET failures = failures + 1, ready_at = ?
                WHERE key = ?
                """,
                (until, key),
            )
            if rate_limited_until is not None:
                self.db.execute(
                    'UPDATE scheduler SET rate_limited_until = ? WHERE id = 1',
                    (rate_limited_until,),
                )
