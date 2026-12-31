"""Exercise the image's writable data mount with disposable state."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import followers
from scheduler_state import SchedulerState, scheduler_lock

with TemporaryDirectory(dir="/data") as directory:
    database = str(Path(directory) / "scheduler.sqlite3")
    with scheduler_lock(database), SchedulerState(database) as state:
        state.save_plan([], until=123)
    with SchedulerState(database) as state:
        assert state.planned_until() == 123

    path = Path(directory) / "followers.json"
    with patch.object(followers, "FOLLOWERS_DATA_FILE", str(path)):
        followers.follow_notifications("123")
        assert json.loads(path.read_text())["followers"] == [{"user_id": "123"}]
        followers.unfollow_notifications("123")
        assert not json.loads(path.read_text())["followers"]
