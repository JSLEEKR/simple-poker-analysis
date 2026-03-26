"""Centralized bot & simulation configuration.

**Single source of truth** for:
- Bot roster (name → bot_type mapping)
- Bot type defaults (think delay, enabled, implemented)
- Valid bot types, default bot type
- Default blind levels (standard & re-entry)
- Default prize payouts
- Simulation defaults (starting chips, blind-up interval, buy-in)

All other modules import from here. To tweak a setting, change it here only.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Bot Roster — 20 named bots with their assigned bot type
# ---------------------------------------------------------------------------

BOT_ROSTER: list[dict] = [
    # Original 20
    {"name": "Daniel",    "bot_type": "cfr2", "enabled": True},
    {"name": "Phil",      "bot_type": "cfr2", "enabled": True},
    {"name": "Vanessa",   "bot_type": "cfr2", "enabled": True},
    {"name": "Doyle",     "bot_type": "cfr2", "enabled": True},
    {"name": "Stu",       "bot_type": "cfr2", "enabled": True},
    {"name": "Johnny",    "bot_type": "cfr2", "enabled": True},
    {"name": "Scotty",    "bot_type": "cfr2", "enabled": True},
    {"name": "Patrik",    "bot_type": "cfr2", "enabled": True},
    {"name": "Gus",       "bot_type": "cfr2", "enabled": True},
    {"name": "Tom",       "bot_type": "cfr2", "enabled": True},
    {"name": "Erik",      "bot_type": "cfr2", "enabled": True},
    {"name": "Antonio",   "bot_type": "cfr2", "enabled": True},
    {"name": "Jennifer",  "bot_type": "cfr2", "enabled": True},
    {"name": "Maria",     "bot_type": "cfr2", "enabled": True},
    {"name": "Chris",     "bot_type": "cfr2", "enabled": True},
    {"name": "Fedor",     "bot_type": "cfr2", "enabled": True},
    {"name": "Bryn",      "bot_type": "cfr2", "enabled": True},
    {"name": "Justin",    "bot_type": "cfr2", "enabled": True},
    {"name": "Jason",     "bot_type": "cfr2", "enabled": True},
    {"name": "Viktor",    "bot_type": "cfr2", "enabled": True},
    # Expansion: 20 more
    {"name": "Ivey",      "bot_type": "cfr2", "enabled": True},
    {"name": "Hellmuth",  "bot_type": "cfr2", "enabled": True},
    {"name": "Negreanu",  "bot_type": "cfr2", "enabled": True},
    {"name": "Brunson",   "bot_type": "cfr2", "enabled": True},
    {"name": "Esfandiari","bot_type": "cfr2", "enabled": True},
    {"name": "Moneymaker","bot_type": "cfr2", "enabled": True},
    {"name": "Dwan",      "bot_type": "cfr2", "enabled": True},
    {"name": "Galfond",   "bot_type": "cfr2", "enabled": True},
    {"name": "Seiver",    "bot_type": "cfr2", "enabled": True},
    {"name": "Polk",      "bot_type": "cfr2", "enabled": True},
    {"name": "Lim",       "bot_type": "cfr2", "enabled": True},
    {"name": "Foxen",     "bot_type": "cfr2", "enabled": True},
    {"name": "Peters",    "bot_type": "cfr2", "enabled": True},
    {"name": "Chidwick",  "bot_type": "cfr2", "enabled": True},
    {"name": "Bonomo",    "bot_type": "cfr2", "enabled": True},
    {"name": "Burns",     "bot_type": "cfr2", "enabled": True},
    {"name": "Imsirovic", "bot_type": "cfr2", "enabled": True},
    {"name": "Lam",       "bot_type": "cfr2", "enabled": True},
    {"name": "Kenney",    "bot_type": "cfr2", "enabled": True},
    {"name": "Tsoukernik","bot_type": "cfr2", "enabled": True},
]


def get_bot_names() -> list[str]:
    """Return the ordered list of all bot names."""
    return [b["name"] for b in BOT_ROSTER]


def get_enabled_bots() -> list[dict]:
    """Return only enabled bots from the roster."""
    return [b for b in BOT_ROSTER if b.get("enabled", True)]


def update_bot_roster_entry(name: str, bot_type: str | None = None, enabled: bool | None = None) -> dict | None:
    """Update a named bot's settings. Returns updated entry or None."""
    for b in BOT_ROSTER:
        if b["name"] == name:
            if bot_type is not None:
                b["bot_type"] = bot_type
            if enabled is not None:
                b["enabled"] = enabled
            return b
    return None


def get_bot_type(name: str) -> str:
    """Return the bot_type for *name*, falling back to ``DEFAULT_BOT_TYPE``."""
    for b in BOT_ROSTER:
        if b["name"] == name:
            return b["bot_type"]
    return DEFAULT_BOT_TYPE


# ---------------------------------------------------------------------------
# Bot type catalogue
# ---------------------------------------------------------------------------

