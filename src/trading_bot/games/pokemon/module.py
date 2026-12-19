from typing import Any

from trading_bot.games.base import GameModule


class PokemonModule(GameModule):
    game_id = "pokemon"
    display_name = "Pokémon"

    def get_listing_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "species", "label": "Pokémon", "required": True},
            {"name": "form", "label": "Form", "required": False},
            {"name": "level", "label": "Level", "required": False},
            {"name": "shiny", "label": "Shiny", "required": False},
            {"name": "game_version", "label": "Game/version", "required": False},
            {"name": "notes", "label": "Additional details", "required": False},
        ]

    def validate_item(self, item_data: dict[str, Any]) -> None:
        species = item_data.get("species")
        if not isinstance(species, str) or not species.strip():
            raise ValueError("Pokémon item requires a species name.")

        level = item_data.get("level")
        if level is not None and not 1 <= int(level) <= 100:
            raise ValueError("Pokémon level must be between 1 and 100.")

    def format_item(self, item_data: dict[str, Any]) -> str:
        species = item_data.get("species", "Unknown Pokémon")
        details = []
        if item_data.get("form"):
            details.append(str(item_data["form"]))
        if item_data.get("level") is not None:
            details.append(f"Lv. {item_data['level']}")
        if item_data.get("shiny"):
            details.append("Shiny")
        suffix = f" ({', '.join(details)})" if details else ""
        return f"{species}{suffix}"

    def get_search_fields(self) -> list[str]:
        return ["species", "form", "game_version"]
