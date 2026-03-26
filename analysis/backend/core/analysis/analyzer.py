"""Bot behavior anomaly analyzer.

Processes tournament logs produced by BotTestRunner and detects
suspicious patterns in bot play.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from backend.core.simulation.schemas import (
    Anomaly,
    AnomalyType,
    AnalysisReport,
    HandLog,
    TournamentLog,
)
from backend.core.engine.deck import Card
from backend.core.engine.hand_evaluator import HandRank, _TB_MULT, fast_hand_rank

logger = logging.getLogger(__name__)

_setattr = object.__setattr__
_FROZEN_EMPTY: frozenset[str] = frozenset()


def _make_anomaly(**kw: Any) -> Anomaly:
    """Create Anomaly without Pydantic validation (internal fast path)."""
    obj = Anomaly.__new__(Anomaly)
    _setattr(obj, "__dict__", kw)
    _setattr(obj, "__pydantic_fields_set__", _FROZEN_EMPTY)
    _setattr(obj, "__pydantic_extra__", None)
    return obj


# ── Starting hand categories ────────────────────────────────────

_PREMIUM_HANDS: set[str] = {
    "AA", "KK", "QQ", "JJ", "TT",
    "AKs", "AQs", "AJs", "KQs", "AKo",
}

_STRONG_HANDS: set[str] = _PREMIUM_HANDS | {
    "99", "88", "ATs", "KJs", "AQo", "KQo",
    "QJs", "KTs", "AJo", "JTs", "77",
}


def _cards_to_notation(hole_cards: list[str]) -> str:
    """Convert e.g. ['As', 'Kh'] → 'AKo', ['Td', 'Tc'] → 'TT'."""
    if len(hole_cards) != 2:
        return "unknown"
    try:
        c1 = Card.from_str(hole_cards[0])
        c2 = Card.from_str(hole_cards[1])
    except (ValueError, IndexError):
        return "unknown"

    r1, r2 = max(c1.rank, c2.rank), min(c1.rank, c2.rank)
    rank_map = {
        14: "A", 13: "K", 12: "Q", 11: "J", 10: "T",
        9: "9", 8: "8", 7: "7", 6: "6", 5: "5",
        4: "4", 3: "3", 2: "2",
    }
    label = rank_map[r1] + rank_map[r2]
    if r1 == r2:
        return label
    return label + ("s" if c1.suit == c2.suit else "o")


_MISSING = object()
_eval_rank_cache: dict[tuple[str, ...], HandRank | None] = {}

# Pre-cache all 52 Card objects to avoid repeated from_str + dataclass creation
_card_obj_cache: dict[str, Card] = {}
for _s in [
    f"{r}{s}"
    for s in "shdc"
    for r in "23456789TJQKA"
]:
    _card_obj_cache[_s] = Card.from_str(_s)


def _eval_rank(hole: list[str], community: list[str]) -> HandRank | None:
    """Evaluate hand strength; returns None on failure.  Results are cached.

    Uses fast_hand_rank (integer-only, no object allocation) for speed.
    """
    if len(hole) != 2 or len(community) < 3:
        return None
    key = (hole[0], hole[1], *community)
    cached = _eval_rank_cache.get(key, _MISSING)
    if cached is not _MISSING:
        return cached  # type: ignore[return-value]
    try:
        cards = [_card_obj_cache[c] for c in hole] + [_card_obj_cache[c] for c in community]
        int_rank = fast_hand_rank(cards)
        result: HandRank | None = HandRank(int_rank // _TB_MULT)
    except Exception:
        result = None
    _eval_rank_cache[key] = result
    return result


def _is_board_flush(hole: list[str], community: list[str]) -> bool:
    """True if flush comes entirely from community (player has no suit)."""
    if len(community) < 5:
        return False
    try:
        comm_cards = [Card.from_str(c) for c in community]
        from collections import Counter
        suit_counts = Counter(c.suit for c in comm_cards)
        flush_suit = None
        for suit, count in suit_counts.items():
            if count >= 5:
                flush_suit = suit
                break
        if flush_suit is None:
            return False
        hole_cards = [Card.from_str(c) for c in hole]
        return not any(c.suit == flush_suit for c in hole_cards)
    except Exception:
        return False


def _is_board_trips(hole: list[str], community: list[str]) -> bool:
    """True if trips come from community (player doesn't hold the rank)."""
    try:
        comm_cards = [Card.from_str(c) for c in community]
        from collections import Counter
        rank_counts = Counter(c.rank for c in comm_cards)
        trip_ranks = {r for r, cnt in rank_counts.items() if cnt >= 3}
        if not trip_ranks:
            return False
        hole_cards = [Card.from_str(c) for c in hole]
        return not any(c.rank in trip_ranks for c in hole_cards)
    except Exception:
        return False


def _community_at_street(hand: HandLog, street: str) -> list[str]:
    """Return community cards visible at the given street."""
    cc = hand.community_cards
    if street == "preflop":
        return []
    if street == "flop":
        return cc[:3] if len(cc) >= 3 else list(cc)
    if street == "turn":
        return cc[:4] if len(cc) >= 4 else list(cc)
    return cc[:5] if len(cc) >= 5 else list(cc)


# ── Analyzer class ──────────────────────────────────────────────


class BotTestAnalyzer:
    """Analyzes a TournamentLog and produces an AnalysisReport."""

    def __init__(self, tournament_log: TournamentLog) -> None:
        self.log = tournament_log
        self.anomalies: list[Anomaly] = []
        # Pre-built per-hand lookup (updated in detect_anomalies loop)
        self._sp: dict[int, Any] = {}

    def detect_anomalies(self) -> list[Anomaly]:
        """Run anomaly detection only (skip expensive bot_stats computation).

        Collects tournament-wide stats (bluffing patterns, passivity) in the
        same loop as per-hand checks to avoid redundant iterations.
        """
        # Tournament-wide accumulators
        bluff_agg: dict[str, dict[str, Any]] = defaultdict(lambda: {
            "name": "", "bot_type": "",
            "total_raises": 0, "raises_with_air": 0, "total_actions": 0,
        })
        passive_agg: dict[str, dict[str, Any]] = defaultdict(lambda: {
            "name": "", "bot_type": "",
            "postflop_actions": 0, "postflop_raises": 0,
        })

        for hand in self.log.hands:
            self._sp = {p.seat: p for p in hand.players}
            self._check_fold_monster(hand)
            self._check_no_raise_premium(hand)
            self._check_fold_to_small_bet(hand)
            self._check_call_with_air(hand)
            self._check_nuts_river(hand)
            self._check_limp_premium(hand)
            self._check_overbet_weak(hand)
            self._check_bad_allin_call(hand)

            # Collect tournament-wide data in same loop (avoid extra iterations)
            for action in hand.actions:
                key = action.player_name
                street = action.street

                # Passive postflop tracking
                if street != "preflop":
                    pa = passive_agg[key]
                    pa["name"] = key
                    pa["bot_type"] = action.bot_type
                    pa["postflop_actions"] += 1
                    if action.action_type in ("raise", "allin"):
                        pa["postflop_raises"] += 1

                # Bluffing pattern tracking
                player = self._sp.get(action.seat)
                if player is not None and player.hole_cards:
                    ba = bluff_agg[key]
                    ba["name"] = key
                    ba["bot_type"] = action.bot_type
                    ba["total_actions"] += 1
                    if action.action_type in ("raise", "allin"):
                        ba["total_raises"] += 1
                        community = _community_at_street(hand, street)
                        if community:
                            rank = _eval_rank(player.hole_cards, community)
                            if rank is not None and rank <= HandRank.HIGH_CARD:
                                ba["raises_with_air"] += 1

        # Finalize tournament-wide checks (no more hand iteration)
        self._finalize_bluffing_patterns(bluff_agg)
        self._finalize_passive_postflop(passive_agg)
        return self.anomalies

    def analyze(self) -> AnalysisReport:
        self.detect_anomalies()

        by_type: dict[str, int] = defaultdict(int)
        by_bot: dict[str, int] = defaultdict(int)
        for a in self.anomalies:
            by_type[a.anomaly_type.value] += 1
            by_bot[a.player_name] += 1

        return AnalysisReport(
            test_id=getattr(self.log, "test_id", "unknown"),
            total_hands=self.log.total_hands,
            total_anomalies=len(self.anomalies),
            anomalies_by_type=dict(by_type),
            anomalies_by_bot=dict(by_bot),
            anomalies=self.anomalies,
            bot_stats=self._compute_bot_stats(),
            reentry_diagnostics=self._compute_reentry_diagnostics(),
        )

    # ── per-hand checks ─────────────────────────────────────────

    def _check_fold_monster(self, hand: HandLog) -> None:
        """Folding premium hands preflop or trips+ postflop."""
        for action in hand.actions:
            if action.action_type != "fold":
                continue
            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue

            community = _community_at_street(hand, action.street)

            if not community:
                # Preflop
                label = _cards_to_notation(player.hole_cards)
                if label in _PREMIUM_HANDS:
                    self.anomalies.append(_make_anomaly(
                        anomaly_type=AnomalyType.FOLD_MONSTER,
                        severity="high",
                        hand_number=hand.hand_number,
                        seat=action.seat,
                        player_name=action.player_name,
                        bot_type=action.bot_type,
                        description=f"Folded premium hand {label} preflop",
                        context={
                            "hole_cards": player.hole_cards,
                            "starting_hand": label,
                            "street": action.street,
                            "reasoning": action.reasoning,
                        },
                    ))
            else:
                # Postflop
                rank = _eval_rank(player.hole_cards, community)
                if rank is not None and rank >= HandRank.THREE_OF_A_KIND:
                    # Filter out false positives: board-only hands
                    if rank == HandRank.FLUSH and _is_board_flush(
                        player.hole_cards, community,
                    ):
                        continue  # Board flush — player has no flush suit
                    if rank == HandRank.THREE_OF_A_KIND and _is_board_trips(
                        player.hole_cards, community,
                    ):
                        continue  # Board trips — player has weak kicker only
                    self.anomalies.append(_make_anomaly(
                        anomaly_type=AnomalyType.FOLD_MONSTER,
                        severity="high",
                        hand_number=hand.hand_number,
                        seat=action.seat,
                        player_name=action.player_name,
                        bot_type=action.bot_type,
                        description=f"Folded {rank.name} on {action.street}",
                        context={
                            "hole_cards": player.hole_cards,
                            "community": community,
                            "hand_rank": rank.name,
                            "street": action.street,
                            "reasoning": action.reasoning,
                        },
                    ))

    def _check_no_raise_premium(self, hand: HandLog) -> None:
        """Not raising with top-tier hands preflop.

        Calling premium in 3bet/4bet pots is GTO-correct, so skip those.
        Only flag when the hand is calling a single open-raise with AA/KK
        or similar (first raise scenario).
        """
        # Count preflop raises to detect 3bet/4bet pots
        preflop_raises = [
            a for a in hand.actions
            if a.street == "preflop" and a.action_type in ("raise", "allin")
        ]

        for action in hand.actions:
            if action.street != "preflop":
                continue
            if action.action_type in ("raise", "allin"):
                continue

            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue

            label = _cards_to_notation(player.hole_cards)
            if label not in _PREMIUM_HANDS:
                continue

            if action.action_type in ("call", "check"):
                # Skip if calling in a 3bet/4bet pot (GTO-correct)
                raises_before = [
                    r for r in preflop_raises
                    if r.action_order < action.action_order
                ]
                if len(raises_before) >= 2:
                    continue  # Already 3bet+ pot — calling is standard

                # Skip if reasoning indicates 3bet/4bet context
                reason = (action.reasoning or "").lower()
                if any(kw in reason for kw in (
                    "3bet", "4bet", "vs-3bet", "vs-4bet",
                    "call-3bet", "call-4bet", "hu-vs-3bet",
                )):
                    continue

                # Only flag AA/KK as high severity; others as low
                severity = "high" if label in ("AA", "KK") else "low"
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.NO_RAISE_PREMIUM,
                    severity=severity,
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Only {action.action_type}ed with {label} preflop",
                    context={
                        "hole_cards": player.hole_cards,
                        "starting_hand": label,
                        "action": action.action_type,
                        "street": "preflop",
                        "valid_actions": action.valid_actions,
                        "reasoning": action.reasoning,
                    },
                ))

    def _check_fold_to_small_bet(self, hand: HandLog) -> None:
        """Folding a made hand to a tiny bet (< 1/3 pot)."""
        for action in hand.actions:
            if action.action_type != "fold" or action.pot_at_time <= 0:
                continue

            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue

            # Find last raise/allin before this fold
            preceding = [
                a for a in hand.actions
                if a.action_order < action.action_order
                and a.action_type in ("raise", "allin")
            ]
            if not preceding:
                continue

            last_bet = preceding[-1]
            ratio = last_bet.amount / max(action.pot_at_time, 1)
            if ratio > 0.33:
                continue

            community = _community_at_street(hand, action.street)
            rank = _eval_rank(player.hole_cards, community) if community else None
            if rank is not None and rank >= HandRank.PAIR:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.FOLD_TO_SMALL_BET,
                    severity="medium",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Folded {rank.name} to {ratio:.0%}-pot bet",
                    context={
                        "hole_cards": player.hole_cards,
                        "community": community,
                        "hand_rank": rank.name,
                        "bet_amount": last_bet.amount,
                        "pot": action.pot_at_time,
                        "ratio": round(ratio, 2),
                        "street": action.street,
                        "reasoning": action.reasoning,
                    },
                ))

    def _check_call_with_air(self, hand: HandLog) -> None:
        """Calling a big bet postflop with only high card."""
        for action in hand.actions:
            if action.action_type != "call" or action.street == "preflop":
                continue

            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue

            community = _community_at_street(hand, action.street)
            if not community:
                continue

            rank = _eval_rank(player.hole_cards, community)
            if rank is None or rank > HandRank.HIGH_CARD:
                continue

            if action.pot_at_time > 0 and action.amount > action.pot_at_time * 0.5:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.CALL_WITH_AIR,
                    severity="low",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Called with {rank.name} on {action.street}",
                    context={
                        "hole_cards": player.hole_cards,
                        "community": community,
                        "hand_rank": rank.name,
                        "call_amount": action.amount,
                        "pot": action.pot_at_time,
                        "street": action.street,
                        "reasoning": action.reasoning,
                    },
                ))

    # ── tournament-wide checks ──────────────────────────────────

    def _finalize_bluffing_patterns(self, agg: dict[str, dict[str, Any]]) -> None:
        """Detect bots that never or always bluff from pre-accumulated data."""
        for stats in agg.values():
            total = stats["total_actions"]
            raises = stats["total_raises"]
            bluffs = stats["raises_with_air"]

            if total < 20:
                continue

            if raises > 10 and bluffs == 0:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.NEVER_BLUFF,
                    severity="low",
                    hand_number=0,
                    seat=0,
                    player_name=stats["name"],
                    bot_type=stats["bot_type"],
                    description=f"Never bluffed in {raises} raises",
                    context={
                        "total_raises": raises,
                        "bluffs": bluffs,
                        "total_actions": total,
                    },
                ))

            if raises > 5 and bluffs / max(raises, 1) > 0.8:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.ALWAYS_BLUFF,
                    severity="medium",
                    hand_number=0,
                    seat=0,
                    player_name=stats["name"],
                    bot_type=stats["bot_type"],
                    description=f"Bluffed {bluffs}/{raises} raises ({bluffs / raises:.0%})",
                    context={
                        "total_raises": raises,
                        "bluffs": bluffs,
                        "total_actions": total,
                    },
                ))

    # ── new per-hand checks ────────────────────────────────────

    def _check_nuts_river(self, hand: HandLog) -> None:
        """Checking behind with a very strong hand on the river."""
        for action in hand.actions:
            if action.action_type != "check" or action.street != "river":
                continue
            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue
            community = _community_at_street(hand, "river")
            if len(community) < 5:
                continue
            rank = _eval_rank(player.hole_cards, community)
            if rank is not None and rank >= HandRank.FLUSH:
                # Ensure it's not a board flush
                if rank == HandRank.FLUSH and _is_board_flush(player.hole_cards, community):
                    continue
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.CHECK_NUTS_RIVER,
                    severity="medium",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Checked {rank.name} on river (missed value)",
                    context={
                        "hole_cards": player.hole_cards,
                        "community": community,
                        "hand_rank": rank.name,
                        "street": action.street,
                        "reasoning": action.reasoning,
                    },
                ))

    def _check_limp_premium(self, hand: HandLog) -> None:
        """Open-limping (just calling BB) with premium hands preflop."""
        # Find all preflop actions to determine if anyone raised before
        preflop_actions = [a for a in hand.actions if a.street == "preflop"]
        for action in preflop_actions:
            if action.action_type != "call":
                continue
            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue
            # Check if this is an open-limp (no raise before this action)
            raises_before = [
                a for a in preflop_actions
                if a.action_order < action.action_order
                and a.action_type in ("raise", "allin")
            ]
            if raises_before:
                continue  # Calling a raise, not limping
            # Check position: skip BB/SB (they posted blinds)
            pos = player.position or ""
            if pos in ("BB",):
                continue  # BB checking is not limping
            label = _cards_to_notation(player.hole_cards)
            if label in {"AA", "KK", "QQ"}:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.LIMP_PREMIUM,
                    severity="high" if label in ("AA", "KK") else "medium",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Open-limped with {label} preflop",
                    context={
                        "hole_cards": player.hole_cards,
                        "starting_hand": label,
                        "position": pos,
                        "street": "preflop",
                        "reasoning": action.reasoning,
                    },
                ))

    def _check_overbet_weak(self, hand: HandLog) -> None:
        """Betting more than 2x pot with a truly weak hand (no overcards)."""
        for action in hand.actions:
            if action.action_type not in ("raise", "allin") or action.street == "preflop":
                continue
            if action.pot_at_time <= 0 or action.amount <= action.pot_at_time * 3:
                continue  # Not a significant overbet (3x pot is standard sizing)
            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue
            community = _community_at_street(hand, action.street)
            if not community:
                continue
            rank = _eval_rank(player.hole_cards, community)
            if rank is not None and rank <= HandRank.HIGH_CARD:
                # Skip if hole cards contain A, K, or Q (reasonable to c-bet)
                try:
                    hole_cards = [Card.from_str(c) for c in player.hole_cards]
                    max_rank = max(c.rank for c in hole_cards)
                    if max_rank >= 12:  # Q=12, K=13, A=14
                        continue
                except Exception:
                    continue
                ratio = action.amount / max(action.pot_at_time, 1)
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.OVERBET_WEAK,
                    severity="medium",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Overbet {ratio:.1f}x pot with {rank.name} on {action.street}",
                    context={
                        "hole_cards": player.hole_cards,
                        "community": community,
                        "hand_rank": rank.name,
                        "bet_amount": action.amount,
                        "pot": action.pot_at_time,
                        "ratio": round(ratio, 2),
                        "street": action.street,
                        "reasoning": action.reasoning,
                    },
                ))

    def _check_bad_allin_call(self, hand: HandLog) -> None:
        """Calling an all-in with a weak hand and losing at showdown."""
        # Find all-in actions
        allin_actions = [a for a in hand.actions if a.action_type == "allin"]
        if not allin_actions:
            return
        allin_seats = {a.seat for a in allin_actions}

        # Find calls that follow an all-in (opponent calls all-in)
        for i, action in enumerate(hand.actions):
            if action.action_type != "call":
                continue
            # Check if a preceding action in same street was all-in
            has_allin_before = False
            for j in range(i - 1, -1, -1):
                prev = hand.actions[j]
                if prev.street != action.street:
                    break
                if prev.action_type == "allin" and prev.seat != action.seat:
                    has_allin_before = True
                    break
            if not has_allin_before:
                continue

            player = self._sp.get(action.seat)
            if player is None or not player.hole_cards:
                continue
            if player.is_winner:
                continue  # Won — not a bad call

            # Check hand strength
            community = _community_at_street(hand, action.street)
            if action.street == "preflop":
                label = _cards_to_notation(player.hole_cards)
                # Flag if calling all-in with non-premium preflop
                if label in _PREMIUM_HANDS:
                    continue  # Premium hand — calling is fine
                loss = player.stack_before - player.stack_after
                if loss <= 0:
                    continue
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.BAD_ALLIN_CALL,
                    severity="high" if loss > player.stack_before * 0.5 else "medium",
                    hand_number=hand.hand_number,
                    seat=action.seat,
                    player_name=action.player_name,
                    bot_type=action.bot_type,
                    description=f"Called all-in with {label} preflop, lost {loss:,}",
                    context={
                        "hole_cards": player.hole_cards,
                        "starting_hand": label,
                        "street": action.street,
                        "loss": loss,
                        "reasoning": action.reasoning,
                    },
                ))
            elif community:
                rank = _eval_rank(player.hole_cards, community)
                if rank is not None and rank <= HandRank.PAIR:
                    loss = player.stack_before - player.stack_after
                    if loss <= 0:
                        continue
                    self.anomalies.append(_make_anomaly(
                        anomaly_type=AnomalyType.BAD_ALLIN_CALL,
                        severity="high" if loss > player.stack_before * 0.5 else "medium",
                        hand_number=hand.hand_number,
                        seat=action.seat,
                        player_name=action.player_name,
                        bot_type=action.bot_type,
                        description=(
                            f"Called all-in with {rank.name} on {action.street}, "
                            f"lost {loss:,}"
                        ),
                        context={
                            "hole_cards": player.hole_cards,
                            "community": community,
                            "hand_rank": rank.name,
                            "street": action.street,
                            "loss": loss,
                            "reasoning": action.reasoning,
                        },
                    ))

    # ── tournament-wide new checks ────────────────────────────

    def _finalize_passive_postflop(self, agg: dict[str, dict[str, Any]]) -> None:
        """Detect extreme passivity from pre-accumulated data."""
        for stats in agg.values():
            total = stats["postflop_actions"]
            raises = stats["postflop_raises"]
            if total < 30:
                continue
            aggression = raises / total
            if aggression < 0.05:
                self.anomalies.append(_make_anomaly(
                    anomaly_type=AnomalyType.PASSIVE_POSTFLOP,
                    severity="low",
                    hand_number=0,
                    seat=0,
                    player_name=stats["name"],
                    bot_type=stats["bot_type"],
                    description=(
                        f"Only raised {raises}/{total} postflop actions "
                        f"({aggression:.1%} aggression)"
                    ),
                    context={
                        "postflop_actions": total,
                        "postflop_raises": raises,
                        "aggression_pct": round(aggression * 100, 1),
                    },
                ))

    # ── aggregate statistics ────────────────────────────────────

    def _compute_bot_stats(self) -> dict[str, dict]:
        stats: dict[str, dict] = defaultdict(lambda: {
            "hands_played": 0,
            "hands_won": 0,
            "folds": 0,
            "calls": 0,
            "raises": 0,
            "allins": 0,
            "total_wagered": 0,
            "showdowns": 0,
            "showdown_wins": 0,
            # Preflop stats for VPIP/PFR/3bet
            "preflop_opportunities": 0,  # hands where player had action
            "vpip_count": 0,  # voluntarily put chips in pot preflop
            "pfr_count": 0,   # preflop raise
            "preflop_3bet_opps": 0,  # opportunities to 3bet
            "preflop_3bet_count": 0,  # actual 3bets
            # Postflop aggression
            "postflop_bets_raises": 0,
            "postflop_calls": 0,
            # All-in by stack depth (bb multiples)
            "allin_by_depth": {"0-5bb": 0, "5-15bb": 0, "15-30bb": 0, "30-50bb": 0, "50bb+": 0},
        })

        for hand in self.log.hands:
            bb = hand.big_blind or 200
            player_map = {p.seat: p for p in hand.players}

            # Track which seats had preflop action and what happened
            preflop_raise_count = 0
            seats_with_preflop_action: set[int] = set()

            for player in hand.players:
                s = stats[player.name]
                s["hands_played"] += 1
                if player.is_winner:
                    s["hands_won"] += 1
                if player.went_to_showdown:
                    s["showdowns"] += 1
                    if player.is_winner:
                        s["showdown_wins"] += 1

            for action in hand.actions:
                s = stats[action.player_name]
                atype = action.action_type

                if atype == "fold":
                    s["folds"] += 1
                elif atype == "call":
                    s["calls"] += 1
                    s["total_wagered"] += action.amount
                elif atype == "raise":
                    s["raises"] += 1
                    s["total_wagered"] += action.amount
                elif atype == "allin":
                    s["allins"] += 1
                    s["total_wagered"] += action.amount

                # Preflop VPIP/PFR/3bet tracking
                if action.street == "preflop":
                    if action.seat not in seats_with_preflop_action:
                        seats_with_preflop_action.add(action.seat)
                        s["preflop_opportunities"] += 1

                    if atype in ("call", "raise", "allin"):
                        s["vpip_count"] += 1
                    if atype in ("raise", "allin"):
                        s["pfr_count"] += 1
                        if preflop_raise_count == 1:
                            s["preflop_3bet_count"] += 1
                        preflop_raise_count += 1
                    # 3bet opportunity: someone raised and you act after
                    if preflop_raise_count == 1 and atype != "raise":
                        s["preflop_3bet_opps"] += 1
                    elif preflop_raise_count == 1 and atype == "raise":
                        s["preflop_3bet_opps"] += 1  # counted above too

                # Postflop aggression
                if action.street != "preflop":
                    if atype in ("raise", "allin"):
                        s["postflop_bets_raises"] += 1
                    elif atype == "call":
                        s["postflop_calls"] += 1

                # All-in by stack depth
                if atype == "allin" and bb > 0:
                    stack_bb = action.stack_at_time / bb
                    if stack_bb <= 5:
                        s["allin_by_depth"]["0-5bb"] += 1
                    elif stack_bb <= 15:
                        s["allin_by_depth"]["5-15bb"] += 1
                    elif stack_bb <= 30:
                        s["allin_by_depth"]["15-30bb"] += 1
                    elif stack_bb <= 50:
                        s["allin_by_depth"]["30-50bb"] += 1
                    else:
                        s["allin_by_depth"]["50bb+"] += 1

        # Compute derived percentages
        for s in stats.values():
            opps = s["preflop_opportunities"]
            s["vpip_pct"] = round(s["vpip_count"] / opps * 100, 1) if opps > 0 else 0.0
            s["pfr_pct"] = round(s["pfr_count"] / opps * 100, 1) if opps > 0 else 0.0
            three_opps = s["preflop_3bet_opps"]
            s["threeb_pct"] = round(s["preflop_3bet_count"] / three_opps * 100, 1) if three_opps > 0 else 0.0
            pf_calls = s["postflop_calls"]
            s["aggression_factor"] = round(s["postflop_bets_raises"] / pf_calls, 2) if pf_calls > 0 else 0.0
            s["wtsd_pct"] = round(s["showdowns"] / s["hands_played"] * 100, 1) if s["hands_played"] > 0 else 0.0
            sd_wins = s["showdown_wins"]
            s["wssd_pct"] = round(sd_wins / s["showdowns"] * 100, 1) if s["showdowns"] > 0 else 0.0

        return dict(stats)

    # ── re-entry diagnostics ─────────────────────────────────────

    def _compute_reentry_diagnostics(self) -> dict:
        """Compute re-entry focused diagnostics from tournament log.

        Returns a dict with:
        - summary: overall re-entry statistics
        - per_bot: per-bot entry counts, survival, bust analysis
        - bust_analysis: how busts happen (stack depth, blind level, hand type)
        - level_distribution: re-entries per blind level
        """
        log = self.log
        if not log.reentry_events and log.total_entries == 0:
            return {}

        # ── 1. Summary ──
        total_entries = log.total_entries
        total_reentries = len(log.reentry_events)
        num_bots = len(log.per_player_entries) if log.per_player_entries else 0

        summary = {
            "total_entries": total_entries,
            "total_reentries": total_reentries,
            "num_bots": num_bots,
            "avg_entries_per_bot": round(total_entries / num_bots, 1) if num_bots > 0 else 0,
        }

        # ── 2. Per-bot entry stats ──
        per_bot: dict[str, dict] = {}
        if log.per_player_entries:
            for seat_str, count in log.per_player_entries.items():
                seat = int(seat_str) if isinstance(seat_str, str) else seat_str
                # Find bot name from hands
                name = f"Seat {seat}"
                for hand in log.hands[:5]:
                    for p in hand.players:
                        if p.seat == seat:
                            name = p.name
                            break
                    if name != f"Seat {seat}":
                        break
                per_bot[name] = {"seat": seat, "entries": count}

        # ── 3. Bust analysis from hand logs ──
        # Track busts: when a player's stack_after = 0
        bust_events: list[dict] = []
        for hand in log.hands:
            bb = hand.big_blind or 200
            for player in hand.players:
                if player.stack_after == 0 and player.stack_before > 0:
                    stack_bb = player.stack_before / bb
                    # Find the last action this player took in this hand
                    last_action = None
                    for act in reversed(hand.actions):
                        if act.seat == player.seat:
                            last_action = act
                            break
                    bust_events.append({
                        "seat": player.seat,
                        "name": player.name,
                        "hand_number": hand.hand_number,
                        "blind_level": hand.blind_level,
                        "stack_before_bb": round(stack_bb, 1),
                        "action_type": last_action.action_type if last_action else "unknown",
                        "hole_cards": player.hole_cards,
                        "hand_rank": player.hand_rank_name or "unknown",
                    })

        # Stack depth buckets at bust
        depth_buckets = {"0-5bb": 0, "5-15bb": 0, "15-30bb": 0, "30-50bb": 0, "50-100bb": 0, "100bb+": 0}
        for b in bust_events:
            d = b["stack_before_bb"]
            if d <= 5:
                depth_buckets["0-5bb"] += 1
            elif d <= 15:
                depth_buckets["5-15bb"] += 1
            elif d <= 30:
                depth_buckets["15-30bb"] += 1
            elif d <= 50:
                depth_buckets["30-50bb"] += 1
            elif d <= 100:
                depth_buckets["50-100bb"] += 1
            else:
                depth_buckets["100bb+"] += 1

        # Bust action distribution
        bust_by_action: dict[str, int] = defaultdict(int)
        for b in bust_events:
            bust_by_action[b["action_type"]] += 1

        # Bust by blind level
        bust_by_level: dict[int, int] = defaultdict(int)
        for b in bust_events:
            bust_by_level[b["blind_level"]] += 1

        # ── 4. Re-entry level distribution ──
        reentry_by_level: dict[int, int] = defaultdict(int)
        for ev in log.reentry_events:
            reentry_by_level[ev.get("blind_level", 0)] += 1

        # ── 5. Survival analysis ──
        # Track hands survived per entry using entry_count changes
        # Approximate: count hands each player participates in per entry
        per_bot_hands: dict[str, list[int]] = defaultdict(list)
        current_entry: dict[str, int] = {}  # name -> entry_count at last seen
        current_streak: dict[str, int] = {}  # name -> hands since last entry

        for hand in log.hands:
            for player in hand.players:
                name = player.name
                ec = player.entry_count
                prev_ec = current_entry.get(name, 0)

                if ec != prev_ec:
                    # New entry detected
                    if prev_ec > 0 and name in current_streak:
                        per_bot_hands[name].append(current_streak[name])
                    current_entry[name] = ec
                    current_streak[name] = 1
                else:
                    current_streak[name] = current_streak.get(name, 0) + 1

        # Flush remaining streaks
        for name, streak in current_streak.items():
            if streak > 0:
                per_bot_hands[name].append(streak)

        survival_stats: dict[str, dict] = {}
        for name, streaks in per_bot_hands.items():
            if streaks:
                survival_stats[name] = {
                    "total_entries": len(streaks),
                    "avg_survival_hands": round(sum(streaks) / len(streaks), 1),
                    "min_survival": min(streaks),
                    "max_survival": max(streaks),
                    "median_survival": sorted(streaks)[len(streaks) // 2],
                }

        # ── 6. Quick bust rate (≤5 hands after entry) ──
        quick_busts = 0
        total_busts = len(bust_events)
        for name, streaks in per_bot_hands.items():
            for s in streaks[:-1]:  # exclude final (game-end) streak
                if s <= 5:
                    quick_busts += 1

        bust_analysis = {
            "total_busts": total_busts,
            "bust_by_stack_depth": dict(depth_buckets),
            "bust_by_action": dict(bust_by_action),
            "bust_by_level": {str(k): v for k, v in sorted(bust_by_level.items())},
            "quick_bust_count": quick_busts,
            "quick_bust_pct": round(quick_busts / max(total_busts, 1) * 100, 1),
            "deep_stack_bust_count": depth_buckets["50-100bb"] + depth_buckets["100bb+"],
            "deep_stack_bust_pct": round(
                (depth_buckets["50-100bb"] + depth_buckets["100bb+"]) / max(total_busts, 1) * 100, 1
            ),
        }

        return {
            "summary": summary,
            "per_bot": per_bot,
            "bust_analysis": bust_analysis,
            "reentry_by_level": {str(k): v for k, v in sorted(reentry_by_level.items())},
            "survival_stats": survival_stats,
        }
