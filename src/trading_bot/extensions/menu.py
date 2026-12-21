from __future__ import annotations

import uuid

import discord
from discord import app_commands
from discord.ext import commands


class ProfileDescriptionModal(discord.ui.Modal, title="Edit profile description"):
    description = discord.ui.TextInput(
        label="Profile description", style=discord.TextStyle.paragraph,
        max_length=500, required=False,
        placeholder="A little about you and what you enjoy trading...",
    )

    def __init__(self, current: str = ""):
        super().__init__()
        self.description.default = current

    async def on_submit(self, interaction: discord.Interaction) -> None:
        async with interaction.client.database.lock:
            await interaction.client.database.connection.execute(
                "INSERT INTO user_profiles (user_id, description) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET description=excluded.description, updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, str(self.description.value).strip()),
            )
            await interaction.client.database.connection.commit()
        await interaction.response.send_message("Your profile description has been updated.", ephemeral=True)


class FavoriteModal(discord.ui.Modal, title="Edit favorite things"):
    pokemon = discord.ui.TextInput(label="Favorite Pokémon", required=False, max_length=80)
    game = discord.ui.TextInput(label="Favorite game", required=False, max_length=80)
    pokemon_type = discord.ui.TextInput(label="Favorite type", required=False, max_length=40)

    def __init__(self, profile):
        super().__init__()
        if profile:
            self.pokemon.default = profile["favorite_pokemon"] or ""
            self.game.default = profile["favorite_game"] or ""
            self.pokemon_type.default = profile["favorite_type"] or ""

    async def on_submit(self, interaction: discord.Interaction) -> None:
        async with interaction.client.database.lock:
            await interaction.client.database.connection.execute(
                "INSERT INTO user_profiles (user_id, favorite_pokemon, favorite_game, favorite_type) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                "favorite_pokemon=excluded.favorite_pokemon, favorite_game=excluded.favorite_game, "
                "favorite_type=excluded.favorite_type, updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, self.pokemon.value.strip() or None,
                 self.game.value.strip() or None, self.pokemon_type.value.strip().title() or None),
            )
            await interaction.client.database.connection.commit()
        await interaction.response.send_message("Your favorites have been updated.", ephemeral=True)


class OwnedMenuView(discord.ui.View):
    def __init__(self, owner_id: int, cog: "ControlPanel"):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.cog = cog

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This control panel belongs to the person who opened it.", ephemeral=True)
            return False
        return True

    async def show_main(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=self.cog.main_embed(interaction.user), view=MainMenuView(self.owner_id, self.cog))


