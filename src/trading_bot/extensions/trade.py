from __future__ import annotations

import json
import copy
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks

from trading_bot.services import ListingService, OfferService
from trading_bot.games.pokemon.catalog import GAME_POKEDEXES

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
        embed.add_field(name="Giveaway", value="Random draw • Enter before the deadline", inline=False)
    # Prefer a regional/form-specific sprite when a listing contains multiple
    # Pokémon. Otherwise the first ordinary species could mask the requested
    # form's artwork in the single Discord embed thumbnail.
    image_items = [
        x["data"] for x in listing["items"]
        if x["data"].get("image_url")
    ]
    thumbnail_pokemon = next(
        (item for item in image_items if item.get("form") or item.get("form_slug")),
        image_items[0] if image_items else None,
    )
    if thumbnail_pokemon:
        logger.info("Rendering listing thumbnail: listing_id=%s species=%s form=%s form_slug=%s pokemon_api_id=%s image_url=%s", listing.get("id"), thumbnail_pokemon.get("species"), thumbnail_pokemon.get("form"), thumbnail_pokemon.get("form_slug"), thumbnail_pokemon.get("pokemon_api_id"), thumbnail_pokemon["image_url"])
        embed.set_thumbnail(url=thumbnail_pokemon["image_url"])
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
    if listing.get("completed_trade"):
        final_trade = listing["completed_trade"]
        if final_trade.get("request_listing"):
            mode_label = "Responder is touch trading" if final_trade.get("trade_mode") == "touch" else "Responder is keeping"
            embed.add_field(
                name=mode_label,
                value="\n".join(f"• {item}" for item in final_trade["responder_items"]) or "No Pokémon recorded",
                inline=False,
            )
            embed.add_field(
                name="Responder",
                value=f"<@{final_trade['responder_id']}>",
                inline=False,
            )
        elif current_status == "completed":
            embed.add_field(name="Final Agreed Trade", value="Both participants confirmed this exchange.", inline=False)
            embed.add_field(
                name=f"{final_trade['host_name']} gave",
                value="\n".join(f"• {item}" for item in final_trade["host_gave"]) or "No items recorded",
                inline=True,
            )
            embed.add_field(
                name=f"{final_trade['other_name']} gave",
                value="\n".join(f"• {item}" for item in final_trade["other_gave"]) or "No items recorded",
                inline=True,
            )
            embed.add_field(name="Trade participants", value=f"<@{final_trade['host_id']}> ↔ <@{final_trade['other_id']}>", inline=False)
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
        if not getattr(self.game_module, "trading_enabled", False):
            await interaction.response.send_message(
                "Trading is disabled for this game. Older games remain available for Pokédex tracking.",
                ephemeral=True,
            )
            return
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
        if listing.get("listing_type") == "request":
            await interaction.response.send_message(
                "Are you offering these Pokémon permanently, or as a touch trade?",
                ephemeral=True, view=RequestOfferModeView(self.cog, listing, module),
            )
            return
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


