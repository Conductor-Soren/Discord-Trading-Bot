from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    guild_id: int
    database_path: Path
    log_level: str = "INFO"


def load_settings() -> Settings:
    load_dotenv()

    token = os.getenv("DISCORD_TOKEN", "").strip()
    guild_id_raw = os.getenv("DISCORD_GUILD_ID", "").strip()
    database_path = Path(os.getenv("DATABASE_PATH", "data/trading_bot.db"))
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()

    if not token or token == "put_your_bot_token_here":
        raise RuntimeError("DISCORD_TOKEN is missing. Set it in your .env file.")

    if not guild_id_raw.isdigit():
        raise RuntimeError("DISCORD_GUILD_ID must be a numeric Discord server ID.")

    return Settings(
        discord_token=token,
        guild_id=int(guild_id_raw),
        database_path=database_path,
        log_level=log_level,
    )
