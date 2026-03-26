"""Bot Logic Validation Test Module.

Runs 500 random poker scenarios per bot and detects anomalous plays.
Reports critical errors (folding nuts, invalid actions) and strategy violations.

Usage:
    python -m backend.tests.test_bot_logic
"""

from __future__ import annotations

import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from backend.core.bots.base_bot import BotConfig, BotDifficulty, create_bot
from backend.core.bots.draw_detection import classify_hand_draws
from backend.core.bots.hand_strength import (
    board_hand_percentile,
    get_preflop_bucket,
)
from backend.core.engine.actions import ActionType, PlayerState
from backend.core.engine.deck import Card, Suit
from backend.core.engine.game_state import GameState, Pot, Street

# ── Constants ──────────────────────────────────────────────────

NUM_SCENARIOS = 500
TEST_SEAT = 3  # Bot under test sits at seat 3
NUM_PLAYERS = 6
SB, BB = 25, 50

ALL_CARDS = [Card(rank=r, suit=s) for s in Suit for r in range(2, 15)]

# Bots to test (new custom bots only)
TEST_BOTS = [
    BotDifficulty.PASSIVE,
    BotDifficulty.OVERPLAY,
    BotDifficulty.LAG,
    BotDifficulty.NIT,
    BotDifficulty.STATION,
    BotDifficulty.MANIAC,
    BotDifficulty.PROBOT,
]

STREETS = [Street.PREFLOP, Street.FLOP, Street.TURN, Street.RIVER]
COMMUNITY_SIZES = {Street.PREFLOP: 0, Street.FLOP: 3, Street.TURN: 4, Street.RIVER: 5}


# ── Anomaly ────────────────────────────────────────────────────

@dataclass
class Anomaly:
    severity: str  # "CRITICAL" or "WARN"
    message: str
    scenario_num: int
    street: str
    hole_cards: str
    community: str
    action: str
    reasoning: str


# ── Scenario Generator ────────────────────────────────────────

def _deal_cards(n: int, exclude: set[Card]) -> list[Card]:
    """Deal n random cards not in exclude set."""
    available = [c for c in ALL_CARDS if c not in exclude]
    return random.sample(available, n)


def generate_scenario(scenario_num: int) -> tuple[GameState, Street]:
    """Generate a random poker scenario for testing."""
    street = random.choice(STREETS)
    community_size = COMMUNITY_SIZES[street]

    # Deal cards
    used: set[Card] = set()

    # Hole cards for test bot
    hole = _deal_cards(2, used)
    used.update(hole)

    # Community cards
    community = tuple(_deal_cards(community_size, used))
    used.update(community)

    # Other players' hole cards (we don't need them, just mark used)
    for _ in range(NUM_PLAYERS - 1):
        other_cards = _deal_cards(2, used)
        used.update(other_cards)

    # Random game situation
    facing_bet = random.random() < 0.5  # 50% chance of facing a bet
    pot_amount = random.randint(200, 5000)
    current_bet = random.randint(BB, min(2000, pot_amount)) if facing_bet else 0

    # Build player states
    seats = []
    for i in range(NUM_PLAYERS):
        seat_num = i + 1
        stack = random.randint(2000, 20000)
        if seat_num == TEST_SEAT:
            seats.append(PlayerState(
                seat=seat_num,
                name="TestBot",
                stack=stack,
                hole_cards=tuple(hole),
                is_active=True,
                is_allin=False,
                current_bet=0 if facing_bet else 0,
                position=["BTN", "SB", "BB", "UTG", "HJ", "CO"][i],
            ))
        else:
            # Other players: some active, some folded
            is_active = random.random() < 0.7
            seats.append(PlayerState(
                seat=seat_num,
                name=f"Player{seat_num}",
                stack=stack,
                hole_cards=(),  # Hidden
                is_active=is_active,
                is_allin=False,
                current_bet=current_bet if (is_active and facing_bet) else 0,
                position=["BTN", "SB", "BB", "UTG", "HJ", "CO"][i],
            ))

    state = GameState(
        seats=tuple(seats),
        dealer_seat=1,
        street=street,
        community_cards=community,
        pots=(Pot(amount=pot_amount, eligible_seats=frozenset(range(1, NUM_PLAYERS + 1))),),
        action_seat=TEST_SEAT,
        min_raise=BB,
        last_raise_amount=BB,
        small_blind=SB,
        big_blind=BB,
        hand_number=scenario_num,
        deck=None,
        current_bet=current_bet,
        acted_seats=frozenset(),
        hand_over=False,
    )

    return state, street


# ── Anomaly Detector ──────────────────────────────────────────

