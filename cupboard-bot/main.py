"""Handle Telegram updates and start the celebration scheduler."""

import signal
import sys
import threading
from _thread import interrupt_main
from random import choice
from types import FrameType

import telebot
from kaomoji.kaomoji import Kaomoji
from telebot import TeleBot

import conversation
import followers
import mentions
import messages
from config import BOT_TOKEN, SCHEDULER_DATA_FILE
from deadline import DeadlineWait, create_timer
from scheduler import CelebrationScheduler
from scheduler_state import SchedulerState, scheduler_lock

try:
    bot = TeleBot(token=BOT_TOKEN)
except ValueError:
    print('Bot token is invalid')
    sys.exit()


kaomoji_generator = Kaomoji()


def sender_name(message: telebot.types.Message) -> str | None:
    if message.sender_chat is not None or message.from_user is None:
        return None
    return mentions.get_mention(bot, message.from_user.id)


@bot.message_handler(commands=['try'])
def try_command(message: telebot.types.Message) -> None:
    if message.text is None or message.from_user is None:
        return

    split_message = message.text.split(' ', 1)
    action = split_message[1] if len(split_message) > 1 else None

    if action is None:
        text = messages.TRY_PROMPT
    else:
        mention = sender_name(message) or 'тебя'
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


def accepts_group_text(message: telebot.types.Message) -> bool:
    if message.text is None:
        return False
    text = conversation.normalize(message.text)
    return (
        conversation.is_bot_mentioned(text)
        or conversation.passive_rule(text) is not None
    )


@bot.message_handler(
    func=accepts_group_text,
    content_types=['text'],
    chat_types=['group', 'supergroup'],
)
@bot.message_handler(content_types=['text'], chat_types=['private'])
def handle_text_message(
    message: telebot.types.Message,
) -> telebot.types.Message | None:
    if message.text is None:
        return None

    rule = conversation.find_response_rule(conversation.normalize(message.text))
    if rule is None:
        return None

    response = choice(rule['responses'])
    if '{0}' in response:
        response = response.format(sender_name(message) or 'тебя')
    return bot.send_message(message.chat.id, response)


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
