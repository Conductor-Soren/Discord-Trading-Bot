from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from trading_bot.services import ListingService, OfferService

logger = logging.getLogger(__name__)

LISTING_TYPES = {
    "trade": "Trade",
    "giveaway": "Giveaway",
    "open_offer": "Open to offers",
    "request": "Looking for",
}


async def parse_bundle(raw: str, game_module) -> list[dict]:
    items = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        item = game_module.parse_item_line(line)
        game_module.validate_item(item)
        if hasattr(game_module, "resolve_item"):
            item = await game_module.resolve_item(item)
        items.append(item)
    return items


def listing_short_id(listing_id: str) -> str:
    return listing_id[:8].upper()


def format_thread_name(title: str, participant_name: str) -> str:
    clean_title = " ".join(title.split()) or "Untitled listing"
    clean_name = " ".join(participant_name.split()) or "Unknown member"
    suffix = f" | {clean_name}"
    if len(suffix) >= 100:
        return suffix[-100:]
    return f"{clean_title[:100 - len(suffix)]}{suffix}"


def format_management_thread_name(title: str, poster_display_name: str) -> str:
    """Name a listing's private management thread."""
    return format_thread_name(title, poster_display_name)


def format_trade_thread_name(title: str, offer_submitter_display_name: str) -> str:
    """Name a future accepted-trade thread using the offer submitter's name."""
    return format_thread_name(title, offer_submitter_display_name)


def listing_embed(listing: dict, game_module, status: str | None = None) -> discord.Embed:
    kind = LISTING_TYPES[listing["listing_type"]]
    embed = discord.Embed(
        title=listing.get("title") or f"{kind}: {listing['game_name']}",
        description=listing.get("description") or "No additional description provided.",
        colour=discord.Colour(game_module.get_embed_color(listing.get("game_id"))),
        timestamp=datetime.now(timezone.utc),
    )
    offered = [game_module.format_item(x["data"]) for x in listing["items"] if x["side"] == "offering"]
    requested = [
        ("~~" + game_module.format_item(x["data"]) + "~~ ✓" if x.get("fulfilled") else game_module.format_item(x["data"]))
        for x in listing["items"] if x["side"] == "requesting"
    ]
    if offered:
        embed.add_field(name="Offering", value="\n".join(f"• {x}" for x in offered)[:1024], inline=False)
    if requested:
        embed.add_field(name="Looking for", value="\n".join(f"• {x}" for x in requested)[:1024], inline=False)
    elif listing["listing_type"] == "open_offer":
        embed.add_field(name="Looking for", value="Open to reasonable offers", inline=False)
    elif listing["listing_type"] == "giveaway":
        embed.add_field(name="Giveaway", value="Free to a community member", inline=False)
    first_pokemon = next((x["data"] for x in listing["items"] if x["data"].get("image_url")), None)
    if first_pokemon:
        embed.set_thumbnail(url=first_pokemon["image_url"])
    embed.add_field(name="Game", value=listing["game_name"], inline=True)
    embed.add_field(name="Posted by", value=f"<@{listing['owner_id']}>", inline=True)
    current_status = status or listing["status"]
    expires = listing.get("expires_at")
    if current_status == "open" and expires:
        try:
            expires_dt = datetime.fromisoformat(expires)
            embed.add_field(name="Expires", value=discord.utils.format_dt(expires_dt, style="R"), inline=True)
        except ValueError:
            pass
    elif current_status in {"closed", "expired"}:
        closed_label = "Withdrawn" if current_status == "closed" else "Expired"
        embed.add_field(name="Closed", value=closed_label, inline=True)
    embed.set_footer(text=f"Listing {listing_short_id(listing['id'])} • {kind} • {current_status.title()}")
    return embed


class ListingEditModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", listing: dict, game_module):
        super().__init__(title=f"Edit listing {listing_short_id(listing['id'])}")
        self.cog = cog
        self.listing = listing
        self.game_module = game_module
        offered = [game_module.serialize_item_line(x["data"]) for x in listing["items"] if x["side"] == "offering"]
        requested = [game_module.serialize_item_line(x["data"]) for x in listing["items"] if x["side"] == "requesting"]
        self.title_input = discord.ui.TextInput(label="Listing title", default=listing.get("title") or "", required=False, max_length=100)
        self.description_input = discord.ui.TextInput(label="Additional details", style=discord.TextStyle.paragraph, default=listing.get("description") or "", required=False, max_length=800)
        self.offering_input = None
        self.requesting_input = None
        if listing["listing_type"] in {"trade", "giveaway", "open_offer"}:
            self.offering_input = discord.ui.TextInput(label="Offering (one Pokémon per line)", style=discord.TextStyle.paragraph, default="\n".join(offered), required=True, max_length=1000)
        if listing["listing_type"] in {"trade", "request"}:
            self.requesting_input = discord.ui.TextInput(label="Looking for (one Pokémon per line)", style=discord.TextStyle.paragraph, default="\n".join(requested), required=True, max_length=1000)
        self.expiry_input = discord.ui.TextInput(label="Expires in days (1–90)", default="30", required=True, max_length=2)
        for item in (self.title_input, self.description_input, self.offering_input, self.requesting_input, self.expiry_input):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            offering = await parse_bundle(self.offering_input.value, self.game_module) if self.offering_input else []
            requesting = await parse_bundle(self.requesting_input.value, self.game_module) if self.requesting_input else []
            self.cog.validate_bundles(self.listing["listing_type"], offering, requesting)
            days = int(self.expiry_input.value)
            if not 1 <= days <= 90:
                raise ValueError("Expiration must be between 1 and 90 days.")
        except (ValueError, TypeError) as exc:
            await interaction.response.send_message(f"Couldn't save the listing: {exc}", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.cog.listings.update_listing(
                self.listing["id"], title=self.title_input.value.strip() or f"{LISTING_TYPES[self.listing['listing_type']]}: {self.listing['game_name']}",
                description=self.description_input.value.strip(), offering=offering, requesting=requesting,
                expires_at=datetime.now(timezone.utc) + timedelta(days=days),
            )
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        updated = await self.cog.listings.get_listing(self.listing["id"])
        await self.cog.refresh_public_listing(updated)
        await self.cog.refresh_management_thread_name(updated, interaction.guild)
        await interaction.followup.send("Your listing has been updated. Any pending offers were cancelled because the listing terms changed.", ephemeral=True)


class ListingControls(discord.ui.View):
    def __init__(self, cog: "Trade", listing_id: str, listing_type: str | None = None):
        super().__init__(timeout=None)
        self.cog = cog
        self.listing_id = listing_id
        edit = discord.ui.Button(label="Edit listing", style=discord.ButtonStyle.secondary, emoji="✏️", custom_id=f"listing:edit:{listing_id}")
        close = discord.ui.Button(label="Withdraw", style=discord.ButtonStyle.danger, emoji="🗑️", custom_id=f"listing:close:{listing_id}")
        edit.callback = self.edit_listing
        close.callback = self.close_listing
        offer_label, offer_emoji = {
            "giveaway": ("Claim", "🎁"),
            "request": ("I can help", "🙋"),
        }.get(listing_type, ("Make offer", "🤝"))
        offer = discord.ui.Button(label=offer_label, style=discord.ButtonStyle.primary, emoji=offer_emoji, custom_id=f"listing:offer:{listing_id}")
        offer.callback = self.make_offer
        self.add_item(edit)
        self.add_item(close)
        self.add_item(offer)
        if listing_type == "request":
            manage = discord.ui.Button(label="Update wishlist", style=discord.ButtonStyle.success, emoji="📘", custom_id=f"listing:wishlist:{listing_id}")
            manage.callback = self.manage_wishlist
            self.add_item(manage)

    async def edit_listing(self, interaction: discord.Interaction) -> None:
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This listing is no longer open.", ephemeral=True)
            return
        if interaction.user.id != listing["owner_id"]:
            await interaction.response.send_message("Only the listing owner can edit it.", ephemeral=True)
            return
        module = self.cog.bot.games.get(listing["game_id"])
        await interaction.response.send_modal(ListingEditModal(self.cog, listing, module))

    async def make_offer(self, interaction: discord.Interaction) -> None:
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This listing is no longer accepting offers.", ephemeral=True)
            return
        if interaction.user.id == listing["owner_id"]:
            await interaction.response.send_message("You cannot make an offer on your own listing.", ephemeral=True)
            return
        module = self.cog.bot.games.get(listing["game_id"])
        await interaction.response.send_modal(OfferModal(self.cog, listing, module))

    async def manage_wishlist(self, interaction: discord.Interaction) -> None:
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This wishlist is no longer open.", ephemeral=True)
            return
        if interaction.user.id != listing["owner_id"]:
            await interaction.response.send_message("Only the wishlist owner can update fulfillment.", ephemeral=True)
            return
        await interaction.response.send_message("Select the wishlist entries that have been fulfilled, then save.", ephemeral=True, view=WishlistManageView(self.cog, listing))

    async def close_listing(self, interaction: discord.Interaction) -> None:
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This listing is no longer open.", ephemeral=True)
            return
        if interaction.user.id != listing["owner_id"]:
            await interaction.response.send_message("Only the listing owner can withdraw it.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Are you sure you want to withdraw this listing?",
            ephemeral=True,
            view=CloseConfirmationView(self.cog, self.listing_id, interaction.user.id),
        )


class WishlistManageView(discord.ui.View):
    def __init__(self, cog: "Trade", listing: dict):
        super().__init__(timeout=180)
        self.cog = cog
        self.listing_id = listing["id"]
        items = [x for x in listing["items"] if x["side"] == "requesting"]
        options = [
            discord.SelectOption(
                label=cog.bot.games.get(listing["game_id"]).format_item(item["data"])[:100],
                value=item["id"], default=bool(item.get("fulfilled")),
            ) for item in items[:25]
        ]
        self.select = discord.ui.Select(placeholder="Choose fulfilled Pokémon", min_values=0, max_values=max(1, len(options)), options=options, disabled=not options)
        self.add_item(self.select)
        save = discord.ui.Button(label="Save wishlist progress", style=discord.ButtonStyle.success)
        save.callback = self.save
        self.add_item(save)

    async def save(self, interaction: discord.Interaction) -> None:
        await self.cog.listings.set_wishlist_fulfilled(self.listing_id, list(self.select.values))
        listing = await self.cog.listings.get_listing(self.listing_id)
        await self.cog.refresh_public_listing(listing)
        await interaction.response.edit_message(content="Wishlist progress updated.", view=None)


class OfferModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", listing: dict, game_module, parent_offer_id: str | None = None):
        listing_type = listing.get("listing_type", "trade")
        title = "Submit a counteroffer" if parent_offer_id else {
            "trade": "Agree to trade terms", "giveaway": "Claim giveaway",
            "open_offer": "Make an offer", "request": "Respond to wishlist",
        }.get(listing_type, "Make an offer")
        super().__init__(title=title)
        self.cog = cog
        self.listing = listing
        self.game_module = game_module
        self.parent_offer_id = parent_offer_id
        self.offering_input = None
        self.requesting_input = None
        if parent_offer_id:
            self.offering_input = discord.ui.TextInput(label="What are you offering? (one per line)", style=discord.TextStyle.paragraph, required=False, max_length=1000)
            self.requesting_input = discord.ui.TextInput(label="What do you want in return? (one per line)", style=discord.TextStyle.paragraph, required=False, max_length=1000)
        elif listing_type in {"open_offer", "request"}:
            label = "What are you offering? (one per line)" if listing_type == "open_offer" else "Which wishlist Pokémon can you provide?"
            self.offering_input = discord.ui.TextInput(label=label, placeholder="Enter Pokédex numbers or names, one per line", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        self.message_input = discord.ui.TextInput(
            label="Note (optional)", placeholder="Add a note for the listing owner",
            style=discord.TextStyle.paragraph, required=False, max_length=500,
        )
        for item in (self.offering_input, self.requesting_input, self.message_input):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            offering = await parse_bundle(self.offering_input.value, self.game_module) if self.offering_input else []
            requesting = await parse_bundle(self.requesting_input.value, self.game_module) if self.requesting_input else []
            if self.parent_offer_id is not None and not offering and not requesting:
                raise ValueError("Add at least one item to your counteroffer.")
            if self.listing.get("listing_type") == "request" and not self.parent_offer_id:
                wanted = {x["data"].get("dex_number") for x in self.listing.get("items", []) if x["side"] == "requesting"}
                invalid = [x for x in offering if x.get("dex_number") not in wanted]
                if invalid:
                    raise ValueError("Choose only Pokémon from the host's wishlist.")
        except (ValueError, TypeError) as exc:
            await interaction.response.send_message(f"Couldn't submit your response: {exc}", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            offer = await self.cog.offers.create_offer(
                listing_id=self.listing["id"], sender_id=interaction.user.id, sender_name=interaction.user.name,
                offering=offering, requesting=requesting, message=self.message_input.value,
                parent_offer_id=self.parent_offer_id,
            )
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        delivered = await self.cog.publish_offer(offer, interaction.guild)
        if delivered:
            text = "Your counteroffer has been sent." if self.parent_offer_id else "Your response has been sent privately to the listing owner."
        else:
            text = "Your response was saved, but I couldn't notify the recipient. Please ask staff to check thread and DM permissions."
        await interaction.followup.send(text, ephemeral=True)


class OfferActionView(discord.ui.View):
    def __init__(self, cog: "Trade", offer_id: str):
        super().__init__(timeout=None)
        self.cog = cog
        self.offer_id = offer_id
        for label, action, style, emoji in (
            ("Accept", "accept", discord.ButtonStyle.success, "✅"),
            ("Decline", "decline", discord.ButtonStyle.danger, "✖️"),
            ("Counteroffer", "counter", discord.ButtonStyle.secondary, "🔁"),
        ):
            button = discord.ui.Button(
                label=label, style=style, emoji=emoji,
                custom_id=f"offer:{action}:{offer_id}",
            )
            button.callback = self._callback(action)
            self.add_item(button)

    def _callback(self, action: str):
        async def callback(interaction: discord.Interaction) -> None:
            offer = await self.cog.offers.get_offer(self.offer_id)
            if offer is None or offer["status"] != "pending":
                await interaction.response.send_message("This offer is no longer pending.", ephemeral=True)
                return
            if interaction.user.id != offer["target_id"]:
                await interaction.response.send_message("Only the person receiving this offer can respond.", ephemeral=True)
                return
            listing = offer["listing"]
            if not listing or listing["status"] != "open":
                await interaction.response.send_message("This listing is no longer available.", ephemeral=True)
                return
            if action == "counter":
                module = self.cog.bot.games.get(listing["game_id"])
                await interaction.response.send_modal(OfferModal(self.cog, {
                    "id": offer["listing_id"], "title": listing["title"],
                    "game_id": listing["game_id"], "game_name": self.cog.bot.games.get(listing["game_id"]).display_name,
                    "listing_type": "trade", "status": "open",
                }, module, parent_offer_id=offer["id"]))
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                result = await self.cog.offers.respond(self.offer_id, interaction.user.id,
                                                       "accepted" if action == "accept" else "declined")
            except ValueError as exc:
                await interaction.followup.send(str(exc), ephemeral=True)
                return
            if action == "decline":
                await self.cog.announce_offer_status(offer, "declined")
                await interaction.followup.send("Offer declined.", ephemeral=True)
                return
            thread_id = await self.cog.create_trade_thread(result, interaction.guild)
            listing_record = await self.cog.listings.get_listing(result["listing_id"])
            await self.cog.refresh_public_listing(listing_record, remove_controls=True, status="pending")
            await self.cog.announce_offer_status(offer, "accepted", thread_id=thread_id)
            if thread_id:
                await interaction.followup.send(f"Offer accepted! Trade coordination is in <#{thread_id}>.", ephemeral=True)
            else:
                await interaction.followup.send("Offer accepted, but I couldn't create the private trade thread. Please ask staff to check thread permissions.", ephemeral=True)
        return callback


class CloseConfirmationView(discord.ui.View):
    def __init__(self, cog: "Trade", listing_id: str, owner_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.listing_id = listing_id
        self.owner_id = owner_id

    @discord.ui.button(label="Yes, withdraw listing", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the listing owner can do that.", ephemeral=True)
            return
        await interaction.response.defer()
        changed = await self.cog.listings.close_listing(self.listing_id, interaction.user.id)
        if changed:
            listing = await self.cog.listings.get_listing(self.listing_id)
            await self.cog.refresh_public_listing(listing, remove_controls=True, status="closed")
            await self.cog.delete_listing_threads(listing)
            await interaction.edit_original_response(content="Listing withdrawn. Its associated threads have been deleted.", view=None)
        else:
            await interaction.edit_original_response(content="This listing was already closed.", view=None)

    @discord.ui.button(label="Keep listing", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="Your listing remains open.", view=None)


class CreateListingModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", game_id: str, listing_type: str):
        super().__init__(title=f"Create {LISTING_TYPES[listing_type]} listing")
        self.cog = cog
        self.game_id = game_id
        self.listing_type = listing_type
        self.title_input = discord.ui.TextInput(label="Listing title", placeholder="Optional short title", required=False, max_length=100)
        self.offering_input = None
        self.requesting_input = None
        if listing_type in {"trade", "giveaway", "open_offer"}:
            label = "Offering (Pokédex number or name)"
            self.offering_input = discord.ui.TextInput(label=label, placeholder="25\nPikachu", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        if listing_type in {"trade", "request"}:
            label = "Looking for (Pokédex number or name)" if listing_type == "trade" else "Pokémon wishlist (number/name per line)"
            self.requesting_input = discord.ui.TextInput(label=label, placeholder="1\n25\nPikachu", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        self.description_input = discord.ui.TextInput(label="Additional details (optional)", style=discord.TextStyle.paragraph, required=False, max_length=800)
        self.expiry_input = discord.ui.TextInput(label="Expires in days (1–90)", default="30", required=True, max_length=2)
        for item in (self.title_input, self.offering_input, self.requesting_input, self.description_input, self.expiry_input):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        module = self.cog.bot.games.get(self.game_id)
        try:
            offering = await parse_bundle(self.offering_input.value, module) if self.offering_input else []
            requesting = await parse_bundle(self.requesting_input.value, module) if self.requesting_input else []
            self.cog.validate_bundles(self.listing_type, offering, requesting)
            days = int(self.expiry_input.value)
            if not 1 <= days <= 90:
                raise ValueError("Expiration must be between 1 and 90 days.")
        except (ValueError, TypeError) as exc:
            await interaction.response.send_message(f"Couldn't create the listing: {exc}", ephemeral=True)
            return
        channel_id = await self.cog.listings.get_game_channel(self.game_id, self.listing_type)
        if channel_id is None:
            mode = await self.cog.listings.get_channel_mode()
            setup_command = "/trade set-shared-channel" if mode == "shared" else "/trade set-channel"
            scope = "shared" if mode == "shared" else module.display_name
            await interaction.response.send_message(
                f"The {scope} channel for {LISTING_TYPES[self.listing_type].lower()} listings hasn't been configured yet. "
                f"Ask a server admin to use `{setup_command}`.", ephemeral=True,
            )
            return
        channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("The configured listing channel is unavailable. Ask a server admin to configure it again.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        listing_id = uuid.uuid4().hex
        title = self.title_input.value.strip() or f"{LISTING_TYPES[self.listing_type]}: {module.display_name}"
        await self.cog.listings.create_listing(
            listing_id=listing_id, game_id=self.game_id, owner_id=interaction.user.id, username=interaction.user.name,
            listing_type=self.listing_type, title=title, description=self.description_input.value.strip(),
            offering=offering, requesting=requesting, expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        )
        listing = await self.cog.listings.get_listing(listing_id)
        try:
            public_message = await channel.send(embed=listing_embed(listing, module), view=ListingControls(self.cog, listing_id, self.listing_type))
        except discord.HTTPException:
            await self.cog.listings.close_listing(listing_id, interaction.user.id)
            logger.exception("Could not publish listing %s", listing_id)
            await interaction.followup.send("I couldn't publish the listing. Check the bot's channel permissions and try again.", ephemeral=True)
            return
        thread_id = None
        try:
            thread = await channel.create_thread(name=format_management_thread_name(title, interaction.user.display_name), type=discord.ChannelType.private_thread, invitable=False, reason="Private listing management thread")
            await thread.add_user(interaction.user)
            await thread.send(f"Private management thread for **{title}**. Only you and server staff can see this thread. Incoming offers and counteroffers will appear here.")
            thread_id = thread.id
        except discord.HTTPException:
            logger.exception("Could not create private management thread for listing %s", listing_id)
        await self.cog.listings.set_discord_references(listing_id, channel.id, public_message.id, thread_id)
        note = "Your listing is live!" + (f" Your private management thread is <#{thread_id}>." if thread_id else " I couldn't create its private management thread; please ask staff to check thread permissions.")
        await interaction.followup.send(note, ephemeral=True)


class ListingTypeButton(discord.ui.Button):
    """A visible button for one listing type; avoids the clipped select menu."""

    def __init__(self, cog: "Trade", game_id: str, listing_type: str, label: str, emoji: str):
        styles = {
            "trade": discord.ButtonStyle.primary,
            "giveaway": discord.ButtonStyle.success,
            "open_offer": discord.ButtonStyle.secondary,
            "request": discord.ButtonStyle.secondary,
        }
        super().__init__(
            label=label,
            style=styles[listing_type],
            emoji=emoji,
            custom_id=f"listing:create-type:{listing_type}",
            row=0,
        )
        self.cog = cog
        self.game_id = game_id
        self.listing_type = listing_type

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(
            CreateListingModal(self.cog, self.game_id, self.listing_type)
        )


class ListingTypeView(discord.ui.View):
    def __init__(self, cog: "Trade", game_id: str):
        super().__init__(timeout=180)
        self.add_item(ListingTypeButton(cog, game_id, "trade", "Trade", "🔁"))
        self.add_item(ListingTypeButton(cog, game_id, "giveaway", "Giveaway", "🎁"))
        self.add_item(ListingTypeButton(cog, game_id, "open_offer", "Open to offers", "🤝"))
        self.add_item(ListingTypeButton(cog, game_id, "request", "Looking for", "🔎"))


def listing_type_prompt() -> str:
    return (
        "**Choose a listing type**\n"
        "🔁 **Trade** — Set firm exchange terms; responders can agree with an optional note.\n"
        "🎁 **Giveaway** — Offer Pokémon for free; members can claim with an optional note.\n"
        "🤝 **Open to offers** — List what you have; members say what they can offer.\n"
        "🔎 **Looking for** — Post a Pokémon wishlist that members can help complete."
    )


class GameSelect(discord.ui.Select):
    def __init__(self, cog: "Trade", modules: list[dict]):
        self.cog = cog
        options = [discord.SelectOption(label=m["display_name"], value=m["game_id"]) for m in modules[:25]]
        super().__init__(placeholder="Choose a game", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            content=listing_type_prompt(),
            view=ListingTypeView(self.cog, self.values[0]),
        )


class GameSelectView(discord.ui.View):
    def __init__(self, cog: "Trade", modules: list[dict]):
        super().__init__(timeout=180)
        self.add_item(GameSelect(cog, modules))


class ConfigureGamesSelect(discord.ui.Select):
    def __init__(self, cog: "Trade", modules: list[dict], enabled_ids: set[str]):
        self.cog = cog
        options = [
            discord.SelectOption(
                label=module.display_name,
                value=module.game_id,
                default=module.game_id in enabled_ids,
            )
            for module in modules[:25]
        ]
        super().__init__(
            placeholder="Choose the games available on this server",
            min_values=1,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.listings.set_enabled_games(self.values)
        names = [self.cog.bot.games.get(game_id).display_name for game_id in self.values]
        await interaction.response.edit_message(
            content="Enabled games: " + ", ".join(names),
            view=None,
        )


class ConfigureGamesView(discord.ui.View):
    def __init__(self, cog: "Trade", modules: list[dict], enabled_ids: set[str]):
        super().__init__(timeout=180)
        self.add_item(ConfigureGamesSelect(cog, modules, enabled_ids))


class Trade(commands.GroupCog, group_name="trade", group_description="Create and manage community trade listings."):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.listings = ListingService(bot.database)
        self.offers = OfferService(bot.database)
        self.expiration_worker.start()

    async def cog_load(self) -> None:
        for module in self.bot.games.all():
            await self.listings.ensure_game(module.game_id, module.display_name)
        # The original generic Pokémon entry is retained only to render existing
        # listings; new listings must choose an explicitly supported title.
        async with self.bot.database.lock:
            await self.bot.database.connection.execute("UPDATE games SET enabled = 0 WHERE game_id = 'pokemon'")
            await self.bot.database.connection.commit()
        await self.restore_listing_views()

    async def cog_unload(self) -> None:
        self.expiration_worker.cancel()

    def validate_bundles(self, listing_type: str, offering: list[dict], requesting: list[dict]) -> None:
        if listing_type in {"trade", "giveaway", "open_offer"} and not offering:
            raise ValueError("Add at least one item to the offering bundle.")
        if listing_type in {"trade", "request"} and not requesting:
            raise ValueError("Add at least one item to the requested bundle.")
        if len(offering) > 25 or len(requesting) > 25:
            raise ValueError("A listing can contain up to 25 Pokémon in each bundle.")
        if listing_type in {"giveaway", "open_offer"} and requesting:
            raise ValueError("Giveaways and open offers don't need a requested bundle.")

    async def restore_listing_views(self) -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT id, listing_type FROM listings WHERE status = 'open'"
            )
            rows = await cursor.fetchall()
        for row in rows:
            self.bot.add_view(ListingControls(self, row["id"], row["listing_type"]))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT id FROM offers WHERE status = 'pending'"
            )
            pending_offers = await cursor.fetchall()
        for row in pending_offers:
            self.bot.add_view(OfferActionView(self, row["id"]))
        logger.info("Restored controls for %s open listing(s) and %s pending offer(s).", len(rows), len(pending_offers))

    async def refresh_management_thread_name(self, listing: dict, guild: discord.Guild | None) -> None:
        if not listing or not listing.get("discord_thread_id"):
            return
        thread = self.bot.get_channel(listing["discord_thread_id"])
        if thread is None:
            try:
                thread = await self.bot.fetch_channel(listing["discord_thread_id"])
            except discord.HTTPException:
                logger.warning("Could not fetch management thread for listing %s", listing["id"])
                return
        if not isinstance(thread, discord.Thread):
            return
        display_name = listing.get("username") or "Unknown member"
        if guild is not None:
            member = guild.get_member(listing["owner_id"])
            if member is None:
                try:
                    member = await guild.fetch_member(listing["owner_id"])
                except discord.HTTPException:
                    member = None
            if member is not None:
                display_name = member.display_name
        try:
            await thread.edit(
                name=format_management_thread_name(listing.get("title") or "Untitled listing", display_name),
                reason="Keep management thread name in sync with listing title",
            )
        except discord.HTTPException:
            logger.exception("Could not rename management thread for listing %s", listing["id"])

    async def refresh_public_listing(self, listing: dict, remove_controls: bool = False, status: str | None = None) -> None:
        if not listing or not listing.get("discord_message_id"):
            return
        channel_id = listing.get("discord_channel_id")
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            message = await channel.fetch_message(listing["discord_message_id"])
            module = self.bot.games.get(listing["game_id"])
            view = None if remove_controls else ListingControls(self, listing["id"], listing.get("listing_type"))
            await message.edit(embed=listing_embed(listing, module, status=status), view=view)
        except discord.NotFound:
            logger.warning("Public listing message %s no longer exists.", listing["discord_message_id"])
        except discord.HTTPException:
            logger.exception("Could not refresh listing message %s", listing["id"])

    async def delete_listing_threads(self, listing: dict) -> None:
        """Delete the management thread and all trade-coordination threads for a listing."""
        if not listing:
            return
        thread_ids: set[int] = set()
        if listing.get("discord_thread_id"):
            thread_ids.add(int(listing["discord_thread_id"]))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT discord_thread_id FROM trades WHERE listing_id = ? AND discord_thread_id IS NOT NULL",
                (listing["id"],),
            )
            thread_ids.update(int(row[0]) for row in await cursor.fetchall())
        for thread_id in thread_ids:
            thread = self.bot.get_channel(thread_id)
            if thread is None:
                try:
                    thread = await self.bot.fetch_channel(thread_id)
                except discord.NotFound:
                    continue
                except discord.HTTPException:
                    logger.exception("Could not fetch thread %s for listing %s", thread_id, listing["id"])
                    continue
            if isinstance(thread, discord.Thread):
                try:
                    await thread.delete(reason=f"Listing {listing['id']} closed or completed")
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    logger.exception("Could not delete thread %s for listing %s", thread_id, listing["id"])

    @app_commands.command(name="complete", description="Mark one of your accepted trades as completed.")
    @app_commands.describe(listing_id="The first 8 characters of the listing ID")
    async def complete(self, interaction: discord.Interaction, listing_id: str) -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT id FROM listings WHERE id LIKE ? AND owner_id = ? AND status = 'pending'",
                (f"{listing_id.strip()}%", interaction.user.id),
            )
            matches = await cursor.fetchall()
        if len(matches) != 1:
            await interaction.response.send_message(
                "I couldn't find one pending listing with that ID belonging to you. Use `/trade my-listings` to check your listings.",
                ephemeral=True,
            )
            return
        target_id = matches[0]["id"]
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "UPDATE listings SET status = 'completed', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                (target_id,),
            )
            await self.bot.database.connection.execute(
                "UPDATE trades SET status = 'completed', completed_at = CURRENT_TIMESTAMP WHERE listing_id = ? AND status = 'arranging'",
                (target_id,),
            )
            await self.bot.database.connection.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) VALUES (?, 'listing_completed', 'listing', ?)",
                (interaction.user.id, target_id),
            )
            await self.bot.database.connection.commit()
        listing = await self.listings.get_listing(target_id)
        await self.refresh_public_listing(listing, remove_controls=True, status="completed")
        await self.delete_listing_threads(listing)
        await interaction.followup.send(
            "Trade marked completed. The original listing remains visible with its Completed status, and associated threads have been deleted.",
            ephemeral=True,
        )

    def offer_embed(self, offer: dict) -> discord.Embed:
        listing = offer["listing"] or {}
        module = self.bot.games.get(listing.get("game_id", "pokemon"))
        embed = discord.Embed(
            title=f"Offer on: {listing.get('title') or 'Listing'}",
            colour=discord.Colour(module.get_embed_color(listing.get("game_id"))),
            description=f"From <@{offer['offeror_id']}>",
            timestamp=datetime.now(timezone.utc),
        )
        offered = [module.format_item(x["data"]) for x in offer["items"] if x["side"] == "offering"]
        requested = [module.format_item(x["data"]) for x in offer["items"] if x["side"] == "requesting"]
        if offered:
            embed.add_field(name="Offering", value="\n".join(f"• {x}" for x in offered)[:1024], inline=False)
        if requested:
            embed.add_field(name="Requesting", value="\n".join(f"• {x}" for x in requested)[:1024], inline=False)
        if not offered and not requested and not offer.get("parent_offer_id"):
            response_label = "Claims this giveaway" if listing.get("listing_type") == "giveaway" else "Agrees to the original listing terms"
            embed.add_field(name="Response", value=response_label, inline=False)
        first_pokemon = next((x["data"] for x in offer["items"] if x["data"].get("image_url")), None)
        if first_pokemon:
            embed.set_thumbnail(url=first_pokemon["image_url"])
        if offer.get("message"):
            embed.add_field(name="Message", value=offer["message"][:1024], inline=False)
        if offer.get("parent_offer_id"):
            embed.add_field(name="Negotiation", value="Counteroffer", inline=True)
        embed.set_footer(text=f"Offer {offer['id'][:8].upper()} • Pending")
        return embed

    async def get_management_thread(self, listing: dict) -> discord.Thread | None:
        thread_id = listing.get("discord_thread_id")
        if not thread_id:
            return None
        thread = self.bot.get_channel(thread_id)
        if thread is None:
            try:
                thread = await self.bot.fetch_channel(thread_id)
            except discord.HTTPException:
                return None
        return thread if isinstance(thread, discord.Thread) else None

    async def publish_offer(self, offer: dict, guild: discord.Guild | None) -> bool:
        listing = offer.get("listing") or {}
        thread = await self.get_management_thread(listing)
        delivered = thread is not None
        view = OfferActionView(self, offer["id"])
        if thread is not None:
            try:
                await thread.send(
                    content=f"<@{offer['target_id']}> New offer received.",
                    embed=self.offer_embed(offer), view=view,
                )
            except discord.HTTPException:
                delivered = False
                logger.exception("Could not post offer %s in management thread", offer["id"])
        else:
            logger.warning("Listing %s has no accessible management thread for offer %s", offer["listing_id"], offer["id"])

        # A counteroffer recipient who is not the listing owner cannot access
        # the management thread, so DM delivery is required for their controls.
        needs_recipient_dm = (
            offer["target_id"] != listing.get("owner_id")
            or thread is None
        )
        if needs_recipient_dm:
            try:
                recipient = self.bot.get_user(offer["target_id"]) or await self.bot.fetch_user(offer["target_id"])
                notice = (
                    f"You received a counteroffer on **{listing.get('title') or 'a listing'}**."
                    if offer.get("parent_offer_id")
                    else f"You received an offer on **{listing.get('title') or 'your listing'}**."
                )
                await recipient.send(notice, embed=self.offer_embed(offer), view=OfferActionView(self, offer["id"]))
                delivered = True
            except (discord.Forbidden, discord.HTTPException):
                delivered = False
                logger.warning("Could not DM offer recipient %s for offer %s", offer["target_id"], offer["id"])

        if not offer.get("parent_offer_id"):
            try:
                sender = self.bot.get_user(offer["offeror_id"]) or await self.bot.fetch_user(offer["offeror_id"])
                await sender.send(f"Your offer on **{listing.get('title') or 'a listing'}** was delivered to the owner.")
            except (discord.Forbidden, discord.HTTPException):
                pass
        return delivered

    async def announce_offer_status(self, offer: dict, status: str, thread_id: int | None = None) -> None:
        listing = offer.get("listing") or {}
        thread = await self.get_management_thread(listing)
        if thread is not None:
            message = f"Offer from <@{offer['offeror_id']}> was **{status}**."
            if thread_id:
                message += f" Trade coordination: <#{thread_id}>."
            await thread.send(message)
        try:
            sender = self.bot.get_user(offer["offeror_id"]) or await self.bot.fetch_user(offer["offeror_id"])
            text = f"Your offer on **{listing.get('title') or 'a listing'}** was {status}."
            if thread_id:
                text += f" Trade coordination is in <#{thread_id}>."
            await sender.send(text)
        except (discord.Forbidden, discord.HTTPException):
            pass

    async def create_trade_thread(self, result: dict, guild: discord.Guild | None) -> int | None:
        listing = await self.listings.get_listing(result["listing_id"])
        offer = await self.offers.get_offer(result["offer_id"])
        if not listing or not offer:
            return None
        channel_id = listing.get("discord_channel_id")
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if not isinstance(channel, discord.TextChannel):
            try:
                channel = await self.bot.fetch_channel(channel_id) if channel_id else None
            except discord.HTTPException:
                return None
        if not isinstance(channel, discord.TextChannel):
            return None
        owner_id = listing["owner_id"]
        other_id = offer["offeror_id"] if offer["offeror_id"] != owner_id else offer["target_id"]
        submitter = guild.get_member(offer["offeror_id"]) if guild is not None else None
        if submitter is None and guild is not None:
            try:
                submitter = await guild.fetch_member(offer["offeror_id"])
            except discord.HTTPException:
                submitter = None
        if submitter is None:
            submitter = self.bot.get_user(offer["offeror_id"])
        if submitter is None:
            try:
                submitter = await self.bot.fetch_user(offer["offeror_id"])
            except discord.HTTPException:
                submitter = None
        submitter_name = (getattr(submitter, "display_name", None) or getattr(submitter, "global_name", None)
                          or getattr(submitter, "name", None) or offer.get("offeror_name", "Unknown member"))
        try:
            thread = await channel.create_thread(
                name=format_trade_thread_name(listing.get("title") or "Trade", submitter_name),
                type=discord.ChannelType.private_thread,
                invitable=False,
                reason="Accepted community trade coordination",
            )
            for user_id in {owner_id, other_id}:
                try:
                    user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
                    await thread.add_user(user)
                except discord.HTTPException:
                    logger.warning("Could not add participant %s to trade thread %s", user_id, thread.id)
            await self.offers.set_trade_thread(result["trade_id"], thread.id)
            module = self.bot.games.get(listing["game_id"])
            listing_offered = [module.format_item(x["data"]) for x in listing["items"] if x["side"] == "offering"]
            listing_requested = [module.format_item(x["data"]) for x in listing["items"] if x["side"] == "requesting"]
            offer_offered = [module.format_item(x["data"]) for x in offer["items"] if x["side"] == "offering"]
            offer_requested = [module.format_item(x["data"]) for x in offer["items"] if x["side"] == "requesting"]
            details = [
                f"🤝 **Trade accepted!**",
                f"Participants: <@{owner_id}> and <@{other_id}>",
                f"Listing: **{listing.get('title') or 'Untitled listing'}**",
            ]
            if listing_offered:
                details.append("**Listing offering:** " + ", ".join(listing_offered))
            if listing_requested:
                details.append("**Listing requesting:** " + ", ".join(listing_requested))
            if offer_offered:
                details.append("**Accepted offer:** " + ", ".join(offer_offered))
            if offer_requested:
                details.append("**Offer requests:** " + ", ".join(offer_requested))
            if offer.get("message"):
                details.append("**Note:** " + offer["message"][:800])
            details.append("Coordinate the in-game exchange here. The bot cannot independently verify the game trade.")
            await thread.send("\n".join(details))
            return thread.id
        except discord.HTTPException:
            logger.exception("Could not create trade thread for trade %s", result["trade_id"])
            return None

    @app_commands.command(name="create", description="Create a new game listing.")
    async def create(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id != self.bot.guild_id:
            await interaction.response.send_message("This bot is configured for a different server.", ephemeral=True)
            return
        enabled_games = await self.listings.get_enabled_games()
        if not enabled_games:
            await interaction.response.send_message(
                "No games are enabled yet. Ask a server admin to configure games with `/trade configure-games`.",
                ephemeral=True,
            )
            return
        if len(enabled_games) == 1:
            await interaction.response.send_message(
                listing_type_prompt(),
                view=ListingTypeView(self, enabled_games[0]["game_id"]),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Choose which game this listing belongs to:",
            view=GameSelectView(self, enabled_games),
            ephemeral=True,
        )

    async def game_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=module.display_name, value=module.game_id)
            for module in self.bot.games.all()
            if getattr(module, "selectable", True)
            and (current.lower() in module.display_name.lower() or current.lower() in module.game_id.lower())
        ][:25]

    @app_commands.command(name="configure-games", description="Choose which game modules are available on this server (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def configure_games(self, interaction: discord.Interaction) -> None:
        modules = [m for m in self.bot.games.all() if getattr(m, "selectable", True)]
        if not modules:
            await interaction.response.send_message("No game modules are registered.", ephemeral=True)
            return
        enabled = await self.listings.get_enabled_games()
        enabled_ids = {game["game_id"] for game in enabled}
        await interaction.response.send_message(
            "Select every game you want members to be able to use. Keep at least one selected.",
            view=ConfigureGamesView(self, modules, enabled_ids),
            ephemeral=True,
        )

    @app_commands.command(name="set-channel-mode", description="Choose shared or separate game listing channels (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(mode=[
        app_commands.Choice(name="Shared channels for all Pokémon versions", value="shared"),
        app_commands.Choice(name="Separate channel for each game version", value="separate"),
    ])
    async def set_channel_mode(
        self, interaction: discord.Interaction, mode: app_commands.Choice[str]
    ) -> None:
        await self.listings.set_channel_mode(mode.value)
        if mode.value == "shared":
            guidance = (
                "Now configure one channel per listing category with `/trade set-shared-channel`. "
                "All Pokémon versions will publish there, retaining their individual embed colors and game labels."
            )
        else:
            guidance = (
                "Listings will use each game's individual channel configuration. "
                "Configure versions with `/trade set-channel`."
            )
        await interaction.response.send_message(
            f"Channel mode changed to **{mode.name}**. {guidance}", ephemeral=True
        )

    @app_commands.command(name="set-shared-channel", description="Set a shared listing channel for all game versions (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(channel_type=[
        app_commands.Choice(name="Trades and open offers", value="trades"),
        app_commands.Choice(name="Giveaways", value="giveaways"),
        app_commands.Choice(name="Looking for / requests", value="requests"),
    ])
    async def set_shared_channel(
        self, interaction: discord.Interaction,
        channel_type: app_commands.Choice[str],
        channel: discord.TextChannel,
    ) -> None:
        await self.listings.set_shared_channel(channel_type.value, channel.id)
        await interaction.response.send_message(
            f"Shared {channel_type.name.lower()} channel set to {channel.mention}. "
            "This channel will receive listings from every enabled game version when shared mode is active.",
            ephemeral=True,
        )

    @app_commands.command(name="set-channel", description="Configure a game's public listing channel (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.autocomplete(game=game_autocomplete)
    @app_commands.choices(
        channel_type=[
            app_commands.Choice(name="Trades and open offers", value="trades"),
            app_commands.Choice(name="Giveaways", value="giveaways"),
            app_commands.Choice(name="Requests", value="requests"),
        ],
    )
    async def set_channel(
        self, interaction: discord.Interaction,
        game: str,
        channel_type: app_commands.Choice[str],
        channel: discord.TextChannel,
    ) -> None:
        try:
            module = self.bot.games.get(game)
        except KeyError:
            await interaction.response.send_message("That game module isn't registered.", ephemeral=True)
            return
        await self.listings.set_game_channel(game, module.display_name, channel_type.value, channel.id)
        await interaction.response.send_message(
            f"{module.display_name} {channel_type.name.lower()} channel set to {channel.mention}.", ephemeral=True
        )

    @app_commands.command(name="my-listings", description="Show your currently open listings.")
    async def my_listings(self, interaction: discord.Interaction) -> None:
        rows = await self.listings.get_open_listings_for_owner(interaction.user.id)
        if not rows:
            await interaction.response.send_message("You don't have any open listings.", ephemeral=True)
            return
        lines = [f"• `{listing_short_id(row['id'])}` **{row['title']}** ({row['game_id']} · {LISTING_TYPES[row['listing_type']]})" for row in rows]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @tasks.loop(minutes=10)
    async def expiration_worker(self) -> None:
        expired = await self.listings.expire_due()
        for row in expired:
            listing = await self.listings.get_listing(row["id"])
            if listing:
                await self.refresh_public_listing(listing, remove_controls=True, status="expired")
        if expired:
            logger.info("Expired %s listing(s).", len(expired))

    @expiration_worker.before_loop
    async def before_expiration_worker(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Trade(bot))
