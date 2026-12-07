# 🏓 Pickleball Tournament Manager

A Telegram-based pickleball tournament management system built with Python.
It helps organize tournaments, generate balanced fixtures, manage match
scoring, calculate standings, and maintain player career statistics.

Designed for pickleball groups that want tournament management directly
inside Telegram without relying on spreadsheets or manual calculations.

## Features

### Tournament management
- Guided interactive tournament creation.
- Singles, Fixed Doubles and Americano Doubles.
- Player selection and registration.
- Support for 1–4 courts.
- Tournament fixture generation and validation.
- Tournament history and summaries.
- Full revenge rounds for Singles and Fixed Doubles.
- Rest fairness during fixture scheduling.

### Tournament formats

| Format | Description |
|---|---|
| Singles | Individual players compete head-to-head. |
| Fixed Doubles | Teams are randomly generated and remain together. |
| Americano Doubles | Rotating partners with individual player standings. |

### Scoring

**Singles and Fixed Doubles**
- Service Point scoring.
- Rally Point scoring.
- First to 15 points.
- Win by 2 points.

**Americano Doubles**
- Legacy scoring.
- Selectable exact targets: 11, 15 or 21.
- No win-by-two requirement.

### Americano scheduling

Two scheduling modes are available:

**Standard Americano**
- Balanced player participation.
- For 10–16 players, exactly 8 appearances per player.
- Partnership and opponent repetition are minimized where possible.
- Smaller groups use a dedicated balanced scheduling strategy.

**All Partner Combinations**
- Ensures every unique player partnership appears at least once.
- Uses the minimum required number of matches.
- Handles unavoidable repeat partnerships when required.

Americano supports 4–16 players.

### Match management
- Automatic fixture generation.
- Court allocation.
- Next-match tracking.
- Match announcements.
- Manual score entry.
- Score correction and audit records.
- Forfeit and unforfeit management.
- Abandonment tracking.

### Live scoring
- Interactive live scoreboard.
- Point-by-point score updates.
- Undo previous scoring actions.
- Score confirmation and finalization.
- Revision-aware updates.
- Persistent live scoring events.
- Final results are saved through an atomic database operation.

Only authorized active players or administrators can confirm live match scores.

### Standings and reports
- Tournament leaderboard.
- Individual player standings.
- Matches played and win/loss records.
- Points for and against.
- Goal/point difference (GD).
- Win percentage.
- Recent tournament standings.
- Completed tournament history.
- Tournament summary reports.
- Excel report export.

### Player career statistics
- Individual career profiles.
- Career leaderboard and ranking.
- Tournament medal tally.
- Titles, runner-up and third-place finishes.
- Career match and point statistics.
- Partnership performance.
- Opponent performance.
- Match history.
- Career records and milestones.
- Achievement notifications.

### Telegram dashboard
Interactive menus for:
- Quick start and player registration
- Tournaments
- Fixtures
- Standings
- Players
- Player profiles
- Reports
- Awards and records
- Administration
- Help

The dashboard is designed for short, button-led screens. Start with
`/dashboard`, join the group as a player, open an active tournament, and use
**Enter scores** for match results. The suggested match opens direct score
entry; enter both scores and confirm before the result is saved. Live scoring
and team-by-team entry remain available as alternate methods. Player profiles
include career performance, match history, and available achievements.

## Telegram Commands

Use `/dashboard` to access the interactive menu.

| Command | Description |
|---|---|
| `/start` | Start or connect the bot |
| `/dashboard` | Open the main dashboard |
| `/help` | Display the command guide |
| `/newtournament` | Create a tournament |
| `/join` | Register or link a player profile |
| `/addplayer Name` | Add a player |
| `/removeplayer Name` | Remove a player |
| `/players` | List registered players |
| `/nextmatch` | Show the next pending match |
| `/fixtures` | View tournament fixtures |
| `/enterscore` | Select a match and enter its score |
| `/score match1 15-10` | Record a match result |
| `/score CODE match1 15-10` | Record a result for a specific tournament |
| `/forfeit` | Record a match forfeit |
| `/unforfeit` | Reverse a forfeit |
| `/leaderboard [CODE]` | View tournament standings |
| `/announce CODE` | Publish match announcements |
| `/summary CODE` | Generate a tournament summary |
| `/history` | View completed tournaments |
| `/stats` | View career statistics |
| `/playerstats NAME` | View an individual player profile |
| `/export CODE` | Download an Excel report |
| `/groupid` | Display the Telegram group ID |
| `/myid` | Display your Telegram user ID |
| `/dbstatus` | Display database information |

`CODE` represents a tournament code.

For tracked match announcements, players can also reply with the match score,
for example `15 12`.

Some commands and administrative actions are restricted by user permissions.

## Technology Stack

| Component | Technology |
|---|---|
| Language | Python 3.13+ |
| Bot framework | python-telegram-bot |
| Database | SQLite |
| Configuration | python-dotenv |
| Excel reports | openpyxl |
| Image processing dependency | Pillow |
| Deployment | Linux / Raspberry Pi |
| Service management | systemd |

## Project Structure

