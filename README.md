# Cupboard Telegram Bot

![bot icon](icon.png)

## Description

A Telegram bot with various funny functions designed for small friend group chats. Examples include responses to
pre-defined messages, a `/try` command that randomizes a result of a given action, and birthday greetings.

## Run on a local PC

### With Docker

1. Create `.env` with `BOT_TOKEN`, `MAIN_CHAT_ID`, and `GIFT_CHAT_ID`. The bot needs permission to
   restrict members in the gift chat.
2. Create the `data` directory in the project and put `birthdays.json` and `timezones.json` there. Keep any existing
   `followers.json` in the same directory.
3. Run `docker compose up -d --build`. Use `docker compose logs -f bot` to view logs and `docker compose stop` to stop
   the bot cleanly.

The container restarts automatically unless explicitly stopped. Enable Docker or Docker Desktop to start with your PC
or at sign-in so the bot comes back after a reboot. The writable `./data` bind mount keeps the database, configuration
files, and followers when the container is replaced. On Linux, give the container's user write access to the directory
and its state files. The default UID and GID are both `10001`. To use your own IDs, set `BOT_UID` and `BOT_GID` in
the shell or in Compose's project `.env` file. Find your IDs with `id -u` and `id -g`. You can also set `DATA_DIR` to
mount a different host directory at `/data` (default: `./data`).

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

Copy [compose.prod.yaml](compose.prod.yaml) to the host. Set up `.env` and the writable data directory as
described above. For a private package, sign in with `docker login ghcr.io` using an account with package
read access and a classic personal access token with `read:packages`.

Add `COMPOSE_FILE=compose.prod.yaml` to the production `.env` so Compose uses the published image.
By default, `latest` tracks the most recent successful build of `main`. To pin a build, set
`BOT_VERSION` to a release version such as `1.2.3` or a commit tag such as `sha-cd2e2e3`.
A release such as `v1.2.3` also updates `1.2` and `1`. Prereleases use only their exact version.

Run these commands on the host for the first deployment and each update.

```sh
docker compose pull
docker compose up -d
```

Publishing an image never triggers deployment. Keep only one instance running against the same bot
token and data directory. To switch versions, change `BOT_VERSION` and repeat the two commands.

## Environment variables (configuration)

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

## Development

Use Git and Python 3.15 to match the production image. From the repository root, create a virtual
environment with `python -m venv .venv`. Activate it in each shell before running checks, committing, or pushing.

- Windows PowerShell — `.\.venv\Scripts\Activate.ps1`
- Linux or macOS — `source .venv/bin/activate`

Install the runtime and development dependencies, then install both Git hooks for this checkout.

```sh
python -m pip install -r requirements-dev.txt
pre-commit install
```

Git hooks look for the development tools on your `PATH`. Repeat the installation after recreating
`.venv`. Tests use temporary state and simulated Telegram responses, so you can run them
without a bot token, calendar files, or Docker.

- **Before commit**, the hooks trim trailing whitespace, fix final newlines, validate YAML, and
  apply safe Ruff fixes and formatting to staged Python files. Review any edits, stage them with
  `git add`, and retry the commit.
- **Before push**, the hooks check lint, formatting, types, GitHub Actions workflows, and the full
  unit test suite. Fix any failures and commit the changes before retrying.

Run either stage manually from the repository root.

```sh
pre-commit run --all-files
pre-commit run --hook-stage pre-push --all-files
```

[CI](.github/workflows/ci.yml) requires Ruff lint, formatting, and Pyright to pass. It also runs
the tests on Linux and Windows and checks the production image before publishing.

### Tests

Run `python -m unittest discover -s tests -v` with the project requirements installed. The tests use temporary state
and simulated Telegram responses.

### Local Telegram E2E tests

CI builds a separate Linux AMD64 E2E image from the production image tested in the same run.
It runs all 17 scheduler scenarios offline with networking disabled. Live Telegram tests run
locally only. The E2E job runs independently of production publishing, so a failed E2E run
can leave the `e2e` tag behind `latest`.

After both production publishing and the offline checks succeed on a push to `main`, CI publishes
`ghcr.io/cupboard-cool/cupboard-bot:e2e-sha-<first seven commit characters>` and updates
`:e2e` for the current tip. Only the E2E images include the test runner and Telethon.

