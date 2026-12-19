# Community Trading Bot

A modular, single-server Discord trading bot. The trading engine is game-agnostic;
game modules define game-specific listing fields and validation.

## Phase 1 foundation

- Python + discord.py
- SQLite + aiosqlite
- Environment-based configuration
- Modular extension and game-module loading
- Persistent database initialization
- Guild-scoped slash-command synchronization
- Basic `/ping` health check

## Requirements

- Python 3.11+
- A Discord application and bot token
- A Discord server where you can manage channels and bot permissions

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env
```

Edit `.env` and set:
- `DISCORD_TOKEN`
- `DISCORD_GUILD_ID`

Then run:

```bash
python -m trading_bot
```

On Windows PowerShell, activate with:

```powershell
.venv\Scripts\Activate.ps1
```

## Discord application setup

In the Discord Developer Portal:

1. Create an application and add a Bot user.
2. Copy the bot token into `.env`. Never commit or share it.
3. Enable the Server Members Intent only if a later feature actually requires it.
4. Invite the bot with `bot` and `applications.commands` scopes.
5. Grant only the permissions needed initially:
   - View Channels
   - Send Messages
   - Send Messages in Threads
   - Create Public Threads
   - Create Private Threads
   - Manage Threads
   - Read Message History
   - Embed Links
   - Use External Emojis (optional)

The bot will synchronize slash commands to the configured server for fast development updates.

## Project layout

```text
community-trading-bot/
├── .env.example
├── requirements.txt
├── README.md
├── deploy/
│   └── community-trading-bot.service
└── src/
    └── trading_bot/
        ├── __init__.py
        ├── __main__.py
        ├── bot.py
        ├── config.py
        ├── logging_config.py
        ├── database/
        │   ├── __init__.py
        │   ├── connection.py
        │   └── schema.sql
        ├── games/
        │   ├── __init__.py
        │   ├── base.py
        │   ├── registry.py
        │   └── pokemon/
        │       ├── __init__.py
        │       └── module.py
        └── extensions/
            ├── __init__.py
            └── general.py
```

## Database policy

The database is authoritative. Discord messages and threads are presentation and
coordination surfaces, not the only copies of trade data.

SQLite is intentional for this single-server first release. Keep the database in
`data/`, outside source control, and back it up as part of server maintenance.

## Deployment

A systemd unit template is provided in `deploy/`. It uses a dedicated working
directory and virtual environment. Adjust the `User`, `WorkingDirectory`, and
`ExecStart` values to match the account and install path on the Debian server.

Do not reuse another bot's database, virtual environment, service name, or secrets.
