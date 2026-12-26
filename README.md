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
calendar. Invalid individual dates, user IDs and time zones are logged and skipped. Changes apply when the bot plans new jobs. Existing jobs keep their saved recipients and deadlines.

## Tests

Run `python -m unittest discover -s tests -v` with the project requirements installed. The tests use temporary state
and simulated Telegram responses.
