# Cupboard Telegram Bot

![bot icon](icon.png)

## Description

A Telegram bot with various funny functions designed for small friend group chats. Examples include responses to
pre-defined messages, a `/try` command that randomizes a result of a given action, and birthday greetings.

## Run on a local PC

### With Docker

1. Create `development.env` with `BOT_TOKEN`, `MAIN_CHAT_ID`, and `GIFT_CHAT_ID`. The bot needs permission to
   restrict members in the gift chat.
2. Create the `data` directory in the project and put `birthdays.json` and `timezones.json` there. Keep any existing
   `followers.json` in the same directory.
3. Run `docker compose up -d --build`. Use `docker compose logs -f bot` to view logs and `docker compose stop` to stop
   the bot cleanly.

The container restarts automatically unless explicitly stopped. Enable Docker or Docker Desktop to start with your PC
or at sign-in so the bot comes back after a reboot. The writable `./data` bind mount keeps the database, configuration
files, and followers when the container is replaced. On Linux, give the container's user write access to the directory
and its state files. The default UID and GID are both `10001`. To use your own IDs, set `BOT_UID` and `BOT_GID` in
the shell or in Compose's project `.env` file. Find your IDs with `id -u` and `id -g`.

The Docker image uses Python 3.15. To rebuild with the latest patch of the base image, run `docker compose build --pull`
followed by `docker compose up -d`.

### With Python

Use Python 3.15 to match Docker. A local Linux install needs Python 3.13 or newer for the system timer API.

> [!TIP]
> It is recommended to create an isolated environment, for example, using `venv`.

1. Install the requirements with `python -m pip install -r requirements.txt`.
2. Create a `.env` file with the same Telegram settings as above. Set the following paths for a project-local data
   directory, and place the two calendar JSON files there.

   ```dotenv
   BIRTHDAYS_DATA_FILE=./data/birthdays.json
   TIMEZONES_DATA_FILE=./data/timezones.json
   FOLLOWERS_DATA_FILE=./data/followers.json
   SCHEDULER_DATA_FILE=./data/scheduler.sqlite3
   ```

3. Run `python cupboard-bot` from the project directory. Press Ctrl+C for a clean shutdown.

For unattended Windows hosting without Docker, use Task Scheduler to start the virtual environment's
`Scripts\python.exe` with `cupboard-bot` as its argument and the project directory as its working directory. Use a
startup or sign-in trigger and enable restarting after failure. Keep the PC awake if on-time greetings matter.

### Production

For the production deployment, you can build a standalone Docker image using
`docker build --target run -t cupboard-bot .` and run it with a writable persistent mount at `/data`, or follow the
[Python setup](#with-python) using the production configuration.

## Environment variables (configuration)

`APP_ENV` - an environment where the bot runs, e.g. `development`, `production`. Default: `development`.

`BOT_TOKEN` - a Telegram bot token.

`MAIN_CHAT_ID` - an ID of a main chat, the bot will send greetings there.

`GIFT_CHAT_ID` - an ID of a chat where users discuss gifts for upcoming birthdays. The user who has a birthday soon will
be banned from this chat.

`FOLLOWERS_DATA_FILE` - a path to a `.json` file with followers' data. Default: `/data/followers.json`.

`BIRTHDAYS_DATA_FILE` - a path to a `.json` file with birthdays data, in the format `"iso_date": user_id`.
Default: `/data/birthdays.json`.

`TIMEZONES_DATA_FILE` - a path to a `.json` file mapping IANA time zone names to Telegram user ID lists, for
example `{"Europe/Warsaw": [123], "Asia/Kathmandu": [456]}`. Default: `/data/timezones.json`.

`SCHEDULER_DATA_FILE` - the SQLite database for calendar and delivery progress. The bot creates it and its lock file
in the configured directory. Default: `/data/scheduler.sqlite3`.

`GIFT_PREP_DAYS` - a number of days users in the gift chat have to make a present. The user who has a birthday in
`GIFT_PREP_DAYS` days or less will be banned. Default: `3`.

The bot reads calendar files at startup and at the daily check. A missing calendar file is treated as an empty
calendar. Changes apply when the bot plans new jobs. Existing jobs keep their saved recipients and deadlines.

## Scheduling and recovery

### When jobs are due

- **Birthdays and gift chats.** The daily check runs at 06:00 UTC. Gift-chat bans start at the check that opens
  the preparation window. Unbans are due at the check the day after the birthday. February 29 birthdays use
  February 28 in non-leap years.
- **New Year.** The bot prepares mentions one minute before January 1 midnight in each configured time zone.
  The first greeting is due at midnight. The scheduler uses the first occurrence of a repeated midnight or
  the first valid instant after a skipped midnight. Telegram request time, simultaneous greetings in one chat,
  and rate limits can delay delivery.

### How jobs run

The planner saves due times in SQLite. The scheduler waits for the next deadline or retry, then advances the
job by one step. Windows and Linux use system timers that follow the wall clock. On other platforms an idle
wait rechecks the clock within 30 seconds with no SQLite queries or Telegram requests.

Each successful message is checkpointed before sending the next message in the same celebration. Failed
scheduled requests retry after 5 seconds and back off exponentially to 15 minutes. Telegram's `retry_after`
can extend the wait.

### What a restart recovers

Keep the SQLite database on persistent local storage and use one active bot instance per token and data directory.
After a restart or resume, the scheduler uses the saved calendar coverage to find missed dates and the saved
checkpoints to resume unfinished jobs. A missed ban applies while its gift-preparation window is open. An overdue
unban is skipped once the next preparation window has begun.

With a new database, recovery starts from the most recent 06:00 UTC check and includes active gift-preparation
windows. A greeting sent by an older deployment in that initial window can be sent again.

Telegram's Bot API offers no exactly-once guarantee for `sendMessage`. If Telegram accepts a message and the
response is lost, or the bot exits before saving the successful response, a retry can repeat that message.
Messages with committed checkpoints are skipped on restart. [Telegram Bot API](https://core.telegram.org/bots/api#sendmessage)

## Tests

Run `python -m unittest discover -s tests -v` with the project requirements installed. The tests use temporary state
and simulated Telegram responses.