VALID_BOT_TYPES: set[str] = {
    "random", "tight", "aggressive", "mcts", "cfr", "cfr2",
    "passive", "overplay", "lag", "nit", "station", "maniac",
    "probot",
}

DEFAULT_BOT_TYPE: str = "cfr2"

# Per-type defaults used by admin panel and tournament bot creation
BOT_TYPE_DEFAULTS: dict[str, dict] = {
    "random": {
        "display_name": "Random Bot (Lv1)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 1.0,
        "config": {},
    },
    "tight": {
        "display_name": "Tight Bot (Lv2)",
        "is_implemented": False,
        "is_enabled": False,
        "think_delay_sec": 1.5,
        "config": {},
    },
    "aggressive": {
        "display_name": "Aggressive Bot (Lv3)",
        "is_implemented": False,
        "is_enabled": False,
        "think_delay_sec": 2.0,
        "config": {},
    },
    "mcts": {
        "display_name": "MCTS Bot (Lv4)",
        "is_implemented": False,
        "is_enabled": False,
        "think_delay_sec": 3.0,
        "config": {"simulations": 1000},
    },
    "cfr": {
        "display_name": "CFR Bot (Lv5)",
        "is_implemented": False,
        "is_enabled": False,
        "think_delay_sec": 3.0,
        "config": {"iterations": 5000},
    },
    "cfr2": {
        "display_name": "CFR2 Bot (Lv6)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 1.0,
        "config": {},
    },
    "passive": {
        "display_name": "Rock (Passive)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "overplay": {
        "display_name": "Whale (Overplay)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "lag": {
        "display_name": "Shark (LAG)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "nit": {
        "display_name": "Turtle (Nit)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "station": {
        "display_name": "Fish (Station)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "maniac": {
        "display_name": "Bomb (Maniac)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
    "probot": {
        "display_name": "Fox (Pro)",
        "is_implemented": True,
        "is_enabled": True,
        "think_delay_sec": 0.5,
        "config": {},
    },
}


def get_think_delay(bot_type: str) -> float:
    """Return the default think delay for a bot type."""
    defaults = BOT_TYPE_DEFAULTS.get(bot_type, {})
    return defaults.get("think_delay_sec", 1.0)


# ---------------------------------------------------------------------------
# Blind levels
# ---------------------------------------------------------------------------

DEFAULT_BLIND_LEVELS: list[dict] = [
    {"level": 1,  "sb": 100,   "bb": 100,   "ante": 0},
    {"level": 2,  "sb": 100,   "bb": 100,   "ante": 100},
    {"level": 3,  "sb": 100,   "bb": 200,   "ante": 200},
    {"level": 4,  "sb": 150,   "bb": 300,   "ante": 300},
    {"level": 5,  "sb": 200,   "bb": 400,   "ante": 400},
    {"level": 6,  "sb": 300,   "bb": 600,   "ante": 600},
    {"level": 7,  "sb": 400,   "bb": 800,   "ante": 800},
    {"level": 8,  "sb": 500,   "bb": 1000,  "ante": 1000},
    {"level": 9,  "sb": 600,   "bb": 1200,  "ante": 1200},
    {"level": 10, "sb": 800,   "bb": 1600,  "ante": 1600},
    {"level": 11, "sb": 1000,  "bb": 2000,  "ante": 2000},
    {"level": 12, "sb": 1500,  "bb": 3000,  "ante": 3000},
    {"level": 13, "sb": 2000,  "bb": 4000,  "ante": 4000},
    {"level": 14, "sb": 3000,  "bb": 6000,  "ante": 6000},
    {"level": 15, "sb": 4000,  "bb": 8000,  "ante": 8000},
    {"level": 16, "sb": 5000,  "bb": 10000, "ante": 10000},
    {"level": 17, "sb": 6000,  "bb": 12000, "ante": 12000},
    {"level": 18, "sb": 8000,  "bb": 16000, "ante": 16000},
    {"level": 19, "sb": 10000, "bb": 20000, "ante": 20000},
    {"level": 20, "sb": 15000, "bb": 30000, "ante": 30000},
    {"level": 21, "sb": 20000, "bb": 40000, "ante": 40000},
    {"level": 22, "sb": 30000, "bb": 60000, "ante": 60000},
]

REENTRY_BLIND_LEVELS: list[dict] = [
    {"level": 1,  "sb": 100,   "bb": 100,   "ante": 0},
    {"level": 2,  "sb": 100,   "bb": 100,   "ante": 100},
    {"level": 3,  "sb": 100,   "bb": 200,   "ante": 200},
    {"level": 4,  "sb": 150,   "bb": 300,   "ante": 300},
    {"level": 5,  "sb": 200,   "bb": 400,   "ante": 400},
    {"level": 6,  "sb": 300,   "bb": 600,   "ante": 600},
    {"level": 7,  "sb": 400,   "bb": 800,   "ante": 800},
    {"level": 8,  "sb": 500,   "bb": 1000,  "ante": 1000},
    {"level": 9,  "sb": 600,   "bb": 1200,  "ante": 1200},
    {"level": 10, "sb": 800,   "bb": 1600,  "ante": 1600},
    {"level": 11, "sb": 1000,  "bb": 2000,  "ante": 2000},
    {"level": 12, "sb": 1500,  "bb": 3000,  "ante": 3000},  # entry close
    {"level": 13, "sb": 2000,  "bb": 4000,  "ante": 4000},
    {"level": 14, "sb": 3000,  "bb": 6000,  "ante": 6000},
    {"level": 15, "sb": 4000,  "bb": 8000,  "ante": 8000},
    {"level": 16, "sb": 5000,  "bb": 10000, "ante": 10000},
    {"level": 17, "sb": 6000,  "bb": 12000, "ante": 12000},
    {"level": 18, "sb": 8000,  "bb": 16000, "ante": 16000},
    {"level": 19, "sb": 10000, "bb": 20000, "ante": 20000},
    {"level": 20, "sb": 15000, "bb": 30000, "ante": 30000},
    {"level": 21, "sb": 20000, "bb": 40000, "ante": 40000},
    {"level": 22, "sb": 30000, "bb": 60000, "ante": 60000},
]


# ---------------------------------------------------------------------------
# Prize payouts — dynamic based on total entries (12.5% ITM cut)
# ---------------------------------------------------------------------------

# Fixed payout tables for small ITM sizes
_PAYOUT_TABLES: dict[int, list[float]] = {
    2: [70, 30],
    3: [50, 30, 20],
    4: [45, 30, 15, 10],
    5: [40, 24, 14, 12, 10],
}

DEFAULT_PRIZE_PAYOUTS: list[dict] = [
    {"rank": 1, "percent": 50},
    {"rank": 2, "percent": 30},
    {"rank": 3, "percent": 20},
]


def calculate_prize_payouts(total_entries: int) -> list[dict]:
    """Calculate prize payouts dynamically based on total entry count.

    Rules:
    - 9 or fewer entries  → 2 paid  (70/30)
    - 10-20 entries       → 3 paid  (50/30/20)
    - 21-30 entries       → 4 paid  (45/30/15/10)
    - 31-40 entries       → 5 paid  (40/24/14/12/10)
    - 41+ entries         → 12.5% cut, 1st=35 (6-10 spots) or 30 (11+ spots)
    """
    if total_entries <= 1:
        return [{"rank": 1, "percent": 100}]

    # Determine number of ITM spots
    if total_entries <= 9:
        itm_count = 2
    elif total_entries <= 20:
        itm_count = 3
    elif total_entries <= 30:
        itm_count = 4
    elif total_entries <= 40:
        itm_count = 5
    else:
        import math
        itm_count = max(6, math.ceil(total_entries * 0.125))

    # Use fixed table if available
    if itm_count in _PAYOUT_TABLES:
        percents = _PAYOUT_TABLES[itm_count]
    else:
        # 6-10 spots: 1st = 35%, 11+ spots: 1st = 30%
        first_pct = 35.0 if itm_count <= 10 else 30.0
        percents = _generate_descending_payouts(itm_count, first_pct)

    return [{"rank": i + 1, "percent": p} for i, p in enumerate(percents)]


def _generate_descending_payouts(count: int, first_pct: float) -> list[float]:
    """Generate descending payout percentages that sum to 100%."""
    if count <= 1:
        return [100.0]

    # Build weights: geometric decay — (count - i) ^ 1.5
    weights = [(count - i) ** 1.5 for i in range(count)]

    # Scale so 1st = first_pct, remaining distributed by weight
    remaining = 100.0 - first_pct
    other_weights = weights[1:]
    other_total = sum(other_weights)

    result = [first_pct]
    for w in other_weights:
        result.append(round(remaining * w / other_total, 1))

    # Fix rounding to exactly 100
    diff = round(100.0 - sum(result), 1)
    if abs(diff) > 0.01:
        result[-1] = round(result[-1] + diff, 1)

    return result


# ---------------------------------------------------------------------------
# Simulation defaults
# ---------------------------------------------------------------------------

SIMULATION_DEFAULTS: dict = {
    "starting_chips": 10000,
    "blind_up_seconds": 60,
    "speed_multiplier": 999.0,
    "bot_think_delay": 0.01,
    # Re-entry mode overrides
    "reentry_starting_chips": 40000,
    "reentry_blind_up_seconds": 240,
    "reentry_late_reg_close_level": 12,
    "reentry_buy_in": 100,
    "reentry_rake_pct": 0.10,
    "reentry_hand_seconds": 2.0,
}


# ---------------------------------------------------------------------------
# Game defaults
# ---------------------------------------------------------------------------

BUY_IN_COST: int = 100
DEFAULT_STARTING_CHIPS: int = 10000
