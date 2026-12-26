"""Handle Telegram updates and start the celebration scheduler."""

import signal
import sys
import threading
from _thread import interrupt_main
from random import choice
from types import FrameType

import telebot
from kaomoji.kaomoji import Kaomoji
from telebot import BaseMiddleware, TeleBot

import conversation
import followers
import mentions
import messages
from config import BOT_TOKEN, SCHEDULER_DATA_FILE
from deadline import DeadlineWait, create_timer
from scheduler import CelebrationScheduler
from scheduler_state import SchedulerState, scheduler_lock

IGNORED_PUNCTUATION = (',', '.', '?', '!', ':', ';', '-', '—')

try:
    bot = TeleBot(token=BOT_TOKEN, use_class_middlewares=True)
except ValueError:
    print('Bot token is invalid')
    sys.exit()


class MessageNormalizationMiddleware(BaseMiddleware):
    """Normalize punctuation in chat messages."""

    def __init__(self) -> None:
        super().__init__()
        self.update_types = ['message']

    def pre_process(
        self, message: telebot.types.Message, data: dict[str, object]
    ) -> None:
        if message.text is None:
            return

        for symbol in IGNORED_PUNCTUATION:
            if symbol in message.text:
                message.text = message.text.replace(symbol, "").lower()

    def post_process(
        self,
        message: telebot.types.Message,
        data: dict[str, object],
        exception: Exception | None = None,
    ) -> None:
        pass


bot.setup_middleware(MessageNormalizationMiddleware())

kaomoji_generator = Kaomoji()


@bot.message_handler(commands=['try'])
def try_command(message: telebot.types.Message) -> None:
    if message.text is None or message.from_user is None:
        return

    split_message = message.text.split(' ', 1)
    action = split_message[1] if len(split_message) > 1 else None
    mention = mentions.get_mention(bot, message.from_user.id)

    if action is None:
        text = messages.TRY_PROMPT
    else:
        is_successful = conversation.attempt_action(action)

        result = messages.TRY_SUCCESS if is_successful else messages.TRY_FAILURE
        categories = (
            ['joy', 'love'] if is_successful else ['indifference', 'sadness']
        )

        kaomoji = kaomoji_generator.create(category=choice(categories))
        text = messages.TRY_REPLY.format(
            mention=mention, result=result, action=action, kaomoji=kaomoji
        )

    bot.reply_to(message, text)


@bot.message_handler(commands=['follow'], chat_types=['private'])
def follow_command(message: telebot.types.Message) -> None:
    if message.from_user is None:
        return

    user_id = str(message.from_user.id)
    response = followers.follow_notifications(user_id)

    bot.send_message(user_id, response)


@bot.message_handler(commands=['unfollow'], chat_types=['private'])
def unfollow_command(message: telebot.types.Message) -> None:
    if message.from_user is None:
        return

    user_id = str(message.from_user.id)
    response = followers.unfollow_notifications(user_id)

    bot.send_message(user_id, response)


def mentions_bot(message: telebot.types.Message) -> bool:
    return message.text is not None and conversation.is_bot_mentioned(message.text)


@bot.message_handler(
    func=mentions_bot,
    content_types=['text'],
    chat_types=['group', 'supergroup'],
)
@bot.message_handler(content_types=['text'], chat_types=['private'])
def handle_text_message(
    message: telebot.types.Message,
) -> telebot.types.Message | None:
    if message.text is None:
        return None

    chat_id = message.chat.id
    mention = mentions.get_mention(bot, chat_id)
    username = mention if mention is not None else 'unknown'
    rule = conversation.find_response_rule(message.text.lower())
    if rule is None:
        return None

    response = choice(rule['responses']).format(username)
    return bot.send_message(chat_id, response)


def main() -> None:
    """Run the bot with exclusive access to its scheduler database."""
    with scheduler_lock(SCHEDULER_DATA_FILE), create_timer() as timer:
        print("Program started.")
        run_bot(timer)


def run_bot(timer: DeadlineWait) -> None:
    """Run Telegram polling and join the scheduler worker on shutdown."""
    worker_errors: list[Exception] = []

    def run_scheduler() -> None:
        try:
            with SchedulerState(SCHEDULER_DATA_FILE) as state:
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
