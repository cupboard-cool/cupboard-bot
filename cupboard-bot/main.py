"""Handle Telegram updates and start the celebration scheduler."""

import signal
import sys
import threading
from _thread import interrupt_main
from contextlib import closing
from difflib import get_close_matches
from random import choice
from types import FrameType
from typing import Optional

import telebot
from kaomoji.kaomoji import Kaomoji
from telebot import BaseMiddleware, TeleBot

import functions
import messages
from config import BOT_TOKEN, SCHEDULER_DATA_FILE
from deadline import DeadlineWait, deadline_wait
from scheduler import CelebrationScheduler
from scheduler_state import SchedulerState, scheduler_lock

try:
    bot = TeleBot(token=BOT_TOKEN, use_class_middlewares=True)
except ValueError:
    print('Bot token is invalid')
    sys.exit()


class Middleware(BaseMiddleware):
    """Normalize punctuation in chat messages."""

    def __init__(self) -> None:
        super().__init__()
        self.update_types = ['message']

    def pre_process(
        self, message: telebot.types.Message, data: dict[str, object]
    ) -> None:
        for symbol in messages.forbidden:
            if message.text is not None and symbol in message.text:
                message.text = message.text.replace(symbol, "").lower()

    def post_process(
        self,
        message: telebot.types.Message,
        data: dict[str, object],
        exception: Optional[Exception] = None,
    ) -> None:
        pass


bot.setup_middleware(Middleware())

kao = Kaomoji()


@bot.message_handler(commands=['try'])
def try_command(message: telebot.types.Message) -> None:
    if message.text is None or message.from_user is None:
        return

    split_message = message.text.split(' ', 1)
    action = split_message[1] if len(split_message) > 1 else None
    mention = functions.get_mention(bot, message.from_user.id)

    if action is None:
        text = 'Что ты вообще пытаешься сделать? O.O'
    else:
        is_successful = functions.try_todo(action)

        result = 'получилось' if is_successful else 'не получилось'
        kao_categories = (
            ['joy', 'love'] if is_successful else ['indifference', 'sadness']
        )

        kaomoji = kao.create(category=choice(kao_categories))
        text = f'У {mention} {result} {action} {kaomoji}'

    bot.reply_to(message, text)


@bot.message_handler(commands=['follow'], chat_types=['private'])
def follow_command(message: telebot.types.Message) -> None:
    if message.from_user is None:
        return

    user_id = str(message.from_user.id)
    response = functions.follow_notifications(user_id)

    bot.send_message(user_id, response)


@bot.message_handler(commands=['unfollow'], chat_types=['private'])
def unfollow_command(message: telebot.types.Message) -> None:
    if message.from_user is None:
        return

    user_id = str(message.from_user.id)
    response = functions.unfollow_notifications(user_id)

    bot.send_message(user_id, response)


@bot.message_handler(
    func=functions.include_name_trigger,
    content_types=['text'],
    chat_types=['group', 'supergroup'],
)
@bot.message_handler(content_types=['text'], chat_types=['private'])
def any_message_handler(
    message: telebot.types.Message,
) -> Optional[telebot.types.Message]:
    if message.text is None:
        return None

    chat_id = message.chat.id
    mention = functions.get_mention(bot, chat_id)
    username = mention if mention is not None else 'unknown'
    message_text = message.text.lower()

    # Check for messages directed to the bot.
    for rule in messages.trigger_message_dictionaries_list:
        triggers = rule['trigger_message_array']
        matches_trigger = any(trigger in message_text for trigger in triggers)

        close_trigger_matches = get_close_matches(
            word=message_text,
            possibilities=triggers,
            n=1,
            cutoff=0.7,
        )

        if matches_trigger or close_trigger_matches:
            response = choice(rule['response_message_array']).format(username)
            return bot.send_message(chat_id, response)

    # Check for messages that merit a reply on their own.
    for rule in messages.nontarget_trigger_message_dictionaries_list:
        triggers = rule['trigger_message_array']
        trigger_matches = [
            {'text': trigger, 'action': rule['action']}
            for trigger in triggers
            if trigger in message_text
        ]

        close_trigger_matches = get_close_matches(
            word=message_text,
            possibilities=triggers,
            n=1,
            cutoff=0.7,
        )

        if trigger_matches or close_trigger_matches:
            if (
                trigger_matches[0]['action'] != 'sneeze'
                or get_close_matches(
                    word=message_text,
                    possibilities=triggers,
                    n=1,
                    cutoff=1,
                )
            ):
                response = choice(rule['response_message_array']).format(
                    username
                )
                return bot.send_message(chat_id, response)

    return None


def main() -> None:
    """Run the bot with exclusive access to its scheduler database."""
    with (
        scheduler_lock(SCHEDULER_DATA_FILE),
        closing(deadline_wait()) as timer,
    ):
        print("Program started.")
        run_bot(timer)


def run_bot(timer: DeadlineWait) -> None:
    """Run Telegram polling and join the scheduler worker on shutdown."""
    worker_errors: list[Exception] = []

    def run_scheduler() -> None:
        try:
            with closing(SchedulerState(SCHEDULER_DATA_FILE)) as state:
                scheduler = CelebrationScheduler(bot, state)
                scheduler.run(timer.wait, timer.stopped)
        except Exception as error:
            worker_errors.append(error)
            if not timer.stopped():
                interrupt_main()

    def request_shutdown(signum: int, frame: FrameType | None) -> None:
        if not timer.stopped():
            timer.stop()
            raise KeyboardInterrupt

    worker = threading.Thread(
        target=run_scheduler,
        name='celebration-scheduler',
    )
    previous_handlers = {
        signum: signal.signal(signum, request_shutdown)
        for signum in (signal.SIGINT, signal.SIGTERM)
    }

    try:
        worker.start()
        bot.infinity_polling()
    except KeyboardInterrupt:
        pass
    finally:
        timer.stop()
        if worker.ident is not None:
            worker.join()
        bot.stop_bot()
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)

    if worker_errors:
        raise worker_errors[0]


if __name__ == '__main__':
    main()
