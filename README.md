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

## Trading notifications and safety (0.5.0)

Server staff can configure one optional notification role per listing type:

- `/trade set-ping-role` with Trade, Giveaway, Open to offers, or Looking for.
- `/trade remove-ping-role` removes that type's ping.

For normal Trade listings, responders enter any Pokémon they are offering and select the Pokémon they want from the host's listed offering bundle. Both sides support multiple entries. Looking For responses remain restricted to the host's wishlist.

Trade completion now requires both participants to run `/trade complete` with the listing's short ID. The original public listing is marked Completed and associated private threads are removed only after both confirmations.

Either participant can use `/trade report-trade` with the listing ID and a reason to flag an active trade. Reports are stored in `trade_reports` and the trade is marked disputed for staff review. A staff-facing report dashboard and feedback/profile system are not included in this milestone.


## Accepted trade workflow (0.5.1)

When an offer is accepted, the private trade coordination thread contains a summary of the selected game version and both sides of the accepted exchange. Both participants use **Confirm / Complete Trade** to confirm completion. The first confirmation is recorded; the second marks the trade completed and removes the listing’s private threads while retaining the database history.

The listing owner can use **Cancel Trade** to cancel the accepted trade attempt and reopen the original listing for new offers. The listing’s private management thread and negotiation history are retained, while the cancelled trade’s coordination thread is deleted. If either participant has already confirmed completion, cancellation is blocked and moderator review is required.

## Phase 3 — User profiles

Members can use `/user profile` to view their community profile, `/user edit` to set a description, `/user favorite` to set favorite Pokémon/game/type, and `/user visibility` to make the profile public or private. `/user feedback` and `/user badges` show received reviews and earned badges.

### Looking For wishlist and automatic match pings (v0.7.5)

Members can maintain a Pokémon wishlist with `/user looking-for-add`, `/user looking-for-remove`, and `/user looking-for-list`. Add a species name and optional form; choose a game to receive matches for that game only, or leave the game blank to match any supported game. `/user wishlist-notifications` enables or disables automatic pings without removing saved wishlist entries. Wishlist entries also appear on the member's community profile.

When a new Trade, Giveaway, or Open to Offers listing includes a Pokémon on a member's wishlist, PokéExchange mentions that member on the public listing post. The listing owner is excluded, game and form preferences are respected, and each member is notified at most once per listing. Looking For request listings do not trigger availability notifications.

Pokémon collection progress is managed separately with `/user collection-add`, `/user collection-remove`, and `/user collection`. Entries are self-reported, keyed to a supported Pokémon game, and can be marked registered or owned. The bot does not infer ownership or Pokédex completion from trades.


### Bulk Pokémon collection registration (v0.6.1)

Use `/user collection-add` with a selected game, a comma-separated list of Pokédex numbers/ranges, and a status. Examples:

- `1-151` adds the selected game's Pokédex entries 1 through 151.
- `1-151,25,133` adds a range plus individual entries.
- `25,133,150` adds three individual entries.

Numbers are validated against that game's configured PokéAPI Pokédex. A range may contain up to 501 numbers. Re-adding an existing entry updates its status details rather than creating a duplicate.

**Living Dex form availability:** PokéAPI's Pokédex data does not reliably identify every form obtainable in each individual game. The bot does not currently infer per-game form availability from generation metadata. A reviewed game-by-game form availability dataset is required before Living Dex form requirements can be switched on.


### Multiple Pokédexes and optional DLC (v0.6.2)

Scarlet and Violet have separate collection targets for:
- `paldea` — base-game Pokédex (default)
- `kitakami` — The Teal Mask
- `blueberry` — The Indigo Disk

Run `/user collection-dexes` to list a game's Pokédex IDs. Use the `dex` option with `/user collection-add`, `/user collection`, and `/user collection-remove`. Omitting `dex` selects the base-game Pokédex. DLC targets are optional and never make base-game completion incomplete.

The same species may appear in more than one regional Pokédex, and is tracked independently in each one. Existing collection records migrate into the `main` primary Pokédex bucket.


## Pokémon game and Pokédex catalogue (v0.6.8)

PokéExchange supports individual game versions across Generations I–IX. Use `/user collection-dexes` to see the regional Pokédexes available for a selected game, then use the `dex` option with `/user collection-add` and `/user collection-remove`. Game selection uses autocomplete; type part of a game title to find it.

Regional subdivisions include Central/Coastal/Mountain Kalos, the four Alola island Pokédexes in Sun/Moon and Ultra Sun/Ultra Moon, and the Galar, Isle of Armor, and Crown Tundra Pokédexes in Sword/Shield. Scarlet/Violet retain Paldea, Kitakami, and Blueberry. DLC Pokédexes are optional. National Pokédexes are not included in completion totals.


## PokéExchange Leaderboards (v0.7.0)

Administrators can configure a dedicated leaderboard channel with
`/trade set-leaderboard-channel channel:#leaderboards`. The bot maintains
three Top 10 messages and refreshes them every 30 minutes:

- Registered regional Pokédex completion (minimum 50 registered entries).
- Successfully completed trades (both participants receive credit).
- Average received trade rating (minimum five reviews).

Administrators can force an update with `/trade update-leaderboards`.
