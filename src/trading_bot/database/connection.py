from pathlib import Path
import aiosqlite
import asyncio


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.connection: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA foreign_keys = ON")
        await self.connection.execute("PRAGMA journal_mode = WAL")

    async def initialize(self) -> None:
        if self.connection is None:
            raise RuntimeError("Database is not connected.")

        schema_path = Path(__file__).with_name("schema.sql")
        schema = schema_path.read_text(encoding="utf-8")
        await self.connection.executescript(schema)
        # Phase 2 migration: retain the original publication channel even if an
        # administrator later changes the game's configured listing channel.
        cursor = await self.connection.execute("PRAGMA table_info(listings)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "discord_channel_id" not in columns:
            await self.connection.execute("ALTER TABLE listings ADD COLUMN discord_channel_id INTEGER")
        if "dex_id" not in columns:
            await self.connection.execute("ALTER TABLE listings ADD COLUMN dex_id TEXT")

        # Phase 3 migration: connect each offer to its recipient and optional parent
        # so counteroffers form a traceable negotiation chain. Existing legacy rows
        # default to the listing owner as their recipient.
        cursor = await self.connection.execute("PRAGMA table_info(offers)")
        offer_columns = {row["name"] for row in await cursor.fetchall()}
        if "target_id" not in offer_columns:
            await self.connection.execute("ALTER TABLE offers ADD COLUMN target_id INTEGER")
        if "parent_offer_id" not in offer_columns:
            await self.connection.execute("ALTER TABLE offers ADD COLUMN parent_offer_id TEXT")
        if "trade_mode" not in offer_columns:
            await self.connection.execute("ALTER TABLE offers ADD COLUMN trade_mode TEXT NOT NULL DEFAULT 'keep'")
        await self.connection.execute(
            "UPDATE offers SET target_id = (SELECT owner_id FROM listings WHERE listings.id = offers.listing_id) "
            "WHERE target_id IS NULL"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_offers_target_status ON offers(target_id, status)"
        )
        # Pokémon wishlist completion marker; additive migration for existing listings.
        cursor = await self.connection.execute("PRAGMA table_info(listing_items)")
        item_columns = {row["name"] for row in await cursor.fetchall()}
        if "fulfilled" not in item_columns:
            await self.connection.execute("ALTER TABLE listing_items ADD COLUMN fulfilled INTEGER NOT NULL DEFAULT 0")
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS pokemon_api_cache (cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT NOT NULL)"
        )
        # Channel routing supports either per-game channels or shared channels
        # by listing category. Default to separate to preserve existing server
        # routing until an administrator explicitly changes the mode.
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS channel_routing_settings ("
            "setting_key TEXT PRIMARY KEY, setting_value TEXT NOT NULL, "
            "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        await self.connection.execute(
            "INSERT OR IGNORE INTO channel_routing_settings (setting_key, setting_value) "
            "VALUES ('mode', 'separate')"
        )
        # Per-listing-type notification roles and moderator reports.
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS listing_ping_roles (listing_type TEXT PRIMARY KEY, role_id INTEGER NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS trade_reports (id TEXT PRIMARY KEY, trade_id TEXT, listing_id TEXT NOT NULL, reporter_id INTEGER NOT NULL, reason TEXT NOT NULL, details TEXT, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT)"
        )
        # Wishlist notifications can be disabled without deleting wishlist entries.
        cursor = await self.connection.execute("PRAGMA table_info(user_profiles)")
        profile_columns = {row["name"] for row in await cursor.fetchall()}
        if "wishlist_notifications" not in profile_columns:
            await self.connection.execute(
                "ALTER TABLE user_profiles ADD COLUMN wishlist_notifications INTEGER NOT NULL DEFAULT 1"
            )
        if "wishlist_public" not in profile_columns:
            await self.connection.execute(
                "ALTER TABLE user_profiles ADD COLUMN wishlist_public INTEGER NOT NULL DEFAULT 1"
            )

        # Phase 3 user profiles and self-managed Pokémon collection records.
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS user_profiles ("
            "user_id INTEGER PRIMARY KEY, description TEXT NOT NULL DEFAULT '', "
            "favorite_pokemon TEXT, favorite_game TEXT, favorite_type TEXT, "
            "public_profile INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "FOREIGN KEY (user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE)"
        )
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS pokemon_collection_entries ("
            "id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, game_id TEXT NOT NULL, pokemon_name TEXT NOT NULL, "
            "national_dex_number INTEGER NOT NULL, game_dex_number INTEGER NOT NULL, "
            "status TEXT NOT NULL CHECK(status IN ('registered','owned')), shiny INTEGER NOT NULL DEFAULT 0, "
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "UNIQUE(user_id, game_id, national_dex_number, status), "
            "FOREIGN KEY(user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_collection_user_game ON pokemon_collection_entries(user_id, game_id)"
        )
        # v0.6.2: track progress independently for each in-game Pokédex,
        # including optional DLC Pokédexes. Keep the prior table for compatibility.
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS pokemon_collection_dex_entries ("
            "id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, game_id TEXT NOT NULL, dex_id TEXT NOT NULL, "
            "dex_name TEXT NOT NULL, pokemon_name TEXT NOT NULL, national_dex_number INTEGER NOT NULL, "
            "game_dex_number INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('registered','owned')), "
            "shiny INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "UNIQUE(user_id, game_id, dex_id, national_dex_number, status), "
            "FOREIGN KEY(user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_collection_dex_user_game ON pokemon_collection_dex_entries(user_id, game_id, dex_id)"
        )
        # Migrate old collection entries into the primary Pokédex bucket.
        await self.connection.execute(
            "INSERT OR IGNORE INTO pokemon_collection_dex_entries "
            "(id,user_id,game_id,dex_id,dex_name,pokemon_name,national_dex_number,game_dex_number,status,shiny,created_at,updated_at) "
            "SELECT id,user_id,game_id,"
            "CASE WHEN game_id IN ('pokemon-scarlet','pokemon-violet') THEN 'paldea' ELSE 'main' END,"
            "CASE WHEN game_id IN ('pokemon-scarlet','pokemon-violet') THEN 'Paldea Pokédex' ELSE 'Main Pokédex' END,"
            "pokemon_name,national_dex_number,game_dex_number,status,shiny,created_at,updated_at "
            "FROM pokemon_collection_entries"
        )
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
