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

        # Phase 3 migration: connect each offer to its recipient and optional parent
        # so counteroffers form a traceable negotiation chain. Existing legacy rows
        # default to the listing owner as their recipient.
        cursor = await self.connection.execute("PRAGMA table_info(offers)")
        offer_columns = {row["name"] for row in await cursor.fetchall()}
        if "target_id" not in offer_columns:
            await self.connection.execute("ALTER TABLE offers ADD COLUMN target_id INTEGER")
        if "parent_offer_id" not in offer_columns:
            await self.connection.execute("ALTER TABLE offers ADD COLUMN parent_offer_id TEXT")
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
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None