```text
pickleball-bot/
│
├── app/
│   ├── main.py                 # Application entry point
│   ├── chat_context.py         # Admin and group context
│   ├── database.py             # Database and persistence
│   ├── tournament_wizard.py   # Tournament creation workflow
│   ├── scheduler.py            # Fixture generation
│   ├── scoring.py              # Match scoring and results
│   ├── dashboard.py            # Interactive Telegram dashboard
│   ├── match_display.py        # Match presentation
│   ├── reports.py              # Statistics and reports
│   └── achievements.py         # Career achievements
│
├── data/
│   └── tournament.db           # SQLite database (generated)
│
├── tests/
│   ├── test_regression.py
│   ├── test_dashboard.py
│   ├── test_fixture_validation.py
│   ├── test_match_display.py
│   ├── test_rc_hardening.py
│   ├── test_career_ranking.py
│   ├── test_parallel_scheduler.py
│   └── test_round_based_solver.py
│
├── scripts/
│   └── import_actual_americano.py
│
├── backups/                    # Local backups (not version controlled)
├── .env                        # Private configuration
├── .env.example                # Configuration template
├── .gitignore
├── requirements.txt
└── README.md
```

## Requirements

- Python 3.13 or newer.
- A Telegram bot token.
- A Telegram group where the bot can operate.
- Linux, Raspberry Pi OS or another supported operating system.

## Installation

### 1. Clone the project

```bash
git clone <YOUR_REPOSITORY_URL> pickleball-bot
cd pickleball-bot
```

Alternatively, use an existing project directory.

### 2. Create a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment variables

```bash
cp .env.example .env
nano .env
```

Configure the required values:

```dotenv
BOT_TOKEN=YOUR_TELEGRAM_BOT_TOKEN

# Comma-separated Telegram administrator user IDs
ADMIN_USER_IDS=123456789

# Optional: default Telegram group ID for private admin commands
DEFAULT_GROUP_ID=-1001234567890

# Optional: database location
# DATABASE_PATH=/absolute/path/to/tournament.db
```

Never publish your actual `.env` file.

### 5. Start the bot

```bash
python app/main.py
```

The application initializes the SQLite database automatically.

## Configuration Reference

| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | Yes | Telegram bot token |
| `ADMIN_USER_IDS` | No | Comma-separated administrator IDs |
| `DEFAULT_GROUP_ID` | No | Default group for private administrator commands |
| `DATABASE_PATH` | No | Custom SQLite database path |

If `DATABASE_PATH` is not specified, the application uses:

```text
data/tournament.db
```

## Database

The application uses SQLite with foreign-key enforcement.

The database contains the following main tables:

| Table | Purpose |
|---|---|
| `groups` | Telegram groups |
| `players` | Registered players |
| `tournaments` | Tournament information |
| `tournament_players` | Tournament participants |
| `matches` | Match fixtures and results |
| `score_audit` | Score audit records |
| `score_correction_audit` | Score correction history |
| `match_forfeits` | Forfeit records |
| `match_forfeit_audit` | Forfeit audit history |
| `match_abandonments` | Abandoned matches |
| `match_live_scores` | Active live score state |
| `match_live_score_events` | Live scoring event history |
| `match_announcements` | Match announcement tracking |
| `achievement_awards` | Career achievement awards |
| `achievement_baselines` | Achievement baseline data |

### Database backup

Create a consistent SQLite backup using:

```bash
sqlite3 data/tournament.db \
  ".backup 'data/tournament-backup.db'"
```

Restore only after stopping the bot and preserving the existing database:

```bash
sudo systemctl stop pickleball-bot.service

cp data/tournament-backup.db data/tournament.db

sudo systemctl start pickleball-bot.service
```

Use the correct database path if `DATABASE_PATH` is customized.

## Testing

Run the test suite from the project root:

```bash
source venv/bin/activate
python -m unittest discover -s tests -v
```

Run an individual test module:

```bash
python -m unittest tests.test_regression -v
```

Run syntax checks:

```bash
python -m compileall -q app tests
```

## Raspberry Pi Deployment

The bot can run continuously using systemd.

Example service configuration:

```ini
[Unit]
Description=Pickleball Tournament Manager Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=YOUR_LINUX_USER
WorkingDirectory=/path/to/pickleball-bot
ExecStart=/path/to/pickleball-bot/venv/bin/python /path/to/pickleball-bot/app/main.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Save the service as:

```text
/etc/systemd/system/pickleball-bot.service
```

Enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable pickleball-bot.service
sudo systemctl start pickleball-bot.service
```

### Service management

Check status:

```bash
sudo systemctl status pickleball-bot.service
```

Restart:

```bash
sudo systemctl restart pickleball-bot.service
```

Stop:

```bash
sudo systemctl stop pickleball-bot.service
```

View logs:

```bash
sudo journalctl -u pickleball-bot.service -f
```

## Security and Maintenance

- Never commit `.env` or Telegram bot tokens.
- Restrict administrator IDs to trusted Telegram users.
- Keep database backups outside the Git repository.
- Avoid exposing the SQLite database publicly.
- Stop the service before replacing the live database.
- Test application changes before deploying them.
- Preserve audit records when correcting tournament results.

## Current Deployment

The production deployment is maintained on a Raspberry Pi.

The production service is:

```text
pickleball-bot.service
```

The application uses a Python virtual environment and a persistent SQLite database.

## License

No public license has been assigned yet.
All rights remain with the project owner unless a license is added.
