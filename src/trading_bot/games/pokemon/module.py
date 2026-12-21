from __future__ import annotations

from typing import Any
import logging

from trading_bot.games.base import GameModule

logger = logging.getLogger(__name__)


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
        details = []
        if item_data.get("form"):
            details.append(f"form={item_data['form']}")
        if item_data.get("notes"):
            details.append(str(item_data["notes"]))
        return value + (" | " + " | ".join(details) if details else "")

    def parse_item_line(self, line: str) -> dict[str, Any]:
        parts = [part.strip() for part in line.split("|")]
        species = parts[0].lstrip("#").strip()
        item: dict[str, Any] = {"species": species}
        notes = []
        regional_forms = {
            "alolan", "alola", "galarian", "galar", "hisuian", "hisui",
            "paldean", "paldea",
        }
        for detail in parts[1:]:
            if not detail:
                continue
            if detail.casefold().startswith(("form=", "form:")):
                form = detail[5:].strip()
                if not form:
                    raise ValueError("Enter a form after `form=`, for example `158|Alolan`.")
                item["form"] = form
            elif detail.casefold() in regional_forms and not item.get("form"):
                # Compact input is supported too: `158|Alolan`.
                item["form"] = detail
            else:
                notes.append(detail)
        if notes:
            item["notes"] = " | ".join(notes)
        return item

    async def resolve_item(self, item_data: dict[str, Any]) -> dict[str, Any]:
        if self.api is None:
            raise ValueError("Pokémon lookup is not initialized. Please try again shortly.")
        query = str(item_data.get("species") or item_data.get("dex_number") or "").strip()
        if not query:
            raise ValueError("Enter a Pokédex number or Pokémon name.")
        resolved = await self.api.resolve(self.pokedex_ids, query)
        resolved.update({k: v for k, v in item_data.items() if k not in resolved})
        requested_form = str(item_data.get("form") or "").strip()
        if requested_form:
            form_key = requested_form.casefold().strip().replace("_", "-").replace(" ", "-")
            form_aliases = {
                "alolan": "alola", "alola": "alola",
                "galarian": "galar", "galar": "galar",
                "hisuian": "hisui", "hisui": "hisui",
                "paldean": "paldea", "paldea": "paldea",
            }
            form_slug = form_aliases.get(form_key, form_key)
            species_slug = str(resolved.get("species_slug") or query).casefold().replace(" ", "-")
            pokemon_slug = f"{species_slug}-{form_slug}"
            logger.info("Resolving requested Pokémon form: species=%s requested_form=%s form_slug=%s resource=%s", species_slug, requested_form, form_slug, pokemon_slug)
            # A requested regional form must resolve to its own PokéAPI resource.
            # Never fall back to the base species image: that silently shows the
            # wrong Pokémon artwork while the listing text claims another form.
            pokemon = await self.api._cached_json(
                f"pokemon:{pokemon_slug}", f"https://pokeapi.co/api/v2/pokemon/{pokemon_slug}/"
            )
            sprites = pokemon.get("sprites") or {}
            other_sprites = sprites.get("other") or {}
            home_sprites = other_sprites.get("home") or {}
            artwork = other_sprites.get("official-artwork") or {}
            # Prefer the HOME render for the exact resolved regional form.
            # Some forms lack HOME artwork, so retain the normal artwork/sprite fallbacks.
            form_image = home_sprites.get("front_default") or artwork.get("front_default") or sprites.get("front_default")
            if not form_image:
                raise ValueError(
                    f"PokéAPI did not provide artwork for {resolved.get('species', query)} "
                    f"({requested_form} form)."
                )
            form_api_id = pokemon.get("id")
            resolved["image_url"] = form_image
            resolved["form"] = requested_form
            resolved["form_slug"] = pokemon_slug
            resolved["pokemon_api_id"] = form_api_id
            logger.info("Resolved Pokémon form artwork: species=%s form=%s form_slug=%s pokemon_api_id=%s image_url=%s", resolved.get("species"), requested_form, pokemon_slug, form_api_id, form_image)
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
