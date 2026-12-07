# Home monitoring and automation

This directory is organized by purpose. Runtime data and credentials are kept
out of source-control history.

## Layout

- `monitoring/firestick/` — Fire TV usage tracking and YouTube controls
- `monitoring/samsung-tv/` — Samsung TV app, DNS, and power monitoring
- `monitoring/jellyfin/` — Jellyfin monitor
- `bots/` — Telegram control and IPO alert scripts
- `projects/` — self-contained bot and Tizen projects
- `network/` — network and wake-on-LAN helpers
- `reports/` — usage reports and graph generation
- `data/` — SQLite database and runtime state
- `config/` — local configuration and credentials
- `archive/` — historical backups and legacy files

## Scheduled jobs

The user crontab runs the Fire TV minute cycle and Samsung TV trackers every
minute. It sends the Fire TV and Samsung usage reports daily at 22:00. Report
output and errors are logged to `/tmp/send_usage.log`.

The daily Telegram report sends concise summaries for Firestick 1080p at
`192.168.1.13` and Samsung Tizen at `192.168.1.9`. It shows app totals for
today, the last 7 days, and this month; the Samsung summary also includes
today's TV-on time and visible-app estimates. Firestick 4K is excluded from
these report messages. YouTube time remains shared across monitored devices.
`/unblock 30` adds 30 minutes to that shared daily allowance; Samsung Tizen
enforcement uses the TV remote to return to Home when its YouTube app reaches
the limit or evening cutoff. The Firestick 4K must have an authorized ADB
connection for its usage and enforcement to be included reliably.

In the Telegram bot, `/stats` (or `/status`) returns today's app usage for the
Firestick 1080p and Samsung TV, plus the shared YouTube limit and restriction
status. Samsung app times are estimated from visible-minute samples.
Telegram command suggestions are registered for private chats; `/unblock`
requires a number of minutes after the suggestion, for example `/unblock 30`.

The systemd units for the Telegram controller, HomeBot, Pickleball bot, and
YouTube Shorts guard point to their corresponding paths under this layout.

## Local setup

Configuration files and runtime data are intentionally ignored by Git. Keep
`config/telegram.conf`, `config/qb_bot.conf`, `config/credentials/`, and
`projects/homebot/.env` local to this machine. The Tizen websocket controller
uses the local virtualenv under `projects/tizenws-test/`; install its packages
with `projects/tizenws-test/venv/bin/python -m pip install -r projects/tizenws-test/requirements.txt`.
