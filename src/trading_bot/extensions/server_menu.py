from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands


LISTING_TYPES = [
    ("Trade", "trade"),
    ("Giveaway", "giveaway"),
    ("Open to offers", "open_offer"),
    ("Looking for", "request"),
]
CHANNEL_TYPES = [
    ("Trades and open offers", "trades"),
    ("Giveaways", "giveaways"),
    ("Looking for / requests", "requests"),
]
PING_ROLE_CATEGORIES = [
    ("Trading (Normal Trades + Open to Offers)", "trade"),
    ("Giveaways", "giveaway"),
    ("Requesting (Looking For)", "request"),
]


class OwnedServerView(discord.ui.View):
    def __init__(self, owner_id: int, cog: "ServerControlPanel"):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.cog = cog

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This server control panel belongs to the person who opened it.", ephemeral=True)
            return False
        if not interaction.guild or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("You need the Manage Server permission to use these settings.", ephemeral=True)
            return False
        return True

    async def show_main(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=self.cog.main_embed(), view=ServerMenuView(self.owner_id, self.cog))


class EnabledGamesSelect(discord.ui.Select):
    def __init__(self, view: "GameAvailabilityView"):
        options = [discord.SelectOption(label=m.display_name[:100], value=m.game_id, default=m.game_id in view.enabled_ids)
                   for m in view.modules[:25]]
        super().__init__(placeholder="Select enabled games", min_values=1, max_values=max(1, len(options)), options=options)
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        view = self.parent_view
        await view.cog.trade.listings.set_enabled_games(list(self.values))
        view.enabled_ids = set(self.values)
        view.refresh()
        names = [view.cog.bot.games.get(game_id).display_name for game_id in self.values]
        await interaction.response.edit_message(
            embed=discord.Embed(title="Game Availability Saved", description="Enabled games:\n" + "\n".join(f"• {name}" for name in names), colour=discord.Colour.green()),
            view=view,
        )


class GameAvailabilityView(OwnedServerView):
    def __init__(self, owner_id: int, cog: "ServerControlPanel", modules, enabled_ids: set[str]):
        super().__init__(owner_id, cog)
        self.modules = modules
        self.enabled_ids = enabled_ids
        self.refresh()

    def refresh(self):
        self.clear_items()
        self.add_item(EnabledGamesSelect(self))
        self.add_item(BackButton())


class ServerMenuView(OwnedServerView):
    @discord.ui.button(label="Game Availability", emoji="🎮", style=discord.ButtonStyle.primary, row=0)
    async def games(self, interaction: discord.Interaction, button: discord.ui.Button):
        modules = [m for m in interaction.client.games.all() if getattr(m, "selectable", True)]
        enabled = await self.cog.trade.listings.get_enabled_games()
        view = GameAvailabilityView(self.owner_id, self.cog, modules, {g["game_id"] for g in enabled})
        await interaction.response.edit_message(embed=discord.Embed(title="Game Availability", description="Select every game members can use. At least one game must remain enabled. Changes save immediately.", colour=discord.Colour.blurple()), view=view)

    @discord.ui.button(label="Listing Channels", emoji="#️⃣", style=discord.ButtonStyle.secondary, row=0)
    async def channels(self, interaction: discord.Interaction, button: discord.ui.Button):
        mode = await self.cog.trade.listings.get_channel_mode()
        description = (
            f"Current mode: **{'Shared channels' if mode == 'shared' else 'Separate game channels'}**\n\n"
            "Choose a routing mode, then configure the destination channels."
        )
        await interaction.response.edit_message(
            embed=discord.Embed(title="Listing Channel Routing", description=description, colour=discord.Colour.blurple()),
            view=ChannelSettingsView(self.owner_id, self.cog, mode),
        )

    @discord.ui.button(label="Notifications & Feedback", emoji="🔔", style=discord.ButtonStyle.secondary, row=1)
    async def notifications(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=discord.Embed(title="Notifications & Feedback", description="Configure notification roles for Trading, Giveaways, and Requesting, and choose where completed-trade feedback is published.", colour=discord.Colour.blurple()), view=NotificationSettingsView(self.owner_id, self.cog))

    @discord.ui.button(label="Close", emoji="✖️", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="PokéExchange server menu closed.", embed=None, view=None)


class BackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Back to Server Menu", emoji="◀", style=discord.ButtonStyle.secondary, row=4)

    async def callback(self, interaction: discord.Interaction):
        view: OwnedServerView = self.view
        await view.show_main(interaction)


