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

Choose Docker or Python and run the commands from the project root. Offline tests simulate
dates and Telegram responses. They run in CI and need no credentials.

#### Docker

Pull the published image.

```sh
docker compose -f compose.e2e.yaml pull e2e
```

For local changes, set `E2E_IMAGE=cupboard-bot:e2e-local` in the project `.env` and build locally instead.

```sh
docker compose -f compose.e2e.yaml build local
```

Run offline.

```sh
docker compose -f compose.e2e.yaml run --rm e2e
```

After [live setup](#live-setup), sign in once.

```sh
docker compose -f compose.e2e.yaml run --rm setup
```

Run live.

```sh
docker compose -f compose.e2e.yaml run --rm live
```

#### Python

Install the dependencies in your activated virtual environment.

```sh
python -m pip install -r requirements-e2e.txt
```

Run offline.

```sh
python -m e2e.runner
```

After [live setup](#live-setup), sign in once.

```sh
python -m e2e.setup
```

Run live.

```sh
python -m e2e.runner --live
```

#### Live setup

Live tests run locally and send real Telegram messages. Follow these steps for either setup.

1. Create a test bot with [BotFather](https://t.me/BotFather) and two private supergroups
   (main and gift). Make the bot an admin in both and allow it to restrict members in the gift group.
   Stop other instances of the test bot and disable its webhook.
2. Use two Telegram accounts. The observer checks messages. The test user receives greetings.
   Both must join both groups and start the bot privately. Keep the test user a regular member.
3. Create `.e2e/` and copy [`.env.e2e.example`](.env.e2e.example) to `.e2e/.env.e2e`.
   Fill in the bot token, bot ID (digits before the colon), both negative group IDs,
   test user ID, and the observer's [Telegram API ID and hash](https://my.telegram.org).

Sign in with the observer account. Setup fills in `E2E_OBSERVER_ID` and saves `.e2e/observer.session`.
Append `--string` to the setup command to save the session in `.env.e2e` instead.
Append `--scenario birthday` to the live command to test a single scenario.

The optional `--allow-membership` flag **temporarily bans the test user** from the gift group.
Give the observer invite rights so it can add the user back. Telegram may delete the user's
earlier messages.
