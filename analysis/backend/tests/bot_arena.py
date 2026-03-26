"""Bot Arena - Cash game simulation, analysis, and optimization pipeline.

Usage:
    python -m backend.tests.bot_arena                 # Phase 1: Arena + Analysis
    python -m backend.tests.bot_arena --optimize      # Phase 3: Optimize Pro bot
    python -m backend.tests.bot_arena --verify         # Phase 4: Verify Pro bot
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from backend.core.bots.base_bot import BotDifficulty, BotConfig, create_bot
from backend.core.simulation.cash_game import CashGameRunner
from backend.core.simulation.schemas import (
    BotPlayerConfig,
    TournamentLog,
    HandLog,
    HandActionLog,
)

# ── Arena Configuration ───────────────────────────────────────────

ARENA_BOT_TYPES = ["passive", "overplay", "lag", "nit", "station", "maniac"]

ARENA_DEFAULTS = {
    "small_blind": 25,
    "big_blind": 50,
    "buy_in_stack": 10000,
    "total_bankroll": 200000,
    "hands_per_session": 2000,
    "num_sessions": 10,
    "max_players": 6,
}


# ── Arena Runner ──────────────────────────────────────────────────


class ArenaRunner:
    """Run cash game sessions between bots."""

    def __init__(
        self,
        bot_types: list[str] | None = None,
        hands_per_session: int = 2000,
        num_sessions: int = 10,
        **kwargs: Any,
    ) -> None:
        self.bot_types = bot_types or ARENA_BOT_TYPES
        self.hands_per_session = hands_per_session
        self.num_sessions = num_sessions
        self.small_blind = kwargs.get("small_blind", ARENA_DEFAULTS["small_blind"])
        self.big_blind = kwargs.get("big_blind", ARENA_DEFAULTS["big_blind"])
        self.buy_in_stack = kwargs.get("buy_in_stack", ARENA_DEFAULTS["buy_in_stack"])
        self.total_bankroll = kwargs.get("total_bankroll", ARENA_DEFAULTS["total_bankroll"])
        self.max_players = kwargs.get("max_players", ARENA_DEFAULTS["max_players"])

    def run(self) -> list[TournamentLog]:
        """Run all sessions. Returns list of logs."""
        logs: list[TournamentLog] = []
        total_bots = len(self.bot_types)

        for session_idx in range(self.num_sessions):
            # Randomize seat assignment each session
            # Always include probot if present, randomly pick remaining
            if total_bots > self.max_players:
                must_include = [b for b in self.bot_types if b == "probot"]
                rest = [b for b in self.bot_types if b != "probot"]
                random.shuffle(rest)
                remaining_slots = self.max_players - len(must_include)
                shuffled = must_include + rest[:remaining_slots]
            else:
                shuffled = list(self.bot_types)
            random.shuffle(shuffled)

            bot_configs = []
            for i, bt in enumerate(shuffled):
                bot_configs.append(BotPlayerConfig(
                    seat=i + 1,
                    player_name=f"Bot-{bt}-{i+1}",
                    bot_type=bt,
                ))

            runner = CashGameRunner(
                bots_config=bot_configs,
                small_blind=self.small_blind,
                big_blind=self.big_blind,
                buy_in_stack=self.buy_in_stack,
                total_bankroll=self.total_bankroll,
                num_hands=self.hands_per_session,
                max_players=self.max_players,
                auto_rebuy=True,
                rake_pct=0.0,
            )

            t0 = time.monotonic()
            log = runner.run()
            elapsed = time.monotonic() - t0

            logs.append(log)
            hands = log.total_hands
            print(f"  Session {session_idx+1}/{self.num_sessions}: "
                  f"{hands} hands in {elapsed:.1f}s "
                  f"({hands/max(elapsed,0.1):.0f} hands/s)")

        return logs


# ── Arena Analyzer ────────────────────────────────────────────────


class ArenaAnalyzer:
    """Analyze cash game results from arena sessions."""

    def __init__(self, logs: list[TournamentLog], big_blind: int = 50) -> None:
        self.logs = logs
        self.big_blind = big_blind
        self._data: dict[str, Any] | None = None

    def _collect(self) -> dict[str, Any]:
        """Single-pass data collection across all hands."""
        if self._data is not None:
            return self._data

        # Per bot-type accumulators
        profit: dict[str, int] = defaultdict(int)
        hands_dealt: dict[str, int] = defaultdict(int)
        hands_won: dict[str, int] = defaultdict(int)

        # HUD stats
        vpip: dict[str, int] = defaultdict(int)
        pfr: dict[str, int] = defaultdict(int)
        postflop_bets: dict[str, int] = defaultdict(int)
        postflop_calls: dict[str, int] = defaultdict(int)
        wtsd: dict[str, int] = defaultdict(int)
        wsd_wins: dict[str, int] = defaultdict(int)
        three_bet: dict[str, int] = defaultdict(int)

        # Action distribution
        actions_by_bot: dict[str, dict[str, int]] = defaultdict(
            lambda: {"fold": 0, "check": 0, "call": 0, "raise": 0, "allin": 0}
        )

        # Street profit
        street_profit: dict[str, dict[str, int]] = defaultdict(
            lambda: {"preflop": 0, "flop": 0, "turn": 0, "river": 0}
        )

        # Position profit
        position_profit: dict[str, dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )
        position_hands: dict[str, dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )

        # Vulnerability metrics
        cbet_opportunities: dict[str, int] = defaultdict(int)
        cbet_made: dict[str, int] = defaultdict(int)
        facing_cbet_count: dict[str, int] = defaultdict(int)
        fold_to_cbet: dict[str, int] = defaultdict(int)
        facing_3bet_count: dict[str, int] = defaultdict(int)
        fold_to_3bet: dict[str, int] = defaultdict(int)

        total_hands = 0

        # Per-hand cumulative profit timeline
        cumulative_profit: dict[str, list[int]] = defaultdict(list)
        running_profit: dict[str, int] = defaultdict(int)

        for log in self.logs:
            # Build seat->bot_type map
            seat_type: dict[int, str] = {}
            for hand in log.hands:
                for p in hand.players:
                    if p.seat not in seat_type:
                        seat_type[p.seat] = p.bot_type

            for hand in log.hands:
                total_hands += 1

                # Per-player stats
                for p in hand.players:
                    bt = p.bot_type
                    if not bt:
                        continue
                    hands_dealt[bt] += 1
                    pf = p.stack_after - p.stack_before
                    profit[bt] += pf
                    running_profit[bt] += pf
                    if p.is_winner:
                        hands_won[bt] += 1
                    if p.went_to_showdown:
                        wtsd[bt] += 1
                        if p.is_winner:
                            wsd_wins[bt] += 1

                    # Position stats
                    pos = p.position or "unknown"
                    position_profit[bt][pos] += pf
                    position_hands[bt][pos] += 1

                # Record cumulative profit snapshot for this hand
                for bt in running_profit:
                    cumulative_profit[bt].append(running_profit[bt])

                # Action-level analysis
                preflop_raisers: list[tuple[int, str]] = []
                flop_first_raiser_type: str = ""

                for action in hand.actions:
                    bt = action.bot_type
                    if not bt:
                        bt = seat_type.get(action.seat, "")
                    if not bt:
                        continue
                    act = action.action_type
                    street = action.street

                    # Action distribution
                    if act in actions_by_bot[bt]:
                        actions_by_bot[bt][act] += 1

                    # VPIP & PFR
                    if street == "preflop":
                        if act in ("call", "raise", "allin"):
                            vpip[bt] += 1
                        if act in ("raise", "allin"):
                            pfr[bt] += 1
                            preflop_raisers.append((action.seat, bt))
                    else:
                        if act in ("raise", "allin"):
                            postflop_bets[bt] += 1
                        elif act == "call":
                            postflop_calls[bt] += 1

                # 3-bet tracking
                if len(preflop_raisers) >= 2:
                    three_bet[preflop_raisers[1][1]] += 1
                    # Fold-to-3bet: did the original raiser fold?
                    orig_seat = preflop_raisers[0][0]
                    orig_type = preflop_raisers[0][1]
                    facing_3bet_count[orig_type] += 1
                    for a in hand.actions:
                        if a.seat == orig_seat and a.action_type == "fold" and a.street == "preflop":
                            fold_to_3bet[orig_type] += 1
                            break

                # C-bet tracking
                if preflop_raisers:
                    pfr_seat = preflop_raisers[-1][0]
                    pfr_type = preflop_raisers[-1][1]
                    flop_actions = [a for a in hand.actions if a.street == "flop"]
                    if flop_actions:
                        # Check if PFR had chance to cbet (first to act or checked to)
                        first_actor = flop_actions[0].seat if flop_actions else 0
                        pfr_flop_actions = [a for a in flop_actions if a.seat == pfr_seat]
                        if pfr_flop_actions:
                            cbet_opportunities[pfr_type] += 1
                            if pfr_flop_actions[0].action_type in ("raise", "allin"):
                                cbet_made[pfr_type] += 1
                                # Track fold-to-cbet for other players
                                for a in flop_actions:
                                    if a.seat != pfr_seat:
                                        opp_type = seat_type.get(a.seat, "")
                                        if opp_type:
                                            facing_cbet_count[opp_type] += 1
                                            if a.action_type == "fold":
                                                fold_to_cbet[opp_type] += 1

        self._data = {
            "total_hands": total_hands,
            "profit": dict(profit),
            "hands_dealt": dict(hands_dealt),
            "hands_won": dict(hands_won),
            "vpip": dict(vpip),
            "pfr": dict(pfr),
            "postflop_bets": dict(postflop_bets),
            "postflop_calls": dict(postflop_calls),
            "wtsd": dict(wtsd),
            "wsd_wins": dict(wsd_wins),
            "three_bet": dict(three_bet),
            "actions_by_bot": {k: dict(v) for k, v in actions_by_bot.items()},
            "position_profit": {k: dict(v) for k, v in position_profit.items()},
            "position_hands": {k: dict(v) for k, v in position_hands.items()},
            "cbet_opportunities": dict(cbet_opportunities),
            "cbet_made": dict(cbet_made),
            "facing_cbet_count": dict(facing_cbet_count),
            "fold_to_cbet": dict(fold_to_cbet),
            "facing_3bet_count": dict(facing_3bet_count),
            "fold_to_3bet": dict(fold_to_3bet),
            "cumulative_profit": dict(cumulative_profit),
        }
        return self._data

    def rankings(self) -> list[dict[str, Any]]:
        """Return bots ranked by BB/100."""
        d = self._collect()
        result = []
        for bt in d["hands_dealt"]:
            hands = d["hands_dealt"][bt]
            net = d["profit"][bt]
            bb100 = (net / self.big_blind) / (hands / 100) if hands > 0 else 0
            result.append({
                "bot_type": bt,
                "bb_per_100": round(bb100, 2),
                "net_profit": net,
                "hands": hands,
                "win_rate": round(d["hands_won"].get(bt, 0) / max(hands, 1) * 100, 1),
            })
        result.sort(key=lambda x: x["bb_per_100"], reverse=True)
        return result

    def hud_stats(self) -> list[dict[str, Any]]:
        """HUD stats per bot type."""
        d = self._collect()
        result = []
        for bt in d["hands_dealt"]:
            hands = d["hands_dealt"][bt]
            if hands == 0:
                continue
            pc = d["postflop_calls"].get(bt, 0)
            pb = d["postflop_bets"].get(bt, 0)
            af = round(pb / pc, 2) if pc > 0 else round(pb, 2)
            wtsd_count = d["wtsd"].get(bt, 0)
            result.append({
                "bot_type": bt,
                "vpip": round(d["vpip"].get(bt, 0) / hands * 100, 1),
                "pfr": round(d["pfr"].get(bt, 0) / hands * 100, 1),
                "af": af,
                "wtsd": round(wtsd_count / hands * 100, 1),
                "wsd": round(d["wsd_wins"].get(bt, 0) / max(wtsd_count, 1) * 100, 1),
                "three_bet": round(d["three_bet"].get(bt, 0) / hands * 100, 1),
            })
        result.sort(key=lambda x: x["bot_type"])
        return result

    def vulnerability_report(self) -> list[dict[str, Any]]:
        """Exploitability metrics per bot type."""
        d = self._collect()
        result = []
        for bt in d["hands_dealt"]:
            cbet_opp = d["cbet_opportunities"].get(bt, 0)
            facing_cb = d["facing_cbet_count"].get(bt, 0)
            facing_3b = d["facing_3bet_count"].get(bt, 0)

            result.append({
                "bot_type": bt,
                "cbet_freq": round(d["cbet_made"].get(bt, 0) / max(cbet_opp, 1) * 100, 1),
                "fold_to_cbet": round(d["fold_to_cbet"].get(bt, 0) / max(facing_cb, 1) * 100, 1),
                "fold_to_3bet": round(d["fold_to_3bet"].get(bt, 0) / max(facing_3b, 1) * 100, 1),
            })
        result.sort(key=lambda x: x["bot_type"])
        return result

    def generate_chart(self, save_path: str | Path | None = None) -> Path:
        """Generate cumulative profit chart per bot type. Returns saved file path."""
        import matplotlib.pyplot as plt
        import matplotlib

        matplotlib.use("Agg")  # Non-interactive backend

        d = self._collect()
        cum = d["cumulative_profit"]
        if not cum:
            raise ValueError("No cumulative profit data to chart")

        # Color palette for bot types
        colors = {
            "passive": "#4CAF50",
            "overplay": "#FF9800",
            "lag": "#2196F3",
            "nit": "#9C27B0",
            "station": "#F44336",
            "maniac": "#00BCD4",
            "probot": "#E91E63",
        }

        fig, ax = plt.subplots(figsize=(14, 7))

        # Sort by final profit (descending) for legend order
        sorted_bots = sorted(cum.keys(), key=lambda bt: cum[bt][-1] if cum[bt] else 0, reverse=True)

        for bt in sorted_bots:
            values = cum[bt]
            if not values:
                continue
            # Convert to BB units
            bb_values = [v / self.big_blind for v in values]
            x = list(range(1, len(bb_values) + 1))
            color = colors.get(bt, "#757575")
            final_bb = bb_values[-1]
            ax.plot(x, bb_values, label=f"{bt} ({final_bb:+,.0f} BB)", color=color, linewidth=1.5, alpha=0.85)

        ax.set_xlabel("Hands Played", fontsize=12)
        ax.set_ylabel("Cumulative Profit (BB)", fontsize=12)
        ax.set_title("Bot Arena - Cumulative Profit per Bot Type", fontsize=14, fontweight="bold")
        ax.legend(loc="upper left", fontsize=10)
        ax.axhline(y=0, color="black", linewidth=0.5, linestyle="--", alpha=0.5)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()

        if save_path is None:
            save_path = Path(__file__).parent / "arena_profit_chart.png"
        else:
            save_path = Path(save_path)

        fig.savefig(save_path, dpi=150)
        plt.close(fig)
        return save_path

    def position_analysis(self) -> dict[str, list[dict[str, Any]]]:
        """Per-position profit per bot type."""
        d = self._collect()
        result: dict[str, list[dict[str, Any]]] = {}
        positions = ["BTN", "CO", "HJ", "SB", "BB", "UTG"]
        for bt in sorted(d["position_profit"]):
            entries = []
            for pos in positions:
                hands = d["position_hands"].get(bt, {}).get(pos, 0)
                pf = d["position_profit"].get(bt, {}).get(pos, 0)
                if hands == 0:
                    continue
                entries.append({
                    "position": pos,
                    "hands": hands,
                    "profit": pf,
                    "bb_per_100": round((pf / self.big_blind) / (hands / 100), 2) if hands > 0 else 0,
                })
            result[bt] = entries
        return result


# ── Report Printer ────────────────────────────────────────────────


def print_report(analyzer: ArenaAnalyzer, total_hands: int, num_sessions: int) -> None:
    """Print comprehensive arena analysis report."""
    bb = analyzer.big_blind
    print(f"\n{'='*65}")
    print(f"  Cash Game Bot Arena Report")
    print(f"  {total_hands:,} hands across {num_sessions} sessions "
          f"(6-max, {bb//2}/{bb} blinds)")
    print(f"{'='*65}")

    # Rankings
    rankings = analyzer.rankings()
    print(f"\n--- Rankings (by BB/100) ---")
    for i, r in enumerate(rankings):
        sign = "+" if r["bb_per_100"] >= 0 else ""
        print(f"  #{i+1} {r['bot_type']:12s} {sign}{r['bb_per_100']:>7.2f} BB/100  "
              f"(net: {r['net_profit']:>+8,})  win: {r['win_rate']:.1f}%")

    # HUD Stats
    hud = analyzer.hud_stats()
    print(f"\n--- HUD Stats ---")
    print(f"  {'Bot':12s} {'VPIP':>6s} {'PFR':>6s} {'AF':>5s} {'WTSD':>6s} {'WSD':>6s} {'3Bet':>6s}")
    print(f"  {'-'*53}")
    for h in hud:
        print(f"  {h['bot_type']:12s} {h['vpip']:>5.1f}% {h['pfr']:>5.1f}% "
              f"{h['af']:>5.1f} {h['wtsd']:>5.1f}% {h['wsd']:>5.1f}% {h['three_bet']:>5.1f}%")

    # Vulnerability
    vuln = analyzer.vulnerability_report()
    print(f"\n--- Vulnerability Analysis ---")
    print(f"  {'Bot':12s} {'CBet%':>7s} {'FoldCB':>7s} {'Fold3B':>7s}")
    print(f"  {'-'*36}")
    for v in vuln:
        print(f"  {v['bot_type']:12s} {v['cbet_freq']:>6.1f}% {v['fold_to_cbet']:>6.1f}% "
              f"{v['fold_to_3bet']:>6.1f}%")

    # Weakness summary
    print(f"\n--- Weakness Summary ---")
    for v in vuln:
        weaknesses = []
        if v["fold_to_cbet"] > 65:
            weaknesses.append(f"FoldCBet={v['fold_to_cbet']:.0f}% (exploitable by frequent cbets)")
        if v["fold_to_3bet"] > 70:
            weaknesses.append(f"Fold3Bet={v['fold_to_3bet']:.0f}% (exploitable by light 3bets)")
        if v["cbet_freq"] < 30:
            weaknesses.append(f"CBet={v['cbet_freq']:.0f}% (too passive, easy to float)")
        if v["cbet_freq"] > 85:
            weaknesses.append(f"CBet={v['cbet_freq']:.0f}% (over-cbetting, exploitable)")
        for h in hud:
            if h["bot_type"] == v["bot_type"]:
                if h["wtsd"] > 35:
                    weaknesses.append(f"WTSD={h['wtsd']:.0f}% (calling too wide)")
                if h["vpip"] < 15:
                    weaknesses.append(f"VPIP={h['vpip']:.0f}% (too tight, exploitable by steals)")
                if h["af"] < 1.0:
                    weaknesses.append(f"AF={h['af']:.1f} (too passive postflop)")
        if weaknesses:
            print(f"  {v['bot_type']:12s}: {'; '.join(weaknesses)}")
        else:
            print(f"  {v['bot_type']:12s}: No major weaknesses detected")

    # Cumulative profit chart
    try:
        chart_path = analyzer.generate_chart()
        print(f"\n--- Profit Chart ---")
        print(f"  Saved to: {chart_path}")
    except Exception as e:
        print(f"\n  (Chart generation failed: {e})")

    # Position analysis
    pos_data = analyzer.position_analysis()
    print(f"\n--- Position Profit (BB/100) ---")
    all_positions = ["BTN", "CO", "HJ", "SB", "BB"]
    header = f"  {'Bot':12s}" + "".join(f" {p:>7s}" for p in all_positions)
    print(header)
    print(f"  {'-'*(12 + 8*len(all_positions))}")
    for bt in sorted(pos_data):
        pos_map = {e["position"]: e["bb_per_100"] for e in pos_data[bt]}
        row = f"  {bt:12s}"
        for p in all_positions:
            v = pos_map.get(p, 0)
            row += f" {v:>+7.1f}"
        print(row)

    print()


# ── Bot Optimizer ─────────────────────────────────────────────────


class BotOptimizer:
    """Hill-climbing optimizer for Pro bot parameters."""

    def __init__(
        self,
        opponent_types: list[str] | None = None,
        hands_per_test: int = 1000,
        sessions_per_test: int = 5,
    ) -> None:
        self.opponent_types = opponent_types or ARENA_BOT_TYPES
        self.hands_per_test = hands_per_test
        self.sessions_per_test = sessions_per_test

    def evaluate(self, params: dict[str, Any]) -> float:
        """Run Pro bot with given params against opponents. Returns BB/100."""
        from backend.core.bots.pro_bot import DEFAULT_PARAMS

        # Build 6-max table: probot + 5 opponents
        opponents = list(self.opponent_types)
        random.shuffle(opponents)
        opponents = opponents[:5]

        all_types = ["probot"] + opponents
        total_profit = 0
        total_hands = 0

        for session in range(self.sessions_per_test):
            random.shuffle(all_types)
            bot_configs = []
            for i, bt in enumerate(all_types):
                bot_configs.append(BotPlayerConfig(
                    seat=i + 1,
                    player_name=f"Bot-{bt}-{i+1}",
                    bot_type=bt,
                ))

            runner = CashGameRunner(
                bots_config=bot_configs,
                small_blind=25,
                big_blind=50,
                buy_in_stack=10000,
                total_bankroll=200000,
                num_hands=self.hands_per_test,
                max_players=6,
                auto_rebuy=True,
                rake_pct=0.0,
            )

            # Inject custom params into probot instances
            for seat, bot in runner.bots.items():
                if runner.bot_types.get(seat) == "probot":
                    bot.params.update(params)

            log = runner.run()

            # Extract probot profit
            for r in log.final_rankings:
                if r.get("bot_type") == "probot":
                    total_profit += r.get("net_profit", 0)
                    break
            for hand in log.hands:
                for p in hand.players:
                    if p.bot_type == "probot":
                        total_hands += 1
                        break

        bb100 = (total_profit / 50) / (total_hands / 100) if total_hands > 0 else 0
        return round(bb100, 2)

    def optimize(self, num_rounds: int = 3) -> dict[str, Any]:
        """Hill-climbing optimization. Returns best params."""
        from backend.core.bots.pro_bot import DEFAULT_PARAMS

        best_params = dict(DEFAULT_PARAMS)
        best_score = self.evaluate(best_params)
        print(f"\n  Baseline: {best_score:+.2f} BB/100")

        # Parameter search space: (name, delta, min, max)
        search_space = [
            # Postflop core
            ("cbet_freq", 0.10, 0.30, 0.90),
            ("cbet_bluff_freq", 0.10, 0.10, 0.60),
            ("cbet_size_mult", 0.10, 0.40, 0.90),
            ("semi_bluff_freq", 0.10, 0.20, 0.70),
            ("check_raise_value_freq", 0.05, 0.05, 0.30),
            ("check_raise_bluff_freq", 0.05, 0.02, 0.20),
            # Thresholds
            ("strong_threshold", 0.05, 0.55, 0.80),
            ("medium_threshold", 0.05, 0.30, 0.55),
            ("fold_threshold", 0.05, 0.15, 0.35),
            ("river_bluff_freq", 0.05, 0.05, 0.30),
            ("value_bet_mult", 0.10, 0.50, 1.00),
            # 3-bet / 4-bet structure
            ("3bet_bluff_freq", 0.03, 0.05, 0.25),
            ("4bet_bluff_freq", 0.03, 0.03, 0.20),
            ("bb_defend_threshold", 1, 2, 5),
            ("continue_vs_3bet", 1, 5, 7),
            # Board texture
            ("dry_cbet_size", 0.05, 0.20, 0.50),
            ("wet_cbet_size", 0.05, 0.50, 1.00),
            ("dry_cbet_freq_bonus", 0.03, 0.0, 0.25),
            ("wet_cbet_freq_penalty", 0.03, 0.0, 0.30),
            # Exploit & multi-street
            ("exploit_weight", 0.1, 0.0, 1.0),
            ("multiway_bluff_penalty", 0.05, 0.05, 0.40),
            ("turn_bluff_decay", 0.05, 0.50, 1.00),
            ("river_bluff_decay", 0.05, 0.25, 0.75),
            # Hand classification
            ("combo_draw_raise_freq", 0.05, 0.30, 0.90),
            ("overcards_continue_freq", 0.05, 0.10, 0.50),
        ]

        for round_num in range(1, num_rounds + 1):
            print(f"\n  === Optimization Round {round_num}/{num_rounds} ===")
            improved = False

            for param_name, delta, lo, hi in search_space:
                current_val = best_params[param_name]

                # Try +delta
                candidates = []
                up_val = min(current_val + delta, hi)
                if up_val != current_val:
                    test_params = dict(best_params)
                    test_params[param_name] = up_val
                    score_up = self.evaluate(test_params)
                    candidates.append((score_up, up_val, "+"))

                # Try -delta
                down_val = max(current_val - delta, lo)
                if down_val != current_val:
                    test_params = dict(best_params)
                    test_params[param_name] = down_val
                    score_down = self.evaluate(test_params)
                    candidates.append((score_down, down_val, "-"))

                # Pick best
                if candidates:
                    best_candidate = max(candidates, key=lambda x: x[0])
                    if best_candidate[0] > best_score:
                        old_val = best_params[param_name]
                        best_params[param_name] = best_candidate[1]
                        best_score = best_candidate[0]
                        improved = True
                        print(f"    {param_name}: {old_val} -> {best_candidate[1]} "
                              f"({best_candidate[2]}) = {best_score:+.2f} BB/100")

            if not improved:
                print(f"  No improvement in round {round_num}, stopping early.")
                break

            # Reduce deltas for next round
            search_space = [
                (name, delta * 0.6, lo, hi)
                for name, delta, lo, hi in search_space
            ]

        print(f"\n  Final optimized score: {best_score:+.2f} BB/100")
        return best_params


# ── Main Entry Points ─────────────────────────────────────────────


def run_arena(num_sessions: int = 10, hands_per_session: int = 2000) -> None:
    """Phase 1: Run arena with all bots including probot, print analysis."""
    all_types = ["probot"] + ARENA_BOT_TYPES
    print(f"Starting Bot Arena: {num_sessions} sessions x {hands_per_session} hands...")
    arena = ArenaRunner(
        bot_types=all_types,
        hands_per_session=hands_per_session,
        num_sessions=num_sessions,
    )
    logs = arena.run()

    total_hands = sum(log.total_hands for log in logs)
    analyzer = ArenaAnalyzer(logs, big_blind=50)
    print_report(analyzer, total_hands, num_sessions)


def run_optimize(
    num_rounds: int = 3,
    hands_per_test: int = 1000,
    sessions_per_test: int = 5,
) -> dict[str, Any]:
    """Phase 3: Optimize Pro bot parameters."""
    print("Starting Pro Bot Optimization...")
    optimizer = BotOptimizer(
        opponent_types=ARENA_BOT_TYPES,
        hands_per_test=hands_per_test,
        sessions_per_test=sessions_per_test,
    )
    best_params = optimizer.optimize(num_rounds=num_rounds)

    # Save to file
    out_path = Path(__file__).parent / "pro_bot_optimized.json"
    out_path.write_text(json.dumps(best_params, indent=2), encoding="utf-8")
    print(f"\n  Saved optimized params to: {out_path}")

    return best_params


def run_verify(params: dict[str, Any] | None = None) -> None:
    """Phase 4: Verify optimized Pro bot against all 6 bots."""
    # Load params from file if not provided
    if params is None:
        param_path = Path(__file__).parent / "pro_bot_optimized.json"
        if param_path.exists():
            params = json.loads(param_path.read_text(encoding="utf-8"))
            print(f"Loaded optimized params from: {param_path}")
        else:
            from backend.core.bots.pro_bot import DEFAULT_PARAMS
            params = dict(DEFAULT_PARAMS)
            print("No optimized params found, using defaults.")

    print(f"\nVerification: Pro bot vs 6 opponent types (5000 hands x 5 sessions)")

    all_types = ["probot"] + ARENA_BOT_TYPES
    total_profit = 0
    total_hands = 0
    all_logs: list[TournamentLog] = []

    for session in range(5):
        shuffled = list(all_types)
        random.shuffle(shuffled)
        # Take only 6 for 6-max
        table = shuffled[:6]
        if "probot" not in table:
            table[0] = "probot"

        bot_configs = []
        for i, bt in enumerate(table):
            bot_configs.append(BotPlayerConfig(
                seat=i + 1,
                player_name=f"Bot-{bt}-{i+1}",
                bot_type=bt,
            ))

        runner = CashGameRunner(
            bots_config=bot_configs,
            small_blind=25,
            big_blind=50,
            buy_in_stack=10000,
            total_bankroll=200000,
            num_hands=5000,
            max_players=6,
            auto_rebuy=True,
            rake_pct=0.0,
        )

        # Inject custom params
        for seat, bot in runner.bots.items():
            if runner.bot_types.get(seat) == "probot":
                bot.params.update(params)

        t0 = time.monotonic()
        log = runner.run()
        elapsed = time.monotonic() - t0
        all_logs.append(log)
        print(f"  Session {session+1}/5: {log.total_hands} hands in {elapsed:.1f}s")

    # Analyze
    total_hands = sum(log.total_hands for log in all_logs)
    analyzer = ArenaAnalyzer(all_logs, big_blind=50)
    print_report(analyzer, total_hands, 5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bot Arena Pipeline")
    parser.add_argument("--optimize", action="store_true", help="Run parameter optimization")
    parser.add_argument("--verify", action="store_true", help="Verify optimized Pro bot")
    parser.add_argument("--sessions", type=int, default=10, help="Number of arena sessions")
    parser.add_argument("--hands", type=int, default=2000, help="Hands per session")
    parser.add_argument("--opt-rounds", type=int, default=3, help="Optimization rounds")
    args = parser.parse_args()

    if args.optimize:
        best_params = run_optimize(
            num_rounds=args.opt_rounds,
            hands_per_test=args.hands,
            sessions_per_test=args.sessions,
        )
    elif args.verify:
        run_verify()
    else:
        run_arena(num_sessions=args.sessions, hands_per_session=args.hands)


if __name__ == "__main__":
    main()
