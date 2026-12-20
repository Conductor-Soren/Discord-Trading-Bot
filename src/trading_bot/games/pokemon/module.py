from __future__ import annotations

from typing import Any

from trading_bot.games.base import GameModule


class PokemonModule(GameModule):
    """A single selectable Pokémon game/version backed by one or more Pokédexes."""

    game_id = "pokemon"
    display_name = "Pokémon"

    def __init__(self, *, game_id: str, display_name: str, pokedex_ids: tuple[int | str, ...], color: int):
        self.game_id = game_id
        self.display_name = display_name
        self.pokedex_ids = pokedex_ids
        self.pokedexes = ()
        self.embed_color = color
        self.api = None

    def attach_api(self, api) -> None:
        self.api = api

    def get_embed_color(self, game_id: str | None = None) -> int:
        return self.embed_color

    def get_listing_fields(self) -> list[dict[str, Any]]:
        return [
            {"name": "species", "label": "Pokémon", "required": True},
            {"name": "form", "label": "Form", "required": False},
            {"name": "notes", "label": "Additional details", "required": False},
        ]

    def serialize_item_line(self, item_data: dict[str, Any]) -> str:
        number = item_data.get("dex_number")
        species = str(item_data.get("species") or item_data.get("name", "Pokémon"))
        value = str(number) if number is not None else species
        notes = item_data.get("notes")
        return value + (f" | {notes}" if notes else "")

    def parse_item_line(self, line: str) -> dict[str, Any]:
        species, separator, details = line.partition("|")
        species = species.strip().lstrip("#").strip()
        item: dict[str, Any] = {"species": species}
        if separator and details.strip():
            item["notes"] = details.strip()
        return item

    async def resolve_item(self, item_data: dict[str, Any]) -> dict[str, Any]:
        if self.api is None:
            raise ValueError("Pokémon lookup is not initialized. Please try again shortly.")
        query = str(item_data.get("species") or item_data.get("dex_number") or "").strip()
        if not query:
            raise ValueError("Enter a Pokédex number or Pokémon name.")
        resolved = await self.api.resolve(self.pokedex_ids, query)
        resolved.update({k: v for k, v in item_data.items() if k not in resolved})
        return resolved

    def validate_item(self, item_data: dict[str, Any]) -> None:
        species = item_data.get("species") or item_data.get("name")
        if not isinstance(species, str) or not species.strip():
            raise ValueError("Enter a Pokédex number or Pokémon name.")

    def format_item(self, item_data: dict[str, Any]) -> str:
        species = item_data.get("species") or item_data.get("name", "Unknown Pokémon")
        number = item_data.get("dex_number")
        prefix = f"#{int(number):03d} " if number is not None else ""
        details = []
        if item_data.get("form"):
            details.append(str(item_data["form"]))
        if item_data.get("shiny"):
            details.append("Shiny")
        if item_data.get("notes"):
            details.append(str(item_data["notes"]))
        suffix = f" ({', '.join(details)})" if details else ""
        return f"{prefix}{species}{suffix}"

    def get_search_fields(self) -> list[str]:
        return ["species", "dex_number", "form"]