class RequestOfferModeView(discord.ui.View):
    def __init__(self, cog: "Trade", listing: dict, game_module):
        super().__init__(timeout=90)
        self.cog = cog
        self.listing = listing
        self.game_module = game_module

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.success, emoji="📦")
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(OfferModal(self.cog, self.listing, self.game_module, response_mode="keep"))

    @discord.ui.button(label="Touch trade", style=discord.ButtonStyle.primary, emoji="🔄")
    async def touch(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(OfferModal(self.cog, self.listing, self.game_module, response_mode="touch"))


class OfferModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", listing: dict, game_module, parent_offer_id: str | None = None, response_mode: str = "keep"):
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
        self.response_mode = response_mode
        self.offering_input = None
        self.requesting_input = None
        if parent_offer_id:
            self.offering_input = discord.ui.TextInput(label="What are you offering? (one per line)", placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=False, max_length=1000)
            self.requesting_input = discord.ui.TextInput(label="What do you want in return? (one per line)", placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=False, max_length=1000)
        elif listing_type == "trade":
            self.offering_input = discord.ui.TextInput(label="What are you offering? (one per line)", placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=True, max_length=1000)
            self.requesting_input = discord.ui.TextInput(label="Which listed Pokémon do you want?", placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        elif listing_type in {"open_offer", "request"}:
            label = "What are you offering? (one per line)" if listing_type == "open_offer" else "Which wishlist Pokémon can you provide?"
            self.offering_input = discord.ui.TextInput(label=label, placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=True, max_length=1000)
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
            if self.listing.get("listing_type") == "trade" and not self.parent_offer_id:
                allowed = {x["data"].get("dex_number") for x in self.listing.get("items", []) if x["side"] == "offering"}
                invalid = [x for x in requesting if x.get("dex_number") not in allowed]
                if invalid:
                    raise ValueError("You can only request Pokémon included in the host's listing.")
                if not offering or not requesting:
                    raise ValueError("Choose at least one Pokémon to offer and one from the host's list to receive.")
        except (ValueError, TypeError) as exc:
            await interaction.response.send_message(f"Couldn't submit your response: {exc}", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            offer = await self.cog.offers.create_offer(
                listing_id=self.listing["id"], sender_id=interaction.user.id, sender_name=interaction.user.name,
                offering=offering, requesting=requesting, message=self.message_input.value,
                parent_offer_id=self.parent_offer_id, trade_mode=self.response_mode,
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


class CancelAcceptedTradeView(discord.ui.View):
    def __init__(self, cog: "Trade", trade_id: str, owner_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.trade_id = trade_id
        self.owner_id = owner_id

    @discord.ui.button(label="Yes, reopen listing", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the listing owner can reopen this listing.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            trade = await self.cog.offers.cancel_trade_and_reopen(self.trade_id, interaction.user.id)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        listing = await self.cog.listings.get_listing(trade["listing_id"])
        await self.cog.refresh_public_listing(listing, remove_controls=False, status="open")
        await interaction.followup.send("Trade cancelled. The original listing is open again and can receive new offers.", ephemeral=True)
        thread_id = trade.get("discord_thread_id")
        if thread_id:
            thread = self.cog.bot.get_channel(thread_id)
            if thread is None:
                try:
                    thread = await self.cog.bot.fetch_channel(thread_id)
                except discord.HTTPException:
                    thread = None
            if isinstance(thread, discord.Thread):
                try:
                    await thread.delete(reason="Accepted trade cancelled; listing reopened")
                except discord.HTTPException:
                    logger.exception("Could not delete cancelled trade thread %s", thread_id)

    @discord.ui.button(label="Keep trade", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(content="The accepted trade remains active.", view=None)


class AcceptedTradeView(discord.ui.View):
    def __init__(self, cog: "Trade", trade_id: str, owner_id: int, offeror_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.trade_id = trade_id
        self.owner_id = owner_id
        self.offeror_id = offeror_id
        self.complete.custom_id = f"accepted_trade:complete:{trade_id}"
        self.cancel.custom_id = f"accepted_trade:cancel:{trade_id}"

    @discord.ui.button(label="Confirm / Complete Trade", style=discord.ButtonStyle.success)
    async def complete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id not in {self.owner_id, self.offeror_id}:
            await interaction.response.send_message("Only the two traders can confirm completion.", ephemeral=True)
            return
        await self.cog.confirm_trade_from_button(interaction, self.trade_id, self.owner_id, self.offeror_id)

    @discord.ui.button(label="Cancel Trade", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the listing owner can cancel this accepted trade and reopen the listing.", ephemeral=True)
            return
        async with self.cog.bot.database.lock:
            cursor = await self.cog.bot.database.connection.execute(
                "SELECT COUNT(*) FROM trade_confirmations WHERE trade_id = ?", (self.trade_id,)
            )
            confirmed = int((await cursor.fetchone())[0])
        if confirmed:
            await interaction.response.send_message(
                "A participant has already confirmed completion. Cancellation is locked; please ask a moderator to review the trade.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Cancel this accepted trade and reopen the original listing for new offers?",
            view=CancelAcceptedTradeView(self.cog, self.trade_id, self.owner_id), ephemeral=True
        )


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


class FeedbackModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", trade_id: str, reviewer_id: int, recipient_id: int):
        super().__init__(title="Leave trade feedback")
        self.cog = cog
        self.trade_id = trade_id
        self.reviewer_id = reviewer_id
        self.recipient_id = recipient_id
        self.rating = discord.ui.TextInput(
            label="Rating (1 to 5 stars)", placeholder="5", required=True, max_length=1
        )
        self.comment = discord.ui.TextInput(
            label="Optional comment", style=discord.TextStyle.paragraph,
            required=False, max_length=500,
        )
        self.add_item(self.rating)
        self.add_item(self.comment)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.reviewer_id:
            await interaction.response.send_message("This feedback form isn't assigned to you.", ephemeral=True)
            return
        try:
            rating = int(self.rating.value)
            if rating < 1 or rating > 5:
                raise ValueError
            await self.cog.submit_feedback(
                self.trade_id, self.reviewer_id, self.recipient_id, rating, self.comment.value.strip()
            )
        except ValueError as exc:
            message = str(exc) or "Rating must be a whole number from 1 to 5."
            await interaction.response.send_message(message, ephemeral=True)
            return
        await interaction.response.send_message("Thank you. Your feedback has been recorded.", ephemeral=True)


class FeedbackView(discord.ui.View):
    def __init__(self, cog: "Trade", trade_id: str, reviewer_id: int, recipient_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.trade_id = trade_id
        self.reviewer_id = reviewer_id
        self.recipient_id = recipient_id
        self.feedback.custom_id = f"trade:feedback:{trade_id}:{reviewer_id}"

    @discord.ui.button(label="Leave feedback", style=discord.ButtonStyle.primary, emoji="⭐")
    async def feedback(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.reviewer_id:
            await interaction.response.send_message("This feedback button belongs to one of the traders.", ephemeral=True)
            return
        await interaction.response.send_modal(
            FeedbackModal(self.cog, self.trade_id, self.reviewer_id, self.recipient_id)
        )


class GiveawayFeedbackModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", listing_id: str, reviewer_id: int, host_id: int):
        super().__init__(title="Review giveaway host")
        self.cog = cog
        self.listing_id = listing_id
        self.reviewer_id = reviewer_id
        self.host_id = host_id
        self.rating = discord.ui.TextInput(label="Rating (1 to 5 stars)", placeholder="5", required=True, max_length=1)
        self.comment = discord.ui.TextInput(label="Optional comment", style=discord.TextStyle.paragraph, required=False, max_length=500)
        self.add_item(self.rating)
        self.add_item(self.comment)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.reviewer_id:
            await interaction.response.send_message("This review isn't assigned to you.", ephemeral=True)
            return
        try:
            rating = int(self.rating.value)
            if not 1 <= rating <= 5:
                raise ValueError
            await self.cog.submit_giveaway_feedback(
                self.listing_id, self.reviewer_id, self.host_id, rating, self.comment.value.strip()
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc) or "Rating must be between 1 and 5.", ephemeral=True)
            return
        await interaction.response.send_message("Your giveaway feedback has been recorded separately from trader ratings.", ephemeral=True)


class GiveawayReviewView(discord.ui.View):
    def __init__(self, cog: "Trade", listing_id: str, winner_id: int, host_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.listing_id = listing_id
        self.winner_id = winner_id
        self.host_id = host_id
        button = discord.ui.Button(
            label="Review giveaway host", style=discord.ButtonStyle.primary, emoji="⭐",
            custom_id=f"giveaway:review:{listing_id}:{winner_id}",
        )
        button.callback = self.review
        self.add_item(button)

    async def review(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.winner_id:
            await interaction.response.send_message("Only the confirmed giveaway winner can review the host.", ephemeral=True)
            return
        await interaction.response.send_modal(
            GiveawayFeedbackModal(self.cog, self.listing_id, self.winner_id, self.host_id)
        )


class PublicTradeReviewView(discord.ui.View):
    def __init__(self, cog: "Trade", trade_id: str, owner_id: int, offeror_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.trade_id = trade_id
        self.owner_id = int(owner_id)
        self.offeror_id = int(offeror_id)
        button = discord.ui.Button(
            label="Review the other trader", style=discord.ButtonStyle.primary, emoji="⭐",
            custom_id=f"trade:public-review:{trade_id}",
        )
        button.callback = self.review
        self.add_item(button)

    async def review(self, interaction: discord.Interaction) -> None:
        participants = {self.owner_id, self.offeror_id}
        if interaction.user.id not in participants:
            await interaction.response.send_message("Only the two participants can review this exchange.", ephemeral=True)
            return
        recipient_id = next(member_id for member_id in participants if member_id != interaction.user.id)
        await interaction.response.send_modal(
            FeedbackModal(self.cog, self.trade_id, interaction.user.id, recipient_id)
        )


class GiveawayView(discord.ui.View):
    def __init__(self, cog: "Trade", listing_id: str, owner_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.listing_id = listing_id
        self.owner_id = owner_id
        self.enter.custom_id = f"giveaway:enter:{listing_id}"
        self.claim.custom_id = f"giveaway:claim:{listing_id}"
        self.redraw.custom_id = f"giveaway:redraw:{listing_id}"
        self.edit_button.custom_id = f"giveaway:edit:{listing_id}"
        self.withdraw_button.custom_id = f"giveaway:withdraw:{listing_id}"

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.secondary, emoji="✏️")
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This giveaway is no longer open.", ephemeral=True)
            return
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the giveaway host can edit it.", ephemeral=True)
            return
        module = self.cog.bot.games.get(listing["game_id"])
        await interaction.response.send_modal(ListingEditModal(self.cog, listing, module))

    @discord.ui.button(label="Withdraw", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def withdraw_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        listing = await self.cog.listings.get_listing(self.listing_id)
        if listing is None or listing["status"] != "open":
            await interaction.response.send_message("This giveaway is no longer open.", ephemeral=True)
            return
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the giveaway host can withdraw it.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Are you sure you want to withdraw this giveaway?",
            ephemeral=True,
            view=CloseConfirmationView(self.cog, self.listing_id, interaction.user.id),
        )

    @discord.ui.button(label="Enter Giveaway", style=discord.ButtonStyle.success, emoji="🎟️")
    async def enter(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            inserted, count = await self.cog.listings.enter_giveaway(
                self.listing_id, interaction.user.id, interaction.user.name
            )
            await interaction.response.send_message(
                f"You're entered! ({count} eligible entr{'y' if count == 1 else 'ies'})." if inserted
                else f"You're already entered. ({count} eligible entries).", ephemeral=True
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @discord.ui.button(label="Claim Prize", style=discord.ButtonStyle.primary, emoji="🏆")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await self.cog.listings.claim_giveaway(self.listing_id, interaction.user.id)
            listing = await self.cog.listings.get_listing(self.listing_id)
            await self.cog.refresh_public_listing(listing, remove_controls=True, status="completed")
            await interaction.response.send_message("Congratulations! The giveaway prize is yours.", ephemeral=True)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @discord.ui.button(label="Redraw", style=discord.ButtonStyle.danger, emoji="🔄")
    async def redraw(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the giveaway host can redraw.", ephemeral=True)
            return
        try:
            result = await self.cog.listings.draw_giveaway_winner(self.listing_id, redraw=True)
            if result is None:
                await interaction.response.send_message("No eligible entrants remain. The giveaway is closed.", ephemeral=True)
                return
            await interaction.response.send_message(
                f"New winner: <@{result['winner_id']}>. They have 48 hours to claim.",
                allowed_mentions=discord.AllowedMentions(users=True),
            )
            await self.cog.notify_giveaway_winner(self.listing_id, result)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

class CreateListingModal(discord.ui.Modal):
    def __init__(self, cog: "Trade", game_id: str, listing_type: str, dex_id: str | None = None):
        super().__init__(title=f"Create {LISTING_TYPES[listing_type]} listing")
        self.cog = cog
        self.game_id = game_id
        self.listing_type = listing_type
        self.dex_id = dex_id
        self.title_input = discord.ui.TextInput(label="Listing title", placeholder="Optional short title", required=False, max_length=100)
        self.offering_input = None
        self.requesting_input = None
        if listing_type in {"trade", "giveaway", "open_offer"}:
            label = "Offering (Pokédex number or name)"
            self.offering_input = discord.ui.TextInput(label=label, placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        if listing_type in {"trade", "request"}:
            label = "Looking for (Pokédex number or name)" if listing_type == "trade" else "Pokémon wishlist (number/name per line)"
            self.requesting_input = discord.ui.TextInput(label=label, placeholder="25\nNinetales | form=Alolan", style=discord.TextStyle.paragraph, required=True, max_length=1000)
        self.description_input = discord.ui.TextInput(label="Additional details (optional)", style=discord.TextStyle.paragraph, required=False, max_length=800)
        self.expiry_input = discord.ui.TextInput(label="Expires in days (1–90)", default="30", required=True, max_length=2)
        self.giveaway_hours_input = (
            discord.ui.TextInput(label="Entry duration in hours (1–720)", default="24", required=True, max_length=3)
            if listing_type == "giveaway" else None
        )
        for item in (self.title_input, self.offering_input, self.requesting_input, self.description_input, self.expiry_input, self.giveaway_hours_input):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        module = self.cog.bot.games.get(self.game_id)
        if not getattr(module, "trading_enabled", False):
            await interaction.response.send_message(
                "Trading is disabled for this game. Older games remain available for Pokédex tracking.",
                ephemeral=True,
            )
            return
        try:
            resolver_module = copy.copy(module)
            if self.dex_id:
                selected_dex = next(
                    (dex for dex in GAME_POKEDEXES.get(self.game_id, ()) if dex["id"] == self.dex_id),
                    None,
                )
                if selected_dex is None:
                    raise ValueError("The selected Pokédex is no longer available. Please start the listing again.")
                resolver_module.pokedex_ids = (selected_dex["api_id"],)
            offering = await parse_bundle(self.offering_input.value, resolver_module) if self.offering_input else []
            requesting = await parse_bundle(self.requesting_input.value, resolver_module) if self.requesting_input else []
            logger.info("Resolved new %s listing Pokémon: game_id=%s selected_dex_id=%s offering=%s requesting=%s", self.listing_type, self.game_id, self.dex_id, [{"species": item.get("species"), "form": item.get("form"), "form_slug": item.get("form_slug"), "pokemon_api_id": item.get("pokemon_api_id"), "image_url": item.get("image_url")} for item in offering], [{"species": item.get("species"), "form": item.get("form"), "form_slug": item.get("form_slug"), "pokemon_api_id": item.get("pokemon_api_id"), "image_url": item.get("image_url")} for item in requesting])
            self.cog.validate_bundles(self.listing_type, offering, requesting)
            days = int(self.expiry_input.value)
            if not 1 <= days <= 90:
                raise ValueError("Expiration must be between 1 and 90 days.")
            giveaway_hours = int(self.giveaway_hours_input.value) if self.giveaway_hours_input else None
            if giveaway_hours is not None and not 1 <= giveaway_hours <= 720:
                raise ValueError("Giveaway entry duration must be between 1 and 720 hours.")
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
        if self.listing_type == "giveaway":
            await self.cog.listings.create_giveaway(
                listing_id, datetime.now(timezone.utc) + timedelta(hours=giveaway_hours)
            )
        listing = await self.cog.listings.get_listing(listing_id)
        try:
            ping_role_id = await self.cog.get_ping_role(self.listing_type)
            wishlist_user_ids = await self.cog.get_wishlist_match_users(listing)
            content_parts = []
            if ping_role_id:
                content_parts.append(f"<@&{ping_role_id}>")
            if wishlist_user_ids:
                mentions = ", ".join(f"<@{user_id}>" for user_id in wishlist_user_ids)
                content_parts.append(
                    "🔔 **Wishlist match!** " + mentions
                    + " A Pokémon on your Looking For list is available in this listing."
                )
            ping_content = "\n".join(content_parts) or None
            public_message = await channel.send(
                content=ping_content, embed=listing_embed(listing, module),
                view=(GiveawayView(self.cog, listing_id, interaction.user.id) if self.listing_type == "giveaway" else ListingControls(self.cog, listing_id, self.listing_type)),
                allowed_mentions=discord.AllowedMentions(roles=True, users=True, everyone=False),
            )
            await self.cog.record_wishlist_notifications(listing_id, wishlist_user_ids)
        except discord.HTTPException:
            await self.cog.listings.close_listing(listing_id, interaction.user.id)
            logger.exception("Could not publish listing %s", listing_id)
            await interaction.followup.send("I couldn't publish the listing. Check the bot's channel permissions and try again.", ephemeral=True)
            return
        # Giveaways are managed from the public post because they do not receive
        # offers. All other listing types need a private host thread so incoming
        # offers and their response controls are visible to the listing owner.
        thread_id = None
        if self.listing_type != "giveaway":
            try:
                thread = await channel.create_thread(
                    name=format_management_thread_name(title, interaction.user.display_name),
                    type=discord.ChannelType.private_thread,
                    invitable=False,
                    reason="Private listing management thread",
                )
                await thread.add_user(interaction.user)
                await thread.send(
                    f"Private management thread for **{title}**. Only you and server staff can see this thread. "
                    "Incoming offers will appear here."
                )
                thread_id = thread.id
            except discord.HTTPException:
                logger.exception("Could not create private management thread for listing %s", listing_id)
        await self.cog.listings.set_discord_references(listing_id, channel.id, public_message.id, thread_id)
        if self.listing_type == "giveaway":
            note = "Your giveaway is live! You can manage it directly from the buttons on its public post."
        elif thread_id:
            note = f"Your listing is live! Incoming offers will appear in your private thread: <#{thread_id}>."
        else:
            note = "Your listing is live, but I couldn't create its private offer thread. Please ask staff to check thread permissions; offers will be sent by DM as a fallback."
        await interaction.followup.send(note, ephemeral=True)


class ListingTypeButton(discord.ui.Button):
    """A visible button for one listing type; avoids the clipped select menu."""

    def __init__(self, cog: "Trade", game_id: str, listing_type: str, label: str, emoji: str, dex_id: str | None = None):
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
        self.dex_id = dex_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(
            CreateListingModal(self.cog, self.game_id, self.listing_type, self.dex_id)
        )


class ListingTypeView(discord.ui.View):
    def __init__(self, cog: "Trade", game_id: str, dex_id: str | None = None):
        super().__init__(timeout=180)
        self.add_item(ListingTypeButton(cog, game_id, "trade", "Trade", "🔁", dex_id))
        self.add_item(ListingTypeButton(cog, game_id, "giveaway", "Giveaway", "🎁", dex_id))
        self.add_item(ListingTypeButton(cog, game_id, "open_offer", "Open to offers", "🤝", dex_id))
        self.add_item(ListingTypeButton(cog, game_id, "request", "Looking for", "🔎", dex_id))


def listing_type_prompt() -> str:
    return (
        "**Choose a listing type**\n"
        "🔁 **Trade** — Set firm exchange terms; responders can agree with an optional note.\n"
        "🎁 **Giveaway** — Offer Pokémon for free; members can claim with an optional note.\n"
        "🤝 **Open to offers** — List what you have; members say what they can offer.\n"
        "🔎 **Looking for** — Post a Pokémon wishlist that members can help complete."
    )


class GameSelect(discord.ui.Select):
    def __init__(self, cog: "Trade", modules: list[dict], page: int = 0):
        self.cog = cog
        start = page * 25
        options = [discord.SelectOption(label=m["display_name"], value=m["game_id"])
                   for m in modules[start:start + 25]]
        super().__init__(placeholder=f"Choose a game (page {page + 1}/{max(1, (len(modules) + 24) // 25)})",
                         min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        # Acknowledge immediately so Discord's short component-interaction
        # deadline is not missed if the event loop is busy.
        await interaction.response.defer()
        game_id = self.values[0]
        dexes = GAME_POKEDEXES.get(game_id, ())
        if any(dex.get("optional") for dex in dexes):
            await interaction.edit_original_response(
                content="Choose the Pokédex to use for number lookups in this game:",
                view=TradingDexSelectView(self.cog, game_id, dexes),
            )
        else:
            await interaction.edit_original_response(
                content=listing_type_prompt(),
                view=ListingTypeView(self.cog, game_id, None),
            )


class TradingDexSelect(discord.ui.Select):
    def __init__(self, cog: "Trade", game_id: str, dexes: tuple[dict, ...]):
        self.cog = cog
        self.game_id = game_id
        options = [
            discord.SelectOption(
                label=dex["name"],
                value=dex["id"],
                description="DLC Pokédex" if dex.get("optional") else "Base-game Pokédex",
            )
            for dex in dexes
        ]
        super().__init__(
            placeholder="Choose base game or DLC Pokédex",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            content=listing_type_prompt(),
            view=ListingTypeView(self.cog, self.game_id, self.values[0]),
        )


class TradingDexSelectView(discord.ui.View):
    def __init__(self, cog: "Trade", game_id: str, dexes: tuple[dict, ...]):
        super().__init__(timeout=180)
        self.add_item(TradingDexSelect(cog, game_id, dexes))


class GameSelectView(discord.ui.View):
    def __init__(self, cog: "Trade", modules: list[dict]):
        super().__init__(timeout=180)
        self.cog, self.modules, self.page = cog, modules, 0
        self._render()

    def _render(self):
        self.clear_items()
        self.add_item(GameSelect(self.cog, self.modules, self.page))
        if len(self.modules) > 25:
            previous = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            next_button = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                                            disabled=(self.page + 1) * 25 >= len(self.modules))
            async def go_previous(interaction):
                self.page -= 1; self._render(); await interaction.response.edit_message(view=self)
            async def go_next(interaction):
                self.page += 1; self._render(); await interaction.response.edit_message(view=self)
            previous.callback, next_button.callback = go_previous, go_next
            self.add_item(previous); self.add_item(next_button)


class ConfigureGamesSelect(discord.ui.Select):
    def __init__(self, cog: "Trade", view: "ConfigureGamesView"):
        self.cog, self.parent_view = cog, view
        page_modules = view.modules[view.page * 25:(view.page + 1) * 25]
        self.page_ids = {module.game_id for module in page_modules}
        options = [discord.SelectOption(label=m.display_name, value=m.game_id,
                                        default=m.game_id in view.selected_ids) for m in page_modules]
        super().__init__(placeholder=f"Choose enabled games (page {view.page + 1}/{max(1, (len(view.modules) + 24) // 25)})",
                         min_values=0, max_values=len(options), options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.parent_view.selected_ids.difference_update(self.page_ids)
        self.parent_view.selected_ids.update(self.values)
        if not self.parent_view.selected_ids:
            await interaction.response.send_message("At least one game must remain enabled.", ephemeral=True)
            return
        await self.cog.listings.set_enabled_games(sorted(self.parent_view.selected_ids))
        self.parent_view._render()
        names = [self.cog.bot.games.get(game_id).display_name for game_id in sorted(self.parent_view.selected_ids)]
        await interaction.response.edit_message(content="Enabled games: " + ", ".join(names), view=self.parent_view)


class ConfigureGamesView(discord.ui.View):
    def __init__(self, cog: "Trade", modules: list[dict], enabled_ids: set[str]):
        super().__init__(timeout=300)
        self.cog, self.modules = cog, modules
        self.selected_ids = set(enabled_ids)
        self.page = 0
        self._render()

    def _render(self):
        self.clear_items()
        self.add_item(ConfigureGamesSelect(self.cog, self))
        if len(self.modules) > 25:
            previous = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            next_button = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                                            disabled=(self.page + 1) * 25 >= len(self.modules))
            async def go_previous(interaction):
                self.page -= 1; self._render(); await interaction.response.edit_message(view=self)
            async def go_next(interaction):
                self.page += 1; self._render(); await interaction.response.edit_message(view=self)
            previous.callback, next_button.callback = go_previous, go_next
            self.add_item(previous); self.add_item(next_button)


class Trade(commands.GroupCog, group_name="trade", group_description="Create and manage community trade listings."):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.listings = ListingService(bot.database)
        self.offers = OfferService(bot.database)
        self.expiration_worker.start()
        self.leaderboard_worker.start()

    async def cog_load(self) -> None:
        for module in self.bot.games.all():
            await self.listings.ensure_game(module.game_id, module.display_name)
        # The original generic Pokémon entry is retained only to render existing
        # listings; new listings must choose an explicitly supported title.
        async with self.bot.database.lock:
            await self.bot.database.connection.execute("UPDATE games SET enabled = 0 WHERE game_id = 'pokemon'")
            await self.bot.database.connection.commit()
        await self.migrate_alola_collection_entries()
        await self.restore_listing_views()

    async def cog_unload(self) -> None:
        self.expiration_worker.cancel()
        self.leaderboard_worker.cancel()

    def validate_bundles(self, listing_type: str, offering: list[dict], requesting: list[dict]) -> None:
        if listing_type in {"trade", "giveaway", "open_offer"} and not offering:
            raise ValueError("Add at least one item to the offering bundle.")
        if listing_type in {"trade", "request"} and not requesting:
            raise ValueError("Add at least one item to the requested bundle.")
        if len(offering) > 25 or len(requesting) > 25:
            raise ValueError("A listing can contain up to 25 Pokémon in each bundle.")
        if listing_type in {"giveaway", "open_offer"} and requesting:
            raise ValueError("Giveaways and open offers don't need a requested bundle.")

    async def get_wishlist_match_users(self, listing: dict) -> list[int]:
        """Return opted-in users whose wishlist matches Pokémon being offered."""
        if listing.get("listing_type") not in {"trade", "giveaway", "open_offer"}:
            return []
        offered = [item["data"] for item in listing.get("items", []) if item.get("side") == "offering"]
        if not offered:
            return []
        normalized_items = []
        for item in offered:
            slug = str(item.get("species_slug") or item.get("species") or item.get("name") or "")
            slug = re.sub(r"[^a-z0-9]", "", slug.lower())
            if not slug:
                continue
            form = re.sub(r"[^a-z0-9]", "", str(item.get("form") or "").lower())
            normalized_items.append((slug, form))
        if not normalized_items:
            return []
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT w.user_id, w.game_id, w.species_slug, w.form "
                "FROM user_wishlist w LEFT JOIN user_profiles p ON p.user_id=w.user_id "
                "WHERE COALESCE(p.wishlist_notifications,1)=1 "
                "AND (w.game_id='*' OR w.game_id=?)",
                (listing["game_id"],),
            )
            wishes = await cursor.fetchall()
            cursor = await self.bot.database.connection.execute(
                "SELECT user_id FROM wishlist_notifications WHERE listing_id=?", (listing["id"],)
            )
            already_notified = {int(row["user_id"]) for row in await cursor.fetchall()}
        matched = set()
        for wish in wishes:
            wish_slug = re.sub(r"[^a-z0-9]", "", str(wish["species_slug"]).lower())
            wish_form = re.sub(r"[^a-z0-9]", "", str(wish["form"] or "").lower())
            if any(slug == wish_slug and (not wish_form or wish_form == item_form) for slug, item_form in normalized_items):
                user_id = int(wish["user_id"])
                if user_id not in already_notified:
                    matched.add(user_id)
        return sorted(matched)[:40]

    async def record_wishlist_notifications(self, listing_id: str, user_ids: list[int]) -> None:
        if not user_ids:
            return
        async with self.bot.database.lock:
            await self.bot.database.connection.executemany(
                "INSERT OR IGNORE INTO wishlist_notifications (listing_id,user_id) VALUES (?,?)",
                [(listing_id, user_id) for user_id in user_ids],
            )
            await self.bot.database.connection.commit()

    async def migrate_alola_collection_entries(self) -> None:
        """Merge legacy island progress into each game's full Alola Pokédex."""
        api = self.bot.pokemon_api
        for game_id, api_id in (
            ("pokemon-sun", 16), ("pokemon-moon", 16),
            ("pokemon-ultra-sun", 21), ("pokemon-ultra-moon", 21),
        ):
            try:
                dex = await api._cached_json(
                    f"pokedex:{api_id}", f"https://pokeapi.co/api/v2/pokedex/{api_id}/"
                )
            except Exception:
                logger.warning("Skipping Alola collection migration for %s: full Pokédex data unavailable.", game_id)
                continue
            number_by_species = {
                entry["pokemon_species"]["name"]: int(entry["entry_number"])
                for entry in dex.get("pokemon_entries", [])
            }
            async with self.bot.database.lock:
                cursor = await self.bot.database.connection.execute(
                    "SELECT id, user_id, pokemon_name, national_dex_number, status, shiny FROM pokemon_collection_dex_entries "
                    "WHERE game_id = ? AND dex_id IN ('melemele','akala','ulaula','poni')",
                    (game_id,),
                )
                rows = await cursor.fetchall()
                for row in rows:
                    slug = re.sub(r"[^a-z0-9]", "", str(row["pokemon_name"]).strip().lower())
                    full_number = next((number for species, number in number_by_species.items()
                                        if re.sub(r"[^a-z0-9]", "", species.lower()) == slug), None)
                    if full_number is None:
                        # Older records may store a display name; national dex
                        # number is retained as a safe fallback for the record.
                        full_number = int(row["national_dex_number"])
                    await self.bot.database.connection.execute(
                        "INSERT INTO pokemon_collection_dex_entries "
                        "(id,user_id,game_id,dex_id,dex_name,pokemon_name,national_dex_number,game_dex_number,status,shiny) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(user_id,game_id,dex_id,national_dex_number,status) DO UPDATE SET "
                        "game_dex_number=excluded.game_dex_number, dex_name=excluded.dex_name, shiny=MAX(shiny,excluded.shiny), "
                        "updated_at=CURRENT_TIMESTAMP",
                        (uuid.uuid4().hex, row["user_id"], game_id, "alola", "Alola Pokédex",
                         row["pokemon_name"], row["national_dex_number"], full_number, row["status"], row["shiny"]),
                    )
                    await self.bot.database.connection.execute(
                        "DELETE FROM pokemon_collection_dex_entries WHERE id=?", (row["id"],)
                    )
                await self.bot.database.connection.commit()

    async def restore_listing_views(self) -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT id, listing_type FROM listings WHERE status = 'open'"
            )
            rows = await cursor.fetchall()
        for row in rows:
            if row["listing_type"] == "giveaway":
                async with self.bot.database.lock:
                    cursor = await self.bot.database.connection.execute("SELECT owner_id FROM listings WHERE id = ?", (row["id"],))
                    owner = await cursor.fetchone()
                if owner:
                    self.bot.add_view(GiveawayView(self, row["id"], owner["owner_id"]))
            else:
                self.bot.add_view(ListingControls(self, row["id"], row["listing_type"]))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT id FROM offers WHERE status = 'pending'"
            )
            pending_offers = await cursor.fetchall()
        for row in pending_offers:
            self.bot.add_view(OfferActionView(self, row["id"]))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT t.id AS trade_id, l.owner_id, o.offeror_id FROM trades t "
                "JOIN listings l ON l.id = t.listing_id "
                "JOIN offers o ON o.id = t.accepted_offer_id "
                "WHERE t.status = 'arranging' AND l.status = 'pending'"
            )
            active_trades = await cursor.fetchall()
        for trade in active_trades:
            self.bot.add_view(AcceptedTradeView(self, trade["trade_id"], trade["owner_id"], trade["offeror_id"]))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT t.id AS trade_id, l.owner_id, o.offeror_id "
                "FROM trades t JOIN listings l ON l.id = t.listing_id "
                "JOIN offers o ON o.id = t.accepted_offer_id "
                "WHERE t.status = 'completed'"
            )
            completed_trades = await cursor.fetchall()
            for trade in completed_trades:
                participants = {int(trade["owner_id"]), int(trade["offeror_id"])}
                # A valid trade has two distinct participants. Legacy or malformed
                # rows with the same ID must not prevent the extension from loading.
                if len(participants) != 2:
                    logger.warning(
                        "Skipping feedback controls for trade %s because it does not have two distinct participants.",
                        trade["trade_id"],
                    )
                    continue
                self.bot.add_view(PublicTradeReviewView(self, trade["trade_id"], trade["owner_id"], trade["offeror_id"]))
                for reviewer_id in participants:
                    cursor = await self.bot.database.connection.execute(
                        "SELECT 1 FROM trade_feedback WHERE trade_id = ? AND from_user_id = ?",
                        (trade["trade_id"], reviewer_id),
                    )
                    if await cursor.fetchone() is None:
                        recipient_id = next(member_id for member_id in participants if member_id != reviewer_id)
                        self.bot.add_view(FeedbackView(self, trade["trade_id"], reviewer_id, recipient_id))
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT g.listing_id, g.current_winner_id, l.owner_id FROM giveaways g "
                "JOIN listings l ON l.id=g.listing_id WHERE g.status='claimed' AND g.current_winner_id IS NOT NULL"
            )
            claimed_giveaways = await cursor.fetchall()
        for giveaway in claimed_giveaways:
            self.bot.add_view(GiveawayReviewView(
                self, giveaway["listing_id"], int(giveaway["current_winner_id"]), int(giveaway["owner_id"])
            ))
            try:
                listing = await self.listings.get_listing(giveaway["listing_id"])
                if listing:
                    await self.refresh_public_listing(listing, remove_controls=True, status="completed")
            except Exception:
                logger.exception("Could not restore giveaway review button for %s", giveaway["listing_id"])

        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT DISTINCT l.id FROM listings l JOIN trades t ON t.listing_id=l.id WHERE t.status='completed'"
            )
            completed_listing_ids = [row["id"] for row in await cursor.fetchall()]
        for listing_id in completed_listing_ids:
            try:
                listing = await self.listings.get_listing(listing_id)
                if listing:
                    await self.refresh_public_listing(listing, status=listing["status"])
            except Exception:
                logger.exception("Could not restore public trade review button for %s", listing_id)
        logger.info(
            "Restored controls for %s open listing(s), %s pending offer(s), and %s accepted trade(s).",
            len(rows), len(pending_offers), len(active_trades)
        )

    async def refresh_management_thread_name(self, listing: dict, guild: discord.Guild | None) -> None:
        # Retained as a compatibility no-op for existing call sites.
        return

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
            if listing.get("listing_type") == "giveaway":
                async with self.bot.database.lock:
                    cursor = await self.bot.database.connection.execute(
                        "SELECT current_winner_id, status FROM giveaways WHERE listing_id = ?",
                        (listing["id"],),
                    )
                    giveaway = await cursor.fetchone()
                if giveaway and giveaway["status"] == "claimed" and giveaway["current_winner_id"]:
                    view = GiveawayReviewView(self, listing["id"], int(giveaway["current_winner_id"]), int(listing["owner_id"]))
                elif remove_controls:
                    view = None
                else:
                    view = GiveawayView(self, listing["id"], listing["owner_id"])
            else:
                view = None if remove_controls else ListingControls(self, listing["id"], listing.get("listing_type"))
                async with self.bot.database.lock:
                    cursor = await self.bot.database.connection.execute(
                        "SELECT t.id AS trade_id, l.owner_id, o.offeror_id FROM trades t "
                        "JOIN listings l ON l.id=t.listing_id JOIN offers o ON o.id=t.accepted_offer_id "
                        "WHERE t.listing_id=? AND t.status='completed' ORDER BY t.completed_at DESC LIMIT 1",
                        (listing["id"],),
                    )
                    completed = await cursor.fetchone()
                if completed:
                    review_view = PublicTradeReviewView(self, completed["trade_id"], completed["owner_id"], completed["offeror_id"])
                    if view is None:
                        view = review_view
                    else:
                        view.add_item(review_view.children[0])
            await message.edit(embed=listing_embed(listing, module, status=status), view=view)
        except discord.NotFound:
            logger.warning("Public listing message %s no longer exists.", listing["discord_message_id"])
        except discord.HTTPException:
            logger.exception("Could not refresh listing message %s", listing["id"])

    async def delete_listing_threads(self, listing: dict) -> None:
        """Delete any legacy management thread and all trade-coordination threads for a listing."""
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

    async def confirm_trade_from_button(
        self, interaction: discord.Interaction, trade_id: str, owner_id: int, offeror_id: int
    ) -> None:
        participants = {owner_id, offeror_id}
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT l.id, l.status, t.status AS trade_status, t.discord_thread_id "
                "FROM trades t JOIN listings l ON l.id = t.listing_id WHERE t.id = ?", (trade_id,)
            )
            active = await cursor.fetchone()
            if active is None or active["status"] != "pending" or active["trade_status"] != "arranging":
                await interaction.followup.send("This trade is no longer awaiting confirmation.", ephemeral=True)
                return
            await self.bot.database.connection.execute(
                "INSERT OR IGNORE INTO trade_confirmations (trade_id, discord_user_id) VALUES (?, ?)",
                (trade_id, interaction.user.id),
            )
            cursor = await self.bot.database.connection.execute(
                "SELECT COUNT(*) FROM trade_confirmations WHERE trade_id = ?", (trade_id,)
            )
            confirmed = int((await cursor.fetchone())[0])
            cursor = await self.bot.database.connection.execute(
                "SELECT id FROM listings WHERE id = ?", (active["id"],)
            )
            await self.bot.database.connection.commit()
        if confirmed < 2:
            other_id = next(member_id for member_id in participants if member_id != interaction.user.id)
            thread = self.bot.get_channel(active["discord_thread_id"]) if active["discord_thread_id"] else None
            if isinstance(thread, discord.Thread):
                await thread.send(f"<@{interaction.user.id}> confirmed completion. Waiting for <@{other_id}>.")
            await interaction.followup.send("Your confirmation is recorded. The trade will complete when the other trader confirms.", ephemeral=True)
            try:
                other = self.bot.get_user(other_id) or await self.bot.fetch_user(other_id)
                await other.send("The other trader confirmed your accepted trade. Open the trade coordination thread and press **Confirm / Complete Trade** to finish it.")
            except (discord.Forbidden, discord.HTTPException):
                pass
            return
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "UPDATE trades SET status = 'completed', completed_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'arranging'",
                (trade_id,),
            )
            await self.bot.database.connection.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) VALUES (?, 'listing_completed_mutual', 'listing', ?)",
                (interaction.user.id, active["id"]),
            )
            await self.bot.database.connection.commit()
        listing = await self.listings.get_listing(active["id"])
        # Build the permanent public completion summary from the final accepted
        # offer in the counteroffer chain, not from the listing's original terms.
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT o.offeror_id, o.target_id, o.trade_mode, u.username AS offeror_name, "
                "target.username AS target_name "
                "FROM trades t JOIN offers o ON o.id = t.accepted_offer_id "
                "JOIN users u ON u.discord_user_id = o.offeror_id "
                "JOIN users target ON target.discord_user_id = o.target_id WHERE t.id = ?",
                (trade_id,),
            )
            accepted = await cursor.fetchone()
            cursor = await self.bot.database.connection.execute(
                "SELECT side, item_data FROM offer_items WHERE offer_id = ("
                "SELECT accepted_offer_id FROM trades WHERE id = ?) ORDER BY side, position",
                (trade_id,),
            )
            accepted_items = [
                {"side": row["side"], "data": json.loads(row["item_data"])}
                for row in await cursor.fetchall()
            ]
        final_status = "completed"
        if accepted and listing:
            module = self.bot.games.get(listing["game_id"])
            formatted_offering = [module.format_item(x["data"]) for x in accepted_items if x["side"] == "offering"]
            formatted_requesting = [module.format_item(x["data"]) for x in accepted_items if x["side"] == "requesting"]
            owner_is_offeror = int(accepted["offeror_id"]) == int(listing["owner_id"])
            if listing.get("listing_type") == "request":
                responder_id = int(accepted["offeror_id"])
                responder_name = accepted["offeror_name"]
                # Remove every wishlist entry supplied in the final accepted offer.
                supplied_numbers = {
                    item["data"].get("dex_number")
                    for item in accepted_items if item["side"] == "offering"
                }
                async with self.bot.database.lock:
                    cursor = await self.bot.database.connection.execute(
                        "SELECT id, item_data FROM listing_items WHERE listing_id = ? AND side = 'requesting'",
                        (listing["id"],),
                    )
                    rows = await cursor.fetchall()
                    remove_ids = [
                        row["id"] for row in rows
                        if json.loads(row["item_data"]).get("dex_number") in supplied_numbers
                    ]
                    if remove_ids:
                        marks = ",".join("?" for _ in remove_ids)
                        await self.bot.database.connection.execute(
                            f"DELETE FROM listing_items WHERE id IN ({marks})", remove_ids
                        )
                    cursor = await self.bot.database.connection.execute(
                        "SELECT COUNT(*) FROM listing_items WHERE listing_id = ? AND side = 'requesting'",
                        (listing["id"],),
                    )
                    remaining = int((await cursor.fetchone())[0])
                    final_status = "open" if remaining else "completed"
                    await self.bot.database.connection.execute(
                        "UPDATE listings SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (final_status, listing["id"]),
                    )
                    await self.bot.database.connection.commit()
                listing = await self.listings.get_listing(listing["id"])
                listing["completed_trade"] = {
                    "request_listing": True,
                    "responder_id": responder_id,
                    "responder_name": responder_name,
                    "responder_items": formatted_offering,
                    "trade_mode": accepted["trade_mode"],
                }
            else:
                listing["completed_trade"] = {
                    "host_id": int(listing["owner_id"]),
                    "other_id": int(accepted["target_id"] if owner_is_offeror else accepted["offeror_id"]),
                    "host_name": listing.get("username") or "Listing owner",
                    "other_name": accepted["offeror_name"] if not owner_is_offeror else accepted["target_name"],
                    "host_gave": formatted_offering if owner_is_offeror else formatted_requesting,
                    "other_gave": formatted_requesting if owner_is_offeror else formatted_offering,
                }
                await self.bot.database.lock.acquire()
                try:
                    await self.bot.database.connection.execute(
                        "UPDATE listings SET status = 'completed', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (listing["id"],),
                    )
                    await self.bot.database.connection.commit()
                finally:
                    self.bot.database.lock.release()
            try:
                other_user = self.bot.get_user(int(listing["completed_trade"].get("other_id", listing["completed_trade"].get("responder_id", 0))))
                if other_user and not listing["completed_trade"].get("request_listing"):
                    listing["completed_trade"]["other_name"] = other_user.display_name
            except (AttributeError, TypeError, ValueError):
                pass
        await self.refresh_public_listing(
            listing, remove_controls=(final_status == "completed"), status=final_status
        )
        await interaction.followup.send("Both traders confirmed. The trade is complete. Its private threads are now being deleted.", ephemeral=True)
        await self.send_feedback_requests(trade_id, participants)
        await self.delete_listing_threads(listing)

    @app_commands.command(name="complete", description="Confirm that your accepted trade is completed.")
    @app_commands.describe(listing_id="The first 8 characters of the listing ID")
    async def complete(self, interaction: discord.Interaction, listing_id: str) -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT l.id, l.owner_id, t.id AS trade_id, o.offeror_id FROM listings l "
                "JOIN trades t ON t.listing_id = l.id JOIN offers o ON o.id = t.accepted_offer_id "
                "WHERE l.id LIKE ? AND l.status = 'pending' AND t.status = 'arranging'",
                (f"{listing_id.strip()}%",),
            )
            matches = await cursor.fetchall()
        if len(matches) != 1:
            await interaction.response.send_message("I couldn't find one active trade with that ID.", ephemeral=True)
            return
        trade = matches[0]
        participants = {trade["owner_id"], trade["offeror_id"]}
        if interaction.user.id not in participants:
            await interaction.response.send_message("Only the two members involved in this trade can confirm completion.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT OR IGNORE INTO trade_confirmations (trade_id, discord_user_id) VALUES (?, ?)",
                (trade["trade_id"], interaction.user.id),
            )
            cursor = await self.bot.database.connection.execute(
                "SELECT COUNT(*) FROM trade_confirmations WHERE trade_id = ?", (trade["trade_id"],)
            )
            confirmed = int((await cursor.fetchone())[0])
            await self.bot.database.connection.commit()
        if confirmed < 2:
            other_id = next(member_id for member_id in participants if member_id != interaction.user.id)
            await interaction.followup.send(
                f"Your completion confirmation is recorded. Waiting for <@{other_id}> to confirm.", ephemeral=True
            )
            try:
                other = self.bot.get_user(other_id) or await self.bot.fetch_user(other_id)
                await other.send(f"Your trade for listing `{listing_short_id(trade['id'])}` has been marked complete by the other trader. Use `/trade complete listing_id:{listing_short_id(trade['id'])}` to confirm.")
            except (discord.Forbidden, discord.HTTPException):
                pass
            return
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "UPDATE listings SET status = 'completed', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                (trade["id"],),
            )
            await self.bot.database.connection.execute(
                "UPDATE trades SET status = 'completed', completed_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'arranging'",
                (trade["trade_id"],),
            )
            await self.bot.database.connection.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) VALUES (?, 'listing_completed_mutual', 'listing', ?)",
                (interaction.user.id, trade["id"]),
            )
            await self.bot.database.connection.commit()
        listing = await self.listings.get_listing(trade["id"])
        await self.refresh_public_listing(listing, remove_controls=True, status="completed")
        await interaction.followup.send("Both traders confirmed. The trade is complete. Its private threads are now being deleted.", ephemeral=True)
        await self.send_feedback_requests(trade["trade_id"], {int(trade["owner_id"]), int(trade["offeror_id"])})
        await self.delete_listing_threads(listing)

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
        if listing.get("listing_type") == "request":
            embed.add_field(
                name="Exchange type",
                value="Touch trade" if offer.get("trade_mode") == "touch" else "Keep",
                inline=False,
            )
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
        is_counteroffer = bool(offer.get("parent_offer_id"))
        delivered = False

        # Initial offers are posted in the listing owner's private host thread.
        # Counteroffers remain DM-only so they go only to the intended recipient.
        if not is_counteroffer and thread is not None:
            try:
                await thread.send(
                    content=f"<@{offer['target_id']}> New offer received.",
                    embed=self.offer_embed(offer),
                    view=OfferActionView(self, offer["id"]),
                )
                delivered = True
            except discord.HTTPException:
                logger.exception("Could not post offer %s in management thread", offer["id"])
        elif not is_counteroffer:
            logger.warning(
                "Listing %s has no accessible management thread for offer %s",
                offer["listing_id"], offer["id"],
            )

        # DM as a fallback when the host thread is unavailable, and always DM
        # counteroffers.
        if is_counteroffer or not delivered:
            try:
                recipient = self.bot.get_user(offer["target_id"]) or await self.bot.fetch_user(offer["target_id"])
                notice = (
                    f"You received a counteroffer on **{listing.get('title') or 'a listing'}**."
                    if is_counteroffer
                    else f"You received an offer on **{listing.get('title') or 'your listing'}**."
                )
                await recipient.send(
                    notice, embed=self.offer_embed(offer),
                    view=OfferActionView(self, offer["id"]),
                )
                delivered = True
            except (discord.Forbidden, discord.HTTPException):
                delivered = False
                logger.warning("Could not DM offer recipient %s for offer %s", offer["target_id"], offer["id"])

        if not is_counteroffer:
            try:
                sender = self.bot.get_user(offer["offeror_id"]) or await self.bot.fetch_user(offer["offeror_id"])
                await sender.send(f"Your offer on **{listing.get('title') or 'a listing'}** was delivered to the owner.")
            except (discord.Forbidden, discord.HTTPException):
                pass
        return delivered

    async def announce_offer_status(self, offer: dict, status: str, thread_id: int | None = None) -> None:
        listing = offer.get("listing") or {}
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
                "🤝 **Accepted trade summary**",
                f"**Game version:** {listing.get('game_name', listing.get('game_id', 'Unknown game'))}",
                f"**Participants:** <@{owner_id}> (host) and <@{other_id}> (responder)",
                f"**Listing:** {listing.get('title') or 'Untitled listing'}",
                "",
                "**Host's side**",
            ]
            if listing_offered:
                details.append("Giving: " + ", ".join(listing_offered))
            if listing_requested:
                details.append("Receiving: " + ", ".join(listing_requested))
            details.append("\n**Responder's side**")
            if offer_offered:
                details.append("Giving: " + ", ".join(offer_offered))
            if offer_requested:
                details.append("Receiving: " + ", ".join(offer_requested))
            if offer.get("message"):
                details.append("**Note:** " + offer["message"][:800])
            details.append("Coordinate the in-game exchange here. The bot cannot independently verify the game trade.")
            await thread.send("\n".join(details), view=AcceptedTradeView(self, result["trade_id"], owner_id, other_id))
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
        enabled_games = [
            game for game in enabled_games
            if getattr(self.bot.games.get(game["game_id"]), "trading_enabled", False)
        ]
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

    async def get_ping_role(self, listing_type: str) -> int | None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT role_id FROM listing_ping_roles WHERE listing_type = ?", (listing_type,)
            )
            row = await cursor.fetchone()
            return int(row[0]) if row else None

    @app_commands.command(name="set-ping-role", description="Set the notification role for a listing type (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(listing_type=[
        app_commands.Choice(name="Trade", value="trade"),
        app_commands.Choice(name="Giveaway", value="giveaway"),
        app_commands.Choice(name="Open to offers", value="open_offer"),
        app_commands.Choice(name="Looking for", value="request"),
    ])
    async def set_ping_role(self, interaction: discord.Interaction, listing_type: app_commands.Choice[str], role: discord.Role) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO listing_ping_roles (listing_type, role_id) VALUES (?, ?) "
                "ON CONFLICT(listing_type) DO UPDATE SET role_id = excluded.role_id, updated_at = CURRENT_TIMESTAMP",
                (listing_type.value, role.id),
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message(f"{listing_type.name} listings will ping {role.mention}.", ephemeral=True, allowed_mentions=discord.AllowedMentions(roles=False))

    @app_commands.command(name="remove-ping-role", description="Remove the notification role for a listing type (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(listing_type=[
        app_commands.Choice(name="Trade", value="trade"),
        app_commands.Choice(name="Giveaway", value="giveaway"),
        app_commands.Choice(name="Open to offers", value="open_offer"),
        app_commands.Choice(name="Looking for", value="request"),
    ])
    async def remove_ping_role(self, interaction: discord.Interaction, listing_type: app_commands.Choice[str]) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute("DELETE FROM listing_ping_roles WHERE listing_type = ?", (listing_type.value,))
            await self.bot.database.connection.commit()
        await interaction.response.send_message(f"Removed the {listing_type.name} notification role.", ephemeral=True)

    @app_commands.command(name="set-feedback-channel", description="Set the channel where completed-trade feedback is published (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_feedback_channel(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO channel_routing_settings (setting_key, setting_value, updated_at) "
                "VALUES ('feedback_channel', ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value, updated_at = CURRENT_TIMESTAMP",
                (str(channel.id),),
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message(f"Trade feedback will be published in {channel.mention}.", ephemeral=True)

    @app_commands.command(name="remove-feedback-channel", description="Disable public feedback-channel notifications (staff only).")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove_feedback_channel(self, interaction: discord.Interaction) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "DELETE FROM channel_routing_settings WHERE setting_key = 'feedback_channel'"
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message("The feedback channel has been disabled. Feedback will still be stored.", ephemeral=True)

    @app_commands.command(name="feedback-channel", description="Show the configured feedback channel.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def feedback_channel(self, interaction: discord.Interaction) -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT setting_value FROM channel_routing_settings WHERE setting_key = 'feedback_channel'"
            )
            row = await cursor.fetchone()
        await interaction.response.send_message(
            f"Feedback channel: <#{row['setting_value']}>" if row else "No feedback channel is configured.",
            ephemeral=True,
        )

    @app_commands.command(name="report-trade", description="Report a problem with an accepted trade (staff can review).")
    @app_commands.describe(listing_id="The first 8 characters of the listing ID", reason="Briefly describe the issue", details="Optional additional context")
    async def report_trade(self, interaction: discord.Interaction, listing_id: str, reason: str, details: str = "") -> None:
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT l.id, t.id AS trade_id, l.owner_id, o.offeror_id FROM listings l "
                "JOIN trades t ON t.listing_id = l.id JOIN offers o ON o.id = t.accepted_offer_id "
                "WHERE l.id LIKE ? AND t.status IN ('arranging', 'disputed')", (f"{listing_id.strip()}%",)
            )
            matches = await cursor.fetchall()
            if len(matches) != 1 or interaction.user.id not in {matches[0]["owner_id"], matches[0]["offeror_id"]}:
                await interaction.response.send_message("I couldn't find an active trade for that ID that you're part of.", ephemeral=True)
                return
            trade = matches[0]
            report_id = uuid.uuid4().hex
            await self.bot.database.connection.execute(
                "INSERT INTO trade_reports (id, trade_id, listing_id, reporter_id, reason, details) VALUES (?, ?, ?, ?, ?, ?)",
                (report_id, trade["trade_id"], trade["id"], interaction.user.id, reason[:200], details[:1500]),
            )
            await self.bot.database.connection.execute("UPDATE trades SET status = 'disputed' WHERE id = ?", (trade["trade_id"],))
            await self.bot.database.connection.commit()
        await interaction.response.send_message(f"Your report has been recorded (#{report_id[:8]}). Staff can review it.", ephemeral=True)

    @app_commands.command(name="my-listings", description="Show your currently open listings.")
    async def my_listings(self, interaction: discord.Interaction) -> None:
        rows = await self.listings.get_open_listings_for_owner(interaction.user.id)
        if not rows:
            await interaction.response.send_message("You don't have any open listings.", ephemeral=True)
            return
        lines = [f"• `{listing_short_id(row['id'])}` **{row['title']}** ({row['game_id']} · {LISTING_TYPES[row['listing_type']]})" for row in rows]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def submit_feedback(
        self, trade_id: str, reviewer_id: int, recipient_id: int, rating: int, comment: str
    ) -> None:
        if rating < 1 or rating > 5:
            raise ValueError("Rating must be between 1 and 5 stars.")
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT t.status, l.game_id, l.owner_id, o.offeror_id "
                "FROM trades t JOIN listings l ON l.id = t.listing_id "
                "JOIN offers o ON o.id = t.accepted_offer_id WHERE t.id = ?", (trade_id,)
            )
            trade = await cursor.fetchone()
            if trade is None or trade["status"] != "completed":
                raise ValueError("Feedback is only available for completed trades.")
            participants = {int(trade["owner_id"]), int(trade["offeror_id"])}
            if reviewer_id not in participants or recipient_id not in participants or reviewer_id == recipient_id:
                raise ValueError("Only the two participants can review one another.")
            try:
                await self.bot.database.connection.execute(
                    "INSERT INTO trade_feedback (id, trade_id, from_user_id, to_user_id, rating, comment) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, trade_id, reviewer_id, recipient_id, rating, comment or None),
                )
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise ValueError("You've already left feedback for this trade.") from exc
                raise
            cursor = await self.bot.database.connection.execute(
                "SELECT display_name FROM games WHERE game_id = ?", (trade["game_id"],)
            )
            game = await cursor.fetchone()
            await self.bot.database.connection.commit()
        # Send a copy to the staff-configured feedback channel, if one is set.
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT setting_value FROM channel_routing_settings WHERE setting_key = 'feedback_channel'"
            )
            channel_row = await cursor.fetchone()
        if channel_row:
            channel = self.bot.get_channel(int(channel_row["setting_value"]))
            if channel is None:
                try:
                    channel = await self.bot.fetch_channel(int(channel_row["setting_value"]))
                except discord.HTTPException:
                    channel = None
            if isinstance(channel, discord.TextChannel):
                embed = discord.Embed(title="New trade feedback", color=discord.Color.gold())
                embed.add_field(name="Reviewer", value=f"<@{reviewer_id}>", inline=True)
                embed.add_field(name="Trader reviewed", value=f"<@{recipient_id}>", inline=True)
                embed.add_field(name="Rating", value=f"{'⭐' * rating} ({rating}/5)", inline=False)
                embed.add_field(name="Comment", value=comment or "No comment provided.", inline=False)
                embed.add_field(name="Game", value=game["display_name"] if game else "Unknown", inline=True)
                embed.add_field(name="Trade reference", value=trade_id[:8].upper(), inline=True)
                try:
                    await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    logger.exception("Could not publish feedback for trade %s", trade_id)

    async def submit_giveaway_feedback(
        self, listing_id: str, reviewer_id: int, host_id: int, rating: int, comment: str
    ) -> None:
        if not 1 <= rating <= 5:
            raise ValueError("Rating must be between 1 and 5 stars.")
        if reviewer_id == host_id:
            raise ValueError("You cannot review your own giveaway.")
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT g.status, g.current_winner_id, l.owner_id, l.game_id "
                "FROM giveaways g JOIN listings l ON l.id=g.listing_id WHERE g.listing_id=?",
                (listing_id,),
            )
            giveaway = await cursor.fetchone()
            if (giveaway is None or giveaway["status"] != "claimed"
                    or int(giveaway["current_winner_id"] or 0) != reviewer_id
                    or int(giveaway["owner_id"]) != host_id):
                raise ValueError("Only the confirmed winner of a claimed giveaway can review its host.")
            try:
                await self.bot.database.connection.execute(
                    "INSERT INTO giveaway_feedback (id, listing_id, from_user_id, to_user_id, rating, comment) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, listing_id, reviewer_id, host_id, rating, comment or None),
                )
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise ValueError("You've already reviewed this giveaway.") from exc
                raise
            await self.bot.database.connection.commit()

    async def send_feedback_requests(self, trade_id: str, participant_ids: set[int]) -> None:
        if len(participant_ids) != 2:
            logger.warning("Skipping feedback requests for trade %s: expected two distinct participants, got %s.", trade_id, len(participant_ids))
            return
        for reviewer_id in participant_ids:
            recipient_id = next(member_id for member_id in participant_ids if member_id != reviewer_id)
            try:
                user = self.bot.get_user(reviewer_id) or await self.bot.fetch_user(reviewer_id)
                await user.send(
                    "Your trade has been marked complete. You can leave one review for the other trader.",
                    view=FeedbackView(self, trade_id, reviewer_id, recipient_id),
                )
            except (discord.Forbidden, discord.HTTPException):
                logger.info("Could not DM feedback request to %s for trade %s", reviewer_id, trade_id)

    async def notify_giveaway_winner(self, listing_id: str, result: dict) -> None:
        listing = await self.listings.get_listing(listing_id)
        if not listing:
            return
        channel_id = listing.get("discord_channel_id")
        channel = self.bot.get_channel(channel_id) if channel_id else None
        if isinstance(channel, discord.TextChannel) and listing.get("discord_message_id"):
            try:
                message = await channel.fetch_message(listing["discord_message_id"])
                embed = message.embeds[0] if message.embeds else listing_embed(listing, self.bot.games.get(listing["game_id"]))
                embed.add_field(name="Giveaway winner", value=f"<@{result['winner_id']}>\nDraw #{result['draw_number']} • 48 hours to claim", inline=False)
                await message.edit(embed=embed, view=GiveawayView(self, listing_id, listing["owner_id"]))
            except discord.HTTPException:
                logger.exception("Could not publish giveaway winner for %s", listing_id)
        try:
            user = self.bot.get_user(result["winner_id"]) or await self.bot.fetch_user(result["winner_id"])
            await user.send(
                f"Congratulations! You won **{listing.get('title') or 'a giveaway'}**. "
                "You have 48 hours to claim it using the **Claim Prize** button on the giveaway post."
            )
        except (discord.Forbidden, discord.HTTPException):
            logger.warning("Could not DM giveaway winner %s", result["winner_id"])

    async def _leaderboard_settings(self):
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT * FROM leaderboard_settings WHERE guild_id = ?", (self.bot.guild_id,)
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def _leaderboard_embeds(self) -> list[discord.Embed]:
        """Build server-wide Top 10 rankings from source-of-truth records."""
        db = self.bot.database.connection
        embeds = []

        # Registered regional Pokédex completion. A dex enters the denominator
        # only after a trainer has entries in it, matching profile semantics.
        async with self.bot.database.lock:
            cursor = await db.execute(
                "SELECT user_id, game_id, dex_id, "
                "COUNT(DISTINCT CASE WHEN status='registered' THEN national_dex_number END) AS registered "
                "FROM pokemon_collection_dex_entries GROUP BY user_id, game_id, dex_id"
            )
            dex_rows = [dict(row) for row in await cursor.fetchall()]
            cursor = await db.execute("SELECT discord_user_id, username FROM users")
            names = {int(row["discord_user_id"]): row["username"] for row in await cursor.fetchall()}

        per_user = {}
        for row in dex_rows:
            module = self.bot.games.get(row["game_id"])
            if module is None:
                continue
            definitions = {item["id"]: item for item in getattr(module, "pokedexes", ())}
            definition = definitions.get(row["dex_id"])
            api_id = definition.get("api_id") if definition else (module.pokedex_ids[0] if module.pokedex_ids else None)
            if api_id is None:
                continue
            try:
                total = await self.bot.pokemon_api.pokedex_total(api_id)
            except Exception:
                logger.exception("Could not load Pokédex total for leaderboard: %s/%s", row["game_id"], row["dex_id"])
                continue
            user_id = int(row["user_id"])
            aggregate = per_user.setdefault(user_id, {"registered": 0, "total": 0, "dexes": 0})
            aggregate["registered"] += int(row["registered"] or 0)
            aggregate["total"] += int(total or 0)
            aggregate["dexes"] += 1

        dex_ranked = []
        for user_id, data in per_user.items():
            if data["registered"] < 50 or not data["total"]:
                continue
            percent = min(100.0, data["registered"] * 100.0 / data["total"])
            dex_ranked.append((percent, data["registered"], data["total"], data["dexes"], user_id))
        dex_ranked.sort(key=lambda item: (-item[0], -item[1], names.get(item[4], "").casefold()))
        embed = discord.Embed(title="📖 Pokédex Completion", colour=discord.Colour.green(),
                              description="Top 10 trainers by registered regional Pokédex completion. Self-reported progress; minimum 50 entries.")
        lines = []
        for index, (percent, registered, total, dexes, user_id) in enumerate(dex_ranked[:10], 1):
            medal = ("🥇", "🥈", "🥉")[index - 1] if index <= 3 else f"`{index}.`"
            lines.append(f"{medal} <@{user_id}> · **{percent:.1f}%** · {registered:,}/{total:,} · {dexes} Pokédex(es)")
        embed.description = (embed.description or "") + "\n\n" + ("\n".join(lines) if lines else "No qualifying trainers yet.")
        embeds.append(embed)

        async with self.bot.database.lock:
            cursor = await db.execute(
                "SELECT participant_id, COUNT(*) AS completed FROM ("
                " SELECT l.owner_id AS participant_id FROM trades t "
                " JOIN listings l ON l.id=t.listing_id WHERE t.status='completed' "
                " UNION ALL "
                " SELECT o.offeror_id AS participant_id FROM trades t "
                " JOIN offers o ON o.id=t.accepted_offer_id WHERE t.status='completed'"
                ") GROUP BY participant_id ORDER BY completed DESC, participant_id ASC LIMIT 10"
            )
            trade_rows = await cursor.fetchall()
        embed = discord.Embed(title="🔄 Most Trades Completed", colour=discord.Colour.blurple(),
                              description="Successfully completed trades. Both participants receive credit.")
        lines = []
        for index, row in enumerate(trade_rows, 1):
            medal = ("🥇", "🥈", "🥉")[index - 1] if index <= 3 else f"`{index}.`"
            lines.append(f"{medal} <@{int(row['participant_id'])}> · **{int(row['completed']):,} trades**")
        embed.description += "\n\n" + ("\n".join(lines) if lines else "No completed trades yet.")
        embeds.append(embed)

        async with self.bot.database.lock:
            cursor = await db.execute(
                "SELECT to_user_id, AVG(rating) AS average, COUNT(*) AS reviews "
                "FROM trade_feedback GROUP BY to_user_id HAVING COUNT(*) >= 5 "
                "ORDER BY average DESC, reviews DESC, to_user_id ASC LIMIT 10"
            )
            rating_rows = await cursor.fetchall()
        embed = discord.Embed(title="⭐ Highest Trader Rating", colour=discord.Colour.gold(),
                              description="Average feedback received; minimum five completed-trade reviews.")
        lines = []
        for index, row in enumerate(rating_rows, 1):
            medal = ("🥇", "🥈", "🥉")[index - 1] if index <= 3 else f"`{index}.`"
            lines.append(f"{medal} <@{int(row['to_user_id'])}> · **{float(row['average']):.2f}/5** · {int(row['reviews'])} reviews")
        embed.description += "\n\n" + ("\n".join(lines) if lines else "No qualifying trainers yet.")
        embeds.append(embed)

        stamp = discord.utils.utcnow().strftime("%Y-%m-%d %H:%M UTC")
        for item in embeds:
            item.set_footer(text=f"PokéExchange • Updated {stamp} • Refreshes every 30 minutes")
        return embeds

    async def refresh_leaderboards(self) -> None:
        settings = await self._leaderboard_settings()
        if not settings:
            return
        channel = self.bot.get_channel(int(settings["channel_id"]))
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(settings["channel_id"]))
            except discord.HTTPException:
                logger.warning("Leaderboard channel %s is unavailable.", settings["channel_id"])
                return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            logger.warning("Configured leaderboard destination is not a text channel.")
            return
        embeds = await self._leaderboard_embeds()
        keys = ("dex_message_id", "trades_message_id", "rating_message_id")
        new_ids = {}
        for key, embed in zip(keys, embeds):
            message = None
            if settings.get(key):
                try:
                    message = await channel.fetch_message(int(settings[key]))
                except discord.NotFound:
                    message = None
                except discord.HTTPException:
                    logger.exception("Could not fetch leaderboard message %s.", settings[key])
                    continue
            try:
                if message is None:
                    message = await channel.send(embed=embed)
                else:
                    await message.edit(embed=embed)
                new_ids[key] = message.id
            except discord.Forbidden:
                logger.error("Missing permission to publish leaderboard in channel %s.", channel.id)
                return
            except discord.HTTPException:
                logger.exception("Could not publish leaderboard message %s.", key)
                continue
        if new_ids:
            async with self.bot.database.lock:
                await self.bot.database.connection.execute(
                    "UPDATE leaderboard_settings SET dex_message_id=COALESCE(?, dex_message_id), "
                    "trades_message_id=COALESCE(?, trades_message_id), "
                    "rating_message_id=COALESCE(?, rating_message_id), updated_at=CURRENT_TIMESTAMP "
                    "WHERE guild_id=?",
                    (new_ids.get("dex_message_id"), new_ids.get("trades_message_id"),
                     new_ids.get("rating_message_id"), self.bot.guild_id),
                )
                await self.bot.database.connection.commit()

    @app_commands.command(name="set-leaderboard-channel", description="Configure the PokéExchange leaderboard channel.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_leaderboard_channel(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        async with self.bot.database.lock:
            await self.bot.database.connection.execute(
                "INSERT INTO leaderboard_settings (guild_id, channel_id) VALUES (?, ?) "
                "ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id, "
                "dex_message_id=NULL, trades_message_id=NULL, rating_message_id=NULL, updated_at=CURRENT_TIMESTAMP",
                (self.bot.guild_id, channel.id),
            )
            await self.bot.database.connection.commit()
        await interaction.response.send_message(
            f"Leaderboard channel set to {channel.mention}. Publishing the three leaderboards now.",
            ephemeral=True,
        )
        await self.refresh_leaderboards()

    @app_commands.command(name="update-leaderboards", description="Refresh all PokéExchange leaderboards immediately.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def update_leaderboards_command(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await self._leaderboard_settings():
            await interaction.followup.send("Configure a channel first with `/trade set-leaderboard-channel`.", ephemeral=True)
            return
        await self.refresh_leaderboards()
        await interaction.followup.send("Leaderboard refresh requested.", ephemeral=True)

    @tasks.loop(minutes=30)
    async def leaderboard_worker(self) -> None:
        try:
            await self.refresh_leaderboards()
        except Exception:
            logger.exception("Unexpected error refreshing PokéExchange leaderboards.")

    @leaderboard_worker.before_loop
    async def before_leaderboard_worker(self) -> None:
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=1)
    async def expiration_worker(self) -> None:
        expired = await self.listings.expire_due()
        for row in expired:
            listing = await self.listings.get_listing(row["id"])
            if listing:
                await self.refresh_public_listing(listing, remove_controls=True, status="expired")
        async with self.bot.database.lock:
            cursor = await self.bot.database.connection.execute(
                "SELECT listing_id FROM giveaways WHERE status = 'accepting' AND entries_close_at <= ?",
                (datetime.now(timezone.utc).isoformat(),),
            )
            due_giveaways = [row["listing_id"] for row in await cursor.fetchall()]
        for listing_id in due_giveaways:
            try:
                result = await self.listings.draw_giveaway_winner(listing_id)
                if result:
                    await self.notify_giveaway_winner(listing_id, result)
                else:
                    listing = await self.listings.get_listing(listing_id)
                    if listing:
                        await self.refresh_public_listing(listing, remove_controls=True, status="closed")
            except ValueError:
                pass
        if expired:
            logger.info("Expired %s listing(s).", len(expired))

    @expiration_worker.before_loop
    async def before_expiration_worker(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Trade(bot))
