import asyncio
import logging

import discord
from discord.ext import commands

from trading_bot.config import load_settings
from trading_bot.database import Database
from trading_bot.games import GameRegistry
from trading_bot.games.pokemon import build_pokemon_modules
from trading_bot.services.pokemon_api import PokemonAPI
from trading_bot.logging_config import configure_logging

logger = logging.getLogger(__name__)


class TradingBot(commands.Bot):
    def __init__(self, database: Database, guild_id: int):
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.database = database
        self.guild_id = guild_id
        self._presence_task: asyncio.Task | None = None
        self.games = GameRegistry()
        self.pokemon_api = PokemonAPI(database)
        for module in build_pokemon_modules(self.pokemon_api):
            self.games.register(module)

    async def setup_hook(self) -> None:
        await self.database.connect()
        await self.database.initialize()
        logger.info("Database initialized.")

        await self.load_extension("trading_bot.extensions.general")
        await self.load_extension("trading_bot.extensions.trade")
        await self.load_extension("trading_bot.extensions.user")
        await self.load_extension("trading_bot.extensions.menu")
        await self.load_extension("trading_bot.extensions.server_menu")

        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        logger.info("Synchronized %s guild slash command(s).", len(synced))
        if self._presence_task is None or self._presence_task.done():
            self._presence_task = asyncio.create_task(
                self._rotate_presence(), name="pokeexchange-presence-rotation"
            )

    async def _presence_counts(self) -> tuple[int, int]:
        async with self.database.lock:
            cursor = await self.database.connection.execute(
                "SELECT COUNT(*) AS count FROM listings "
                "WHERE status IN ('open', 'pending') AND listing_type != 'giveaway'"
            )
            listings = int((await cursor.fetchone())["count"])
            cursor = await self.database.connection.execute(
                "SELECT COUNT(*) AS count FROM giveaways g "
                "JOIN listings l ON l.id=g.listing_id "
                "WHERE g.status='accepting' AND l.status='open'"
            )
            giveaways = int((await cursor.fetchone())["count"])
        return listings, giveaways

    async def _rotate_presence(self) -> None:
        await self.wait_until_ready()
        index = 0
        try:
            while not self.is_closed():
                listings, giveaways = await self._presence_counts()
                statuses = [
                    f"Watching {listings} active listings" if listings else "Waiting for the next great trade!",
                    f"Watching {giveaways} active giveaways" if giveaways else "Watching for the next giveaway",
                    "Watching the community leaderboards",
                    "Watching trainers complete their Pokédex",
                    "Watching over the trading hub",
                ]
                # Use a custom activity so every phrase is displayed exactly as
                # written instead of relying on Discord's activity-type prefix.
                activity = discord.CustomActivity(name=statuses[index % len(statuses)])
                await self.change_presence(activity=activity)
                index += 1
                await asyncio.sleep(45)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("PokéExchange presence rotation stopped unexpectedly.")

    async def close(self) -> None:
        if self._presence_task is not None and not self._presence_task.done():
            self._presence_task.cancel()
            try:
                await self._presence_task
            except asyncio.CancelledError:
                pass
        await self.pokemon_api.close()
        await self.database.close()
        await super().close()


async def run_bot() -> None:
    settings = load_settings()
    configure_logging(settings.log_level)

    database = Database(settings.database_path)
    bot = TradingBot(database=database, guild_id=settings.guild_id)

    async with bot:
        await bot.start(settings.discord_token)