class MainMenuView(OwnedMenuView):
    @discord.ui.button(label="My Profile", emoji="👤", style=discord.ButtonStyle.primary, row=0)
    async def profile(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.cog.profile_embed(interaction.user), view=ProfileMenuView(self.owner_id, self.cog))

    @discord.ui.button(label="My Activity", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def activity(self, interaction: discord.Interaction, button: discord.ui.Button):
        trade = interaction.client.get_cog("Trade")
        count = await trade.listings.count_open_listings_for_owner(interaction.user.id) if trade else 0
        rows = await trade.listings.get_open_listings_for_owner(interaction.user.id, limit=25, offset=0) if trade else []
        view = ActivityMenuView(self.owner_id, self.cog, rows, page=0, total=count)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Wishlist", emoji="💜", style=discord.ButtonStyle.secondary, row=0)
    async def wishlist(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=WishlistMenuView(self.owner_id, self.cog).embed(),
            view=WishlistMenuView(self.owner_id, self.cog),
        )

    @discord.ui.button(label="Collection", emoji="📚", style=discord.ButtonStyle.secondary, row=1)
    async def collection(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = CollectionMenuView(self.owner_id, self.cog)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Help", emoji="❔", style=discord.ButtonStyle.secondary, row=1)
    async def help(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="PokéExchange Help", colour=discord.Colour.blurple(),
            description=("**Create a listing**\nUse `/trade create` in the appropriate listing channel.\n\n"
                         "**Browse listings**\nUse `/trade search` to find available Pokémon.\n\n"
                         "**Offers and accepted trades**\nUse the buttons on listing posts and in trade coordination threads.\n\n"
                         "**Profiles and collections**\nUse the Profile, Wishlist, and Collection sections in this menu."),
        )
        await interaction.response.edit_message(embed=embed, view=BackMenuView(self.owner_id, self.cog))

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="PokéExchange menu closed.", embed=None, view=None)


class BackMenuView(OwnedMenuView):
    @discord.ui.button(label="Back to Menu", emoji="◀", style=discord.ButtonStyle.secondary, row=4)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_main(interaction)


class ProfileMenuView(OwnedMenuView):
    @discord.ui.button(label="Edit Description", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def edit_description(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "SELECT description FROM user_profiles WHERE user_id=?", (interaction.user.id,)
            )
            row = await cur.fetchone()
        await interaction.response.send_modal(ProfileDescriptionModal(row["description"] if row else ""))

    @discord.ui.button(label="Edit Favorites", emoji="⭐", style=discord.ButtonStyle.secondary, row=0)
    async def edit_favorites(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "SELECT favorite_pokemon, favorite_game, favorite_type FROM user_profiles WHERE user_id=?", (interaction.user.id,)
            )
            row = await cur.fetchone()
        await interaction.response.send_modal(FavoriteModal(row))

    @discord.ui.button(label="Toggle Visibility", emoji="🔒", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_visibility(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "SELECT public_profile FROM user_profiles WHERE user_id=?", (interaction.user.id,)
            )
            row = await cur.fetchone()
            new_value = 0 if row and row["public_profile"] else 1
            await interaction.client.database.connection.execute(
                "INSERT INTO user_profiles (user_id, public_profile) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET public_profile=excluded.public_profile, updated_at=CURRENT_TIMESTAMP",
                (interaction.user.id, new_value),
            )
            await interaction.client.database.connection.commit()
        await interaction.response.edit_message(embed=self.cog.profile_embed(interaction.user, visibility=new_value), view=self)

    @discord.ui.button(label="Back", emoji="◀", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_main(interaction)


class ActivityListingSelect(discord.ui.Select):
    def __init__(self, listings):
        options = [discord.SelectOption(label=str(row["title"])[:100], value=row["id"], description=f"{row['game_id']} · {row['listing_type'].replace('_', ' ').title()}"[:100]) for row in listings]
        super().__init__(placeholder="Choose one of your active listings", min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        self.view.listing_id = self.values[0]
        listing = await self.view.trade.listings.get_listing(self.view.listing_id)
        if listing is None or listing["status"] != "open" or listing["owner_id"] != interaction.user.id:
            await interaction.response.send_message("That listing is no longer available.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=self.view.listing_embed(listing), view=self.view)


class ActivityMenuView(BackMenuView):
    def __init__(self, owner_id: int, cog: "ControlPanel", listings=None, page: int = 0, total: int = 0):
        super().__init__(owner_id, cog)
        self.trade = cog.bot.get_cog("Trade")
        self.listing_id, self.page, self.total = None, page, total
        self.listings = listings or []
        if self.listings:
            self.add_item(ActivityListingSelect(self.listings))

    def embed(self):
        embed = discord.Embed(title="Your Active Listings", colour=discord.Colour.blurple())
        if self.total:
            embed.description = f"You have **{self.total}** active listing(s). Select one below.\nShowing **{self.page * 25 + 1}–{self.page * 25 + len(self.listings)}**."
        else:
            embed.description = "You don't have any open listings right now."
        return embed

    async def change_page(self, interaction: discord.Interaction, page: int):
        count = await self.trade.listings.count_open_listings_for_owner(interaction.user.id)
        page = max(0, min(page, max(0, (count - 1) // 25)))
        rows = await self.trade.listings.get_open_listings_for_owner(interaction.user.id, limit=25, offset=page * 25)
        view = ActivityMenuView(self.owner_id, self.cog, rows, page, count)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=1)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_page(interaction, self.page - 1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.change_page(interaction, self.page + 1)

    def listing_embed(self, listing):
        module = self.cog.bot.games.get(listing["game_id"])
        embed = discord.Embed(title=listing["title"], colour=discord.Colour(module.get_embed_color()) if module else discord.Colour.blurple(), description=listing.get("description") or "No additional description.")
        embed.add_field(name="Game", value=module.display_name if module else listing["game_id"], inline=True)
        embed.add_field(name="Type", value=listing["listing_type"].replace("_", " ").title(), inline=True)
        embed.add_field(name="Status", value=listing["status"].title(), inline=True)
        embed.set_footer(text=f"Listing ID: {listing['id'][:8]}")
        return embed

    @discord.ui.button(label="Edit Selected", emoji="✏️", style=discord.ButtonStyle.primary, row=2)
    async def edit_selected(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.listing_id or self.trade is None:
            await interaction.response.send_message("Select an active listing first.", ephemeral=True); return
        from .trade import ListingControls
        await ListingControls(self.trade, self.listing_id).edit_listing(interaction)

    @discord.ui.button(label="Withdraw Selected", emoji="🗑️", style=discord.ButtonStyle.danger, row=2)
    async def withdraw_selected(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.listing_id or self.trade is None:
            await interaction.response.send_message("Select an active listing first.", ephemeral=True); return
        from .trade import ListingControls
        await ListingControls(self.trade, self.listing_id).close_listing(interaction)


class WishlistAddModal(discord.ui.Modal, title="Add to your wishlist"):
    pokemon = discord.ui.TextInput(
        label="Pokémon names or Pokédex numbers", max_length=300,
        placeholder="Ninetales|Alolan, 25, or 1-10", required=True,
    )

    def __init__(self, game_id: str | None):
        super().__init__()
        self.game_id = game_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("UserProfiles")
        if not cog:
            await interaction.response.send_message("Wishlist services are currently unavailable.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        dex_ids = None
        try:
            resolved = await interaction.client.pokemon_api.resolve_wishlist_many(str(self.pokemon.value), dex_ids)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        except Exception:
            await interaction.followup.send("Pokémon data is temporarily unavailable. Please try again shortly.", ephemeral=True)
            return
        await cog.ensure_user(interaction.user)
        game_id = self.game_id or "*"
        added = 0
        async with interaction.client.database.lock:
            for entry in resolved:
                cur = await interaction.client.database.connection.execute(
                    "INSERT OR IGNORE INTO user_wishlist (id,user_id,game_id,species_slug,pokemon_name,form) VALUES (?,?,?,?,?,?)",
                    (uuid.uuid4().hex, interaction.user.id, game_id, entry["species_slug"], entry["pokemon_name"], entry.get("form", "")),
                )
                added += max(0, cur.rowcount)
            await interaction.client.database.connection.commit()
        label = interaction.client.games.get(self.game_id).display_name if self.game_id else "any supported game"
        await interaction.followup.send(f"Added **{added}** Pokémon to your wishlist for **{label}**.", ephemeral=True)


class WishlistRemoveModal(discord.ui.Modal, title="Remove from your wishlist"):
    pokemon = discord.ui.TextInput(label="Pokémon name", max_length=100, required=True, placeholder="Ninetales")

    def __init__(self, game_id: str | None):
        super().__init__()
        self.game_id = game_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        query = str(self.pokemon.value).strip().lower().replace(" ", "-")
        try:
            data = await interaction.client.pokemon_api._cached_json(
                f"pokemon:{query}", f"https://pokeapi.co/api/v2/pokemon/{query}/"
            )
            slug = str((data.get("species") or {}).get("name") or query)
        except Exception:
            slug = query
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "DELETE FROM user_wishlist WHERE user_id=? AND game_id=? AND species_slug=?",
                (interaction.user.id, self.game_id or "*", slug),
            )
            await interaction.client.database.connection.commit()
        await interaction.followup.send(
            "Removed that Pokémon from your wishlist." if cur.rowcount else "That Pokémon wasn't found in the selected wishlist.",
            ephemeral=True,
        )


class WishlistGameSelect(discord.ui.Select):
    def __init__(self):
        options = [discord.SelectOption(label="Any supported game", value="*")]
        options.extend(
            discord.SelectOption(label=m.display_name[:100], value=m.game_id)
            for m in []
        )
        super().__init__(placeholder="Choose wishlist game scope", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        self.view.game_id = None if self.values[0] == "*" else self.values[0]
        await interaction.response.edit_message(embed=self.view.embed(), view=self.view)


class WishlistMenuView(BackMenuView):
    def __init__(self, owner_id: int, cog: "ControlPanel"):
        super().__init__(owner_id, cog)
        self.game_id: str | None = None
        modules = [m for m in cog.bot.games.all() if getattr(m, "trading_enabled", False)]
        options = [discord.SelectOption(label="Any supported game", value="*")]
        options += [discord.SelectOption(label=m.display_name[:100], value=m.game_id) for m in modules[:24]]
        self.add_item(WishlistScopeSelect(options))

    def embed(self):
        label = self.cog.bot.games.get(self.game_id).display_name if self.game_id else "Any supported game"
        return discord.Embed(
            title="Your Wishlist", colour=discord.Colour.blurple(),
            description=f"**Scope:** {label}\nAdd Pokémon to receive matching listing notifications, remove entries, or view your saved list.",
        )

    @discord.ui.button(label="Add Pokémon", style=discord.ButtonStyle.success, row=1)
    async def add_pokemon(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WishlistAddModal(self.game_id))

    @discord.ui.button(label="Remove Pokémon", style=discord.ButtonStyle.danger, row=1)
    async def remove_pokemon(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WishlistRemoveModal(self.game_id))

    @discord.ui.button(label="View Wishlist", style=discord.ButtonStyle.primary, row=2)
    async def view_wishlist(self, interaction: discord.Interaction, button: discord.ui.Button):
        game_clause = " AND game_id='*'" if self.game_id is None else " AND game_id IN ('*', ?)"
        args = [interaction.user.id] + ([] if self.game_id is None else [self.game_id])
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "SELECT pokemon_name,form,game_id FROM user_wishlist WHERE user_id=?" + game_clause + " ORDER BY pokemon_name COLLATE NOCASE",
                args,
            )
            rows = await cur.fetchall()
        if not rows:
            await interaction.response.send_message("No Pokémon are saved in that wishlist scope yet.", ephemeral=True)
            return
        lines = [f"• **{r['pokemon_name']}**" + (f" ({r['form']})" if r['form'] else "") for r in rows]
        embed = discord.Embed(title="Your Looking For List", description="\n".join(lines[:40]), colour=discord.Colour.blurple())
        if len(lines) > 40:
            embed.set_footer(text=f"Showing 40 of {len(lines)} entries. Open the Wishlist section to browse your saved entries.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class WishlistScopeSelect(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="Choose game scope", min_values=1, max_values=1, options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        self.view.game_id = None if self.values[0] == "*" else self.values[0]
        await interaction.response.edit_message(embed=self.view.embed(), view=self.view)


class CollectionSearchResultsView(discord.ui.View):
    """A filtered game picker, keeping Discord's 25-option limit out of the main menu."""
    def __init__(self, owner_id: int, cog: "ControlPanel", modules):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.cog = cog
        options = [discord.SelectOption(label=m.display_name[:100], value=m.game_id) for m in modules[:25]]
        self.add_item(CollectionSearchResultSelect(options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This collection picker belongs to the person who opened it.", ephemeral=True)
            return False
        return True


class CollectionSearchResultSelect(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="Select a matching game", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        view = CollectionMenuView(self.view.owner_id, self.view.cog, self.values[0])
        await interaction.response.edit_message(content=None, embed=view.embed(), view=view)


class CollectionGameSearchModal(discord.ui.Modal, title="Find a game"):
    game = discord.ui.TextInput(label="Game name", placeholder="Try Scarlet, Legends, Sword...", max_length=100, required=True)

    def __init__(self, owner_id: int, cog: "ControlPanel"):
        super().__init__()
        self.owner_id = owner_id
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        query = str(self.game.value).strip().casefold()
        modules = self.cog.bot.games.all()
        matches = [m for m in modules if query in m.display_name.casefold() or query in m.game_id.casefold()]
        if not matches:
            await interaction.response.send_message(
                f"I couldn't find a game matching **{self.game.value.strip()}**. Try another name or part of a name.", ephemeral=True
            )
            return
        exact = [m for m in matches if query in (m.display_name.casefold(), m.game_id.casefold())]
        if exact:
            matches = exact
        await interaction.response.send_message(
            "Select your game:" if len(matches) > 1 else f"Found **{matches[0].display_name}**. Select it to manage your collection.",
            view=CollectionSearchResultsView(self.owner_id, self.cog, matches), ephemeral=True,
        )


class CollectionEntryModal(discord.ui.Modal):
    numbers = discord.ui.TextInput(
        label="Pokédex number(s) or range", max_length=300, required=True,
        placeholder="25, 1-10, or 1, 4, 7",
    )
    dex = discord.ui.TextInput(
        label="Pokédex ID (optional)", max_length=60, required=False,
        placeholder="Leave blank for the first regional Pokédex",
    )

    def __init__(self, game_id: str, status: str, removing: bool = False):
        super().__init__(title="Remove Pokémon" if removing else "Add Pokémon")
        self.game_id = game_id
        self.status = status
        self.removing = removing
        if removing:
            self.numbers.label = "National Pokédex number"
            self.numbers.placeholder = "Example: 38"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("UserProfiles")
        if cog is None:
            await interaction.response.send_message("Collection management is temporarily unavailable.", ephemeral=True)
            return
        module = interaction.client.games.get(self.game_id)
        if module is None:
            await interaction.response.send_message("That game is no longer available.", ephemeral=True)
            return
        try:
            dex_info = cog.get_game_dex(self.game_id, str(self.dex.value).strip() or None)
            if self.removing:
                number = int(str(self.numbers.value).strip())
                if number < 1 or number > 2000:
                    raise ValueError("Enter a National Pokédex number between 1 and 2000.")
                async with interaction.client.database.lock:
                    cur = await interaction.client.database.connection.execute(
                        "DELETE FROM pokemon_collection_dex_entries WHERE user_id=? AND game_id=? AND dex_id=? AND national_dex_number=? AND status=?",
                        (interaction.user.id, self.game_id, dex_info["id"], number, self.status),
                    )
                    await interaction.client.database.connection.commit()
                message = "Collection entry removed." if cur.rowcount else "No matching entry was found in that Pokédex and status."
            else:
                ids = (dex_info["api_id"],) if dex_info.get("api_id") is not None else tuple(module.pokedex_ids)
                resolved = await interaction.client.pokemon_api.resolve_many(ids, str(self.numbers.value).strip())
                await cog.ensure_user(interaction.user)
                async with interaction.client.database.lock:
                    for pokemon in resolved:
                        await interaction.client.database.connection.execute(
                            "INSERT INTO pokemon_collection_dex_entries "
                            "(id,user_id,game_id,dex_id,dex_name,pokemon_name,national_dex_number,game_dex_number,status,shiny) "
                            "VALUES (?,?,?,?,?,?,?,?,?,0) "
                            "ON CONFLICT(user_id,game_id,dex_id,national_dex_number,status) DO UPDATE SET "
                            "dex_name=excluded.dex_name,pokemon_name=excluded.pokemon_name,game_dex_number=excluded.game_dex_number,updated_at=CURRENT_TIMESTAMP",
                            (uuid.uuid4().hex, interaction.user.id, self.game_id, dex_info["id"], dex_info["name"],
                             pokemon["species"], pokemon["national_dex_number"], pokemon["dex_number"], self.status),
                        )
                    await interaction.client.database.connection.commit()
                message = f"Added **{len(resolved)} Pokémon** to **{module.display_name} · {dex_info['name']}** ({self.status})."
        except (ValueError, TypeError) as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        menu_cog = interaction.client.get_cog("ControlPanel")
        view = CollectionMenuView(interaction.user.id, menu_cog, self.game_id)
        await interaction.response.send_message(message, embed=view.embed(), view=view, ephemeral=True)


class CollectionStatusView(OwnedMenuView):
    def __init__(self, owner_id: int, cog: "ControlPanel", game_id: str, removing: bool):
        super().__init__(owner_id, cog)
        self.game_id = game_id
        self.removing = removing
        action = "remove" if removing else "add"
        for status, label in (("registered", "Registered in Pokédex"), ("owned", "Owned")):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.primary)
            async def callback(interaction: discord.Interaction, selected=status):
                await interaction.response.send_modal(CollectionEntryModal(self.game_id, selected, self.removing))
            button.callback = callback
            self.add_item(button)


class CollectionMenuView(BackMenuView):
    def __init__(self, owner_id: int, cog: "ControlPanel", game_id: str | None = None):
        super().__init__(owner_id, cog)
        self.game_id = game_id

    def embed(self):
        if not self.game_id:
            description = "Find a game to view and manage your tracked Pokédex progress. Collection tracking is separate for each game and regional or DLC Pokédex."
        else:
            module = self.cog.bot.games.get(self.game_id)
            description = f"Selected: **{module.display_name}**\nAdd or remove Pokémon, or view your registered and owned progress."
        return discord.Embed(title="Your Pokémon Collection", description=description, colour=discord.Colour.blurple())

    @discord.ui.button(label="Find Game", emoji="🔎", style=discord.ButtonStyle.primary, row=0)
    async def find_game(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CollectionGameSearchModal(self.owner_id, self.cog))

    @discord.ui.button(label="View Progress", style=discord.ButtonStyle.primary, row=1)
    async def view_progress(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.game_id:
            await interaction.response.send_modal(CollectionGameSearchModal(self.owner_id, self.cog))
            return
        await self.show_progress(interaction)

    async def show_progress(self, interaction: discord.Interaction):
        module = self.cog.bot.games.get(self.game_id)
        async with interaction.client.database.lock:
            cur = await interaction.client.database.connection.execute(
                "SELECT dex_name,status,COUNT(*) AS total FROM pokemon_collection_dex_entries WHERE user_id=? AND game_id=? GROUP BY dex_id,dex_name,status ORDER BY dex_id,status",
                (interaction.user.id, self.game_id),
            )
            rows = await cur.fetchall()
        grouped = {}
        for row in rows:
            grouped.setdefault(row["dex_name"], {})[row["status"]] = row["total"]
        lines = [f"**{name}**\nRegistered: **{counts.get('registered', 0)}** · Owned: **{counts.get('owned', 0)}**" for name, counts in grouped.items()]
        embed = discord.Embed(title=f"{module.display_name} Collection Progress", description="\n\n".join(lines)[:4000] if lines else "No collection entries yet.", colour=discord.Colour(module.get_embed_color()))
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Add Pokémon", emoji="➕", style=discord.ButtonStyle.success, row=2)
    async def add_pokemon(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.game_id:
            await interaction.response.send_modal(CollectionGameSearchModal(self.owner_id, self.cog))
            return
        await interaction.response.send_message("What should this entry track?", view=CollectionStatusView(self.owner_id, self.cog, self.game_id, False), ephemeral=True)

    @discord.ui.button(label="Remove Pokémon", emoji="➖", style=discord.ButtonStyle.danger, row=2)
    async def remove_pokemon(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.game_id:
            await interaction.response.send_modal(CollectionGameSearchModal(self.owner_id, self.cog))
            return
        await interaction.response.send_message("Which kind of entry should be removed?", view=CollectionStatusView(self.owner_id, self.cog, self.game_id, True), ephemeral=True)


class ControlPanel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def main_embed(self, user: discord.abc.User) -> discord.Embed:
        embed = discord.Embed(
            title="PokéExchange Control Panel", colour=discord.Colour.blurple(),
            description=(f"Welcome, {user.mention}!\n\n"
                         "Choose a section below to manage your profile, listings, and wishlist.\n\n"
                         "This panel is private. Only you can see and use it."),
        )
        if self.bot.user:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        return embed

    def profile_embed(self, user: discord.abc.User, visibility: int | None = None) -> discord.Embed:
        embed = discord.Embed(title="Your Profile Settings", colour=discord.Colour.blurple())
        embed.description = ("Edit your profile description and favorites, or change whether other members can view your profile.\n\n"
                            "Use **Edit Description** or **Edit Favorites** to open a form.")
        # The toggle callback refreshes this panel with the new visibility state.
        if visibility is None:
            embed.set_footer(text="Profile visibility can be changed below.")
        else:
            embed.set_footer(text=f"Your profile is now {'public' if visibility else 'private'}.")
        return embed

    @app_commands.command(name="menu", description="Open your private PokéExchange control panel.")
    async def menu(self, interaction: discord.Interaction) -> None:
        user_cog = self.bot.get_cog("UserProfiles")
        if user_cog:
            await user_cog.ensure_user(interaction.user)
        await interaction.response.send_message(
            embed=self.main_embed(interaction.user),
            view=MainMenuView(interaction.user.id, self),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ControlPanel(bot))
