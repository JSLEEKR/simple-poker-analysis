"""Lightweight bot helper — generates action recommendations for human players.

Uses hand strength + pot odds to rank actions.
- Preflop: static equity lookup table.
- Flop/Turn: Monte Carlo equity (accounts for draws and remaining cards).
- River: Exact board percentile (no cards to come).
Does NOT run the full solver or range tables — keeps latency minimal.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from backend.core.bots.hand_strength import board_hand_percentile, monte_carlo_hand_strength
from backend.core.engine.actions import ActionType
from backend.core.engine.game_state import GameEngine, Street

if TYPE_CHECKING:
    from backend.core.engine.game_state import GameState

logger = logging.getLogger(__name__)

# Simple preflop hand strength table (approximate percentile vs random hand)
_PREFLOP_STRENGTH: dict[str, float] = {
    "AA": 0.98, "KK": 0.95, "QQ": 0.92, "JJ": 0.88, "TT": 0.83,
    "99": 0.77, "88": 0.72, "77": 0.67, "66": 0.63, "55": 0.60,
    "44": 0.57, "33": 0.54, "22": 0.51,
    "AKs": 0.90, "AQs": 0.86, "AJs": 0.82, "ATs": 0.79, "A9s": 0.73,
    "A8s": 0.71, "A7s": 0.69, "A6s": 0.67, "A5s": 0.68, "A4s": 0.66,
    "A3s": 0.65, "A2s": 0.63,
    "AKo": 0.87, "AQo": 0.83, "AJo": 0.79, "ATo": 0.76, "A9o": 0.68,
    "A8o": 0.66, "A7o": 0.64, "A6o": 0.62, "A5o": 0.63, "A4o": 0.61,
    "A3o": 0.60, "A2o": 0.58,
    "KQs": 0.84, "KJs": 0.80, "KTs": 0.78, "K9s": 0.72, "K8s": 0.68,
    "K7s": 0.66, "K6s": 0.64, "K5s": 0.62, "K4s": 0.61, "K3s": 0.60,
    "K2s": 0.59,
    "KQo": 0.80, "KJo": 0.76, "KTo": 0.74, "K9o": 0.67, "K8o": 0.62,
    "K7o": 0.60, "K6o": 0.58, "K5o": 0.57, "K4o": 0.56, "K3o": 0.55,
    "K2o": 0.54,
    "QJs": 0.78, "QTs": 0.76, "Q9s": 0.70, "Q8s": 0.66, "Q7s": 0.63,
    "Q6s": 0.62, "Q5s": 0.60, "Q4s": 0.59, "Q3s": 0.58, "Q2s": 0.57,
    "QJo": 0.74, "QTo": 0.72, "Q9o": 0.65, "Q8o": 0.60, "Q7o": 0.57,
    "JTs": 0.76, "J9s": 0.70, "J8s": 0.66, "J7s": 0.62,
    "JTo": 0.72, "J9o": 0.65, "J8o": 0.60,
    "T9s": 0.72, "T8s": 0.67, "T7s": 0.63,
    "T9o": 0.67, "T8o": 0.62,
    "98s": 0.68, "97s": 0.64, "96s": 0.60,
    "98o": 0.63, "97o": 0.58,
    "87s": 0.65, "86s": 0.61, "85s": 0.57,
    "87o": 0.60, "86o": 0.55,
    "76s": 0.63, "75s": 0.59, "74s": 0.55,
    "76o": 0.57, "75o": 0.53,
    "65s": 0.61, "64s": 0.57, "63s": 0.53,
    "65o": 0.55, "64o": 0.51,
    "54s": 0.59, "53s": 0.55, "52s": 0.52,
    "54o": 0.53,
    "43s": 0.55, "42s": 0.52,
    "32s": 0.52,
}

_RANK_CHAR: dict[int, str] = {
    14: "A", 13: "K", 12: "Q", 11: "J", 10: "T",
    9: "9", 8: "8", 7: "7", 6: "6", 5: "5", 4: "4", 3: "3", 2: "2",
}


def _hole_to_notation(hole: tuple) -> str:
    """Convert two hole Card objects to canonical notation like 'AKs'."""
    c1, c2 = hole[0], hole[1]
    r1, r2 = c1.rank, c2.rank
    hi, lo = max(r1, r2), min(r1, r2)
    hi_c = _RANK_CHAR.get(hi, "?")
    lo_c = _RANK_CHAR.get(lo, "?")
    if hi == lo:
        return f"{hi_c}{lo_c}"
    if c1.suit == c2.suit:
        return f"{hi_c}{lo_c}s"
    return f"{hi_c}{lo_c}o"


def _preflop_strength(hole: tuple) -> float:
    """Estimate preflop hand strength from lookup table."""
    notation = _hole_to_notation(hole)
    return _PREFLOP_STRENGTH.get(notation, 0.40)


def get_recommendations(state: "GameState", seat: int) -> dict:
    """Generate top 3 action recommendations for a human player.

    Returns a dict with:
      - recommendations: [{action, confidence, reason}, ...]
      - analysis: {hand_strength, pot_odds, effective_pot, to_call, spr}
    """
    engine = GameEngine()
    valid = engine.get_valid_actions(state, seat)
    valid_set = {a.value for a in valid}

    player = state.seats[seat - 1]
    hole = player.hole_cards
    community = state.community_cards

    # Hand strength
    if community and len(community) >= 3:
        if len(community) == 5:
            # River: exact percentile — no cards to come
            pct = board_hand_percentile(hole, tuple(community))
        else:
            # Flop/Turn: Monte Carlo equity — accounts for draws
            pct = monte_carlo_hand_strength(hole, tuple(community), num_simulations=300)
        pct_label = f"equity {int(pct * 100)}%"
    else:
        pct = _preflop_strength(hole)
        notation = _hole_to_notation(hole)
        pct_label = f"{notation} ({int(pct * 100)}th pct)"

    # Pot odds
    pot_total = sum(p.amount for p in state.pots)
    street_bets = sum(ps.current_bet for ps in state.seats)
    effective_pot = pot_total + street_bets
    to_call = max(0, state.current_bet - player.current_bet)
    pot_odds = to_call / (effective_pot + to_call) if (effective_pot + to_call) > 0 else 0.0
    facing_bet = to_call > 0

    spr = player.stack / max(effective_pot, 1)
    is_preflop = state.street == Street.PREFLOP

    recs: list[dict] = []

    if not facing_bet:
        # Can check for free — never recommend fold over check
        if pct >= 0.85:
            recs = [
                {"action": "raise", "confidence": 70,
                 "reason": f"Very strong hand ({pct_label}) — bet for value"},
                {"action": "check", "confidence": 20,
                 "reason": "Slow-play to trap opponents"},
                {"action": "allin", "confidence": 10,
                 "reason": "Maximum pressure"},
            ]
        elif pct >= 0.65:
            recs = [
                {"action": "raise", "confidence": 55,
                 "reason": f"Strong hand ({pct_label}) — bet for value"},
                {"action": "check", "confidence": 45,
                 "reason": "Pot control with good hand"},
            ]
        elif pct >= 0.45:
            recs = [
                {"action": "check", "confidence": 60,
                 "reason": f"Medium hand ({pct_label}) — check to see next card"},
                {"action": "raise", "confidence": 40,
                 "reason": "Thin value bet / protection"},
            ]
        else:
            recs = [
                {"action": "check", "confidence": 80,
                 "reason": f"Weak hand ({pct_label}) — take the free check"},
                {"action": "raise", "confidence": 20,
                 "reason": "Bluff attempt (risky)"},
            ]
    else:
        # Facing a bet
        odds_pct = int(pot_odds * 100)
        if pct >= 0.90:
            recs = [
                {"action": "raise", "confidence": 60,
                 "reason": f"Premium hand ({pct_label}) — re-raise for value"},
                {"action": "call", "confidence": 30,
                 "reason": "Slow-play to trap"},
                {"action": "allin", "confidence": 10,
                 "reason": "Maximum value"},
            ]
        elif pct >= 0.75:
            recs = [
                {"action": "call", "confidence": 50,
                 "reason": f"Strong hand ({pct_label}) — flat call"},
                {"action": "raise", "confidence": 40,
                 "reason": "Raise for value / protection"},
                {"action": "fold", "confidence": 10,
                 "reason": "Conservative option"},
            ]
        elif pct >= pot_odds + 0.10:
            recs = [
                {"action": "call", "confidence": 60,
                 "reason": f"Pot odds OK (need {odds_pct}%, have {int(pct*100)}%)"},
                {"action": "raise", "confidence": 20,
                 "reason": "Semi-bluff raise"},
                {"action": "fold", "confidence": 20,
                 "reason": "Marginal — folding is fine"},
            ]
        elif pct >= pot_odds:
            recs = [
                {"action": "call", "confidence": 45,
                 "reason": f"Barely enough equity ({int(pct*100)}% vs {odds_pct}% needed)"},
                {"action": "fold", "confidence": 45,
                 "reason": "Borderline — folding is OK too"},
                {"action": "raise", "confidence": 10,
                 "reason": "Bluff raise (very risky)"},
            ]
        else:
            recs = [
                {"action": "fold", "confidence": 65,
                 "reason": f"Equity too low ({int(pct*100)}% < {odds_pct}% needed)"},
                {"action": "call", "confidence": 25,
                 "reason": "Speculative call (implied odds)"},
                {"action": "raise", "confidence": 10,
                 "reason": "Bluff raise (very risky)"},
            ]

    # SPR-based adjustments
    if spr < 2.0 and pct >= 0.60 and "allin" in valid_set:
        # Pot-committed with decent hand — push allin higher
        for rec in recs:
            if rec["action"] == "allin":
                rec["confidence"] = max(rec["confidence"], 50)
                rec["reason"] = f"Pot committed (SPR={spr:.1f}) — push all-in"

    # Filter to only valid actions and ensure we have up to 3
    filtered = [r for r in recs if r["action"] in valid_set]

    # Add remaining valid actions if needed
    for a in valid:
        if a.value not in {r["action"] for r in filtered}:
            filtered.append({
                "action": a.value,
                "confidence": 5,
                "reason": "Available option",
            })
        if len(filtered) >= 3:
            break

    # Sort by confidence and return top 3
    filtered.sort(key=lambda r: r["confidence"], reverse=True)

    return {
        "recommendations": filtered[:3],
        "analysis": {
            "hand_strength": round(pct * 100, 1),
            "pot_odds": round(pot_odds * 100, 1),
            "effective_pot": effective_pot,
            "to_call": to_call,
            "spr": round(spr, 1),
        },
    }
