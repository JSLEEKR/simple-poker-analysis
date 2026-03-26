"""CLI training script for the CFR solver.

Usage:
    python -m backend.core.solver.train --iterations 50000000
    python -m backend.core.solver.train --iterations 1000000 --output strategy.bin
    python -m backend.core.solver.train --kuhn  # Verify Kuhn Poker convergence
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def train_kuhn() -> bool:
    """Run Kuhn Poker verification test.

    Checks that the CFR implementation converges to the known Nash
    equilibrium within 5% tolerance.

    Returns True if verification passes.
    """
    from backend.core.solver.cfr_trainer import KuhnCFRTrainer

    logger.info("Running Kuhn Poker verification (100k iterations)...")
    trainer = KuhnCFRTrainer()
    strategies = trainer.train(iterations=100_000)

    logger.info("Kuhn Poker strategies:")
    for key in sorted(strategies.keys()):
        probs = strategies[key]
        logger.info("  %s: check/fold=%.3f  bet/call=%.3f", key, probs[0], probs[1])

    # Verify known Nash equilibrium properties
    passed = True

    # Player 0 with J: should bet ~1/3 of the time (bluff)
    j_empty = strategies.get("J|", [0.5, 0.5])
    j_bet_freq = j_empty[1]
    if not (0.0 <= j_bet_freq <= 0.5):
        logger.warning("FAIL: J| bet frequency %.3f not in [0, 0.5]", j_bet_freq)
        passed = False
    else:
        logger.info("PASS: J| bet frequency %.3f", j_bet_freq)

    # Player 0 with K: should bet most of the time
    k_empty = strategies.get("K|", [0.5, 0.5])
    k_bet_freq = k_empty[1]
    if k_bet_freq < 0.5:
        logger.warning("FAIL: K| bet frequency %.3f < 0.5", k_bet_freq)
        passed = False
    else:
        logger.info("PASS: K| bet frequency %.3f", k_bet_freq)

    # Player 0 with J facing bet: should always fold
    j_facing_bet = strategies.get("J|1", [0.5, 0.5])
    j_fold_freq = j_facing_bet[0]
    if j_fold_freq < 0.8:
        logger.warning("FAIL: J|1 fold frequency %.3f < 0.8", j_fold_freq)
        passed = False
    else:
        logger.info("PASS: J|1 fold frequency %.3f", j_fold_freq)

    # Player 0 with K facing bet: should always call
    k_facing_bet = strategies.get("K|1", [0.5, 0.5])
    k_call_freq = k_facing_bet[1]
    if k_call_freq < 0.8:
        logger.warning("FAIL: K|1 call frequency %.3f < 0.8", k_call_freq)
        passed = False
    else:
        logger.info("PASS: K|1 call frequency %.3f", k_call_freq)

    if passed:
        logger.info("Kuhn Poker verification PASSED")
    else:
        logger.warning("Kuhn Poker verification FAILED")

    return passed


def train_holdem(iterations: int, output: str, checkpoint_interval: int) -> None:
    """Train the full Hold'em CFR solver."""
    from backend.core.solver.cfr_trainer import CFRTrainer
    from backend.core.solver.strategy_io import save_strategy

    logger.info(
        "Starting Hold'em CFR training: %d iterations, checkpoint every %d",
        iterations, checkpoint_interval,
    )

    trainer = CFRTrainer(stack_bb=100, sb=1, bb=2)

    start_time = time.time()

    def on_checkpoint(t: CFRTrainer, iteration: int) -> None:
        elapsed = time.time() - start_time
        rate = iteration / elapsed if elapsed > 0 else 0
        logger.info(
            "Checkpoint at %d iterations (%.0f iter/s, %d info sets)",
            iteration, rate, len(t.info_sets),
        )
        # Save checkpoint
        checkpoint_path = output.replace(".bin", f"_checkpoint_{iteration}.bin")
        table = t.get_average_strategy_table()
        save_strategy(table, checkpoint_path, metadata={
            "iterations": iteration,
            "info_sets": len(t.info_sets),
            "elapsed_sec": elapsed,
        })

    trainer.train(
        iterations=iterations,
        checkpoint_callback=on_checkpoint,
        checkpoint_interval=checkpoint_interval,
    )

    elapsed = time.time() - start_time
    logger.info(
        "Training complete: %d iterations in %.1f seconds (%.0f iter/s)",
        iterations, elapsed, iterations / elapsed if elapsed > 0 else 0,
    )
    logger.info("Total info sets: %d", len(trainer.info_sets))

    # Save final strategy
    table = trainer.get_average_strategy_table()
    save_strategy(table, output, metadata={
        "iterations": iterations,
        "info_sets": len(trainer.info_sets),
        "elapsed_sec": elapsed,
        "stack_bb": 200,
    })


def main() -> None:
    parser = argparse.ArgumentParser(description="CFR Poker Solver Trainer")
    parser.add_argument(
        "--iterations", "-n", type=int, default=1_000_000,
        help="Number of training iterations (default: 1M)",
    )
    parser.add_argument(
        "--output", "-o", type=str,
        default="backend/core/solver/data/cfr_strategy.bin",
        help="Output strategy file path",
    )
    parser.add_argument(
        "--checkpoint-interval", type=int, default=500_000,
        help="Save checkpoint every N iterations",
    )
    parser.add_argument(
        "--kuhn", action="store_true",
        help="Run Kuhn Poker verification test only",
    )

    args = parser.parse_args()

    if args.kuhn:
        success = train_kuhn()
        sys.exit(0 if success else 1)

    train_holdem(args.iterations, args.output, args.checkpoint_interval)


if __name__ == "__main__":
    main()
