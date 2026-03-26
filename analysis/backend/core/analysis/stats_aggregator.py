"""Aggregate statistics across multiple bot-test tournament logs.

Reads TournamentLog instances and computes:
- Starting hand win rates
- Position profitability
- Street-level action distributions
- Bot-type performance comparisons
- Anomaly summaries
- Notable hands (big pots, good bluffs, value bets, hero calls, coolers)

Optimised: basic stats are collected in a single pass over all hands,
anomaly detection uses the lightweight detect_anomalies() path (no bot_stats).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any

from backend.core.analysis.analyzer import BotTestAnalyzer, _cards_to_notation, _card_obj_cache
from backend.core.simulation.schemas import (
    HandLog,
    TournamentLog,
)
from backend.core.engine.hand_evaluator import fast_hand_rank, _TB_MULT

logger = logging.getLogger(__name__)

# Canonical position order (late to early)
_POSITION_ORDER = ["BTN", "CO", "HJ", "MP", "UTG+2", "UTG+1", "UTG", "SB", "BB"]


class StatsAggregator:
    """Aggregates statistics across multiple tournament logs."""

    def __init__(
        self,
        logs: list[TournamentLog],
        log_session_map: list[tuple[str, int]] | None = None,
    ) -> None:
        self.logs = logs
        # Maps global log index → (session_id, local_game_index)
        self.log_session_map = log_session_map

    @staticmethod
    def _build_seat_maps(log: TournamentLog) -> tuple[
        dict[int, str], dict[int, str], dict[int, str],
    ]:
        """Build seat→bot_type, seat→name, seat→behavior maps from hand data.

        BotPlayerConfig no longer has a 'seat' field, so we derive mappings
        from the player snapshots recorded in each hand.
        """
        seat_to_type: dict[int, str] = {}
        seat_to_name: dict[int, str] = {}
        for hand in log.hands:
            for p in hand.players:
                s = p.seat if hasattr(p, 'seat') else getattr(p, 'seat_number', 0)
                if s and s not in seat_to_type:
                    seat_to_type[s] = getattr(p, 'bot_type', None) or 'human'
                    seat_to_name[s] = getattr(p, 'name', None) or f"Seat-{s}"
        # Build behavior map from config bots by matching names
        name_to_behavior: dict[str, str] = {}
        for bc in log.config.bots:
            name = getattr(bc, 'name', None) or getattr(bc, 'player_name', '') or bc.bot_type
            entry_beh = getattr(bc, 'entry_behavior', None) or getattr(bc, 'behavior', '') or ''
            beh = entry_beh.value if hasattr(entry_beh, 'value') else str(entry_beh)
            name_to_behavior[name] = beh
        seat_to_behavior: dict[int, str] = {
            s: name_to_behavior.get(n, "random") for s, n in seat_to_name.items()
        }
        return seat_to_type, seat_to_name, seat_to_behavior

    def compute_all(self) -> dict[str, Any]:
        """Return the full statistics payload.

        Basic stats (session_info through street_stats) are collected in a
        single pass over all hands to avoid redundant iteration.
        """
        raw = self._collect_basic_data()

        result: dict[str, Any] = {}
        result["session_info"] = self._format_session_info(raw)
        result["starting_hand_stats"] = self._format_starting_hand_stats(raw)
        result["position_stats"] = self._format_position_stats(raw)
        result["position_stats_by_count"] = self._format_position_stats_by_count(raw)
        result["action_distribution"] = self._format_action_distribution(raw)
        result["bot_performance"] = self._format_bot_performance(raw)
        result["street_stats"] = self._format_street_stats(raw)
        result["anomaly_summary"] = self._anomaly_summary(raw)
        result["notable_hands"] = self._notable_hands(raw)
        result["roi_stats"] = self._format_roi_stats()
        result["reentry_summary"] = self._format_reentry_summary()
        result["game_hand_index"] = self._build_game_hand_index()
        result["per_game_profit"] = self._per_game_profit()
        return result

    # ── single-pass data collection ─────────────────────────────

    def _collect_basic_data(self) -> dict[str, Any]:
        """Iterate all hands exactly once and collect data for every stat."""

        # Session info
        bot_types: set[str] = set()

        # Starting hand stats
        hand_data: dict[str, dict[str, int]] = defaultdict(
            lambda: {"dealt": 0, "won": 0, "showdowns": 0, "showdown_wins": 0, "total_profit": 0,
                      "saw_flop": 0, "saw_turn": 0, "saw_river": 0, "total_bb_profit": 0.0}
        )

        # Position stats
        pos_data: dict[str, dict[str, int]] = defaultdict(
            lambda: {"hands": 0, "won": 0, "total_profit": 0, "vpip_count": 0,
                      "three_bet": 0, "four_bet_plus": 0,
                      "three_bet_won": 0, "four_bet_plus_won": 0}
        )

        # Action distribution
        act_by_street: dict[str, dict[str, int]] = defaultdict(
            lambda: {"fold": 0, "check": 0, "call": 0, "raise": 0, "allin": 0, "total": 0}
        )
        act_by_bot_street: dict[str, dict[str, dict[str, int]]] = defaultdict(
            lambda: defaultdict(
                lambda: {"fold": 0, "check": 0, "call": 0, "raise": 0, "allin": 0, "total": 0}
            )
        )

        # Bot performance
        perf: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "tournaments": 0, "tournament_wins": 0, "finish_positions": [],
                "itm_count": 0,
                "hands_played": 0, "hands_won": 0, "folds": 0, "calls": 0,
                "raises": 0, "allins": 0, "total_actions": 0,
                "showdowns": 0, "showdown_wins": 0, "total_wagered": 0, "total_profit": 0,
                "vpip_hands": 0, "pfr_hands": 0,
                "postflop_bets_raises": 0, "postflop_calls": 0,
                "wtsd_hands": 0, "wsd_wins": 0,
                "dealt_hands": 0,
            }
        )

        # Bot-type hand counts (for anomaly rate)
        bot_type_hands: dict[str, int] = defaultdict(int)

        # Street stats
        total_hands = 0
        streets_seen_counts: dict[str, int] = defaultdict(int)
        showdown_pots: list[int] = []

        # Pre-indexed hand list for notable_hands / anomaly
        all_hands_indexed: list[tuple[int, HandLog]] = []
        game_count = len(self.logs)

        # ── tournament-level data (rankings, config) ──
        for log in self.logs:
            for bc in log.config.bots:
                bot_types.add(bc.bot_type)
            # Build seat→name and seat→bot_type maps from hand player data
            seat_to_bot: dict[int, str] = {}
            seat_to_name: dict[int, str] = {}
            for hand in log.hands:
                for p in hand.players:
                    s = p.seat if hasattr(p, 'seat') else getattr(p, 'seat_number', 0)
                    bt = getattr(p, 'bot_type', None) or 'human'
                    nm = getattr(p, 'name', None) or f"Seat-{s}"
                    if s and s not in seat_to_bot:
                        seat_to_bot[s] = bt
                        seat_to_name[s] = nm
            ranked_names: set[str] = set()
            money_positions = log.config.money_positions if hasattr(log.config, 'money_positions') else 3
            for ranking in log.final_rankings:
                seat = ranking.get("seat", 0)
                pname = ranking.get("name") or seat_to_name.get(seat, "unknown")
                ranked_names.add(pname)
                perf[pname]["tournaments"] += 1
                rank = ranking.get("rank", 99)
                perf[pname]["finish_positions"].append(rank)
                if rank == 1:
                    perf[pname]["tournament_wins"] += 1
                prize_pct = ranking.get("prize_percent", 0)
                if prize_pct > 0:
                    perf[pname]["itm_count"] += 1

            # Include eliminated bots not in final_rankings (reentry / seat reuse)
            elim_order = getattr(log, "elimination_order", None) or []
            for elim in elim_order:
                ename = elim.get("name", "")
                # Skip placeholder seat names (e.g. "Seat 3")
                if ename and not ename.startswith("Seat ") and ename not in ranked_names:
                    ranked_names.add(ename)
                    perf[ename]["tournaments"] += 1
                    elim_rank = elim.get("rank", 99)
                    perf[ename]["finish_positions"].append(elim_rank)

        # Position stats by player count (for table-size tabs)
        pos_by_count: dict[int, dict[str, dict[str, int]]] = defaultdict(
            lambda: defaultdict(
                lambda: {"hands": 0, "won": 0, "total_profit": 0, "vpip_count": 0,
                          "three_bet": 0, "four_bet_plus": 0,
                          "three_bet_won": 0, "four_bet_plus_won": 0}
            )
        )

        # ── hand-level data (single pass) ──
        for game_index, log in enumerate(self.logs):
            for hand in log.hands:
                total_hands += 1
                all_hands_indexed.append((game_index, hand))

                bb = hand.big_blind or 200  # fallback
                active_players = len([p for p in hand.players if p.stack_before > 0])

                # Per-action aggregation
                vpip_seats: set[int] = set()
                streets_in_hand: set[str] = set()
                has_river_fold = False
                # Track fold street per seat
                seat_fold_street: dict[int, str] = {}

                # Build seat→name map for this hand
                hand_seat_name: dict[int, str] = {
                    p.seat: (getattr(p, 'name', None) or f"Seat-{p.seat}")
                    for p in hand.players
                }

                for action in hand.actions:
                    street = action.street
                    act = action.action_type
                    pname = action.player_name or hand_seat_name.get(action.seat, action.bot_type)
                    streets_in_hand.add(street)

                    # VPIP
                    if street == "preflop" and act in ("call", "raise", "allin"):
                        vpip_seats.add(action.seat)

                    # River fold tracking
                    if act == "fold" and street == "river":
                        has_river_fold = True

                    # Fold street tracking per seat
                    if act == "fold" and action.seat not in seat_fold_street:
                        seat_fold_street[action.seat] = street

                    # Action distribution
                    if act in act_by_street[street]:
                        act_by_street[street][act] += 1
                        act_by_street[street]["total"] += 1
                    if act in act_by_bot_street[pname][street]:
                        act_by_bot_street[pname][street][act] += 1
                        act_by_bot_street[pname][street]["total"] += 1

                    # Bot performance — action counts
                    perf[pname]["total_actions"] += 1
                    if act == "fold":
                        perf[pname]["folds"] += 1
                    elif act in ("call", "check"):
                        perf[pname]["calls"] += 1
                    elif act == "raise":
                        perf[pname]["raises"] += 1
                    elif act == "allin":
                        perf[pname]["allins"] += 1
                    perf[pname]["total_wagered"] += action.amount

                    # HUD stat tracking
                    if street == "preflop":
                        if act in ("call", "raise", "allin"):
                            perf[pname]["vpip_hands"] += 1
                        if act in ("raise", "allin"):
                            perf[pname]["pfr_hands"] += 1
                    else:
                        # Postflop aggression factor
                        if act in ("raise", "allin"):
                            perf[pname]["postflop_bets_raises"] += 1
                        elif act == "call":
                            perf[pname]["postflop_calls"] += 1

                # 3bet / 4bet+ tracking (preflop raise sequence)
                preflop_raises = [
                    a for a in hand.actions
                    if a.street == "preflop" and a.action_type in ("raise", "allin")
                ]
                seat_to_pos = {p.seat: (p.position or "unknown") for p in hand.players}
                winner_seats = {p.seat for p in hand.players if p.is_winner}
                for raise_idx, pf_action in enumerate(preflop_raises):
                    pos = seat_to_pos.get(pf_action.seat, "unknown")
                    won = pf_action.seat in winner_seats
                    if raise_idx == 1:  # 3bet (second raise)
                        pos_data[pos]["three_bet"] += 1
                        if won:
                            pos_data[pos]["three_bet_won"] += 1
                        if pos != "unknown":
                            pos_by_count[active_players][pos]["three_bet"] += 1
                            if won:
                                pos_by_count[active_players][pos]["three_bet_won"] += 1
                    elif raise_idx >= 2:  # 4bet+
                        pos_data[pos]["four_bet_plus"] += 1
                        if won:
                            pos_data[pos]["four_bet_plus_won"] += 1
                        if pos != "unknown":
                            pos_by_count[active_players][pos]["four_bet_plus"] += 1
                            if won:
                                pos_by_count[active_players][pos]["four_bet_plus_won"] += 1

                # Street stats
                for st in streets_in_hand:
                    streets_seen_counts[st] += 1
                if "showdown" in streets_in_hand or (
                    "river" in streets_in_hand and not has_river_fold
                ):
                    showdown_pots.append(hand.pot_total)

                # Per-player aggregation
                for player in hand.players:
                    pname = getattr(player, 'name', None) or f"Seat-{player.seat}"
                    bt = player.bot_type
                    profit = player.stack_after - player.stack_before
                    bot_type_hands[bt] += 1

                    # Determine which streets this player saw
                    fold_street = seat_fold_street.get(player.seat)
                    # If didn't fold preflop and flop existed, they saw flop
                    saw_flop = fold_street != "preflop" and "flop" in streets_in_hand
                    saw_turn = saw_flop and fold_street not in ("preflop", "flop") and "turn" in streets_in_hand
                    saw_river = saw_turn and fold_street not in ("preflop", "flop", "turn") and "river" in streets_in_hand

                    # Starting hand stats
                    if player.hole_cards and len(player.hole_cards) == 2:
                        notation = _cards_to_notation(player.hole_cards)
                        if notation != "unknown":
                            entry = hand_data[notation]
                            entry["dealt"] += 1
                            if player.is_winner:
                                entry["won"] += 1
                            if player.went_to_showdown:
                                entry["showdowns"] += 1
                                if player.is_winner:
                                    entry["showdown_wins"] += 1
                            entry["total_profit"] += profit
                            entry["total_bb_profit"] += profit / bb if bb > 0 else 0
                            if saw_flop:
                                entry["saw_flop"] += 1
                            if saw_turn:
                                entry["saw_turn"] += 1
                            if saw_river:
                                entry["saw_river"] += 1

                    # Position stats (combined)
                    pos = player.position or "unknown"
                    pe = pos_data[pos]
                    pe["hands"] += 1
                    if player.is_winner:
                        pe["won"] += 1
                    pe["total_profit"] += profit
                    if player.seat in vpip_seats:
                        pe["vpip_count"] += 1

                    # Position stats by player count
                    if pos != "unknown":
                        pe2 = pos_by_count[active_players][pos]
                        pe2["hands"] += 1
                        if player.is_winner:
                            pe2["won"] += 1
                        pe2["total_profit"] += profit
                        if player.seat in vpip_seats:
                            pe2["vpip_count"] += 1

                    # Bot performance — hand-level stats (keyed by player name)
                    perf[pname]["hands_played"] += 1
                    perf[pname]["dealt_hands"] += 1
                    if player.is_winner:
                        perf[pname]["hands_won"] += 1
                    if player.went_to_showdown:
                        perf[pname]["showdowns"] += 1
                        perf[pname]["wtsd_hands"] += 1
                        if player.is_winner:
                            perf[pname]["showdown_wins"] += 1
                            perf[pname]["wsd_wins"] += 1
                    perf[pname]["total_profit"] += profit

        # Fallback: bots that played hands but weren't in final_rankings
        # or elimination_order still need tournaments=1 (and filter seat placeholders)
        for pname, pdata in list(perf.items()):
            if pname.startswith("Seat ") and pdata["hands_played"] == 0:
                del perf[pname]
                continue
            if pdata["dealt_hands"] > 0 and pdata["tournaments"] == 0:
                pdata["tournaments"] = 1

        return {
            "bot_types": bot_types,
            "total_hands": total_hands,
            "hand_data": hand_data,
            "pos_data": pos_data,
            "pos_by_count": dict(pos_by_count),
            "act_by_street": act_by_street,
            "act_by_bot_street": act_by_bot_street,
            "perf": perf,
            "bot_type_hands": bot_type_hands,
            "streets_seen_counts": streets_seen_counts,
            "showdown_pots": showdown_pots,
            "all_hands_indexed": all_hands_indexed,
            "game_count": game_count,
        }

    # ── formatting helpers (no iteration, just transforms) ──────

    @staticmethod
    def _format_session_info(raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "game_count": raw["game_count"],
            "total_hands": raw["total_hands"],
            "bot_types": sorted(raw["bot_types"]),
        }

    @staticmethod
    def _format_starting_hand_stats(raw: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        for hand_name, data in raw["hand_data"].items():
            dealt = data["dealt"]
            result.append({
                "hand": hand_name,
                "dealt": dealt,
                "won": data["won"],
                "win_rate": round(data["won"] / dealt, 4) if dealt else 0,
                "showdowns": data["showdowns"],
                "showdown_win_rate": (
                    round(data["showdown_wins"] / data["showdowns"], 4)
                    if data["showdowns"]
                    else 0
                ),
                "avg_profit": round(data["total_profit"] / dealt, 1) if dealt else 0,
                "avg_profit_bb": round(data["total_bb_profit"] / dealt, 2) if dealt else 0,
                "flop_pct": round(data["saw_flop"] / dealt, 4) if dealt else 0,
                "turn_pct": round(data["saw_turn"] / dealt, 4) if dealt else 0,
                "river_pct": round(data["saw_river"] / dealt, 4) if dealt else 0,
            })
        result.sort(key=lambda x: x["dealt"], reverse=True)
        return result

    @staticmethod
    def _format_position_stats(raw: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        for pos, data in raw["pos_data"].items():
            if pos == "unknown":
                continue
            hands = data["hands"]
            result.append({
                "position": pos,
                "hands": hands,
                "won": data["won"],
                "win_rate": round(data["won"] / hands, 4) if hands else 0,
                "avg_profit": round(data["total_profit"] / hands, 1) if hands else 0,
                "vpip": round(data["vpip_count"] / hands, 4) if hands else 0,
                "three_bet_pct": round(data["three_bet"] / hands, 4) if hands else 0,
                "four_bet_plus_pct": round(data["four_bet_plus"] / hands, 4) if hands else 0,
                "three_bet_win_rate": round(data["three_bet_won"] / data["three_bet"], 4) if data["three_bet"] else 0,
                "four_bet_plus_win_rate": round(data["four_bet_plus_won"] / data["four_bet_plus"], 4) if data["four_bet_plus"] else 0,
            })
        pos_order = {p: i for i, p in enumerate(_POSITION_ORDER)}
        result.sort(key=lambda x: pos_order.get(x["position"], 99))
        return result

    @staticmethod
    def _format_position_stats_by_count(raw: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        """Position stats broken down by active player count (2=HU, 3, ..., 9)."""
        pos_by_count = raw.get("pos_by_count", {})
        result: dict[str, list[dict[str, Any]]] = {}
        pos_order = {p: i for i, p in enumerate(_POSITION_ORDER)}

        for count, pos_dict in sorted(pos_by_count.items()):
            entries = []
            for pos, data in pos_dict.items():
                if pos == "unknown":
                    continue
                hands = data["hands"]
                entries.append({
                    "position": pos,
                    "hands": hands,
                    "won": data["won"],
                    "win_rate": round(data["won"] / hands, 4) if hands else 0,
                    "avg_profit": round(data["total_profit"] / hands, 1) if hands else 0,
                    "vpip": round(data["vpip_count"] / hands, 4) if hands else 0,
                    "three_bet_pct": round(data["three_bet"] / hands, 4) if hands else 0,
                    "four_bet_plus_pct": round(data["four_bet_plus"] / hands, 4) if hands else 0,
                    "three_bet_win_rate": round(data["three_bet_won"] / data["three_bet"], 4) if data["three_bet"] else 0,
                    "four_bet_plus_win_rate": round(data["four_bet_plus_won"] / data["four_bet_plus"], 4) if data["four_bet_plus"] else 0,
                })
            entries.sort(key=lambda x: pos_order.get(x["position"], 99))
            result[str(count)] = entries

        return result

    @staticmethod
    def _format_action_distribution(raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "by_street": dict(raw["act_by_street"]),
            "by_bot_and_street": {
                bot: {st: dict(counts) for st, counts in streets.items()}
                for bot, streets in raw["act_by_bot_street"].items()
            },
        }

    @staticmethod
    def _format_bot_performance(raw: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        for bot_type, data in raw["perf"].items():
            ta = data["total_actions"] or 1
            hp = data["hands_played"] or 1
            dh = data.get("dealt_hands") or hp
            fp = data["finish_positions"]

            # HUD stats
            vpip_pct = round(data.get("vpip_hands", 0) / dh, 4) if dh else 0
            pfr_pct = round(data.get("pfr_hands", 0) / dh, 4) if dh else 0
            post_calls = data.get("postflop_calls", 0)
            post_br = data.get("postflop_bets_raises", 0)
            af = round(post_br / post_calls, 2) if post_calls > 0 else round(post_br, 2)
            wtsd_pct = round(data.get("wtsd_hands", 0) / dh, 4) if dh else 0
            wsd_pct = (
                round(data.get("wsd_wins", 0) / data.get("wtsd_hands", 1), 4)
                if data.get("wtsd_hands", 0) > 0 else 0
            )

            result.append({
                "bot_type": bot_type,
                "tournaments": data["tournaments"],
                "tournament_wins": data["tournament_wins"],
                "itm_count": data.get("itm_count", 0),
                "avg_finish": round(sum(fp) / len(fp), 2) if fp else 0,
                "hands_played": data["hands_played"],
                "hands_won": data["hands_won"],
                "win_rate": round(data["hands_won"] / hp, 4),
                "fold_pct": round(data["folds"] / ta, 4),
                "call_pct": round(data["calls"] / ta, 4),
                "raise_pct": round(data["raises"] / ta, 4),
                "allin_pct": round(data["allins"] / ta, 4),
                "showdown_pct": round(data["showdowns"] / hp, 4),
                "showdown_win_pct": (
                    round(data["showdown_wins"] / data["showdowns"], 4)
                    if data["showdowns"]
                    else 0
                ),
                "avg_profit": round(data["total_profit"] / hp, 1),
                "total_profit": data["total_profit"],
                "total_wagered": data["total_wagered"],
                # HUD stats
                "vpip_pct": vpip_pct,
                "pfr_pct": pfr_pct,
                "af": af,
                "wtsd_pct": wtsd_pct,
                "wsd_pct": wsd_pct,
            })
        result.sort(key=lambda x: x["avg_finish"])
        return result

    @staticmethod
    def _format_street_stats(raw: dict[str, Any]) -> dict[str, Any]:
        th = raw["total_hands"] or 1
        sc = raw["streets_seen_counts"]
        sp = raw["showdown_pots"]
        return {
            "total_hands": raw["total_hands"],
            "flop_seen_rate": round(sc.get("flop", 0) / th, 4),
            "turn_seen_rate": round(sc.get("turn", 0) / th, 4),
            "river_seen_rate": round(sc.get("river", 0) / th, 4),
            "showdown_rate": round(len(sp) / th, 4) if sp else 0,
            "avg_pot_at_showdown": round(sum(sp) / len(sp)) if sp else 0,
        }

    # ── ROI, reentry, game index ──────────────────────────────────

    def _format_roi_stats(self) -> list[dict[str, Any]]:
        """Per-bot ROI across all games, keyed by bot name (not type).

        Groups by individual bot name (e.g. Bot-cfr2-1, Bot-cfr2-8) so
        different entry behaviors show distinct ROI.
        Works for both reentry and non-reentry tournaments.
        """
        bot_totals: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"total_entries": 0, "total_buy_in": 0, "total_prize": 0,
                      "bot_type": "", "entry_behavior": ""}
        )

        for log in self.logs:
            is_cash = getattr(log.config, "game_mode", "").startswith("cash")
            seat_to_type, seat_to_name, seat_to_behavior = self._build_seat_maps(log)

            if is_cash:
                # Cash game: use net_profit and total_invested from final_rankings
                for ranking in log.final_rankings:
                    name = ranking.get("name", "")
                    if not name or name.startswith("Seat "):
                        continue
                    seat = ranking.get("seat", 0)
                    net_profit = ranking.get("net_profit", 0)
                    total_invested = ranking.get("total_invested", 0)
                    bot_totals[name]["total_entries"] += 1
                    bot_totals[name]["total_buy_in"] += total_invested
                    bot_totals[name]["total_prize"] += total_invested + net_profit
                    bot_totals[name]["bot_type"] = ranking.get("bot_type", "") or seat_to_type.get(seat, "unknown")
                continue

            buy_in = log.config.buy_in
            if buy_in <= 0:
                continue
            rake_pct = getattr(log.config, "rake_pct", 0.0)

            if log.config.reentry_enabled:
                # Reentry: use final_rankings with entries count
                for ranking in log.final_rankings:
                    seat = ranking.get("seat", 0)
                    name = ranking.get("name") or seat_to_name.get(seat, f"Seat-{seat}")
                    entries = ranking.get("entries", 1)
                    prize = ranking.get("prize", 0)
                    bot_totals[name]["total_entries"] += entries
                    bot_totals[name]["total_buy_in"] += entries * buy_in
                    bot_totals[name]["total_prize"] += prize
                    bot_totals[name]["bot_type"] = seat_to_type.get(seat, "unknown")
                    bot_totals[name]["entry_behavior"] = seat_to_behavior.get(seat, "random")
            else:
                # Non-reentry: each player enters once
                # Collect all player names from final_rankings + elimination_order
                all_players: dict[str, dict[str, Any]] = {}
                for ranking in log.final_rankings:
                    seat = ranking.get("seat", 0)
                    name = ranking.get("name") or seat_to_name.get(seat, f"Seat-{seat}")
                    if name.startswith("Seat "):
                        continue
                    all_players[name] = {
                        "seat": seat,
                        "prize_percent": ranking.get("prize_percent", 0),
                        "rank": ranking.get("rank", 99),
                    }
                elim_order = getattr(log, "elimination_order", None) or []
                for elim in elim_order:
                    ename = elim.get("name", "")
                    if ename and not ename.startswith("Seat ") and ename not in all_players:
                        all_players[ename] = {
                            "seat": elim.get("seat", 0),
                            "prize_percent": 0,
                            "rank": elim.get("rank", 99),
                        }
                # Also add bots from hands data not in either list
                for hand in log.hands:
                    for p in hand.players:
                        pn = getattr(p, "name", None) or ""
                        if pn and not pn.startswith("Seat ") and pn not in all_players:
                            s = p.seat if hasattr(p, "seat") else 0
                            all_players[pn] = {
                                "seat": s,
                                "prize_percent": 0,
                                "rank": 99,
                            }

                total_players = len(all_players)
                total_pool = total_players * buy_in
                total_rake_amt = int(total_pool * rake_pct)
                prize_pool = total_pool - total_rake_amt

                for name, info in all_players.items():
                    prize = int(prize_pool * info["prize_percent"] / 100)
                    seat = info["seat"]
                    bot_totals[name]["total_entries"] += 1
                    bot_totals[name]["total_buy_in"] += buy_in
                    bot_totals[name]["total_prize"] += prize
                    bot_totals[name]["bot_type"] = seat_to_type.get(seat, "unknown")
                    if not bot_totals[name]["entry_behavior"]:
                        bot_totals[name]["entry_behavior"] = seat_to_behavior.get(seat, "")

        if not bot_totals:
            return []

        result = []
        for name, data in sorted(bot_totals.items()):
            total_buy = data["total_buy_in"] or 1
            net = data["total_prize"] - data["total_buy_in"]
            result.append({
                "bot_type": data["bot_type"],
                "bot_name": name,
                "total_entries": data["total_entries"],
                "total_buy_in": data["total_buy_in"],
                "total_prize": data["total_prize"],
                "net_profit": net,
                "roi_pct": round(net / total_buy * 100, 1),
                "entry_behavior": data["entry_behavior"],
            })
        result.sort(key=lambda x: x["roi_pct"], reverse=True)
        return result

    def _per_game_profit(self) -> dict[str, list[dict[str, Any]]]:
        """Per-game profit timeline for each player.

        Returns a dict keyed by player name, each value is a list of
        {game_index, buy_in, prize, net_profit, cumulative_profit}.
        """
        timelines: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for game_idx, log in enumerate(self.logs):
            is_cash = getattr(log.config, "game_mode", "").startswith("cash")

            if is_cash:
                # Cash game: read net_profit and total_invested from final_rankings
                game_rake = sum(getattr(h, "rake_collected", 0) for h in log.hands)
                num_players = len([r for r in log.final_rankings
                                   if r.get("name", "") and not r["name"].startswith("Seat ")])
                per_player_rake = game_rake // max(num_players, 1)
                for ranking in log.final_rankings:
                    name = ranking.get("name", "")
                    if not name or name.startswith("Seat "):
                        continue
                    total_inv = ranking.get("total_invested", 0)
                    net = ranking.get("net_profit", 0)
                    timelines[name].append({
                        "game_index": game_idx,
                        "buy_in": total_inv,
                        "prize": total_inv + net,
                        "net_profit": net,
                        "rake_paid": per_player_rake,
                    })
                continue

            buy_in = log.config.buy_in
            if buy_in <= 0:
                continue
            rake_pct = getattr(log.config, "rake_pct", 0.0)

            # Use per_player_prizes if available (migrated data)
            pp_prizes = getattr(log, "per_player_prizes", None) or {}
            pp_entries = getattr(log, "per_player_entries", None) or {}

            if pp_prizes:
                # Migrated or new data with per_player info
                all_names = set(pp_prizes.keys()) | set(pp_entries.keys())
                for name in all_names:
                    if name.startswith("Seat "):
                        continue
                    entries = pp_entries.get(name, 1)
                    prize = pp_prizes.get(name, 0)
                    cost = entries * buy_in
                    net = prize - cost
                    timelines[name].append({
                        "game_index": game_idx,
                        "buy_in": cost,
                        "prize": prize,
                        "net_profit": net,
                    })
            else:
                # Fallback: compute from final_rankings
                all_players: set[str] = set()
                for hand in log.hands:
                    for p in hand.players:
                        n = getattr(p, "name", None) or ""
                        if n and not n.startswith("Seat "):
                            all_players.add(n)

                total_pool = len(all_players) * buy_in
                total_rake_amt = int(total_pool * rake_pct)
                prize_pool = total_pool - total_rake_amt

                prize_map: dict[str, int] = {}
                for r in log.final_rankings:
                    rn = r.get("name", "")
                    pct = r.get("prize_percent", 0)
                    if rn and pct > 0:
                        prize_map[rn] = int(prize_pool * pct / 100)

                for name in all_players:
                    prize = prize_map.get(name, 0)
                    net = prize - buy_in
                    timelines[name].append({
                        "game_index": game_idx,
                        "buy_in": buy_in,
                        "prize": prize,
                        "net_profit": net,
                    })

        # Add cumulative profit and cumulative rake
        for name, games in timelines.items():
            cumulative = 0
            cumulative_rake = 0
            for g in games:
                cumulative += g["net_profit"]
                g["cumulative_profit"] = cumulative
                cumulative_rake += g.get("rake_paid", 0)
                g["cumulative_rake"] = cumulative_rake

        return dict(timelines)

    def _format_reentry_summary(self) -> dict[str, Any] | None:
        """Summary of reentry/rake statistics across all games."""
        total_reentries = 0
        total_entries = 0
        per_bot_entries: dict[str, list[int]] = defaultdict(list)
        total_rake = 0
        total_prize_pool = 0
        game_count = 0

        # Check if any game is cash
        has_cash = any(
            getattr(log.config, "game_mode", "").startswith("cash")
            for log in self.logs
        )

        for log in self.logs:
            is_cash = getattr(log.config, "game_mode", "").startswith("cash")

            if is_cash:
                game_count += 1
                # Sum rake from hand logs
                for hand in log.hands:
                    total_rake += getattr(hand, "rake_collected", 0)
                # Count entries from final_rankings
                for ranking in log.final_rankings:
                    name = ranking.get("name", "")
                    if name and not name.startswith("Seat "):
                        total_entries += 1
                        rebuys = ranking.get("rebuys", 0)
                        total_reentries += rebuys
                        per_bot_entries[name].append(1 + rebuys)
                continue

            if not log.config.reentry_enabled:
                continue
            game_count += 1
            total_entries += getattr(log, "total_entries", 0)
            total_rake += getattr(log, "total_rake", 0)
            total_prize_pool += getattr(log, "total_prize_pool", 0)
            total_reentries += len(log.reentry_events)

            _, seat_to_name, _ = self._build_seat_maps(log)
            pp_entries = getattr(log, "per_player_entries", None) or {}
            for seat_str, count in pp_entries.items():
                seat = int(seat_str)
                name = seat_to_name.get(seat, f"Seat-{seat}")
                per_bot_entries[name].append(count)

        if game_count == 0:
            return None

        per_bot_avg: dict[str, float] = {}
        for name, entries_list in sorted(per_bot_entries.items()):
            per_bot_avg[name] = round(sum(entries_list) / len(entries_list), 2)

        return {
            "total_reentries": total_reentries,
            "total_entries": total_entries,
            "avg_entries_per_game": round(total_entries / game_count, 1),
            "per_bot_avg_entries": per_bot_avg,
            "total_rake": total_rake,
            "total_prize_pool": total_prize_pool,
        }

    def _build_game_hand_index(self) -> list[dict[str, Any]]:
        """Build a per-game hand summary for the game browser."""
        index = []
        for game_idx, log in enumerate(self.logs):
            hands_summary = []
            for hand in log.hands:
                winner_info = []
                for w in hand.winners:
                    winner_info.append({
                        "seat": w.get("seat", 0),
                        "name": next(
                            (p.name for p in hand.players if p.seat == w.get("seat", 0)),
                            "unknown",
                        ),
                    })
                hands_summary.append({
                    "hand_number": hand.hand_number,
                    "blind_level": hand.blind_level,
                    "pot_total": hand.pot_total,
                    "winners": winner_info,
                })
            # Include reentry events for this game
            reentry_events = []
            if hasattr(log, "reentry_events"):
                reentry_events = log.reentry_events

            index.append({
                "game_index": game_idx,
                "total_hands": len(log.hands),
                "final_rankings": log.final_rankings,
                "hands": hands_summary,
                "reentry_events": reentry_events,
            })
        return index

    # ── anomaly summary ───────────────────────────────────────────

    def _anomaly_summary(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Run BotTestAnalyzer on each game log and summarise anomalies.

        Uses detect_anomalies() which skips the expensive bot_stats computation.
        """
        all_anomalies: list[dict[str, Any]] = []
        by_type: dict[str, int] = defaultdict(int)
        by_bot: dict[str, int] = defaultdict(int)
        by_severity: dict[str, int] = defaultdict(int)
        by_street: dict[str, int] = defaultdict(int)
        type_severity: dict[str, dict[str, int]] = defaultdict(
            lambda: {"high": 0, "medium": 0, "low": 0}
        )
        type_street: dict[str, dict[str, int]] = defaultdict(
            lambda: {"preflop": 0, "flop": 0, "turn": 0, "river": 0, "overall": 0}
        )
        bot_type_anomalies: dict[str, int] = defaultdict(int)

        bot_type_hands = raw["bot_type_hands"]

        for game_index, log in enumerate(self.logs):
            try:
                analyzer = BotTestAnalyzer(log)
                anomalies = analyzer.detect_anomalies()
                for anomaly in anomalies:
                    atype = anomaly.anomaly_type.value
                    by_type[atype] += 1
                    by_bot[anomaly.player_name] += 1
                    by_severity[anomaly.severity] += 1
                    bot_type_anomalies[anomaly.bot_type] += 1

                    ctx = anomaly.context or {}
                    street = ctx.get("street", "overall")
                    if street not in ("preflop", "flop", "turn", "river"):
                        street = "overall"
                    by_street[street] += 1
                    type_street[atype][street] += 1
                    type_severity[atype][anomaly.severity] += 1

                    item: dict[str, Any] = {
                        "anomaly_type": atype,
                        "severity": anomaly.severity,
                        "hand_number": anomaly.hand_number,
                        "game_index": game_index,
                        "rl_label": "bad",
                        "player_name": anomaly.player_name,
                        "bot_type": anomaly.bot_type,
                        "description": anomaly.description,
                        "context": ctx,
                    }
                    if self.log_session_map and game_index < len(self.log_session_map):
                        sid, local_idx = self.log_session_map[game_index]
                        item["session_id"] = sid
                        item["session_game_index"] = local_idx
                    all_anomalies.append(item)
            except Exception:
                log_id = getattr(log, "test_id", None) or game_index
                logger.warning("Failed to analyze log %s", log_id, exc_info=True)

        severity_order = {"high": 0, "medium": 1, "low": 2}
        all_anomalies.sort(key=lambda a: severity_order.get(a["severity"], 3))

        per_bot_type_rates: list[dict[str, Any]] = []
        for bt, count in sorted(bot_type_anomalies.items()):
            hands = bot_type_hands.get(bt, 1)
            per_bot_type_rates.append({
                "bot_type": bt,
                "anomalies": count,
                "hands_played": hands,
                "rate": round(count / hands * 100, 2),
            })
        per_bot_type_rates.sort(key=lambda x: x["rate"], reverse=True)

        type_details: list[dict[str, Any]] = []
        total_hands = raw["total_hands"] or 1
        for atype, count in sorted(by_type.items(), key=lambda x: x[1], reverse=True):
            examples = [
                a for a in all_anomalies if a["anomaly_type"] == atype
            ][:10]
            type_details.append({
                "type": atype,
                "count": count,
                "rate_per_hand": round(count / total_hands * 100, 2),
                "severity_breakdown": dict(type_severity[atype]),
                "street_breakdown": {
                    k: v for k, v in type_street[atype].items() if v > 0
                },
                "examples": examples,
            })

        return {
            "total_anomalies": len(all_anomalies),
            "anomaly_rate": round(len(all_anomalies) / total_hands * 100, 2),
            "by_type": dict(by_type),
            "by_bot": dict(by_bot),
            "by_severity": dict(by_severity),
            "by_street": dict(by_street),
            "per_bot_type_rates": per_bot_type_rates,
            "type_details": type_details,
            "top_anomalies": all_anomalies,
        }

    # ── notable hands ────────────────────────────────────────────

    _STRONG_HANDS = {"Straight", "Flush", "Full House", "Four of a Kind", "Straight Flush", "Royal Flush"}
    _MEDIUM_HANDS = {"Pair", "Two Pair", "Three of a Kind", "Straight"}
    _MONSTER_HANDS = {"Full House", "Four of a Kind", "Straight Flush", "Royal Flush"}
    _WEAK_HANDS = {"High Card", "Pair"}

    def _notable_hands(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Detect notable hands: big pots, good bluffs, value bets, hero calls, coolers."""
        items: list[dict[str, Any]] = []
        by_category: dict[str, int] = defaultdict(int)

        all_hands_indexed: list[tuple[int, HandLog]] = raw["all_hands_indexed"]

        # ── big_pot: top 20 by pot size ──
        sorted_by_pot = sorted(all_hands_indexed, key=lambda x: x[1].pot_total, reverse=True)
        for game_index, hand in sorted_by_pot[:20]:
            winner_players = [p for p in hand.players if p.is_winner]
            winner_names = [p.name for p in winner_players] or ["unknown"]
            winner_bot = winner_players[0].bot_type if winner_players else ""
            pot = hand.pot_total
            items.append({
                "category": "big_pot",
                "rl_label": "neutral",
                "game_index": game_index,
                "hand_number": hand.hand_number,
                "player_name": winner_names[0],
                "bot_type": winner_bot,
                "pot_total": pot,
                "description": f"Big pot ({pot:,}) won by {', '.join(winner_names)}",
                "context": {
                    "community_cards": hand.community_cards,
                    "num_players": len(hand.players),
                    "blind_level": hand.blind_level,
                },
            })
            by_category["big_pot"] += 1

        # ── per-hand category detection ──
        for game_index, hand in all_hands_indexed:
            winners = {p.seat for p in hand.players if p.is_winner}

            # Compute actual showdown players from actions (fixes old data bug
            # where went_to_showdown was True for ALL players).
            dealt_seats = {
                p.seat for p in hand.players
                if p.hole_cards and p.stack_before > 0
            }
            folded_seats = {
                a.seat for a in hand.actions if a.action_type == "fold"
            }
            active_seats = dealt_seats - folded_seats
            has_showdown = len(active_seats) >= 2
            showdown_players = [
                p for p in hand.players if p.seat in active_seats
            ] if has_showdown else []

            # ── good_bluff: won without showdown with weak hand ──
            # Flags High Card, empty (unshown), Pair, and "playing the board".
            if not has_showdown:
                for p in hand.players:
                    if not p.is_winner:
                        continue
                    player_raised = any(
                        a.seat == p.seat
                        and a.action_type in ("raise", "allin")
                        for a in hand.actions
                    )
                    if not player_raised:
                        continue
                    rank = p.hand_rank_name or ""
                    if rank not in ("High Card", "", "Pair"):
                        continue  # Flag weak/unknown hands as bluffs
                    notation = ""
                    if p.hole_cards and len(p.hole_cards) == 2:
                        notation = _cards_to_notation(p.hole_cards)
                    items.append({
                        "category": "good_bluff",
                        "rl_label": "good",
                        "game_index": game_index,
                        "hand_number": hand.hand_number,
                        "player_name": p.name,
                        "bot_type": p.bot_type,
                        "pot_total": hand.pot_total,
                        "description": (
                            f"Successful bluff with {notation or rank or 'unknown hand'}, "
                            f"won {hand.pot_total:,}"
                        ),
                        "context": {
                            "hole_cards": p.hole_cards,
                            "hand_rank": rank or "unshown",
                            "community_cards": hand.community_cards,
                        },
                    })
                    by_category["good_bluff"] += 1

            # ── good_value: strong hand, river bet/raise, called, won showdown ──
            for p in showdown_players:
                if p.seat not in winners:
                    continue
                rank = p.hand_rank_name or ""
                if rank not in self._STRONG_HANDS:
                    continue
                river_aggro = any(
                    a.seat == p.seat
                    and a.street == "river"
                    and a.action_type in ("raise", "allin")
                    for a in hand.actions
                )
                if not river_aggro:
                    continue
                notation = ""
                if p.hole_cards and len(p.hole_cards) == 2:
                    notation = _cards_to_notation(p.hole_cards)
                items.append({
                    "category": "good_value",
                    "rl_label": "good",
                    "game_index": game_index,
                    "hand_number": hand.hand_number,
                    "player_name": p.name,
                    "bot_type": p.bot_type,
                    "pot_total": hand.pot_total,
                    "description": (
                        f"Value bet with {rank} ({notation}), "
                        f"won {hand.pot_total:,} at showdown"
                    ),
                    "context": {
                        "hole_cards": p.hole_cards,
                        "hand_rank": rank,
                        "community_cards": hand.community_cards,
                    },
                })
                by_category["good_value"] += 1

            # ── hero_call: river call ≥33% pot, won showdown ──
            # Build river action list for call-amount inference
            river_actions = [
                a for a in hand.actions if a.street == "river"
            ]
            for p in showdown_players:
                if p.seat not in winners:
                    continue
                rank = p.hand_rank_name or ""
                if rank in self._MONSTER_HANDS:
                    continue
                for idx, ca in enumerate(river_actions):
                    if ca.seat != p.seat or ca.action_type != "call":
                        continue
                    # Use recorded amount; if 0 (old data), infer from
                    # preceding raise/all-in
                    call_amt = ca.amount
                    if call_amt == 0:
                        for j in range(idx - 1, -1, -1):
                            if river_actions[j].action_type in ("raise", "allin"):
                                call_amt = river_actions[j].amount
                                break
                    pot_at_time = ca.pot_at_time or 1
                    if call_amt >= pot_at_time * 0.33:
                        notation = ""
                        if p.hole_cards and len(p.hole_cards) == 2:
                            notation = _cards_to_notation(p.hole_cards)
                        items.append({
                            "category": "hero_call",
                            "rl_label": "good",
                            "game_index": game_index,
                            "hand_number": hand.hand_number,
                            "player_name": p.name,
                            "bot_type": p.bot_type,
                            "pot_total": hand.pot_total,
                            "description": (
                                f"Hero call ({call_amt:,} into {pot_at_time:,} pot) "
                                f"with {rank} ({notation}), won"
                            ),
                            "context": {
                                "hole_cards": p.hole_cards,
                                "hand_rank": rank,
                                "call_amount": call_amt,
                                "pot_at_call": pot_at_time,
                                "community_cards": hand.community_cards,
                            },
                        })
                        by_category["hero_call"] += 1
                        break

            # ── cooler: 2+ players at showdown both have FULL_HOUSE+ ──
            if len(showdown_players) >= 2:
                monster_count = sum(
                    1 for p in showdown_players
                    if (p.hand_rank_name or "") in self._MONSTER_HANDS
                )
                if monster_count >= 2:
                    desc_parts = []
                    for p in showdown_players:
                        if (p.hand_rank_name or "") in self._MONSTER_HANDS:
                            desc_parts.append(f"{p.name}({p.hand_rank_name})")
                    items.append({
                        "category": "cooler",
                        "rl_label": "neutral",
                        "game_index": game_index,
                        "hand_number": hand.hand_number,
                        "player_name": desc_parts[0].split("(")[0],
                        "bot_type": "",
                        "pot_total": hand.pot_total,
                        "description": (
                            f"Cooler: {' vs '.join(desc_parts)}, "
                            f"pot {hand.pot_total:,}"
                        ),
                        "context": {
                            "community_cards": hand.community_cards,
                            "showdown_hands": [
                                {"name": p.name, "rank": p.hand_rank_name}
                                for p in showdown_players
                            ],
                        },
                    })
                    by_category["cooler"] += 1

            # ── bad_bluff: raised/all-in on turn/river with nothing, lost ──
            # Flags two cases:
            # 1. High Card (literally no made hand)
            # 2. "Playing the board" — player's 7-card rank == board's 5-card rank,
            #    meaning hole cards contribute nothing to the hand.
            board_int_rank = 0
            board_card_objs: list = []
            if len(hand.community_cards) == 5:
                board_card_objs = [
                    _card_obj_cache.get(c) for c in hand.community_cards
                ]
                if all(c is not None for c in board_card_objs):
                    board_int_rank = fast_hand_rank(board_card_objs)

            for p in showdown_players:
                if p.seat in winners:
                    continue
                rank = p.hand_rank_name or ""
                if rank in self._STRONG_HANDS or rank in self._MONSTER_HANDS:
                    continue
                loss = p.stack_before - p.stack_after
                if loss <= 0:
                    continue
                late_aggro = [
                    a for a in hand.actions
                    if a.seat == p.seat
                    and a.action_type in ("raise", "allin")
                    and a.street in ("turn", "river")
                ]
                if not late_aggro:
                    continue
                # Check if hand is truly worthless
                is_nothing = rank in ("High Card", "")
                is_playing_board = False
                if (not is_nothing and board_int_rank > 0
                        and p.hole_cards and len(p.hole_cards) == 2):
                    hole_objs = [_card_obj_cache.get(c) for c in p.hole_cards]
                    if all(c is not None for c in hole_objs):
                        player_int = fast_hand_rank(hole_objs + board_card_objs)
                        # Compare hand rank categories (not exact values):
                        # e.g. both "Three of a Kind" even if kickers differ
                        is_playing_board = (
                            player_int // _TB_MULT == board_int_rank // _TB_MULT
                        )
                if not is_nothing and not is_playing_board:
                    continue
                notation = ""
                if p.hole_cards and len(p.hole_cards) == 2:
                    notation = _cards_to_notation(p.hole_cards)
                winner_rank = ""
                for w in showdown_players:
                    if w.seat in winners:
                        winner_rank = w.hand_rank_name or "unknown"
                        break
                items.append({
                    "category": "bad_bluff",
                    "rl_label": "bad",
                    "game_index": game_index,
                    "hand_number": hand.hand_number,
                    "player_name": p.name,
                    "bot_type": p.bot_type,
                    "pot_total": hand.pot_total,
                    "description": (
                        f"Failed bluff with {rank or 'weak hand'} ({notation}), "
                        f"lost {loss:,} to {winner_rank}"
                    ),
                    "context": {
                        "hole_cards": p.hole_cards,
                        "hand_rank": rank or "unshown",
                        "community_cards": hand.community_cards,
                        "loss": loss,
                        "winner_hand": winner_rank,
                    },
                })
                by_category["bad_bluff"] += 1

            # ── all_in_preflop: preflop all-in confrontation ──
            preflop_allins = [
                a for a in hand.actions
                if a.street == "preflop" and a.action_type == "allin"
            ]
            if len(preflop_allins) >= 2 and has_showdown:
                allin_seats = {a.seat for a in preflop_allins}
                allin_players = [p for p in hand.players if p.seat in allin_seats]
                desc_parts = []
                for p in allin_players:
                    rank = p.hand_rank_name or ""
                    notation = ""
                    if p.hole_cards and len(p.hole_cards) == 2:
                        notation = _cards_to_notation(p.hole_cards)
                    w_tag = " [W]" if p.is_winner else ""
                    desc_parts.append(f"{p.name}({notation or rank}){w_tag}")
                items.append({
                    "category": "all_in_preflop",
                    "rl_label": "neutral",
                    "game_index": game_index,
                    "hand_number": hand.hand_number,
                    "player_name": allin_players[0].name,
                    "bot_type": allin_players[0].bot_type,
                    "pot_total": hand.pot_total,
                    "description": f"Preflop all-in: {' vs '.join(desc_parts)}, pot {hand.pot_total:,}",
                    "context": {
                        "community_cards": hand.community_cards,
                        "matchup": [
                            {"name": p.name, "cards": p.hole_cards, "rank": p.hand_rank_name, "won": p.is_winner}
                            for p in allin_players
                        ],
                    },
                })
                by_category["all_in_preflop"] += 1

            # ── bad_call: called ≥33% pot on river with weak hand, lost ──
            bad_bluff_players: set[str] = set()
            for it in items[-50:]:  # check recent items only
                if (it["category"] == "bad_bluff"
                        and it["hand_number"] == hand.hand_number
                        and it["game_index"] == game_index):
                    bad_bluff_players.add(it["player_name"])

            for p in showdown_players:
                if p.seat in winners:
                    continue
                if p.name in bad_bluff_players:
                    continue
                rank = p.hand_rank_name or ""
                if rank not in self._WEAK_HANDS and rank not in ("", "Two Pair"):
                    continue
                for idx, ca in enumerate(river_actions):
                    if ca.seat != p.seat or ca.action_type != "call":
                        continue
                    call_amt = ca.amount
                    if call_amt == 0:
                        for j in range(idx - 1, -1, -1):
                            if river_actions[j].action_type in ("raise", "allin"):
                                call_amt = river_actions[j].amount
                                break
                    pot_at_time = ca.pot_at_time or 1
                    if call_amt >= pot_at_time * 0.33:
                        loss = p.stack_before - p.stack_after
                        if loss <= 0:
                            continue
                        notation = ""
                        if p.hole_cards and len(p.hole_cards) == 2:
                            notation = _cards_to_notation(p.hole_cards)
                        winner_rank = ""
                        for w in showdown_players:
                            if w.seat in winners:
                                winner_rank = w.hand_rank_name or "unknown"
                                break
                        items.append({
                            "category": "bad_call",
                            "rl_label": "bad",
                            "game_index": game_index,
                            "hand_number": hand.hand_number,
                            "player_name": p.name,
                            "bot_type": p.bot_type,
                            "pot_total": hand.pot_total,
                            "description": (
                                f"Loose call ({call_amt:,} into "
                                f"{pot_at_time:,} pot) with {rank or 'weak hand'} "
                                f"({notation}), lost to {winner_rank}"
                            ),
                            "context": {
                                "hole_cards": p.hole_cards,
                                "hand_rank": rank or "unshown",
                                "call_amount": call_amt,
                                "pot_at_call": pot_at_time,
                                "community_cards": hand.community_cards,
                                "loss": loss,
                                "winner_hand": winner_rank,
                            },
                        })
                        by_category["bad_call"] += 1
                        break

            # ── allin_showdown: any player went all-in and hand reached showdown ──
            all_allin_actions = [
                a for a in hand.actions if a.action_type == "allin"
            ]
            if all_allin_actions and has_showdown:
                allin_seats = {a.seat for a in all_allin_actions}
                allin_players_sd = [p for p in showdown_players if p.seat in allin_seats]
                # Also include callers of all-ins who went to showdown
                caller_players_sd = [p for p in showdown_players if p.seat not in allin_seats]
                if allin_players_sd:
                    desc_parts = []
                    for p in (allin_players_sd + caller_players_sd):
                        rank = p.hand_rank_name or ""
                        notation = ""
                        if p.hole_cards and len(p.hole_cards) == 2:
                            notation = _cards_to_notation(p.hole_cards)
                        w_tag = " [W]" if p.is_winner else ""
                        allin_tag = " ALL-IN" if p.seat in allin_seats else " CALL"
                        desc_parts.append(f"{p.name}({notation or rank}){allin_tag}{w_tag}")
                    items.append({
                        "category": "allin_showdown",
                        "rl_label": "neutral",
                        "game_index": game_index,
                        "hand_number": hand.hand_number,
                        "player_name": allin_players_sd[0].name,
                        "bot_type": allin_players_sd[0].bot_type,
                        "pot_total": hand.pot_total,
                        "description": f"All-in showdown: {' vs '.join(desc_parts)}, pot {hand.pot_total:,}",
                        "context": {
                            "community_cards": hand.community_cards,
                            "matchup": [
                                {
                                    "name": p.name,
                                    "cards": p.hole_cards,
                                    "rank": p.hand_rank_name,
                                    "won": p.is_winner,
                                    "is_allin": p.seat in allin_seats,
                                    "stack_before": p.stack_before,
                                    "stack_after": p.stack_after,
                                }
                                for p in (allin_players_sd + caller_players_sd)
                            ],
                        },
                    })
                    by_category["allin_showdown"] += 1

        # ── big_pot_relative: pots >= 3x average stack ──
        # Compute average stack across all hands
        total_stacks = 0
        total_stack_count = 0
        for _, hand in all_hands_indexed:
            for p in hand.players:
                if p.stack_before > 0:
                    total_stacks += p.stack_before
                    total_stack_count += 1
        avg_stack = total_stacks // max(total_stack_count, 1)
        big_pot_threshold = avg_stack * 3

        if avg_stack > 0:
            for game_index, hand in all_hands_indexed:
                if hand.pot_total >= big_pot_threshold:
                    # Check if already in items as big_pot
                    already_big_pot = any(
                        it["category"] == "big_pot_relative"
                        and it["hand_number"] == hand.hand_number
                        and it["game_index"] == game_index
                        for it in items[-200:]
                    )
                    if already_big_pot:
                        continue
                    winner_players = [p for p in hand.players if p.is_winner]
                    winner_names = [p.name for p in winner_players] or ["unknown"]
                    winner_bot = winner_players[0].bot_type if winner_players else ""
                    ratio = hand.pot_total / avg_stack
                    items.append({
                        "category": "big_pot_relative",
                        "rl_label": "neutral",
                        "game_index": game_index,
                        "hand_number": hand.hand_number,
                        "player_name": winner_names[0],
                        "bot_type": winner_bot,
                        "pot_total": hand.pot_total,
                        "description": (
                            f"Big pot ({hand.pot_total:,} = {ratio:.1f}x avg stack) "
                            f"won by {', '.join(winner_names)}"
                        ),
                        "context": {
                            "community_cards": hand.community_cards,
                            "avg_stack": avg_stack,
                            "ratio": round(ratio, 1),
                            "num_players": len(hand.players),
                            "blind_level": hand.blind_level,
                        },
                    })
                    by_category["big_pot_relative"] += 1

        # Sort by pot size descending, limit to 150
        items.sort(key=lambda x: x["pot_total"], reverse=True)
        items = items[:150]

        # Inject session_id / session_game_index for hand replay resolution
        if self.log_session_map:
            for item in items:
                gi = item.get("game_index", -1)
                if 0 <= gi < len(self.log_session_map):
                    sid, local_idx = self.log_session_map[gi]
                    item["session_id"] = sid
                    item["session_game_index"] = local_idx

        return {
            "total_notable": len(items),
            "by_category": dict(by_category),
            "items": items,
        }
