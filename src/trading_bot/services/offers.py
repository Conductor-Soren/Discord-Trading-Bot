from __future__ import annotations

import json
import uuid
from typing import Any


class OfferService:
    """Persistent offer and counteroffer operations. Discord stays in the cog layer."""

    def __init__(self, database):
        self.database = database

    @property
    def connection(self):
        if self.database.connection is None:
            raise RuntimeError("Database is not connected.")
        return self.database.connection

    async def create_offer(
        self, *, listing_id: str, sender_id: int, sender_name: str,
        offering: list[dict[str, Any]], requesting: list[dict[str, Any]],
        message: str = "", parent_offer_id: str | None = None, trade_mode: str = "keep",
    ) -> dict[str, Any]:
        if trade_mode not in {"keep", "touch"}:
            raise ValueError("Exchange type must be Keep or Touch trade.")
        offer_id = uuid.uuid4().hex
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT owner_id, status FROM listings WHERE id = ?", (listing_id,)
                )
                listing = await cursor.fetchone()
                if listing is None or listing["status"] != "open":
                    raise ValueError("This listing is no longer accepting offers.")

                if parent_offer_id is None:
                    if sender_id == listing["owner_id"]:
                        raise ValueError("You cannot make an offer on your own listing.")
                    target_id = listing["owner_id"]
                else:
                    cursor = await self.connection.execute(
                        "SELECT * FROM offers WHERE id = ? AND listing_id = ?",
                        (parent_offer_id, listing_id),
                    )
                    parent = await cursor.fetchone()
                    if parent is None or parent["status"] != "pending":
                        raise ValueError("That offer is no longer available to counter.")
                    if parent["target_id"] != sender_id:
                        raise ValueError("Only the recipient of an offer can counter it.")
                    target_id = parent["offeror_id"]
                    trade_mode = parent["trade_mode"] if "trade_mode" in parent.keys() else trade_mode
                    await self.connection.execute(
                        "UPDATE offers SET status = 'countered', updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ? AND status = 'pending'", (parent_offer_id,)
                    )

                await self.connection.execute(
                    "INSERT INTO users (discord_user_id, username) VALUES (?, ?) "
                    "ON CONFLICT(discord_user_id) DO UPDATE SET username = excluded.username, updated_at = CURRENT_TIMESTAMP",
                    (sender_id, sender_name),
                )
                await self.connection.execute(
                    "INSERT INTO offers (id, listing_id, offeror_id, target_id, parent_offer_id, status, message, trade_mode) "
                    "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
                    (offer_id, listing_id, sender_id, target_id, parent_offer_id, message.strip(), trade_mode),
                )
                for side, items in (("offering", offering), ("requesting", requesting)):
                    for position, item in enumerate(items):
                        await self.connection.execute(
                            "INSERT INTO offer_items (id, offer_id, side, item_data, position) VALUES (?, ?, ?, ?, ?)",
                            (uuid.uuid4().hex, offer_id, side, json.dumps(item, ensure_ascii=False), position),
                        )
                await self.connection.execute(
                    "INSERT INTO audit_log (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, 'offer', ?, ?)",
                    (sender_id, "offer_created" if parent_offer_id is None else "offer_countered", offer_id,
                     json.dumps({"listing_id": listing_id, "parent_offer_id": parent_offer_id})),
                )
                await self.connection.commit()
            except Exception:
                await self.connection.rollback()
                raise
        return await self.get_offer(offer_id)

    async def get_offer(self, offer_id: str) -> dict[str, Any] | None:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT o.*, u.username AS offeror_name FROM offers o "
                "JOIN users u ON u.discord_user_id = o.offeror_id WHERE o.id = ?", (offer_id,)
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            offer = dict(row)
            cursor = await self.connection.execute(
                "SELECT side, item_data, position FROM offer_items WHERE offer_id = ? ORDER BY side, position",
                (offer_id,),
            )
            offer["items"] = [
                {"side": item["side"], "data": json.loads(item["item_data"]), "position": item["position"]}
                for item in await cursor.fetchall()
            ]
            cursor = await self.connection.execute(
                "SELECT title, owner_id, game_id, discord_thread_id, status, listing_type FROM listings WHERE id = ?",
                (offer["listing_id"],),
            )
            listing = await cursor.fetchone()
            offer["listing"] = dict(listing) if listing else None
            return offer

    async def get_pending_offers(self, listing_id: str) -> list[dict[str, Any]]:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT id FROM offers WHERE listing_id = ? AND status = 'pending' ORDER BY created_at",
                (listing_id,),
            )
            ids = [row["id"] for row in await cursor.fetchall()]
        offers = []
        for offer_id in ids:
            offer = await self.get_offer(offer_id)
            if offer:
                offers.append(offer)
        return offers

    async def respond(self, offer_id: str, actor_id: int, action: str) -> dict[str, Any] | None:
        if action not in {"accepted", "declined"}:
            raise ValueError("Unsupported offer response.")
        trade_id = uuid.uuid4().hex
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT o.*, l.status AS listing_status, l.owner_id, l.title "
                    "FROM offers o JOIN listings l ON l.id = o.listing_id WHERE o.id = ?",
                    (offer_id,),
                )
                offer = await cursor.fetchone()
                if offer is None or offer["status"] != "pending":
                    raise ValueError("This offer is no longer pending.")
                if offer["target_id"] != actor_id:
                    raise ValueError("Only the person receiving this offer can respond.")
                if action == "declined":
                    await self.connection.execute(
                        "UPDATE offers SET status = 'declined', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                        (offer_id,),
                    )
                    await self.connection.execute(
                        "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) VALUES (?, 'offer_declined', 'offer', ?)",
                        (actor_id, offer_id),
                    )
                    await self.connection.commit()
                    return None

                if offer["listing_status"] != "open":
                    raise ValueError("This listing has already been accepted or closed.")
                await self.connection.execute(
                    "UPDATE listings SET status = 'pending', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'open'",
                    (offer["listing_id"],),
                )
                await self.connection.execute(
                    "UPDATE offers SET status = 'accepted', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                    (offer_id,),
                )
                await self.connection.execute(
                    "UPDATE offers SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                    "WHERE listing_id = ? AND id != ? AND status = 'pending'",
                    (offer["listing_id"], offer_id),
                )
                await self.connection.execute(
                    "INSERT INTO trades (id, listing_id, accepted_offer_id, status) VALUES (?, ?, ?, 'arranging')",
                    (trade_id, offer["listing_id"], offer_id),
                )
                await self.connection.execute(
                    "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) VALUES (?, 'offer_accepted', 'offer', ?)",
                    (actor_id, offer_id),
                )
                await self.connection.commit()
            except Exception:
                await self.connection.rollback()
                raise
        return {"trade_id": trade_id, "listing_id": offer["listing_id"], "title": offer["title"],
                "owner_id": offer["owner_id"], "offeror_id": offer["offeror_id"],
                "target_id": offer["target_id"], "offer_id": offer_id}


    async def cancel_trade_and_reopen(self, trade_id: str, actor_id: int) -> dict[str, Any]:
        """Cancel an arranging trade and reopen its listing, unless either party confirmed."""
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT t.id AS trade_id, t.discord_thread_id, t.listing_id, t.accepted_offer_id, "
                    "l.owner_id, l.status AS listing_status, o.offeror_id "
                    "FROM trades t JOIN listings l ON l.id = t.listing_id "
                    "JOIN offers o ON o.id = t.accepted_offer_id WHERE t.id = ?", (trade_id,)
                )
                trade = await cursor.fetchone()
                if trade is None:
                    raise ValueError("That trade could not be found.")
                if actor_id != trade["owner_id"]:
                    raise ValueError("Only the listing owner can reopen the listing this way.")
                if trade["listing_status"] != "pending":
                    raise ValueError("This listing is no longer in an active accepted trade.")
                cursor = await self.connection.execute(
                    "SELECT COUNT(*) FROM trade_confirmations WHERE trade_id = ?", (trade_id,)
                )
                if int((await cursor.fetchone())[0]) > 0:
                    raise ValueError("A participant has already confirmed completion. Please ask a moderator to review this trade.")
                cursor = await self.connection.execute("SELECT status FROM trades WHERE id = ?", (trade_id,))
                status_row = await cursor.fetchone()
                if status_row is None or status_row["status"] != "arranging":
                    raise ValueError("This trade is no longer awaiting completion.")
                await self.connection.execute(
                    "UPDATE trades SET status = 'cancelled' WHERE id = ? AND status = 'arranging'", (trade_id,)
                )
                await self.connection.execute(
                    "UPDATE offers SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'accepted'",
                    (trade["accepted_offer_id"],)
                )
                await self.connection.execute(
                    "UPDATE listings SET status = 'open', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'pending'",
                    (trade["listing_id"],)
                )
                await self.connection.execute(
                    "INSERT INTO audit_log (actor_id, action, entity_type, entity_id, details) "
                    "VALUES (?, 'accepted_trade_cancelled_listing_reopened', 'trade', ?, ?)",
                    (actor_id, trade_id, trade["listing_id"])
                )
                await self.connection.commit()
                return dict(trade)
            except Exception:
                await self.connection.rollback()
                raise

    async def set_trade_thread(self, trade_id: str, thread_id: int) -> None:
        async with self.database.lock:
            await self.connection.execute("UPDATE trades SET discord_thread_id = ? WHERE id = ?", (thread_id, trade_id))
            await self.connection.commit()
