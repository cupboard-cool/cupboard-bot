"""Drive the production scheduler up to explicit virtual checkpoints."""

import json
import time
from datetime import UTC, datetime

from .settings import check


def run_case(case, transport, folder, offline):
    import celebration_schedule
    from scheduler import CelebrationScheduler
    from scheduler_state import SchedulerState, scheduler_lock

    user = transport.user
    (folder / "birthdays.json").write_text(
        json.dumps({case.born: user} if case.born else {})
    )
    recipients = [user, transport.second] if case.name == "new-year-pair" else [user]
    (folder / "timezones.json").write_text(
        json.dumps({case.zone: recipients} if case.zone else {})
    )
    celebration_schedule.GIFT_PREP_DAYS = 3 if case.moderate else 0
    database = str(folder / (case.name + ".db"))
    now = case.start
    limit = time.monotonic() + 180
    transport.begin(case.moderate)

    def advance(target, interrupt=False):
        nonlocal now
        cursor = len(transport.sent)

        def stopped():
            check(time.monotonic() < limit, "Scenario timed out.")
            return interrupt and any(
                chat == transport.main for _, chat, _ in transport.sent[cursor:]
            )

        def wait(deadline):
            nonlocal now
            check(deadline > now, "Scheduler did not advance.")
            if deadline > target:
                now = target
                return True
            # Keep short Telegram delivery delays on real time. Skip calendar gaps.
            if not offline and deadline - now <= 15:
                time.sleep(deadline - now)
            now = deadline
            return False

        with scheduler_lock(database), SchedulerState(database) as state:
            scheduler = CelebrationScheduler(
                transport,
                state,
                lambda: now,
                (lambda: now) if offline else time.monotonic(),
            )
            transport.clock = lambda: now
            scheduler.run(wait, stopped)
            check(
                not state.db.execute(
                    "SELECT 1 FROM operations WHERE failure_reason IS NOT NULL OR failures > 0"
                ).fetchone(),
                "Scheduler rejected a delivery or scheduled a retry.",
            )
            if interrupt:
                check(stopped(), "Missing first delivery before restart.")
            else:
                pending = state.next_operation()
                check(
                    not pending or pending.next_attempt_at > target,
                    "Unfinished due work.",
                )

    advance(case.start)
    check(not transport.sent, "Early delivery at startup.")
    if case.resume:
        now = case.resume
    for event in case.events:
        when = datetime.fromtimestamp(event.at, UTC).isoformat()
        print("  ", when, flush=True)
        before = len(transport.sent)
        if now < event.at:
            advance(event.at - 1)
            check(len(transport.sent) == before, f"Early delivery before {when}.")
        if case.restart_after_first:
            advance(event.at + 15, interrupt=True)
        advance(event.at + 15)
        delivered = transport.sent[before:]
        for chat, expected in [
            (transport.main, event.main),
            (transport.gift, event.gift),
        ]:
            actual = tuple(text for _, dest, text in delivered if dest == chat)
            check(
                actual == expected,
                f"{when} chat {chat}: expected {expected!r}, received {actual!r}",
            )
            times = [at for at, dest, _ in delivered if dest == chat]
            check(
                not times
                or (
                    times[0] == event.at
                    and all(event.at <= t <= event.at + 15 for t in times)
                ),
                f"Incorrect virtual delivery time for {chat}.",
            )
        if event.membership:
            check(
                transport.status() == event.membership,
                f"Expected membership {event.membership}.",
            )
        transport.verify()
    count = len(transport.sent)
    advance(now + 60)
    check(len(transport.sent) == count, "Duplicate delivery after restart.")
    transport.verify()
