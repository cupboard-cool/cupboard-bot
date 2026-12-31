import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from telebot.apihelper import ApiTelegramException
from telebot.types import Message

from tests.bot_test_config import configure_bot

configure_bot()

import conversation
import followers
import main
import mentions
import messages


class RoutingTests(unittest.TestCase):
    def test_handler_order_and_filters(self) -> None:
        handlers = main.bot.message_handlers
        self.assertEqual(
            [h['function'] for h in handlers],
            [
                main.try_command,
                main.follow_command,
                main.unfollow_command,
                main.handle_text_message,
                main.handle_text_message,
            ],
        )
        attempt, follow, unfollow, private, group = [h['filters'] for h in handlers]
        self.assertEqual(attempt['commands'], ['try'])
        self.assertNotIn('chat_types', attempt)
        self.assertEqual(follow['commands'], ['follow'])
        self.assertEqual(unfollow['commands'], ['unfollow'])
        for filters in (follow, unfollow, private):
            self.assertEqual(filters['chat_types'], ['private'])
        self.assertNotIn('func', private)
        self.assertEqual(group['chat_types'], ['group', 'supergroup'])
        for filters in (private, group):
            self.assertEqual(filters['content_types'], ['text'])
        self.assertFalse(group['func'](Mock(text=None)))
        self.assertTrue(group['func'](Mock(text='апчхи')))
        self.assertTrue(group['func'](Mock(text='шкафовчянин привет')))

    def test_routing_and_command_arguments(self) -> None:
        bot = main.bot
        self.enterContext(patch.object(bot, 'threaded', False))
        lookup = self.enterContext(patch.object(bot, 'get_chat'))
        lookup.return_value.username = 'friend'
        send = self.enterContext(patch.object(bot, 'send_message'))
        reply = self.enterContext(patch.object(bot, 'reply_to'))

        def dispatch(text, chat_type):
            message = Message.de_json(
                {
                    'message_id': 1,
                    'date': 1,
                    'text': text,
                    'chat': {'id': -100, 'type': chat_type},
                    'from': {'id': 42, 'first_name': 'Alex', 'is_bot': False},
                }
            )
            bot.process_new_messages([message])
            self.assertEqual(message.text, text)

        for chat in ('group', 'supergroup', 'private'):
            for text in (
                '🤧',
                'АПЧХИ!',
                'апчх',
                'я чихнул',
                'шкафовчянин апчхи',
                'привет',
                'шкафовчянин привет',
            ):
                with self.subTest(chat=chat, text=text):
                    send.reset_mock()
                    dispatch(text, chat)
                    expected = text in ('🤧', 'АПЧХИ!', 'шкафовчянин привет')
                    if chat == 'private' and text == 'привет':
                        expected = True
                    self.assertEqual(send.call_count, int(expected))
        lookup.assert_not_called()
        for action in ('Hello-World', '10-5', 'C++!'):
            dispatch('/try ' + action, 'private')
            self.assertIn(action, reply.call_args.args[1])


class MatchingTests(unittest.TestCase):
    def test_fuzzy_match_precedes_later_exact_match(self) -> None:
        first = dict(messages.GOOD_MORNING, triggers=('hello',))
        second = dict(first, triggers=('helo',))
        with patch.object(messages, 'DIRECTED_RULES', (first, second)):
            self.assertIs(conversation.find_response_rule('helo'), first)

    def test_all_sneeze_triggers_require_a_whole_message(self) -> None:
        for trigger in messages.SNEEZE['triggers']:
            with self.subTest(trigger=trigger):
                rule = conversation.find_response_rule(trigger)
                self.assertIs(rule, messages.SNEEZE)
                self.assertIsNone(conversation.find_response_rule(trigger + ' xyz'))

    def test_bot_name_can_match_a_similar_word(self) -> None:
        self.assertTrue(conversation.is_bot_mentioned(messages.BOT_NAMES[0][:-1]))


class MentionTests(unittest.TestCase):
    def test_username_or_escaped_profile_link(self) -> None:
        bot = Mock()
        chat = bot.get_chat.return_value
        chat.username = 'friend'
        chat.first_name = 'A & B'
        self.assertEqual(mentions.get_mention(bot, 42), '@friend')
        chat.username = None
        self.assertEqual(mentions.get_mention(bot, 42), 'A & B')
        self.assertEqual(
            mentions.get_mention(bot, 42, parse_mode='HTML'),
            '<a href="tg://user?id=42">A &amp; B</a>',
        )

    def test_unavailable_users_are_skipped_even_with_retries(self) -> None:
        bot = Mock()
        for code, reason in [(400, 'Bad Request: chat not found'), (403, 'Forbidden')]:
            bot.get_chat.side_effect = ApiTelegramException(
                'getChat',
                Mock(),
                {
                    'error_code': code,
                    'description': reason,
                },
            )
            self.assertIsNone(mentions.get_mention(bot, 42, retry_errors=True))

    def test_retryable_errors_propagate_only_when_requested(self) -> None:
        bot = Mock()
        bot.get_chat.side_effect = ApiTelegramException(
            'getChat',
            Mock(),
            {
                'error_code': 429,
                'description': 'Too Many Requests',
            },
        )
        self.assertIsNone(mentions.get_mention(bot, 42))
        with self.assertRaises(ApiTelegramException):
            mentions.get_mention(bot, 42, retry_errors=True)


class ConversationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bot = self.enterContext(patch.object(main, 'bot'))
        self.bot.get_chat.return_value.username = 'friend'
        self.message = Mock()
        self.message.sender_chat = None
        self.message.chat.id = -100
        self.message.from_user.id = 42
        self.choice = self.enterContext(
            patch.object(main, 'choice', side_effect=lambda items: items[0])
        )

    def test_first_directed_rule_wins(self) -> None:
        self.message.text = 'держи печенье ПРИВЕТ'
        result = main.handle_text_message(self.message)
        self.bot.get_chat.assert_not_called()
        self.bot.send_message.assert_called_once_with(-100, 'Доблае утра :3')
        self.assertIs(result, self.bot.send_message.return_value)

    def test_fuzzy_trigger_and_missing_mention(self) -> None:
        self.message.text = 'привт'
        self.choice.side_effect = None
        self.choice.return_value = 'Hello {0}'
        with patch.object(mentions, 'get_mention', return_value=None):
            main.handle_text_message(self.message)
        self.bot.send_message.assert_called_once_with(-100, 'Hello тебя')

    def test_unmatched_and_partial_sneeze_do_not_send(self) -> None:
        for text in ('zzz', 'я чихнул'):
            self.message.text = text
            self.assertIsNone(main.handle_text_message(self.message))
        self.bot.get_chat.assert_not_called()
        self.choice.assert_not_called()
        self.bot.send_message.assert_not_called()

    def test_exact_sneeze(self) -> None:
        self.message.text = 'апчхи'
        main.handle_text_message(self.message)
        self.bot.send_message.assert_called_once_with(-100, 'Будь здалов!')

    def test_fuzzy_only_sneeze_is_ignored(self) -> None:
        self.message.text = 'апчх'
        self.assertIsNone(main.handle_text_message(self.message))
        self.choice.assert_not_called()
        self.bot.send_message.assert_not_called()

    def test_try_without_argument(self) -> None:
        self.message.text = '/try'
        main.try_command(self.message)
        self.bot.get_chat.assert_not_called()
        self.bot.reply_to.assert_called_once_with(
            self.message, 'Что ты вообще пытаешься сделать? O.O'
        )

    def test_try_random_outcomes_including_empty_argument(self) -> None:
        with (
            patch.object(conversation, 'getrandbits', side_effect=[1, 0]) as bits,
            patch.object(main.kaomoji_generator, 'create', return_value=':3') as create,
        ):
            for text in ('/try eat cake', '/try '):
                self.message.text = text
                main.try_command(self.message)
        self.assertEqual(bits.call_args_list, [call(1), call(1)])
        self.assertEqual(
            self.choice.call_args_list,
            [
                call(['joy', 'love']),
                call(['indifference', 'sadness']),
            ],
        )
        self.assertEqual(
            create.call_args_list,
            [
                call(category='joy'),
                call(category='indifference'),
            ],
        )
        self.assertEqual(
            self.bot.reply_to.call_args_list,
            [
                call(self.message, 'У @friend получилось eat cake :3'),
                call(self.message, 'У @friend не получилось  :3'),
            ],
        )

    def test_try_matches_exception_without_changing_original_text(self) -> None:
        action = 'Обижаться на Антошку!'
        self.message.text = '/try ' + action
        with (
            patch.object(conversation, 'getrandbits', return_value=0) as bits,
            patch.object(main.kaomoji_generator, 'create', return_value=':3'),
        ):
            main.try_command(self.message)
        bits.assert_not_called()
        self.bot.reply_to.assert_called_once_with(
            self.message, f'У @friend получилось {action} :3'
        )

    def test_action_exceptions_bypass_randomness(self) -> None:
        with patch.object(conversation, 'getrandbits') as bits:
            for action in ('обижаться на антошку', 'абижаца на антошку'):
                self.assertTrue(conversation.attempt_action(action))
            bits.assert_not_called()

    def test_private_subscription_replies(self) -> None:
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / 'followers.json')
            with patch.object(followers, 'FOLLOWERS_DATA_FILE', path):
                main.follow_command(self.message)
                main.follow_command(self.message)
                main.unfollow_command(self.message)
                main.unfollow_command(self.message)
        self.assertEqual(
            self.bot.send_message.call_args_list,
            [
                call('42', messages.SUCCESSFUL_FOLLOW_RESPONSE),
                call('42', messages.ERROR_FOLLOW_RESPONSE),
                call('42', messages.SUCCESSFUL_UNFOLLOW_RESPONSE),
                call('42', messages.ERROR_UNFOLLOW_RESPONSE),
            ],
        )

    def test_group_hug_uses_sender_or_neutral_fallback(self) -> None:
        self.message.text = 'шкафовчянин обнял'
        main.handle_text_message(self.message)
        self.bot.get_chat.assert_called_once_with(42)
        self.assertIn('@friend', self.bot.send_message.call_args.args[1])
        self.message.sender_chat = Mock()
        main.handle_text_message(self.message)
        self.bot.get_chat.assert_called_once()
        self.assertNotIn('@friend', self.bot.send_message.call_args.args[1])
