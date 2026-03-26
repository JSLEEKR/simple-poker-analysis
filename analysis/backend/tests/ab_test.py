"""A/B test harness for ProBot improvements.

Runs N trials of ProBot vs random opponent mixes,
reports win rate, avg BB/100, and consistency metrics.

Usage:
    python -m backend.tests.ab_test              # baseline
    python -m backend.tests.ab_test --label "pot_odds"  # labeled run
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from typing import Any

from backend.core.simulation.cash_game import CashGameRunner
from backend.core.simulation.schemas import BotPlayerConfig

OPPONENT_POOL = ["passive", "overplay", "lag", "nit", "station", "maniac"]

# Fixed seeds for reproducible opponent mixes across A/B tests
TRIAL_SEEDS = [
    1001, 1002, 1003, 1004, 1005, 1006, 1007, 1008,
    1009, 1010, 1011, 1012, 1013, 1014, 1015, 1016,
]


def run_single_trial(
    trial_idx: int,
    seed: int,
    hands_per_session: int = 1000,
    num_sessions: int = 3,
    custom_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one trial with a fixed random seed for opponent selection."""
    rng = random.Random(seed)
    opponents = [rng.choice(OPPONENT_POOL) for _ in range(5)]

    total_profit = 0
    total_hands = 0

    for session in range(num_sessions):
        table = ["probot"] + opponents
        random.shuffle(table)
        bot_configs = [
            BotPlayerConfig(seat=i + 1, player_name=f"Bot-{bt}-{i+1}", bot_type=bt)
            for i, bt in enumerate(table)
        ]

        runner = CashGameRunner(
            bots_config=bot_configs,
            small_blind=25,
            big_blind=50,
            buy_in_stack=10000,
            total_bankroll=200000,
            num_hands=hands_per_session,
            max_players=6,
            auto_rebuy=True,
            rake_pct=0.0,
        )

        if custom_params:
            for seat, bot in runner.bots.items():
                if runner.bot_types.get(seat) == "probot":
                    bot.params.update(custom_params)

        log = runner.run()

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
    rank = 1 if total_profit > 0 else 3

    return {
        "trial": trial_idx + 1,
        "seed": seed,
        "opponents": opponents,
        "profit": total_profit,
        "hands": total_hands,
        "bb100": round(bb100, 1),
        "profitable": total_profit > 0,
    }


def run_ab_test(
    num_trials: int = 16,
    hands: int = 1000,
    sessions: int = 3,
    label: str = "baseline",
    custom_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full A/B test suite and return summary."""
    results = []
    t0 = time.monotonic()

    for i in range(num_trials):
        seed = TRIAL_SEEDS[i] if i < len(TRIAL_SEEDS) else 2000 + i
        r = run_single_trial(i, seed, hands, sessions, custom_params)
        results.append(r)

        sign = "+" if r["bb100"] >= 0 else ""
        opps = ",".join(r["opponents"])
        print(f"  Trial {r['trial']:>2}/{num_trials}: {sign}{r['bb100']:>8.1f} BB/100 | {opps}",
              flush=True)

    elapsed = time.monotonic() - t0
    profitable_count = sum(1 for r in results if r["profitable"])
    bb100_list = [r["bb100"] for r in results]
    avg_bb100 = sum(bb100_list) / len(bb100_list)
    worst = min(bb100_list)
    best = max(bb100_list)

    # Median
    sorted_bb = sorted(bb100_list)
    mid = len(sorted_bb) // 2
    median = (sorted_bb[mid - 1] + sorted_bb[mid]) / 2 if len(sorted_bb) % 2 == 0 else sorted_bb[mid]

    summary = {
        "label": label,
        "num_trials": num_trials,
        "profitable": profitable_count,
        "profitable_pct": round(profitable_count / num_trials * 100, 1),
        "avg_bb100": round(avg_bb100, 1),
        "median_bb100": round(median, 1),
        "worst_bb100": round(worst, 1),
        "best_bb100": round(best, 1),
        "elapsed_sec": round(elapsed, 1),
        "results": results,
    }

    print(f"\n{'='*55}")
    print(f"  [{label}] Results: {num_trials} trials")
    print(f"{'='*55}")
    print(f"  Profitable : {profitable_count}/{num_trials} ({summary['profitable_pct']}%)")
    print(f"  Avg BB/100 : {avg_bb100:+.1f}")
    print(f"  Median     : {median:+.1f}")
    print(f"  Worst      : {worst:+.1f}")
    print(f"  Best       : {best:+.1f}")
    print(f"  Time       : {elapsed:.1f}s")
    print(f"{'='*55}\n", flush=True)

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="ProBot A/B Test")
    parser.add_argument("--trials", type=int, default=16, help="Number of trials")
    parser.add_argument("--hands", type=int, default=1000, help="Hands per session")
    parser.add_argument("--sessions", type=int, default=3, help="Sessions per trial")
    parser.add_argument("--label", type=str, default="baseline", help="Test label")
    args = parser.parse_args()

    run_ab_test(
        num_trials=args.trials,
        hands=args.hands,
        sessions=args.sessions,
        label=args.label,
    )


if __name__ == "__main__":
    main()
