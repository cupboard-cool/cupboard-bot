import json
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'cupboard-bot'))
os.environ.setdefault('BOT_TOKEN', '123:test')
os.environ.setdefault('MAIN_CHAT_ID', '-1001')
os.environ.setdefault('GIFT_CHAT_ID', '-1002')

import functions
import messages


class FollowerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / 'followers.json'
        self.enterContext(
            patch.object(functions, 'FOLLOWERS_DATA_FILE', str(self.path))
        )

    def test_reads_both_id_formats_and_preserves_existing_data(self) -> None:
        original = {
            'followers': [{'chat_id': 10, 'extra': True}, {'user_id': '20'}],
            'version': 1,
        }
        self.path.write_text(json.dumps(original), encoding='utf-8')

        result = functions.follow_notifications('10')
        self.assertEqual(result, messages.error_follow_response)

        bot = Mock()
        functions.notify_followers(bot, 'hello')
        self.assertEqual(
            bot.send_message.call_args_list,
            [call(10, 'hello'), call('20', 'hello')],
        )
        self.assertEqual(
            functions.unfollow_notifications('20'),
            messages.successful_unfollow_response,
        )
        self.assertEqual(
            functions.follow_notifications('30'),
            messages.successful_follow_response,
        )
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {
            'followers': [original['followers'][0], {'user_id': '30'}],
            'version': 1,
        })

    def test_concurrent_updates_keep_every_distinct_follower(self) -> None:
        user_ids = [str(number) for number in range(24)]
        repeated_ids = user_ids + user_ids
        with ThreadPoolExecutor(max_workers=8) as pool:
            subscriptions = pool.map(
                functions.follow_notifications, repeated_ids
            )
            results = list(subscriptions)

        successful = results.count(messages.successful_follow_response)
        self.assertEqual(successful, len(user_ids))
        data = json.loads(self.path.read_text(encoding='utf-8'))
        saved_ids = [row['user_id'] for row in data['followers']]
        self.assertCountEqual(saved_ids, user_ids)

    def test_failed_replace_leaves_previous_file_intact(self) -> None:
        functions.follow_notifications('10')
        original = self.path.read_bytes()
        error = OSError('replace failed')
        with patch.object(Path, 'replace', side_effect=error):
            with self.assertRaises(OSError):
                functions.follow_notifications('20')
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
