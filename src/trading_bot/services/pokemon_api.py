from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

import aiohttp

logger = logging.getLogger(__name__)
BASE_URL = "https://pokeapi.co/api/v2"
CACHE_TTL = timedelta(days=30)


class PokemonAPI:
    """PokéAPI client with a persistent SQLite cache."""

    def __init__(self, database):
        self.database = database
        self._session: aiohttp.ClientSession | None = None

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=15)
            self._session = aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "CommunityTradingBot/0.4"})
        return self._session

    async def _cached_json(self, key: str, url: str) -> dict:
        async with self.database.lock:
            cursor = await self.database.connection.execute(
                "SELECT payload, fetched_at FROM pokemon_api_cache WHERE cache_key = ?", (key,)
            )
            row = await cursor.fetchone()
        if row:
            try:
                fetched = datetime.fromisoformat(row["fetched_at"])
                if datetime.now(timezone.utc) - fetched < CACHE_TTL:
                    return json.loads(row["payload"])
            except (ValueError, TypeError, json.JSONDecodeError):
                pass
        session = await self._get_session()
        try:
            async with session.get(url) as response:
                if response.status == 404:
                    raise ValueError("That Pokémon isn't in this game's configured Pokédex.")
                response.raise_for_status()
                payload = await response.json()
        except (aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("PokéAPI request failed for %s: %s", url, exc)
            if row:
                return json.loads(row["payload"])
            raise ValueError("Pokémon data is temporarily unavailable. Please try again later.") from exc
        async with self.database.lock:
            await self.database.connection.execute(
                "INSERT INTO pokemon_api_cache(cache_key, payload, fetched_at) VALUES (?, ?, ?) "
                "ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload, fetched_at=excluded.fetched_at",
                (key, json.dumps(payload), datetime.now(timezone.utc).isoformat()),
            )
            await self.database.connection.commit()
        return payload

    async def pokedex_total(self, pokedex_id: int | str) -> int:
        """Return the number of entries in a cached PokéAPI Pokédex resource."""
        dex = await self._cached_json(
            f"pokedex:{pokedex_id}", f"{BASE_URL}/pokedex/{pokedex_id}/"
        )
        return len(dex.get("pokemon_entries", []))

    async def resolve(self, pokedex_ids: tuple[int, ...], query: str) -> dict:
        entries = []
        for pokedex_id in pokedex_ids:
            dex = await self._cached_json(f"pokedex:{pokedex_id}", f"{BASE_URL}/pokedex/{pokedex_id}/")
            entries.extend(dex.get("pokemon_entries", []))
        normalized = re.sub(r"[^a-z0-9]", "", query.lower())
        if query.isdigit():
            number = int(query)
            matches = [e for e in entries if int(e["entry_number"]) == number]
        else:
            matches = [e for e in entries if re.sub(r"[^a-z0-9]", "", e["pokemon_species"]["name"].lower()) == normalized]
            if not matches:
                matches = [e for e in entries if normalized in re.sub(r"[^a-z0-9]", "", e["pokemon_species"]["name"].lower())]
        if not matches:
            raise ValueError(f"Couldn't find '{query}' in this game's configured Pokédex.")
        unique = {(e["pokemon_species"]["name"], int(e["entry_number"])): e for e in matches}
        if len(unique) > 1:
            choices = ", ".join(f"#{e['entry_number']} {e['pokemon_species']['name'].replace('-', ' ').title()}" for e in list(unique.values())[:5])
            raise ValueError(f"That name matches multiple Pokédex entries. Try a number: {choices}")
        entry = next(iter(unique.values()))
        species = entry["pokemon_species"]["name"]
        pokemon = await self._cached_json(f"pokemon:{species}", f"{BASE_URL}/pokemon/{species}/")
        sprites = pokemon.get("sprites") or {}
        other_sprites = sprites.get("other") or {}
        home_sprites = other_sprites.get("home") or {}
        artwork = other_sprites.get("official-artwork") or {}
        # Prefer the Pokémon HOME render, then fall back when an entry has no HOME art.
        image_url = home_sprites.get("front_default") or artwork.get("front_default") or sprites.get("front_default")
        return {
            "species": species.replace("-", " ").title(),
            "species_slug": species,
            "dex_number": int(entry["entry_number"]),
            "national_dex_number": int(pokemon.get("id", 0)) or None,
            "image_url": image_url,
            "types": [x["type"]["name"].title() for x in pokemon.get("types", [])],
            "pokemon_api_id": pokemon.get("id"),
        }

    async def resolve_wishlist_many(self, expression: str, pokedex_ids: tuple[int, ...] | None = None) -> list[dict]:
        """Resolve wishlist entries; optional forms use `number|form` or `name|form`."""
        tokens = [token.strip() for token in expression.split(",") if token.strip()]
        if not tokens:
            raise ValueError("Enter Pokémon names, Pokédex numbers, or ranges such as 1-151,25,133.")
        if len(tokens) > 100:
            raise ValueError("Please add no more than 100 entries at once.")

        requested_numbers: set[int] = set()
        requested_names: list[tuple[str, str]] = []
        number_forms: dict[int, str] = {}
        for token in tokens:
            base, separator, raw_form = token.partition("|")
            base = base.strip()
            form = raw_form.strip() if separator else ""
            if separator and not form:
                raise ValueError(f"Add a form after the `|` in '{token}', for example `158|Alolan`.")
            if re.fullmatch(r"\\d+", base):
                number = int(base)
                requested_numbers.add(number)
                if form:
                    number_forms[number] = form
            elif re.fullmatch(r"\\d+\\s*-\\s*\\d+", base):
                if form:
                    raise ValueError("Forms must be attached to a single Pokémon number or name, not a range.")
                start, end = [int(part.strip()) for part in base.split("-", 1)]
                if start < 1 or end < start or end - start > 500:
                    raise ValueError("Ranges must be ascending and contain no more than 501 Pokémon.")
                requested_numbers.update(range(start, end + 1))
            else:
                requested_names.append((base.lower().replace(" ", "-"), form))

        if any(number < 1 for number in requested_numbers):
            raise ValueError("Pokédex numbers must be greater than zero.")

        results_by_id: dict[tuple[str, str], dict] = {}
        if requested_numbers:
            species_by_id = {}
            if pokedex_ids:
                for pokedex_id in pokedex_ids:
                    dex = await self._cached_json(
                        f"pokedex:{pokedex_id}", f"{BASE_URL}/pokedex/{pokedex_id}/"
                    )
                    for entry in dex.get("pokemon_entries", []):
                        species_by_id.setdefault(int(entry["entry_number"]), entry["pokemon_species"]["name"])
                number_label = "selected Pokédex"
            else:
                listing = await self._cached_json(
                    "pokemon-species:list:2000", f"{BASE_URL}/pokemon-species?limit=2000"
                )
                for item in listing.get("results", []):
                    url_id = item.get("url", "").rstrip("/").rsplit("/", 1)[-1]
                    if url_id.isdigit():
                        species_by_id[int(url_id)] = item["name"]
                number_label = "National Pokédex"
            missing = sorted(number for number in requested_numbers if number not in species_by_id)
            if missing:
                preview = ", ".join(str(number) for number in missing[:12])
                suffix = "…" if len(missing) > 12 else ""
                raise ValueError(f"These numbers aren't in the {number_label}: {preview}{suffix}")
            for number in requested_numbers:
                slug = species_by_id[number]
                form = number_forms.get(number, "")
                results_by_id[(slug, form.casefold())] = {
                    "species_slug": slug,
                    "pokemon_name": slug.replace("-", " ").title(),
                    "form": form,
                    "national_dex_number": number,
                }

        for name, form in requested_names:
            species = await self._cached_json(
                f"pokemon-species:{name}", f"{BASE_URL}/pokemon-species/{name}/"
            )
            number = int(species.get("id") or 0)
            slug = str(species.get("name") or name)
            if not number:
                raise ValueError(f"Pokémon species '{name}' could not be identified.")
            results_by_id[(slug, form.casefold())] = {
                "species_slug": slug,
                "pokemon_name": slug.replace("-", " ").title(),
                "form": form,
                "national_dex_number": number,
            }
        return sorted(results_by_id.values(), key=lambda entry: (entry["national_dex_number"], entry["form"].casefold()))

    async def resolve_many(self, pokedex_ids: tuple[int, ...], expression: str) -> list[dict]:
        """Resolve comma-separated Pokédex numbers and inclusive ranges."""
        entries_by_number: dict[int, dict] = {}
        for pokedex_id in pokedex_ids:
            dex = await self._cached_json(f"pokedex:{pokedex_id}", f"{BASE_URL}/pokedex/{pokedex_id}/")
            for entry in dex.get("pokemon_entries", []):
                entries_by_number.setdefault(int(entry["entry_number"]), entry)
        requested: set[int] = set()
        for token in expression.replace(" ", "").split(","):
            if not token:
                continue
            if "-" in token:
                parts = token.split("-")
                if len(parts) != 2 or not all(part.isdigit() for part in parts):
                    raise ValueError(f"Invalid range '{token}'. Use numbers such as 1-151,25,133.")
                start, end = map(int, parts)
                if start < 1 or end < start or end - start > 500:
                    raise ValueError("Ranges must be ascending and contain no more than 501 numbers.")
                requested.update(range(start, end + 1))
            elif token.isdigit():
                requested.add(int(token))
            else:
                raise ValueError(f"Invalid entry '{token}'. Use Pokédex numbers and ranges only.")
        if not requested:
            raise ValueError("Enter at least one Pokédex number or range.")
        missing = sorted(number for number in requested if number not in entries_by_number)
        if missing:
            preview = ", ".join(str(number) for number in missing[:12])
            suffix = "…" if len(missing) > 12 else ""
            raise ValueError(f"These numbers aren't in the selected game's Pokédex: {preview}{suffix}")
        results = []
        for number in sorted(requested):
            entry = entries_by_number[number]
            species_entry = entry["pokemon_species"]
            species = species_entry["name"]
            # PokéAPI's pokemon_species URL ends with the National Dex number.
            # Read it from the already-fetched Pokédex payload instead of making
            # another /pokemon/{name}/ request for every entry in a bulk range.
            species_url = species_entry.get("url", "").rstrip("/")
            national_dex_text = species_url.rsplit("/", 1)[-1]
            if not national_dex_text.isdigit():
                raise ValueError(
                    f"PokéAPI returned an invalid species identifier for {species}. "
                    "Please try again later."
                )
            national_dex_number = int(national_dex_text)
            results.append({
                "species": species.replace("-", " ").title(),
                "species_slug": species,
                "dex_number": number,
                "national_dex_number": national_dex_number,
                "pokemon_api_id": national_dex_number,
            })
        return results
