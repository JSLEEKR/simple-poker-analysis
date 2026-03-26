"""Bot abstraction layer and interface contracts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.engine.game_state import GameState

from backend.core.engine.actions import Action, ActionType


class BotDifficulty(str, Enum):
    """Bot difficulty levels."""

    RANDOM = "random"
    TIGHT = "tight"
    AGGRESSIVE = "aggressive"
    MCTS = "mcts"
    CFR = "cfr"
    CFR2 = "cfr2"
    PASSIVE = "passive"
    OVERPLAY = "overplay"
    LAG = "lag"
    NIT = "nit"
    STATION = "station"
    MANIAC = "maniac"
    PROBOT = "probot"


@dataclass
class BotConfig:
    """Configuration for a bot instance."""

    difficulty: BotDifficulty
    think_delay_sec: float = 1.0
    is_enabled: bool = True
    is_implemented: bool = False
    custom_params: dict[str, Any] = field(default_factory=dict)


@dataclass
class BotInfo:
    """Public information about a bot for UI display."""

    difficulty: BotDifficulty
    display_name: str
    description: str
    config: BotConfig


@dataclass
class BotAction:
    """Result of a bot decision."""

    action: Action
    reasoning: str = ""


class BaseBot(ABC):
    """Abstract base class for all poker bots."""

    def __init__(self, config: BotConfig, seat: int, name: str) -> None:
        self.config = config
        self.seat = seat
        self.name = name

    @property
    def think_delay(self) -> float:
        """Base delay in seconds. GameManager divides by speed_multiplier."""
        return self.config.think_delay_sec

    @abstractmethod
    def decide_action(self, state: "GameState") -> BotAction:
        """Given game state, return the bot chosen action (sync, no delay)."""
        ...

    def get_valid_actions(self, state: "GameState") -> list[ActionType]:
        """Return list of valid action types for this bot seat."""
        from backend.core.engine.game_state import GameEngine
        engine = GameEngine()
        return engine.get_valid_actions(state, self.seat)

    def get_info(self) -> BotInfo:
        """Return public bot information for UI display."""
        return BotInfo(
            difficulty=self.config.difficulty,
            display_name=self._display_name(),
            description=self._description(),
            config=self.config,
        )

    @abstractmethod
    def _display_name(self) -> str: ...

    @abstractmethod
    def _description(self) -> str: ...


def create_bot(
    difficulty: BotDifficulty,
    config: BotConfig,
    seat: int,
    name: str,
) -> BaseBot:
    """Factory function to create a bot instance."""
    from backend.core.bots.random_bot import RandomBot
    from backend.core.bots.tight_bot import TightBot
    from backend.core.bots.aggressive_bot import AggressiveBot
    from backend.core.bots.mcts_bot import MCTSBot
    from backend.core.bots.cfr_bot import CFRBot
    from backend.core.bots.cfr2_bot import CFR2Bot
    from backend.core.bots.passive_bot import PassiveBot
    from backend.core.bots.overplay_bot import OverplayBot
    from backend.core.bots.lag_bot import LAGBot
    from backend.core.bots.nit_bot import NitBot
    from backend.core.bots.station_bot import StationBot
    from backend.core.bots.maniac_bot import ManiacBot
    from backend.core.bots.pro_bot import ProBot

    mapping: dict[BotDifficulty, type[BaseBot]] = {
        BotDifficulty.RANDOM: RandomBot,
        BotDifficulty.TIGHT: TightBot,
        BotDifficulty.AGGRESSIVE: AggressiveBot,
        BotDifficulty.MCTS: MCTSBot,
        BotDifficulty.CFR: CFRBot,
        BotDifficulty.CFR2: CFR2Bot,
        BotDifficulty.PASSIVE: PassiveBot,
        BotDifficulty.OVERPLAY: OverplayBot,
        BotDifficulty.LAG: LAGBot,
        BotDifficulty.NIT: NitBot,
        BotDifficulty.STATION: StationBot,
        BotDifficulty.MANIAC: ManiacBot,
        BotDifficulty.PROBOT: ProBot,
    }
    cls = mapping.get(difficulty)
    if cls is None:
        raise ValueError(f"Unknown bot difficulty: {difficulty}")
    return cls(config=config, seat=seat, name=name)
