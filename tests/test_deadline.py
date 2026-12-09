import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'cupboard-bot'))

from deadline import deadline_wait
from scheduler_state import scheduler_lock


class DeadlineTests(unittest.TestCase):
    def test_wait_wakes_at_the_absolute_deadline(self) -> None:
        with closing(deadline_wait()) as timer:
            target = time() + 0.1
            self.assertFalse(timer.wait(target))
            self.assertGreaterEqual(time(), target - 0.001)
            self.assertLess(time() - target, 1)

    def test_stop_interrupts_a_far_future_wait(self) -> None:
        with closing(deadline_wait()) as timer:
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