def detect_anomalies(
    bot_type: str,
    state: GameState,
    valid_actions: list[ActionType],
    action_type: ActionType,
    reasoning: str,
    scenario_num: int,
) -> list[Anomaly]:
    """Check a single bot decision for anomalies."""
    anomalies: list[Anomaly] = []
    player = state.seats[TEST_SEAT - 1]
    hole = player.hole_cards
    street = state.street
    community = state.community_cards

    hole_str = " ".join(str(c) for c in hole) if hole else "??"
    comm_str = " ".join(str(c) for c in community) if community else "-"

    def _add(severity: str, msg: str) -> None:
        anomalies.append(Anomaly(
            severity=severity,
            message=msg,
            scenario_num=scenario_num,
            street=street.value,
            hole_cards=hole_str,
            community=comm_str,
            action=action_type.value,
            reasoning=reasoning,
        ))

    # ── Critical checks ──

    # 1. Invalid action
    if action_type not in valid_actions:
        _add("CRITICAL", f"Invalid action '{action_type.value}' not in {[a.value for a in valid_actions]}")

    # 2. Folding when check is free
    if action_type == ActionType.FOLD and ActionType.CHECK in valid_actions:
        _add("CRITICAL", "Folded when CHECK was free")

    # 3. Folding the nuts (postflop only)
    if action_type == ActionType.FOLD and len(community) >= 3 and hole and len(hole) >= 2:
        try:
            pctl = board_hand_percentile((hole[0], hole[1]), tuple(community))
            if pctl >= 0.95:
                _add("CRITICAL", f"Folded near-nuts (percentile={pctl:.3f})")
        except Exception:
            pass

    # ── Strategy-specific checks ──

    if not hole or len(hole) < 2:
        return anomalies

    if bot_type == "passive":
        # Rock should only raise with nuts (pctl >= 0.90) or AA/KK preflop
        if action_type in (ActionType.RAISE, ActionType.ALLIN):
            if street == Street.PREFLOP:
                r1, r2 = hole[0].rank, hole[1].rank
                is_aa_kk = r1 == r2 and r1 >= 13
                if not is_aa_kk:
                    bucket = get_preflop_bucket(hole[0], hole[1])
                    _add("WARN", f"Rock raised preflop with bucket={bucket} (not AA/KK)")
            elif len(community) >= 3:
                try:
                    pctl = board_hand_percentile((hole[0], hole[1]), tuple(community))
                    if pctl < 0.90:
                        _add("WARN", f"Rock raised with percentile={pctl:.2f} (< 0.90)")
                except Exception:
                    pass

    elif bot_type == "nit":
        # Turtle should not play trash preflop (bucket < 5)
        if street == Street.PREFLOP and action_type in (ActionType.RAISE, ActionType.CALL):
            bucket = get_preflop_bucket(hole[0], hole[1])
            if bucket < 5:
                _add("WARN", f"Nit played trash preflop (bucket={bucket})")

    elif bot_type == "overplay":
        # Whale should never fold top pair or better postflop
        if action_type == ActionType.FOLD and len(community) >= 3:
            try:
                hc = classify_hand_draws((hole[0], hole[1]), list(community))
                if hc.made_hand in ("set", "two_pair", "overpair", "top_pair"):
                    _add("WARN", f"Whale folded {hc.made_hand} postflop")
            except Exception:
                pass

    elif bot_type == "station":
        # Fish should never fold a pair postflop
        if action_type == ActionType.FOLD and len(community) >= 3:
            try:
                hc = classify_hand_draws((hole[0], hole[1]), list(community))
                if hc.made_hand in ("set", "two_pair", "overpair", "top_pair", "mid_pair", "low_pair"):
                    _add("WARN", f"Station folded {hc.made_hand} postflop")
            except Exception:
                pass

    return anomalies


# ── Bot Test Runner ───────────────────────────────────────────

@dataclass
class BotTestResult:
    bot_type: str
    display_name: str
    total_scenarios: int
    anomalies: list[Anomaly]
    action_counts: Counter
    street_action_counts: dict[str, Counter]
    crashes: int


