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
- Game listing creation and management
- Offer submission, counteroffers, and accepted-trade thread creation
- `/trade create` interactive listing creation
- `/trade set-channel` game channel configuration
- `/trade my-listings` owner listing overview
- Persistent listing controls, private management threads, and expiration worker

## Requirements

- Python 3.11+
- A Discord application and bot token
- A Discord server where you can manage channels and bot permissions

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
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

## Phase 2 listing commands

After deploying Phase 2 and restarting the bot:

- `/trade set-channel` — staff configure the game's trades, giveaways, and requests channels.
- `/trade create` — members create a listing through game/type selectors and a modal.
- `/trade my-listings` — members view their open listings.

Bundle entry uses one item per line. Optional details can follow a pipe, for example:

```text
Fuecoco
Sprigatito | Female, level 5
Quaxly
```

The Pokémon module stores each line as a Pokémon item. Other game modules can provide their own parser and formatter.

The listing owner can edit or withdraw an open listing using its public message buttons. The bot creates a private management thread for the owner. Listings expire automatically after the selected 1–90 day period (default 30 days).

Before members create listings, a server manager must configure the game's relevant public channels with `/trade set-channel`.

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


## Game configuration

Server managers can enable the registered games available to members with
`/trade configure-games`. At least one game must remain enabled. When exactly
one game is enabled, `/trade create` goes straight to listing type selection;
when multiple games are enabled, members first choose a game.

## Listing thread names

Private listing management threads use `<Listing Title> | <Poster Display Name>`.
Accepted trade threads will use `<Listing Title> | <Offer Submitter Display Name>`.


## Phase 3 — Offers & Counteroffers

Offers are submitted from public listing buttons and are recorded in the database. Negotiation messages appear in the listing owner's existing private management thread. Counteroffer recipients receive a private DM with response controls. Only an accepted offer creates a separate private trade coordination thread.

The bot applies additive SQLite migrations at startup. Back up `data/trading_bot.db` before deploying updates.

### Game-version embed colors

Game modules can override `get_embed_color(game_id)` to supply a distinct Discord
embed accent color for each supported title. The Pokémon module currently defines
Scarlet red (`#D83A45`) for `pokemon-scarlet` and Violet purple (`#7546B8`) for
`pokemon-violet`. Listing and offer embeds share this color source. Unconfigured
versions use Discord blurple. The individual version IDs will become selectable
when the game-version catalog is introduced.


## Pokémon game versions and PokéAPI

Pokémon titles are registered as separate selectable games, including paired versions. Each listing stores exactly one game ID. The current manually approved catalog is:

- Pokémon Scarlet and Pokémon Violet (Paldea Pokédex, API ID 31; separate game IDs and embed colors)
- Pokémon Sword and Pokémon Shield (Galar Pokédex, API ID 27; separate game IDs and embed colors)
- Let's Go, Pikachu! and Let's Go, Eevee! (Let's Go Kanto Pokédex, API ID 26; separate game IDs and embed colors)
- Pokémon Legends: Arceus (Hisui Pokédex, API ID 30)
- Pokémon Legends: Z-A (Lumiose City Pokédex, API resource `lumiose-city`)

PokéAPI's Pokédex endpoint supplies game-region entry numbers and species references. Pokémon details are loaded from the Pokémon endpoint and cached in SQLite for 30 days. The bot accepts a Pokédex number or species name, then stores the resolved name, selected game's Pokédex number, National Pokédex number, type data, and artwork URL with the listing item. If PokéAPI is temporarily unavailable, previously cached data can still be used.

Important: paired games remain distinct in the bot even where PokéAPI associates both games with the same regional Pokédex. Regional Pokédex membership alone does not encode every version-exclusive availability rule. Those rules must be reviewed and added as version-specific data before the bot can reject every version-exclusive mismatch. The bot does not claim that a shared regional Pokédex proves a Pokémon is obtainable in both versions.

Future titles such as Winds and Waves are intentionally not selectable until their PokéAPI Pokédex resources are available and manually reviewed. Legends: Z-A is included because PokéAPI has a `lumiose-city` Pokédex resource. Add a new entry to `src/trading_bot/games/pokemon/catalog.py` only after checking the corresponding `/api/v2/pokedex/{id-or-name}/` resource.

## Pokémon listing interactions

- Trade listings contain firm offering/requesting terms. A responder agrees to those terms and may add a note.
- Giveaway listings are claimed with an optional note.
- Open to offers listings show the host's offering bundle; responders enter what they can offer.
- Looking For listings contain a host wishlist; responders enter only Pokémon from that wishlist that they can provide. The host can use **Update wishlist** to mark fulfilled entries.
- Public listing embeds use the selected game version's configured accent color and display Pokémon artwork when available.


## Listing channel organization

Administrators can choose how game-version listings are routed:

- `/trade set-channel-mode mode:Shared channels for all Pokémon versions` routes all versions into shared category channels. Configure them with `/trade set-shared-channel` for trades/open offers, giveaways, and Looking For requests.
- `/trade set-channel-mode mode:Separate channel for each game version` routes listings using each game's individual channel configuration. Configure these with `/trade set-channel`.

Shared mode keeps each listing's selected game, game-specific embed color, and Pokémon lookup unchanged. Only the destination channel changes. The default for existing installations is separate mode so current channel configuration continues working until an administrator changes it.
