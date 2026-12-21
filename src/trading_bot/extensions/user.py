from __future__ import annotations

import uuid

from trading_bot.games.pokemon.catalog import GAME_POKEDEXES

import discord
from discord import app_commands
from discord.ext import commands


async def game_autocomplete(interaction: discord.Interaction, current: str):
    """Offer the registered game catalogue without Discord's 25-choice cap."""
    modules = [module for module in interaction.client.games.all()
               if getattr(module, "selectable", True)]
    matches = [app_commands.Choice(name=module.display_name, value=module.game_id)
               for module in modules
               if current.casefold() in module.display_name.casefold()
               or current.casefold() in module.game_id.casefold()]
    return matches[:25]



async def trading_game_autocomplete(interaction: discord.Interaction, current: str):
    """Only offer games that are eligible for actual Pokémon trading."""
    modules = [
        module for module in interaction.client.games.all()
        if getattr(module, "selectable", True)
        and getattr(module, "trading_enabled", False)
    ]
    return [
        app_commands.Choice(name=module.display_name, value=module.game_id)
        for module in modules
        if current.casefold() in module.display_name.casefold()
        or current.casefold() in module.game_id.casefold()
    ][:25]


async def wishlist_dex_autocomplete(interaction: discord.Interaction, current: str):
    """Offer the regional and DLC Pokédexes for the selected trading game."""
    game_id = getattr(interaction.namespace, "game", None)
    if not game_id:
        return []
    dexes = GAME_POKEDEXES.get(game_id, ())
    return [
        app_commands.Choice(name=dex["name"], value=dex["id"])
        for dex in dexes
        if current.casefold() in dex["name"].casefold()
        or current.casefold() in dex["id"].casefold()
    ][:25]


class ProfileEditModal(discord.ui.Modal, title="Edit your community profile"):
    description = discord.ui.TextInput(
        label="Profile description", style=discord.TextStyle.paragraph,
        max_length=500, required=False, placeholder="A little about you and what you enjoy trading..."
    )

    def __init__(self, cog: "UserProfiles", current: str = ""):
        super().__init__()
        self.cog = cog
        self.description.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.ensure_user(interaction.user)
        async with self.cog.bot.database.lock:
            await self.cog.bot.database.connection.execute(
                "INSERT INTO user_profiles (user_id, description) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET description=excluded.description, updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, str(self.description.value).strip()),
            )
            await self.cog.bot.database.connection.commit()
        await interaction.response.send_message("Your profile description has been updated.", ephemeral=True)


class CollectionGamePager(discord.ui.View):
    """Page through a member's per-game collection progress embeds."""

    def __init__(self, embeds: list[discord.Embed]):
        super().__init__(timeout=300)
        self.embeds = embeds
        self.index = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.previous_button.disabled = self.index <= 0
        self.next_button.disabled = self.index >= len(self.embeds) - 1

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, emoji="◀")
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.index = max(0, self.index - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embeds=[self.embeds[self.index]], view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary, emoji="▶")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.index = min(len(self.embeds) - 1, self.index + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embeds=[self.embeds[self.index]], view=self)


class WishlistPager(discord.ui.View):
    def __init__(self, owner_id: int, title: str, entries: list[str]):
        super().__init__(timeout=180)
        self.owner_id, self.title, self.entries, self.page = owner_id, title, entries, 0
        self.total_pages = max(1, (len(entries) + 9) // 10)
        self._sync()

    def _sync(self):
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= self.total_pages - 1

    def embed(self):
        chunk = self.entries[self.page * 10:(self.page + 1) * 10]
        e = discord.Embed(title=self.title, description="\n".join(chunk), colour=discord.Colour.blurple())
        e.set_footer(text=f"Page {self.page + 1} of {self.total_pages} · {len(self.entries)} Pokémon")
        return e

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("These controls belong to the person who opened the list.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction, button):
        self.page -= 1
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary)
    async def next(self, interaction, button):
        self.page += 1
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)


