from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any


class ListingService:
    """Database operations for listings. Discord is deliberately kept out of this layer."""

    def __init__(self, database):
        self.database = database

    @property
    def connection(self):
        if self.database.connection is None:
            raise RuntimeError("Database is not connected.")
        return self.database.connection

    async def ensure_game(self, game_id: str, display_name: str) -> None:
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO games (game_id, display_name) VALUES (?, ?) "
                "ON CONFLICT(game_id) DO UPDATE SET display_name = excluded.display_name",
                (game_id, display_name),
            )
            await self.connection.commit()

    async def get_enabled_games(self) -> list[dict[str, Any]]:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT game_id, display_name FROM games WHERE enabled = 1 ORDER BY display_name COLLATE NOCASE"
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def set_enabled_games(self, game_ids: list[str]) -> None:
        if not game_ids:
            raise ValueError("At least one game must remain enabled.")
        async with self.database.lock:
            cursor = await self.connection.execute("SELECT game_id FROM games")
            registered = {row[0] for row in await cursor.fetchall()}
            unknown = set(game_ids) - registered
            if unknown:
                raise ValueError(f"Unregistered game(s): {', '.join(sorted(unknown))}")
            await self.connection.execute("UPDATE games SET enabled = 0")
            placeholders = ",".join("?" for _ in game_ids)
            await self.connection.execute(
                f"UPDATE games SET enabled = 1 WHERE game_id IN ({placeholders})",
                tuple(game_ids),
            )
            await self.connection.commit()

    async def set_game_channel(self, game_id: str, display_name: str, channel_type: str, channel_id: int) -> None:
        columns = {
            "trades": "trade_channel_id",
            "giveaways": "giveaway_channel_id",
            "requests": "request_channel_id",
        }
        column = columns.get(channel_type)
        if column is None:
            raise ValueError("Unsupported channel type.")
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO games (game_id, display_name) VALUES (?, ?) "
                "ON CONFLICT(game_id) DO UPDATE SET display_name = excluded.display_name",
                (game_id, display_name),
            )
            await self.connection.execute(
                f"UPDATE games SET {column} = ? WHERE game_id = ?",
                (channel_id, game_id),
            )
            await self.connection.commit()

    async def set_channel_mode(self, mode: str) -> None:
        if mode not in {"shared", "separate"}:
            raise ValueError("Channel mode must be 'shared' or 'separate'.")
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO channel_routing_settings (setting_key, setting_value, updated_at) "
                "VALUES ('mode', ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value, "
                "updated_at = CURRENT_TIMESTAMP",
                (mode,),
            )
            await self.connection.commit()

    async def get_channel_mode(self) -> str:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT setting_value FROM channel_routing_settings WHERE setting_key = 'mode'"
            )
            row = await cursor.fetchone()
            return str(row[0]) if row else "separate"

    async def set_shared_channel(self, channel_type: str, channel_id: int) -> None:
        keys = {"trades": "shared_trades", "giveaways": "shared_giveaways", "requests": "shared_requests"}
        key = keys.get(channel_type)
        if key is None:
            raise ValueError("Unsupported channel type.")
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO channel_routing_settings (setting_key, setting_value, updated_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value, "
                "updated_at = CURRENT_TIMESTAMP",
                (key, str(channel_id)),
            )
            await self.connection.commit()

    async def get_game_channel(self, game_id: str, listing_type: str) -> int | None:
        column = {
            "trade": "trade_channel_id",
            "open_offer": "trade_channel_id",
            "giveaway": "giveaway_channel_id",
            "request": "request_channel_id",
        }[listing_type]
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT setting_value FROM channel_routing_settings WHERE setting_key = 'mode'"
            )
            mode_row = await cursor.fetchone()
            mode = str(mode_row[0]) if mode_row else "separate"
            if mode == "shared":
                shared_key = {
                    "trade": "shared_trades", "open_offer": "shared_trades",
                    "giveaway": "shared_giveaways", "request": "shared_requests",
                }[listing_type]
                cursor = await self.connection.execute(
                    "SELECT setting_value FROM channel_routing_settings WHERE setting_key = ?",
                    (shared_key,),
                )
                row = await cursor.fetchone()
                return int(row[0]) if row and row[0] else None
            cursor = await self.connection.execute(
                f"SELECT {column} FROM games WHERE game_id = ?", (game_id,)
            )
            row = await cursor.fetchone()
            return int(row[0]) if row and row[0] is not None else None

    async def create_listing(
        self,
        *,
        listing_id: str,
        game_id: str,
        owner_id: int,
        username: str,
        listing_type: str,
        title: str,
        description: str,
        offering: list[dict[str, Any]],
        requesting: list[dict[str, Any]],
        dex_id: str | None = None,
        expires_at: datetime,
    ) -> None:
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO users (discord_user_id, username) VALUES (?, ?) "
                "ON CONFLICT(discord_user_id) DO UPDATE SET username = excluded.username, "
                "updated_at = CURRENT_TIMESTAMP",
                (owner_id, username),
            )
            await self.connection.execute(
                """INSERT INTO listings
                (id, game_id, owner_id, listing_type, status, title, description, dex_id, expires_at)
                VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?)""",
                (listing_id, game_id, owner_id, listing_type, title, description, dex_id,
                 expires_at.astimezone(timezone.utc).isoformat()),
            )
            for side, items in (("offering", offering), ("requesting", requesting)):
                for position, item in enumerate(items):
                    await self.connection.execute(
                        "INSERT INTO listing_items (id, listing_id, side, item_data, position) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (uuid.uuid4().hex, listing_id, side,
                         json.dumps(item, ensure_ascii=False), position),
                    )
            await self.connection.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, entity_id, details) "
                "VALUES (?, 'listing_created', 'listing', ?, ?)",
                (owner_id, listing_id, json.dumps({"type": listing_type, "game": game_id})),
            )
            await self.connection.commit()

    async def get_listing(self, listing_id: str) -> dict[str, Any] | None:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT l.*, u.username, g.display_name AS game_name "
                "FROM listings l JOIN users u ON u.discord_user_id = l.owner_id "
                "JOIN games g ON g.game_id = l.game_id WHERE l.id = ?",
                (listing_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            listing = dict(row)
            item_cursor = await self.connection.execute(
                "SELECT id, side, item_data, position, fulfilled FROM listing_items "
                "WHERE listing_id = ? ORDER BY side, position",
                (listing_id,),
            )
            listing["items"] = [
                {"id": item["id"], "side": item["side"], "data": json.loads(item["item_data"]), "position": item["position"], "fulfilled": bool(item["fulfilled"])}
                for item in await item_cursor.fetchall()
            ]
            return listing

    async def set_wishlist_fulfilled(self, listing_id: str, item_ids: list[str]) -> None:
        async with self.database.lock:
            await self.connection.execute(
                "UPDATE listing_items SET fulfilled = 0 WHERE listing_id = ? AND side = 'requesting'", (listing_id,)
            )
            if item_ids:
                placeholders = ",".join("?" for _ in item_ids)
                await self.connection.execute(
                    f"UPDATE listing_items SET fulfilled = 1 WHERE listing_id = ? AND side = 'requesting' AND id IN ({placeholders})",
                    (listing_id, *item_ids),
                )
            await self.connection.commit()

    async def set_discord_references(self, listing_id: str, channel_id: int, message_id: int, thread_id: int | None) -> None:
        async with self.database.lock:
            await self.connection.execute(
                "UPDATE listings SET discord_channel_id = ?, discord_message_id = ?, discord_thread_id = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (channel_id, message_id, thread_id, listing_id),
            )
            await self.connection.commit()

    async def update_listing(
        self, listing_id: str, *, title: str, description: str,
        offering: list[dict[str, Any]], requesting: list[dict[str, Any]],
        expires_at: datetime,
    ) -> None:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "UPDATE listings SET title = ?, description = ?, expires_at = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'open'",
                (title, description, expires_at.astimezone(timezone.utc).isoformat(), listing_id),
            )
            if cursor.rowcount == 0:
                await self.connection.rollback()
                raise ValueError("This listing is no longer open and cannot be edited.")
            # Editing a listing changes the terms; pending offers must not remain
            # actionable against details that no longer match the public listing.
            await self.connection.execute(
                "UPDATE offers SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                "WHERE listing_id = ? AND status = 'pending'", (listing_id,)
            )
            await self.connection.execute("DELETE FROM listing_items WHERE listing_id = ?", (listing_id,))
            for side, items in (("offering", offering), ("requesting", requesting)):
                for position, item in enumerate(items):
                    await self.connection.execute(
                        "INSERT INTO listing_items (id, listing_id, side, item_data, position) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (uuid.uuid4().hex, listing_id, side, json.dumps(item, ensure_ascii=False), position),
                    )
            await self.connection.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) "
                "SELECT owner_id, 'listing_edited', 'listing', id FROM listings WHERE id = ?",
                (listing_id,),
            )
            await self.connection.commit()

    async def close_listing(self, listing_id: str, actor_id: int, status: str = "closed") -> bool:
        if status not in {"closed", "expired"}:
            raise ValueError("Invalid closing status.")
        async with self.database.lock:
            cursor = await self.connection.execute(
                "UPDATE listings SET status = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status = 'open'",
                (status, listing_id),
            )
            changed = cursor.rowcount > 0
            if changed:
                await self.connection.execute(
                    "UPDATE offers SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                    "WHERE listing_id = ? AND status = 'pending'", (listing_id,)
                )
                await self.connection.execute(
                    "INSERT INTO audit_log (actor_id, action, entity_type, entity_id) "
                    "VALUES (?, ?, 'listing', ?)",
                    (actor_id, f"listing_{status}", listing_id),
                )
            await self.connection.commit()
            return changed

    async def expire_due(self) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc).isoformat()
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT l.id, l.game_id, l.listing_type, l.discord_channel_id AS channel_id, l.discord_message_id "
                "FROM listings l JOIN games g ON g.game_id = l.game_id "
                "WHERE l.status = 'open' AND l.expires_at <= ?",
                (now,),
            )
            rows = [dict(row) for row in await cursor.fetchall()]
            if rows:
                ids = [row["id"] for row in rows]
                placeholders = ",".join("?" for _ in ids)
                await self.connection.execute(
                    f"UPDATE listings SET status = 'expired', updated_at = CURRENT_TIMESTAMP "
                    f"WHERE id IN ({placeholders}) AND status = 'open'", ids,
                )
                for row in rows:
                    await self.connection.execute(
                        "UPDATE offers SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                        "WHERE listing_id = ? AND status = 'pending'", (row["id"],)
                    )
                    await self.connection.execute(
                        "INSERT INTO audit_log (action, entity_type, entity_id) "
                        "VALUES ('listing_expired', 'listing', ?)", (row["id"],)
                    )
                await self.connection.commit()
            return rows

    async def get_open_listings_for_owner(
        self, owner_id: int, limit: int = 25, offset: int = 0
    ) -> list[dict[str, Any]]:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT id, game_id, listing_type, title, created_at FROM listings "
                "WHERE owner_id = ? AND status = 'open' ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (owner_id, limit, offset),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def count_open_listings_for_owner(self, owner_id: int) -> int:
        async with self.database.lock:
            cursor = await self.connection.execute(
                "SELECT COUNT(*) FROM listings WHERE owner_id = ? AND status = 'open'", (owner_id,)
            )
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def create_giveaway(self, listing_id: str, entries_close_at: datetime) -> None:
        async with self.database.lock:
            await self.connection.execute(
                "INSERT INTO giveaways (listing_id, entries_close_at, status) VALUES (?, ?, 'accepting')",
                (listing_id, entries_close_at.astimezone(timezone.utc).isoformat()),
            )
            await self.connection.commit()

    async def enter_giveaway(self, listing_id: str, user_id: int, username: str) -> tuple[bool, int]:
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT g.status, g.entries_close_at, l.owner_id FROM giveaways g "
                    "JOIN listings l ON l.id = g.listing_id WHERE g.listing_id = ?", (listing_id,)
                )
                giveaway = await cursor.fetchone()
                if giveaway is None or giveaway["status"] != "accepting":
                    raise ValueError("This giveaway is no longer accepting entries.")
                if datetime.fromisoformat(giveaway["entries_close_at"]) <= datetime.now(timezone.utc):
                    raise ValueError("The entry period has ended.")
                if int(giveaway["owner_id"]) == user_id:
                    raise ValueError("The host cannot enter their own giveaway.")
                await self.connection.execute(
                    "INSERT INTO users (discord_user_id, username) VALUES (?, ?) "
                    "ON CONFLICT(discord_user_id) DO UPDATE SET username=excluded.username",
                    (user_id, username),
                )
                cursor = await self.connection.execute(
                    "INSERT OR IGNORE INTO giveaway_entries (listing_id, user_id) VALUES (?, ?)",
                    (listing_id, user_id),
                )
                inserted = cursor.rowcount > 0
                cursor = await self.connection.execute(
                    "SELECT COUNT(*) FROM giveaway_entries WHERE listing_id = ? AND excluded = 0",
                    (listing_id,),
                )
                count = int((await cursor.fetchone())[0])
                await self.connection.commit()
                return inserted, count
            except Exception:
                await self.connection.rollback()
                raise

    async def draw_giveaway_winner(self, listing_id: str, redraw: bool = False) -> dict | None:
        import secrets
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT status, entries_close_at, current_winner_id FROM giveaways WHERE listing_id = ?",
                    (listing_id,),
                )
                giveaway = await cursor.fetchone()
                if giveaway is None or giveaway["status"] == "claimed" or giveaway["status"] == "closed":
                    raise ValueError("This giveaway is no longer active.")
                now = datetime.now(timezone.utc)
                if not redraw and datetime.fromisoformat(giveaway["entries_close_at"]) > now:
                    raise ValueError("The entry period has not ended yet.")
                if redraw and giveaway["status"] != "awaiting_claim":
                    raise ValueError("There is no winner awaiting a redraw.")
                if redraw and giveaway["current_winner_id"] is not None:
                    await self.connection.execute(
                        "UPDATE giveaway_entries SET excluded = 1 WHERE listing_id = ? AND user_id = ?",
                        (listing_id, giveaway["current_winner_id"]),
                    )
                    await self.connection.execute(
                        "UPDATE giveaway_draws SET outcome = 'redrawn' WHERE listing_id = ? AND winner_id = ? AND outcome = 'pending'",
                        (listing_id, giveaway["current_winner_id"]),
                    )
                cursor = await self.connection.execute(
                    "SELECT user_id FROM giveaway_entries WHERE listing_id = ? AND excluded = 0 ORDER BY user_id",
                    (listing_id,),
                )
                candidates = [int(row[0]) for row in await cursor.fetchall()]
                if not candidates:
                    await self.connection.execute(
                        "UPDATE giveaways SET status = 'closed', current_winner_id = NULL WHERE listing_id = ?",
                        (listing_id,),
                    )
                    await self.connection.commit()
                    return None
                winner_id = secrets.choice(candidates)
                cursor = await self.connection.execute(
                    "SELECT COALESCE(MAX(draw_number), 0) + 1 FROM giveaway_draws WHERE listing_id = ?",
                    (listing_id,),
                )
                draw_number = int((await cursor.fetchone())[0])
                deadline = now + timedelta(hours=48)
                await self.connection.execute(
                    "INSERT INTO giveaway_draws (listing_id, winner_id, draw_number) VALUES (?, ?, ?)",
                    (listing_id, winner_id, draw_number),
                )
                await self.connection.execute(
                    "UPDATE giveaways SET status = 'awaiting_claim', current_winner_id = ?, winner_deadline = ? WHERE listing_id = ?",
                    (winner_id, deadline.isoformat(), listing_id),
                )
                await self.connection.commit()
                return {"winner_id": winner_id, "draw_number": draw_number, "deadline": deadline}
            except Exception:
                await self.connection.rollback()
                raise

    async def claim_giveaway(self, listing_id: str, user_id: int) -> bool:
        async with self.database.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.connection.execute(
                    "SELECT current_winner_id, winner_deadline, status FROM giveaways WHERE listing_id = ?",
                    (listing_id,),
                )
                row = await cursor.fetchone()
                if row is None or row["status"] != "awaiting_claim" or int(row["current_winner_id"] or 0) != user_id:
                    raise ValueError("Only the currently selected winner can claim this giveaway.")
                if datetime.fromisoformat(row["winner_deadline"]) < datetime.now(timezone.utc):
                    raise ValueError("The winner response window has expired. Ask the host to redraw.")
                await self.connection.execute(
                    "UPDATE giveaways SET status = 'claimed' WHERE listing_id = ?", (listing_id,)
                )
                await self.connection.execute(
                    "UPDATE giveaway_draws SET outcome = 'claimed' WHERE listing_id = ? AND winner_id = ? AND outcome = 'pending'",
                    (listing_id, user_id),
                )
                await self.connection.execute(
                    "UPDATE listings SET status = 'completed', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (listing_id,),
                )
                await self.connection.commit()
                return True
            except Exception:
                await self.connection.rollback()
                raise
