import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import time

from tests.bot_test_config import configure_bot

configure_bot()

from deadline import DeadlineWait, create_timer
from scheduler_state import scheduler_lock


class DeadlineTests(unittest.TestCase):
    def test_wait_wakes_at_the_absolute_deadline(self) -> None:
        with create_timer() as timer:
            target = time() + 0.1
            self.assertFalse(timer.wait(target))
            self.assertGreaterEqual(time(), target - 0.001)
            self.assertLess(time() - target, 1)

    def test_stop_interrupts_a_far_future_wait(self) -> None:
        with create_timer() as timer:
            started = Event()
            results: list[bool] = []

            def wait() -> None:
                started.set()
                results.append(timer.wait(time() + 3600))

            thread = Thread(target=wait, daemon=True)
            thread.start()
            self.assertTrue(started.wait(1))
            timer.stop()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results, [True])

    def test_another_instance_cannot_own_the_same_state(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = str(directory / 'scheduler.sqlite3')
        with scheduler_lock(path):
            with self.assertRaisesRegex(RuntimeError, 'one bot process'):
                with scheduler_lock(path):
                    self.fail('Opened an already locked scheduler database')
        with scheduler_lock(path):
            pass

    def test_wait_returns_immediately_when_deadline_has_passed(self) -> None:
        with create_timer() as timer:
            self.assertFalse(timer.wait(time() - 1))

    def test_fallback_deadline_wait_wakes_on_stop(self) -> None:
        with DeadlineWait() as timer:
            started = Event()
            results: list[bool] = []

            def wait() -> None:
                started.set()
                results.append(timer.wait(time() + 3600))

            thread = Thread(target=wait, daemon=True)
            thread.start()
            self.assertTrue(started.wait(1))
            timer.stop()
            thread.join(1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results, [True])