#### Run with Docker

From the project directory, pull the E2E image and run the offline suite without credentials.

```sh
docker compose -f compose.e2e.yaml pull e2e
docker compose -f compose.e2e.yaml run --rm e2e
```

For a particular build, set `E2E_IMAGE` in your shell or Compose project `.env` to the full
image name including the commit tag. To test local changes before publishing, run
`docker compose -f compose.e2e.yaml build local` and set `E2E_IMAGE=cupboard-bot:e2e-local`
for all subsequent commands. In PowerShell, use `$env:E2E_IMAGE = 'cupboard-bot:e2e-local'`.

#### Run with Python

From the repository root in an activated virtual environment, run the same offline scenarios.

```sh
python -m pip install -r requirements-e2e.txt
python -m e2e.runner
```

The rehearsal runs the production scheduler with temporary JSON files and SQLite databases.
It advances virtual UTC time across birthdays, leap years, simultaneous events, five New Year
time zones, group mentions, late/expired deliveries and restarts. A restart closes and reopens
the database and scheduler, including a stop between greeting and cake. It doesn't restart the OS.

#### One-time live setup

1. Use a dedicated BotFather bot, **two private supergroups** (main and gift), an observer user
   and a different regular test user. Both users must join both groups and privately start the bot.
   Make the test bot an admin in both groups with permission to restrict members in the gift group.
   Stop any other instance of the test bot and disable its webhook. The conversation test consumes
   its pending updates. Use only disposable test chats and accounts.
2. Copy [`.env.e2e.example`](.env.e2e.example) to `.env.e2e` for Python, or create the `.e2e`
   directory and copy the template to `.e2e/.env.e2e` for Docker. If you already have a
   project-root `.env.e2e`, move it into `.e2e/` to share
   it with Docker. Python looks in the project root first, then in `.e2e/`. On Linux, set
   `BOT_UID` and `BOT_GID` to your IDs so the container can write the mounted directory.
   Enter the bot token, expected
   bot ID (numeric token prefix), both negative supergroup IDs and the regular test user's ID.
   Enter the observer application's API ID and hash from [Telegram](https://my.telegram.org).
   The runner reads this file directly, independently of production settings.
3. Choose **one** login method. Both prompt locally for the observer phone, Telegram code and
   two-step password if enabled. Setup fills in `E2E_OBSERVER_ID`. You may set it beforehand
   to check the login. Keep both session formats private because they grant account access.

   - `python -m e2e.setup` saves `.e2e/observer.session`. Leave `E2E_OBSERVER_SESSION` blank.
   - `python -m e2e.setup --string` writes `E2E_OBSERVER_SESSION` to `.env.e2e` without printing it.
     A populated string takes precedence over a file session.

For Docker, use the interactive setup service in place of the Python command. Choose one line.
The host directory `.e2e/` stores both the updated settings and any session file across runs.

```sh
docker compose -f compose.e2e.yaml run --rm setup
docker compose -f compose.e2e.yaml run --rm setup --string
```

#### Run live

```sh
python -m e2e.runner --live --scenario birthday
python -m e2e.runner --live --scenario conversation
python -m e2e.runner --live
```

Use `--help` for scenario names. Live runs send real Telegram messages. Only scheduler time
is simulated. The observer checks actual chat history, message IDs, order, text and mentions.
The runner checks for early, missing and repeated sends and removes recorded messages afterward.
The conversation test polls for the observer's private probes and dispatches them through the
bot's handlers for `/try`, subscriptions and a text response. No production polling loop is started.

The live suite skips membership changes by default. To include them, add `--allow-membership`.
For just that test, use `python -m e2e.runner --live --scenario membership --allow-membership`.
This **bans the test user** in the gift group, checks the notices and unban, then attempts to
invite them back. Use an observer with invite rights and a test user who accepts their invitations.
Telegram may remove the user's prior messages. If interrupted or blocked by privacy settings,
check the ban list and rejoin manually before retrying.

The Docker `live` service supplies `--live` and mounts the observer settings and session.
Use the same scenario and membership flags as with Python.

```sh
docker compose -f compose.e2e.yaml run --rm live --scenario birthday
docker compose -f compose.e2e.yaml run --rm live
```
