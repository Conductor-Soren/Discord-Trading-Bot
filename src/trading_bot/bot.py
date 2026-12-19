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

        guild = discord.Object(id=self.guild_id)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        logger.info("Synchronized %s guild slash command(s).", len(synced))

    async def close(self) -> None:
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