class UserProfiles(commands.GroupCog, group_name="user", group_description="View and manage community profiles."):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def ensure_user(self, user: discord.abc.User) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO users (discord_user_id, username) VALUES (?, ?) "
                "ON CONFLICT(discord_user_id) DO UPDATE SET username=excluded.username, updated_at=CURRENT_TIMESTAMP",
                (user.id, user.name),
            )
            await self.bot.database.connection.execute(
                "INSERT OR IGNORE INTO user_profiles (user_id) VALUES (?)", (user.id,)
            )
            await self.bot.database.connection.commit()

    async def stats(self, user_id: int) -> dict:
        db = self.bot.database.connection
        async with self.bot.database.lock:
            cur = await db.execute(
                "SELECT COUNT(*) AS count FROM trades t JOIN listings l ON l.id=t.listing_id "
                "JOIN offers o ON o.id=t.accepted_offer_id WHERE t.status='completed' AND (l.owner_id=? OR o.offeror_id=? OR o.target_id=?)",
                (user_id, user_id, user_id),
            )
            completed = (await cur.fetchone())["count"]
            cur = await db.execute("SELECT COUNT(*) AS count FROM giveaway_draws WHERE winner_id=? AND outcome='claimed'", (user_id,))
            wins = (await cur.fetchone())["count"]
            cur = await db.execute("SELECT AVG(rating) AS average, COUNT(*) AS count FROM trade_feedback WHERE to_user_id=?", (user_id,))
            feedback = await cur.fetchone()
            cur = await db.execute("SELECT AVG(rating) AS average, COUNT(*) AS count FROM giveaway_feedback WHERE to_user_id=?", (user_id,))
            giveaway_feedback = await cur.fetchone()
            cur = await db.execute("SELECT COUNT(*) AS count FROM pokemon_collection_dex_entries WHERE user_id=? AND status='registered'", (user_id,))
            registered = (await cur.fetchone())["count"]
            cur = await db.execute("SELECT COUNT(*) AS count FROM pokemon_collection_dex_entries WHERE user_id=? AND status='owned'", (user_id,))
            owned = (await cur.fetchone())["count"]
            cur = await db.execute(
                "SELECT game_id, dex_id, COUNT(DISTINCT CASE WHEN status='registered' THEN national_dex_number END) AS registered, "
                "COUNT(DISTINCT CASE WHEN status='owned' THEN national_dex_number END) AS owned "
                "FROM pokemon_collection_dex_entries WHERE user_id=? GROUP BY game_id, dex_id",
                (user_id,),
            )
            dex_progress = await cur.fetchall()
            cur = await db.execute("SELECT description, favorite_pokemon, favorite_game, favorite_type, public_profile FROM user_profiles WHERE user_id=?", (user_id,))
            profile = await cur.fetchone()

        total_slots = 0
        for dex_row in dex_progress:
            module = self.bot.games.get(dex_row["game_id"])
            if not module:
                continue
            definitions = {item["id"]: item for item in getattr(module, "pokedexes", ())}
            definition = definitions.get(dex_row["dex_id"])
            api_id = definition.get("api_id") if definition else None
            if api_id is None and module.pokedex_ids:
                api_id = module.pokedex_ids[0]
            if api_id is not None:
                total_slots += await self.bot.pokemon_api.pokedex_total(api_id)
        registered_percent = round(registered * 100 / total_slots) if total_slots else 0
        owned_percent = round(owned * 100 / total_slots) if total_slots else 0
        return {"completed": completed, "wins": wins, "average": feedback["average"], "reviews": feedback["count"],
                "registered": registered, "owned": owned, "dex_total": total_slots,
                "registered_percent": min(100, registered_percent), "owned_percent": min(100, owned_percent),
                "giveaway_average": giveaway_feedback["average"], "giveaway_reviews": giveaway_feedback["count"],
                "profile": profile}

    @app_commands.command(name="profile", description="View a member's community trading profile.")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        target = member or interaction.user
        await self.ensure_user(target)
        data = await self.stats(target.id)
        profile = data["profile"]
        if profile and not profile["public_profile"] and target.id != interaction.user.id:
            await interaction.response.send_message("That member's profile is private.", ephemeral=True)
            return
        embed = discord.Embed(title=f"{target.display_name}'s Community Profile", colour=discord.Colour.blurple())
        embed.set_thumbnail(url=target.display_avatar.url)
        if profile and profile["description"]:
            embed.description = profile["description"][:500]
        embed.add_field(name="Trading", value=f"Completed trades: **{data['completed']}**\nGiveaway wins: **{data['wins']}**", inline=True)
        rating = f"{data['average']:.2f}/5" if data["average"] is not None else "No reviews yet"
        embed.add_field(name="Reputation", value=f"Rating: **{rating}**\nReviews: **{data['reviews']}**", inline=True)
        giveaway_rating = f"{data['giveaway_average']:.2f}/5" if data["giveaway_average"] is not None else "No giveaway reviews"
        embed.add_field(name="Giveaway Feedback (separate)", value=f"Rating: **{giveaway_rating}**\nReviews: **{data['giveaway_reviews']}**", inline=True)
        async with self.bot.database.lock:
            wishlist_cursor = await self.bot.database.connection.execute(
                "SELECT w.pokemon_name, w.form, w.game_id, g.display_name "
                "FROM user_wishlist w LEFT JOIN games g ON g.game_id=w.game_id "
                "WHERE w.user_id=? ORDER BY w.pokemon_name COLLATE NOCASE LIMIT 12", (target.id,)
            )
            wishlist_rows = await wishlist_cursor.fetchall()
        if wishlist_rows:
            wishlist_lines = []
            for entry in wishlist_rows:
                game_label = entry["display_name"] or "Any supported game" if entry["game_id"] != "*" else "Any supported game"
                form_label = f" ({entry['form']})" if entry["form"] else ""
                wishlist_lines.append(f"• **{entry['pokemon_name']}{form_label}** · {game_label}")
            embed.add_field(name="Looking For", value="\n".join(wishlist_lines)[:1024], inline=False)
        if data["dex_total"]:
            def overall_line(label: str, count: int, percent: int) -> str:
                filled = min(12, round(percent * 12 / 100))
                bar = "█" * filled + "░" * (12 - filled)
                return f"**{label}:** `{bar}` **{count}/{data['dex_total']}** ({percent}%)"
            collection_value = (
                "**Overall Game Completion**\n"
                + overall_line("Registered", data["registered"], data["registered_percent"]) + "\n"
                + overall_line("Owned", data["owned"], data["owned_percent"])
            )
        else:
            collection_value = "No game collections added yet.\nUse `/user collection-add` to get started."
        embed.add_field(name="Pokédex Completion (self-reported)", value=collection_value, inline=False)
        if profile:
            favorites = [f"Pokémon: {profile['favorite_pokemon']}" if profile["favorite_pokemon"] else None,
                         f"Game: {profile['favorite_game']}" if profile["favorite_game"] else None,
                         f"Type: {profile['favorite_type']}" if profile["favorite_type"] else None]
            if any(favorites):
                embed.add_field(name="Favorites", value="\n".join(x for x in favorites if x), inline=False)
        badges = []
        if data["completed"] >= 1: badges.append("First Trade")
        if data["completed"] >= 10 and data["reviews"] >= 5 and data["average"] is not None and data["average"] >= 4.5: badges.append("Trusted Trader")
        if data["wins"] >= 3: badges.append("Lucky Trainer")
        if data["registered"] >= 100: badges.append("Pokédex Researcher")
        embed.add_field(name="Badges", value=" • ".join(badges) if badges else "No badges earned yet", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=(target.id == interaction.user.id))

    @app_commands.command(name="edit", description="Edit your profile description.")
    async def edit(self, interaction: discord.Interaction) -> None:
        await self.ensure_user(interaction.user)
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute("SELECT description FROM user_profiles WHERE user_id=?", (interaction.user.id,))
            row = await cur.fetchone()
        await interaction.response.send_modal(ProfileEditModal(self, row["description"] if row else ""))

    @app_commands.command(name="visibility", description="Choose whether other members can view your profile.")
    async def visibility(self, interaction: discord.Interaction, public: bool) -> None:
        await self.ensure_user(interaction.user)
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO user_profiles (user_id, public_profile) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET public_profile=excluded.public_profile, updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, int(public)),
            )
            await self.bot.database.connection.commit()
        state = "public" if public else "private"
        await interaction.response.send_message(f"Your profile is now **{state}**.", ephemeral=True)

    @app_commands.command(name="favorite", description="Set your favorite Pokémon, game, and type.")
    @app_commands.describe(pokemon="Favorite Pokémon", game="Favorite Pokémon game", pokemon_type="Favorite Pokémon type")
    async def favorite(self, interaction: discord.Interaction, pokemon: str | None = None, game: str | None = None, pokemon_type: str | None = None) -> None:
        await self.ensure_user(interaction.user)
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO user_profiles (user_id, favorite_pokemon, favorite_game, favorite_type) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET favorite_pokemon=COALESCE(excluded.favorite_pokemon,user_profiles.favorite_pokemon), "
                "favorite_game=COALESCE(excluded.favorite_game,user_profiles.favorite_game), favorite_type=COALESCE(excluded.favorite_type,user_profiles.favorite_type), updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, pokemon.strip() if pokemon else None, game.strip() if game else None, pokemon_type.strip().title() if pokemon_type else None),
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message("Your favorites have been updated.", ephemeral=True)

    def get_game_dex(self, game_id: str, dex_key: str | None = None) -> dict:
        dexes = GAME_POKEDEXES.get(
            game_id,
            ({"id": "main", "name": "Main Pokédex", "api_id": None, "optional": False},),
        )
        if dex_key:
            normalized = dex_key.strip().lower().replace(" ", "-")
            for dex in dexes:
                if normalized in {dex["id"], dex["name"].lower(), dex["name"].lower().replace(" ", "-")}:
                    return dex
            available = ", ".join(d["id"] for d in dexes)
            raise ValueError(f"Unknown Pokédex '{dex_key}'. Available for this game: {available}.")
        return dexes[0]

    @app_commands.command(name="looking-for-add", description="Add a Pokémon to your Looking For wishlist.")
    @app_commands.describe(
        pokemon="Names or Dex numbers/ranges; add |Form, e.g. 158|Alolan or Ninetales|Alolan",
        game="Leave blank to accept matches from any supported game",
        dex="Optional regional or DLC Pokédex; numeric entries use this Dex's numbering",
    )
    @app_commands.autocomplete(game=trading_game_autocomplete, dex=wishlist_dex_autocomplete)
    async def looking_for_add(
        self, interaction: discord.Interaction, pokemon: str,
        game: str | None = None, dex: str | None = None,
    ) -> None:
        await self.ensure_user(interaction.user)
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not pokemon.strip():
            await interaction.followup.send(
                "Enter Pokémon names or Pokédex numbers. Add a form with `|`, for example `158|Alolan` or `Ninetales|Alolan`. Ranges such as `1-151` are also supported.",
                ephemeral=True,
            )
            return
        if game and not getattr(self.bot.games.get(game), "trading_enabled", False):
            await interaction.followup.send(
                "That game isn't enabled for trading. Looking For matches use the same game list as trading.",
                ephemeral=True,
            )
            return
        selected_dex = None
        dex_ids = None
        if dex and not game:
            await interaction.followup.send("Choose a game before selecting a regional or DLC Pokédex.", ephemeral=True)
            return
        if game:
            try:
                selected_dex = self.get_game_dex(game, dex)
            except ValueError as exc:
                await interaction.followup.send(str(exc), ephemeral=True)
                return
            if selected_dex.get("api_id") is None:
                await interaction.followup.send("That Pokédex doesn't support numeric lookup.", ephemeral=True)
                return
            dex_ids = (int(selected_dex["api_id"]),)
        try:
            resolved = await self.bot.pokemon_api.resolve_wishlist_many(pokemon, dex_ids)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        except Exception:
            await interaction.followup.send(
                "Pokémon data is temporarily unavailable. Please try again shortly.",
                ephemeral=True,
            )
            return

        game_id = game or "*"
        added = 0
        already_present = 0
        async with self.bot.database.lock:
            for entry in resolved:
                cursor = await self.bot.database.connection.execute(
                    "INSERT OR IGNORE INTO user_wishlist "
                    "(id,user_id,game_id,species_slug,pokemon_name,form) VALUES (?,?,?,?,?,?)",
                    (uuid.uuid4().hex, interaction.user.id, game_id, entry["species_slug"],
                     entry["pokemon_name"], entry.get("form", "")),
                )
                if cursor.rowcount:
                    added += 1
                else:
                    already_present += 1
            await self.bot.database.connection.commit()

        game_label = self.bot.games.get(game).display_name if game else "any supported game"
        dex_label = f" · {selected_dex['name']}" if selected_dex else ""
        names = ", ".join(entry["pokemon_name"] for entry in resolved[:8])
        if len(resolved) > 8:
            names += f", and {len(resolved) - 8} more"
        await interaction.followup.send(
            f"Added **{added}** Pokémon to your Looking For list for **{game_label}**{dex_label}. "
            f"Already listed: **{already_present}**.\n"
            f"Entries: {names}\n"
            "I'll ping you when matching listings are posted.",
            ephemeral=True,
        )

    @app_commands.command(name="looking-for-remove", description="Remove a Pokémon from your Looking For wishlist.")
    @app_commands.describe(pokemon="Pokémon species name", game="Game scope; leave blank to remove the any-game entry")
    @app_commands.autocomplete(game=trading_game_autocomplete)
    async def looking_for_remove(
        self, interaction: discord.Interaction, pokemon: str,
        game: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        query = pokemon.strip().lower().replace(" ", "-")
        try:
            resolved = await self.bot.pokemon_api._cached_json(
                f"pokemon:{query}", f"https://pokeapi.co/api/v2/pokemon/{query}/"
            )
            species_slug = str((resolved.get("species") or {}).get("name") or query)
        except Exception:
            species_slug = query
        game_id = game or "*"
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "DELETE FROM user_wishlist WHERE user_id=? AND game_id=? AND species_slug=?",
                (interaction.user.id, game_id, species_slug),
            )
            removed = cursor.rowcount
            await self.bot.database.connection.commit()
        message = "Removed that Pokémon from your Looking For list." if removed else "I couldn't find that Pokémon entry on your Looking For list."
        await interaction.followup.send(message, ephemeral=True)

    @app_commands.command(name="looking-for-list", description="Browse a trainer's Looking For wishlist.")
    @app_commands.describe(user="Optional trainer; leave blank for your own list", game="Trading game", dex="Optional regional or DLC Pokédex")
    @app_commands.autocomplete(game=trading_game_autocomplete, dex=wishlist_dex_autocomplete)
    async def looking_for_list(self, interaction: discord.Interaction, game: str,
                               user: discord.Member | None = None, dex: str | None = None) -> None:
        target = user or interaction.user
        module = self.bot.games.get(game)
        if not getattr(module, "trading_enabled", False):
            await interaction.response.send_message("Choose a game enabled for trading.", ephemeral=True)
            return
        dex_name = "All Pokédexes"
        if dex:
            try:
                selected = self.get_game_dex(game, dex)
            except ValueError as exc:
                await interaction.response.send_message(str(exc), ephemeral=True)
                return
            dex_name = selected["name"]
            api_id = selected.get("api_id")
        else:
            api_id = None
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute(
                "SELECT wishlist_public FROM user_profiles WHERE user_id=?", (target.id,))
            profile = await cur.fetchone()
            if target.id != interaction.user.id and (profile is None or not profile["wishlist_public"]):
                await interaction.response.send_message("That trainer's wishlist is private.", ephemeral=True)
                return
            cur = await self.bot.database.connection.execute(
                "SELECT pokemon_name,species_slug,form FROM user_wishlist WHERE user_id=? "
                "AND (game_id=? OR game_id='*') ORDER BY pokemon_name COLLATE NOCASE",
                (target.id, game))
            rows = await cur.fetchall()
        if api_id:
            try:
                data = await self.bot.pokemon_api._cached_json(
                    f"pokedex:{api_id}", f"https://pokeapi.co/api/v2/pokedex/{api_id}/")
                species = {x["pokemon_species"]["name"] for x in data.get("pokemon_entries", [])}
                rows = [r for r in rows if r["species_slug"] in species]
            except Exception:
                await interaction.response.send_message("Pokédex data is temporarily unavailable.", ephemeral=True)
                return
        entries, seen = [], set()
        for row in rows:
            if row["species_slug"] in seen:
                continue
            seen.add(row["species_slug"])
            suffix = f" ({row['form']})" if row["form"] else ""
            entries.append(f"• **{row['pokemon_name']}{suffix}**")
        if not entries:
            await interaction.response.send_message("No wishlist Pokémon found for that selection.", ephemeral=True)
            return
        pager = WishlistPager(interaction.user.id, f"{target.display_name}'s Looking For List · {module.display_name} · {dex_name}", entries)
        await interaction.response.send_message(embed=pager.embed(), view=pager, ephemeral=(target.id == interaction.user.id))

    @app_commands.command(name="wishlist-visibility", description="Set whether other trainers can view your Looking For list.")
    @app_commands.choices(visibility=[app_commands.Choice(name="Public", value="public"), app_commands.Choice(name="Private", value="private")])
    async def wishlist_visibility(self, interaction: discord.Interaction, visibility: app_commands.Choice[str]) -> None:
        await self.ensure_user(interaction.user)
        value = int(visibility.value == "public")
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "UPDATE user_profiles SET wishlist_public=?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                (value, interaction.user.id))
            await self.bot.database.connection.commit()
        await interaction.response.send_message(f"Your Looking For list is now **{visibility.value}**.", ephemeral=True)

    @app_commands.command(name="wishlist-notifications", description="Turn automatic Looking For match pings on or off.")
    async def wishlist_notifications(self, interaction: discord.Interaction, enabled: bool) -> None:
        await self.ensure_user(interaction.user)
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "UPDATE user_profiles SET wishlist_notifications=?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
                (int(enabled), interaction.user.id),
            )
            await self.bot.database.connection.commit()
        state = "on" if enabled else "off"
        await interaction.response.send_message(f"Automatic Looking For notifications are now **{state}**. Your wishlist entries are unchanged.", ephemeral=True)

    @app_commands.command(name="collection-dexes", description="List the Pokédexes available for a game.")
    @app_commands.autocomplete(game=game_autocomplete)
    async def collection_dexes(self, interaction: discord.Interaction, game: str) -> None:
        module = self.bot.games.get(game)
        if module is None:
            await interaction.response.send_message("That game is not available.", ephemeral=True)
            return
        dexes = getattr(module, "pokedexes", ()) or (
            {"id": "main", "name": "Main Pokédex", "optional": False},
        )
        lines = []
        for dex in dexes:
            marker = " · Optional DLC" if dex.get("optional") else " · Base game"
            lines.append(f"**{dex['name']}** (`{dex['id']}`){marker}")
        await interaction.response.send_message(
            f"Pokédexes for **{module.display_name}**:\n" + "\n".join(lines)
            + "\nUse the `dex` option on `/user collection-add` to choose one. "
              "Omitting it selects the first regional Pokédex listed for that game.",
            ephemeral=True,
        )

    @app_commands.command(name="collection-add", description="Add Pokémon by number, list, or range.")
    @app_commands.autocomplete(game=game_autocomplete)
    @app_commands.choices(status=[app_commands.Choice(name="Registered in Pokédex", value="registered"), app_commands.Choice(name="Owned", value="owned")])
    @app_commands.describe(dex="Pokédex ID from /user collection-dexes; defaults to the first regional Pokédex.")
    async def collection_add(self, interaction: discord.Interaction, game: str,
                             numbers: str, status: app_commands.Choice[str], shiny: bool = False,
                             dex: str | None = None) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        module = self.bot.games.get(game)
        if module is None:
            await interaction.followup.send("That game is not available.", ephemeral=True)
            return
        try:
            dex_info = self.get_game_dex(game, dex)
            api_id = dex_info.get("api_id")
            if api_id is None:
                # Non-DLC legacy modules continue to use their configured Pokédex IDs.
                ids = tuple(module.pokedex_ids)
            else:
                ids = (api_id,)
            resolved = await self.bot.pokemon_api.resolve_many(ids, numbers)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await self.ensure_user(interaction.user)
        async with self.bot.database.lock:
            for pokemon in resolved:
                await self.bot.database.connection.execute(
                    "INSERT INTO pokemon_collection_dex_entries "
                    "(id,user_id,game_id,dex_id,dex_name,pokemon_name,national_dex_number,game_dex_number,status,shiny) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(user_id,game_id,dex_id,national_dex_number,status) DO UPDATE SET "
                    "dex_name=excluded.dex_name,pokemon_name=excluded.pokemon_name,game_dex_number=excluded.game_dex_number,"
                    "shiny=excluded.shiny,updated_at=CURRENT_TIMESTAMP",
                    (uuid.uuid4().hex, interaction.user.id, game, dex_info["id"], dex_info["name"],
                     pokemon["species"], pokemon["national_dex_number"], pokemon["dex_number"], status.value, int(shiny)),
                )
            await self.bot.database.connection.commit()
        await interaction.followup.send(
            f"Added **{len(resolved)} Pokémon** to **{module.display_name} · {dex_info['name']}** ({status.name.lower()}). "
            "DLC Pokédexes are optional and tracked separately; repeated additions update existing entries.",
            ephemeral=True,
        )

    @app_commands.command(name="collection-remove", description="Remove a Pokémon from a selected Pokédex.")
    @app_commands.autocomplete(game=game_autocomplete)
    @app_commands.choices(status=[app_commands.Choice(name="Registered in Pokédex", value="registered"), app_commands.Choice(name="Owned", value="owned")])
    @app_commands.describe(dex="Pokédex ID from /user collection-dexes; defaults to the first regional Pokédex.")
    async def collection_remove(self, interaction: discord.Interaction, game: str,
                                national_dex_number: app_commands.Range[int, 1, 2000],
                                status: app_commands.Choice[str], dex: str | None = None) -> None:
        try:
            dex_info = self.get_game_dex(game, dex)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute(
                "DELETE FROM pokemon_collection_dex_entries WHERE user_id=? AND game_id=? AND dex_id=? AND national_dex_number=? AND status=?",
                (interaction.user.id, game, dex_info["id"], national_dex_number, status.value),
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message(
            "Collection entry removed." if cur.rowcount else "No matching collection entry was found.",
            ephemeral=True,
        )

    @app_commands.command(name="collection", description="View your Pokémon collection progress.")
    @app_commands.autocomplete(game=game_autocomplete)
    @app_commands.describe(dex="Optional Pokédex ID from /user collection-dexes.")
    async def collection(self, interaction: discord.Interaction, game: str | None = None,
                         dex: str | None = None) -> None:
        query = "SELECT game_id,dex_id,dex_name,status,COUNT(*) AS total FROM pokemon_collection_dex_entries WHERE user_id=?"
        args: list[object] = [interaction.user.id]
        if game:
            query += " AND game_id=?"; args.append(game)
        if dex:
            query += " AND dex_id=?"; args.append(dex.strip().lower().replace(" ", "-"))
        query += " GROUP BY game_id,dex_id,dex_name,status ORDER BY game_id,dex_id,status"
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute(query, args)
            rows = await cur.fetchall()
        if not rows:
            await interaction.response.send_message(
                "Your collection is empty for that selection. Use `/user collection-dexes` to see available Pokédexes, "
                "then `/user collection-add` with a range such as `1-151`.", ephemeral=True,
            )
            return

        detail_query = "SELECT game_id,dex_name,pokemon_name,national_dex_number,status,shiny FROM pokemon_collection_dex_entries WHERE user_id=?"
        detail_args: list[object] = [interaction.user.id]
        if game:
            detail_query += " AND game_id=?"; detail_args.append(game)
        if dex:
            detail_query += " AND dex_id=?"; detail_args.append(dex.strip().lower().replace(" ", "-"))
        detail_query += " ORDER BY game_id,dex_id,status,national_dex_number LIMIT 20"
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute(detail_query, detail_args)
            entries = await cur.fetchall()

        game_names = {module.game_id: module.display_name for module in self.bot.games.all()}
        grouped: dict[str, list] = {}
        for row in rows:
            grouped.setdefault(row["game_id"], []).append(row)
        embeds = []
        for game_id, game_rows in grouped.items():
            module = self.bot.games.get(game_id)
            colour = discord.Colour(module.get_embed_color() if module else 0x5865F2)
            embed = discord.Embed(
                title=f"{game_names.get(game_id, game_id)} Collection Progress",
                colour=colour,
            )
            dex_groups: dict[tuple[str, str], dict[str, int]] = {}
            for row in game_rows:
                key = (row["dex_id"], row["dex_name"])
                dex_groups.setdefault(key, {"registered": 0, "owned": 0})[row["status"]] = row["total"]
            dex_definitions = {d["id"]: d for d in getattr(module, "pokedexes", ())} if module else {}
            # Show every configured Pokédex for a game with collection activity,
            # including DLC dexes that currently have zero entries.
            for definition in dex_definitions.values():
                dex_groups.setdefault((definition["id"], definition["name"]), {"registered": 0, "owned": 0})
            for (dex_id, dex_name), counts in dex_groups.items():
                definition = dex_definitions.get(dex_id, {})
                api_id = definition.get("api_id")
                if api_id is None and module and module.pokedex_ids:
                    api_id = module.pokedex_ids[0]
                denominator = await self.bot.pokemon_api.pokedex_total(api_id) if api_id is not None else max(counts.values())
                denominator = max(1, denominator)
                def progress_line(label: str, count: int) -> str:
                    percent = min(100, round(count * 100 / denominator))
                    filled = min(12, round(percent * 12 / 100))
                    bar = "█" * filled + "░" * (12 - filled)
                    return f"**{label}:** `{bar}` **{count}/{denominator}** ({percent}%)"
                embed.add_field(
                    name=dex_name,
                    value=progress_line("Registered", counts["registered"]) + "\n" + progress_line("Owned", counts["owned"]),
                    inline=False,
                )
            recent = [entry for entry in entries if entry["game_id"] == game_id]
            if recent:
                recent_lines = [
                    f"• {entry['pokemon_name']} (National #{entry['national_dex_number']}) · {entry['dex_name']} · {entry['status']}"
                    + (" · Shiny" if entry["shiny"] else "") for entry in recent[:10]
                ]
                embed.add_field(name="Recent entries", value="\n".join(recent_lines)[:1024], inline=False)
            embed.set_footer(text=f"Game {len(embeds) + 1} of {len(grouped)}")
            embeds.append(embed)
        embeds = embeds[:10]
        if len(embeds) > 1:
            pager = CollectionGamePager(embeds)
            await interaction.response.send_message(embeds=[embeds[0]], view=pager, ephemeral=True)
        else:
            await interaction.response.send_message(embeds=embeds, ephemeral=True)

    @app_commands.command(name="feedback", description="View feedback members have left for you.")
    async def feedback(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        target = member or interaction.user
        async with self.bot.database.lock:
            cur = await self.bot.database.connection.execute(
                "SELECT rating, comment, created_at FROM trade_feedback WHERE to_user_id=? ORDER BY created_at DESC LIMIT 10", (target.id,)
            )
            rows = await cur.fetchall()
        if not rows:
            await interaction.response.send_message("No feedback has been submitted for this member yet.", ephemeral=True)
            return
        embed = discord.Embed(title=f"Recent feedback for {target.display_name}", colour=discord.Colour.gold())
        for index, row in enumerate(rows, 1):
            stars = "★" * row["rating"] + "☆" * (5 - row["rating"])
            embed.add_field(name=f"{index}. {stars}", value=(row["comment"] or "No written comment")[:900], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="badges", description="View your earned community badges.")
    async def badges(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        target = member or interaction.user
        data = await self.stats(target.id)
        badges = []
        if data["completed"] >= 1: badges.append("First Trade: completed at least one trade")
        if data["completed"] >= 10 and data["reviews"] >= 5 and data["average"] is not None and data["average"] >= 4.5: badges.append("Trusted Trader: 10+ trades, 5+ reviews, 4.5+ average")
        if data["wins"] >= 3: badges.append("Lucky Trainer: claimed 3+ giveaways")
        if data["registered"] >= 100: badges.append("Pokédex Researcher: registered 100+ entries")
        await interaction.response.send_message("\n".join(f"• {b}" for b in badges) if badges else "No badges earned yet.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(UserProfiles(bot))
