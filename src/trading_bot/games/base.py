from abc import ABC, abstractmethod
from typing import Any


class GameModule(ABC):
    game_id: str
    display_name: str

    @abstractmethod
    def get_listing_fields(self) -> list[dict[str, Any]]:
        """Return the game-specific fields used by listing forms."""

    @abstractmethod
    def validate_item(self, item_data: dict[str, Any]) -> None:
        """Raise ValueError when the supplied item data is invalid."""

    @abstractmethod
    def format_item(self, item_data: dict[str, Any]) -> str:
        """Return a human-readable representation of an item."""

    @abstractmethod
    def get_search_fields(self) -> list[str]:
        """Return item-data keys that should be searchable."""
