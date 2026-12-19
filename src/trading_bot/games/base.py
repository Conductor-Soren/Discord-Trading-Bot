from abc import ABC, abstractmethod
from typing import Any


class GameModule(ABC):
    game_id: str
    display_name: str

    def get_embed_color(self, game_id: str | None = None) -> int:
        """Return the Discord embed accent color for this game/version.

        Subclasses may override this to provide per-version colors. The default
        is Discord blurple, represented as an RGB integer.
        """
        return 0x5865F2

    @abstractmethod
    def get_listing_fields(self) -> list[dict[str, Any]]:
        """Return the game-specific fields used by listing forms."""

    def serialize_item_line(self, item_data: dict[str, Any]) -> str:
        """Convert an item back to the editable one-line bundle format."""
        name = str(item_data.get("name", "Item"))
        notes = item_data.get("notes")
        return f"{name} | {notes}" if notes else name

    def parse_item_line(self, line: str) -> dict[str, Any]:
        """Convert one user-entered bundle line into a game item."""
        name, separator, notes = line.partition("|")
        item = {"name": name.strip()}
        if separator and notes.strip():
            item["notes"] = notes.strip()
        return item

    @abstractmethod
    def validate_item(self, item_data: dict[str, Any]) -> None:
        """Raise ValueError when the supplied item data is invalid."""

    @abstractmethod
    def format_item(self, item_data: dict[str, Any]) -> str:
        """Return a human-readable representation of an item."""

    @abstractmethod
    def get_search_fields(self) -> list[str]:
        """Return item-data keys that should be searchable."""