def run_bot_test(difficulty: BotDifficulty, num_scenarios: int = NUM_SCENARIOS) -> BotTestResult:
    """Run N random scenarios for a single bot and collect anomalies."""
    config = BotConfig(difficulty=difficulty)
    bot = create_bot(difficulty, config, seat=TEST_SEAT, name="TestBot")
    bot_type = difficulty.value
    display_name = bot._display_name()

    all_anomalies: list[Anomaly] = []
    action_counts: Counter = Counter()
    street_action_counts: dict[str, Counter] = defaultdict(Counter)
    crashes = 0

    for i in range(num_scenarios):
        state, street = generate_scenario(i)

        try:
            result = bot.decide_action(state)
            action_type = result.action.type
            reasoning = result.reasoning

            # Get valid actions
            valid = bot.get_valid_actions(state)

            # Count actions
            action_counts[action_type.value] += 1
            street_action_counts[street.value][action_type.value] += 1

            # Detect anomalies
            anomalies = detect_anomalies(
                bot_type, state, valid, action_type, reasoning, i,
            )
            all_anomalies.extend(anomalies)

        except Exception as e:
            crashes += 1
            all_anomalies.append(Anomaly(
                severity="CRITICAL",
                message=f"CRASH: {type(e).__name__}: {e}",
                scenario_num=i,
                street=street.value,
                hole_cards="??",
                community="??",
                action="crash",
                reasoning="",
            ))

    # ── Statistical anomalies ──
    total = sum(action_counts.values())
    if total > 0:
        fold_rate = action_counts.get("fold", 0) / total
        raise_rate = (action_counts.get("raise", 0) + action_counts.get("allin", 0)) / total
        call_rate = action_counts.get("call", 0) / total

        if bot_type == "maniac" and fold_rate > 0.40:
            all_anomalies.append(Anomaly(
                severity="WARN", message=f"Maniac fold rate too high: {fold_rate:.1%}",
                scenario_num=-1, street="all", hole_cards="-", community="-",
                action="stats", reasoning="",
            ))
        if bot_type == "nit" and fold_rate < 0.30:
            all_anomalies.append(Anomaly(
                severity="WARN", message=f"Nit fold rate too low: {fold_rate:.1%}",
                scenario_num=-1, street="all", hole_cards="-", community="-",
                action="stats", reasoning="",
            ))
        if bot_type in ("lag", "maniac") and raise_rate < 0.05:
            all_anomalies.append(Anomaly(
                severity="WARN", message=f"{bot_type} raise rate too low: {raise_rate:.1%}",
                scenario_num=-1, street="all", hole_cards="-", community="-",
                action="stats", reasoning="",
            ))
        if bot_type == "station" and call_rate < 0.10:
            all_anomalies.append(Anomaly(
                severity="WARN", message=f"Station call rate too low: {call_rate:.1%}",
                scenario_num=-1, street="all", hole_cards="-", community="-",
                action="stats", reasoning="",
            ))

    return BotTestResult(
        bot_type=bot_type,
        display_name=display_name,
        total_scenarios=num_scenarios,
        anomalies=all_anomalies,
        action_counts=action_counts,
        street_action_counts=dict(street_action_counts),
        crashes=crashes,
    )


# ── Report Printer ────────────────────────────────────────────

def print_report(results: list[BotTestResult]) -> int:
    """Print validation report. Returns number of critical anomalies."""
    print("\n" + "=" * 60)
    print("  Bot Logic Validation Report")
    print("=" * 60)

    total_critical = 0

    for r in results:
        critical = [a for a in r.anomalies if a.severity == "CRITICAL"]
        warnings = [a for a in r.anomalies if a.severity == "WARN"]
        total_critical += len(critical)
        pass_count = r.total_scenarios - len(critical) - r.crashes

        status = "PASS" if not critical else "FAIL"
        print(f"\n[{r.display_name}] ({r.bot_type}) -{r.total_scenarios} scenarios -{status}")

        if r.crashes:
            print(f"  CRASHES: {r.crashes}")

        # Action distribution
        total = sum(r.action_counts.values())
        if total:
            parts = []
            for act in ["fold", "check", "call", "raise", "allin"]:
                cnt = r.action_counts.get(act, 0)
                if cnt:
                    parts.append(f"{act}={cnt / total:.1%}")
            print(f"  Actions: {' | '.join(parts)}")

        # Per-street breakdown
        for st in ["preflop", "flop", "turn", "river"]:
            sc = r.street_action_counts.get(st)
            if sc:
                st_total = sum(sc.values())
                parts = []
                for act in ["fold", "check", "call", "raise", "allin"]:
                    cnt = sc.get(act, 0)
                    if cnt:
                        parts.append(f"{act}={cnt}")
                print(f"    {st:8s}: {' | '.join(parts)}  (n={st_total})")

        # Critical anomalies
        if critical:
            print(f"  CRITICAL ({len(critical)}):")
            for a in critical[:10]:  # Show max 10
                print(f"    #{a.scenario_num} {a.street}: {a.message}")
                if a.hole_cards != "??":
                    print(f"      Cards: [{a.hole_cards}] Board: [{a.community}] -> {a.action}")

        # Warnings
        if warnings:
            print(f"  Warnings ({len(warnings)}):")
            for a in warnings[:10]:  # Show max 10
                print(f"    #{a.scenario_num} {a.street}: {a.message}")
                if a.hole_cards not in ("??", "-"):
                    print(f"      Cards: [{a.hole_cards}] Board: [{a.community}]")

        if not critical and not warnings:
            print(f"  All {r.total_scenarios} scenarios passed cleanly!")

    print("\n" + "=" * 60)
    print(f"  Total critical anomalies: {total_critical}")
    print("=" * 60 + "\n")

    return total_critical


# ── Main ──────────────────────────────────────────────────────

def main() -> None:
    print(f"Running {NUM_SCENARIOS} random scenarios for each of {len(TEST_BOTS)} bots...")
    results = []
    for diff in TEST_BOTS:
        print(f"  Testing {diff.value}...", end=" ", flush=True)
        result = run_bot_test(diff)
        crit = sum(1 for a in result.anomalies if a.severity == "CRITICAL")
        warn = sum(1 for a in result.anomalies if a.severity == "WARN")
        print(f"done ({crit} critical, {warn} warnings)")
        results.append(result)

    critical_count = print_report(results)
    if critical_count > 0:
        print(f"FAILED: {critical_count} critical anomalies found.")
        sys.exit(1)
    else:
        print("ALL BOTS PASSED validation.")


if __name__ == "__main__":
    main()