class ModeSelect(discord.ui.Select):
    def __init__(self, view: "ChannelSettingsView"):
        super().__init__(placeholder="Choose channel routing mode", min_values=1, max_values=1, row=0, options=[
            discord.SelectOption(label="Shared channels for all games", value="shared", default=view.mode == "shared"),
            discord.SelectOption(label="Separate channels for each game", value="separate", default=view.mode == "separate"),
        ])
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.mode = self.values[0]
        await self.parent_view.cog.trade.listings.set_channel_mode(self.values[0])
        self.parent_view.refresh()
        await interaction.response.edit_message(embed=self.parent_view.embed(), view=self.parent_view)


class ChannelTypeSelect(discord.ui.Select):
    def __init__(self, view: "ChannelSettingsView"):
        super().__init__(placeholder="Choose listing category to configure", min_values=1, max_values=1, row=1,
                         options=[discord.SelectOption(label=n, value=v) for n, v in CHANNEL_TYPES])
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.channel_type = self.values[0]
        self.parent_view.refresh()
        await interaction.response.edit_message(embed=self.parent_view.embed(), view=self.parent_view)


class DestinationChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, view: "ChannelSettingsView"):
        super().__init__(placeholder="Select destination text channel", channel_types=[discord.ChannelType.text], min_values=1, max_values=1, row=3)
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        view = self.parent_view
        if view.mode == "shared":
            await view.cog.trade.listings.set_shared_channel(view.channel_type, channel.id)
            message = f"Shared **{view.channel_type}** listings will be posted in {channel.mention}."
        else:
            if not view.game_id:
                await interaction.response.send_message("Choose a game first.", ephemeral=True)
                return
            module = interaction.client.games.get(view.game_id)
            await view.cog.trade.listings.set_game_channel(view.game_id, module.display_name, view.channel_type, channel.id)
            message = f"{module.display_name} **{view.channel_type}** listings will be posted in {channel.mention}."
        await interaction.response.edit_message(embed=discord.Embed(title="Channel Saved", description=message, colour=discord.Colour.green()), view=ChannelSettingsView(view.owner_id, view.cog, view.mode))


class GameChannelSelect(discord.ui.Select):
    def __init__(self, view: "ChannelSettingsView"):
        modules = [m for m in view.cog.bot.games.all() if getattr(m, "selectable", True)]
        super().__init__(placeholder="Choose game for channel routing", min_values=1, max_values=1, row=2,
                         options=[discord.SelectOption(label=m.display_name[:100], value=m.game_id, default=m.game_id == view.game_id) for m in modules[:25]])
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.game_id = self.values[0]
        self.parent_view.refresh()
        await interaction.response.edit_message(embed=self.parent_view.embed(), view=self.parent_view)


class ChannelSettingsView(OwnedServerView):
    def __init__(self, owner_id: int, cog: "ServerControlPanel", mode: str):
        super().__init__(owner_id, cog)
        self.mode = mode
        self.channel_type = "trades"
        self.game_id: str | None = None
        self.refresh()

    def refresh(self):
        self.clear_items()
        self.add_item(ModeSelect(self))
        self.add_item(ChannelTypeSelect(self))
        if self.mode == "separate":
            self.add_item(GameChannelSelect(self))
        self.add_item(DestinationChannelSelect(self))
        self.add_item(BackButton())

    def embed(self):
        target = "all enabled games" if self.mode == "shared" else (self.cog.bot.games.get(self.game_id).display_name if self.game_id else "select a game")
        description = (
            f"**Mode:** {self.mode.title()}\n"
            f"**Category:** {self.channel_type.title()}\n"
            f"**Game:** {target}\n\n"
            "Choose the destination channel. Changes save immediately."
        )
        return discord.Embed(title="Listing Channel Routing", description=description, colour=discord.Colour.blurple())


class ListingTypeSelect(discord.ui.Select):
    def __init__(self, view: "NotificationSettingsView"):
        super().__init__(placeholder="Choose listing type for ping role", min_values=1, max_values=1, row=0,
                         options=[discord.SelectOption(label=n, value=v) for n, v in PING_ROLE_CATEGORIES])
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.listing_type = self.values[0]
        self.parent_view.refresh()
        await interaction.response.edit_message(embed=self.parent_view.embed(), view=self.parent_view)


class PingRoleSelect(discord.ui.RoleSelect):
    def __init__(self, view: "NotificationSettingsView"):
        super().__init__(placeholder="Select notification role", min_values=1, max_values=1, row=1)
        self.parent_view = view

    async def callback(self, interaction: discord.Interaction):
        role = self.values[0]
        view = self.parent_view
        async with view.cog.bot.database.lock:
            await view.cog.bot.database.connection.execute(
                "INSERT INTO listing_ping_roles (listing_type, role_id) VALUES (?, ?) "
                "ON CONFLICT(listing_type) DO UPDATE SET role_id=excluded.role_id, updated_at=CURRENT_TIMESTAMP",
                (view.listing_type, role.id),
            )
            await view.cog.bot.database.connection.commit()
        await interaction.response.edit_message(embed=discord.Embed(title="Notification Role Saved", description=f"{role.mention} is now the notification role for **{view.listing_type.replace('_', ' ')}** listings.", colour=discord.Colour.green()), view=NotificationSettingsView(view.owner_id, view.cog))


class FeedbackChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(placeholder="Select feedback destination channel", channel_types=[discord.ChannelType.text], min_values=1, max_values=1, row=2)

    async def callback(self, interaction: discord.Interaction):
        channel = self.values[0]
        view: NotificationSettingsView = self.view
        async with view.cog.bot.database.lock:
            await view.cog.bot.database.connection.execute(
                "INSERT INTO channel_routing_settings (setting_key, setting_value, updated_at) VALUES ('feedback_channel', ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value, updated_at=CURRENT_TIMESTAMP",
                (str(channel.id),),
            )
            await view.cog.bot.database.connection.commit()
        await interaction.response.edit_message(embed=discord.Embed(title="Feedback Channel Saved", description=f"Completed-trade feedback will be published in {channel.mention}.", colour=discord.Colour.green()), view=NotificationSettingsView(view.owner_id, view.cog))


class ClearPingRoleButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Remove Selected Ping Role", style=discord.ButtonStyle.danger, row=3)

    async def callback(self, interaction: discord.Interaction):
        view: NotificationSettingsView = self.view
        async with view.cog.bot.database.lock:
            await view.cog.bot.database.connection.execute(
                "DELETE FROM listing_ping_roles WHERE listing_type = ?", (view.listing_type,)
            )
            await view.cog.bot.database.connection.commit()
        await interaction.response.edit_message(
            embed=discord.Embed(title="Ping Role Removed", description=f"Removed the notification role for **{view.listing_type.replace('_', ' ')}** listings.", colour=discord.Colour.green()),
            view=NotificationSettingsView(view.owner_id, view.cog),
        )


class ClearFeedbackButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Disable Feedback Channel", style=discord.ButtonStyle.danger, row=3)

    async def callback(self, interaction: discord.Interaction):
        view: NotificationSettingsView = self.view
        async with view.cog.bot.database.lock:
            await view.cog.bot.database.connection.execute(
                "DELETE FROM channel_routing_settings WHERE setting_key = 'feedback_channel'"
            )
            await view.cog.bot.database.connection.commit()
        await interaction.response.edit_message(
            embed=discord.Embed(title="Feedback Channel Disabled", description="Feedback will still be stored, but it will no longer be published to a server channel.", colour=discord.Colour.green()),
            view=NotificationSettingsView(view.owner_id, view.cog),
        )


class NotificationSettingsView(OwnedServerView):
    def __init__(self, owner_id: int, cog: "ServerControlPanel"):
        super().__init__(owner_id, cog)
        self.listing_type = "trade"
        self.refresh()

    def refresh(self):
        self.clear_items()
        self.add_item(ListingTypeSelect(self))
        self.add_item(PingRoleSelect(self))
        self.add_item(FeedbackChannelSelect())
        self.add_item(ClearPingRoleButton())
        self.add_item(ClearFeedbackButton())
        self.add_item(BackButton())

    def embed(self):
        description = (
            f"**Ping role category:** {dict((value, label) for label, value in PING_ROLE_CATEGORIES)[self.listing_type]}\n\n"
            "Trading roles apply to both Normal Trades and Open to Offers. Requesting roles apply to Looking For listings. Select a role to save it, or select a text channel to set the feedback destination. Changes save immediately."
        )
        return discord.Embed(title="Notifications & Feedback", description=description, colour=discord.Colour.blurple())



class ServerControlPanel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.trade = bot.get_cog("Trade")

    def main_embed(self) -> discord.Embed:
        description = (
            "Manage server-wide configuration.\n\n"
            "**Game Availability** · Choose which games members can use.\n"
            "**Listing Channels** · Configure shared or per-game channels.\n"
            "**Notifications & Feedback** · Configure ping roles and feedback destination.\n\n"
            "Changes are saved immediately. Only members with **Manage Server** permission can use this panel."
        )
        return discord.Embed(title="PokéExchange Server Settings", colour=discord.Colour.blurple(), description=description)

    @app_commands.command(name="server-menu", description="Open the private PokéExchange server settings panel.")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def server_menu(self, interaction: discord.Interaction) -> None:
        self.trade = self.bot.get_cog("Trade")
        await interaction.response.send_message(embed=self.main_embed(), view=ServerMenuView(interaction.user.id, self), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ServerControlPanel(bot))
