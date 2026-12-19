from trading_bot.games.base import GameModule


class GameRegistry:
    def __init__(self) -> None:
        self._modules: dict[str, GameModule] = {}

    def register(self, module: GameModule) -> None:
        if module.game_id in self._modules:
            raise ValueError(f"Game module already registered: {module.game_id}")
        self._modules[module.game_id] = module

    def get(self, game_id: str) -> GameModule:
        try:
            return self._modules[game_id]
        except KeyError as exc:
            raise KeyError(f"Unknown game module: {game_id}") from exc

    def all(self) -> list[GameModule]:
        return list(self._modules.values())
