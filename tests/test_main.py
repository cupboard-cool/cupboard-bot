import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.bot_test_config import SOURCE, configure_bot

configure_bot()

import main


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.path = str(Path(directory) / 'state.db')
        self.enterContext(patch.object(main, 'SCHEDULER_DATA_FILE', self.path))
        self.bot = self.enterContext(patch.object(main, 'bot'))
        self.scheduler = self.enterContext(patch.object(main, 'CelebrationScheduler'))
        self.enterContext(patch('builtins.print'))

    def test_entry_point_runs_polling_and_worker(self) -> None:
        runpy.run_path(str(SOURCE / '__main__.py'))
        self.bot.infinity_polling.assert_called_once_with()
        self.scheduler.return_value.run.assert_called_once()
        self.bot.stop_bot.assert_called_once_with()

    def test_timer_creation_failure_releases_lock(self) -> None:
        with (
            patch.object(main, 'create_timer', side_effect=OSError('timer')),
            self.assertRaisesRegex(OSError, 'timer'),
        ):
            main.main()
        with main.scheduler_lock(self.path):
            pass

    def test_worker_failure_closes_state_and_timer(self) -> None:
        timer = main.DeadlineWait()
        self.scheduler.return_value.run.side_effect = ValueError('worker')
        with (
            patch.object(main, 'create_timer', return_value=timer),
            patch.object(timer, 'close', wraps=timer.close) as close_timer,
            patch.object(
                main.SchedulerState,
                'close',
                autospec=True,
                side_effect=main.SchedulerState.close,
            ) as close_state,
            patch.object(main, 'interrupt_main'),
            self.assertRaisesRegex(ValueError, 'worker'),
        ):
            main.main()
        close_state.assert_called_once()
        close_timer.assert_called_once_with()
        self.assertTrue(timer.stopped())
        with main.scheduler_lock(self.path):
            pass
