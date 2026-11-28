"""Owned physical-item eligibility and authenticated gold settlement (161.46).

Current DA applicability borrows qualified legacy clauses. No missing-source
amount is recovered in code; GoldPerProc explicitly enables the capability.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

_MODES = {
    "item_TFT_Item_ForceOfNature": "win",
    "item_TFT_Item_TacticiansRing": "timer",
    "item_TFT_Item_TacticiansScepter": "death",
}


@dataclass(frozen=True)
class TacticianCopy:
    unit_uid: int
    item_index: int
    item_id: str
    effect_id: str
    event: str
    chance_percent: float
    gold_per_proc: int
    timer: float | None


@dataclass(frozen=True)
class OwnedItemIntent:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    copies: tuple[TacticianCopy, ...]


@dataclass(frozen=True)
class TacticianEligibility:
    unit_uid: int
    team: int
    item_index: int
    item_id: str
    effect_id: str
    event: str
    occurred_at: float


@dataclass(frozen=True)
class ItemGoldReceipt:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    unit_uid: int
    item_index: int
    item_id: str
    effect_id: str
    event: str
    eligible: bool
    attempted: bool
    chance_percent: float
    roll: float | None
    success: bool
    requested_gold: int
    delivered_gold: int
    before_gold: int
    after_gold: int
    reason: str


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _copies(unit):
    if unit.is_summon:
        return ()
    result = []
    for index in unit.owned_item_indices:
        item = unit.items[index]
        event = _MODES.get(item.effect_id)
        if event is None or "GoldPerProc" not in item.params:
            continue
        amount = item.params["GoldPerProc"]
        chance = item.params.get("PercentGoldChance")
        timer = item.params.get("Timer") if event == "timer" else None
        if (not _finite(amount) or amount <= 0 or int(amount) != amount or not _finite(chance)
                or not 0 <= chance <= 100 or event == "timer" and (not _finite(timer) or timer <= 0)):
            raise ValueError("malformed authored item gold capability")
        result.append(TacticianCopy(unit.uid, index, item.id, item.effect_id, event, float(chance), int(amount), timer))
    return tuple(result)


def capture_owned_item_intent(player, round_id, kind):
    if kind not in ("player_combat", "ghost", "pve"):
        raise ValueError("unsupported owned combat kind")
    return OwnedItemIntent(player.player_id, (round_id.stage, round_id.round), kind,
                           tuple(copy for hex_ in sorted(player.board) for copy in _copies(player.board[hex_])))


class ItemEconomyTracker:
    def __init__(self, units, data):
        self.copies = tuple((unit, copy) for unit in units for copy in _copies(unit))
        self.checked = set()
        self._facts = {}
        self._finished = None
        self.time = 0.0

    @property
    def facts(self):
        return tuple(self._facts[key] for key in sorted(self._facts))

    def _record(self, unit, copy, time):
        key = (copy.unit_uid, copy.item_index)
        self._facts.setdefault(key, TacticianEligibility(copy.unit_uid, unit.team, copy.item_index, copy.item_id, copy.effect_id, copy.event, time))

    def advance(self, previous_time, now):
        self.time = now
        for unit, copy in self.copies:
            key = (copy.unit_uid, copy.item_index)
            if copy.event == "timer" and key not in self.checked and previous_time < copy.timer <= now:
                self.checked.add(key)
                if unit.alive:
                    self._record(unit, copy, copy.timer)

    def holder_died(self, unit, time):
        for original, copy in self.copies:
            if original is unit and copy.event == "death":
                self._record(unit, copy, time)

    def finish(self, winner):
        if self._finished is None:
            for unit, copy in self.copies:
                if copy.event == "win" and unit.team == winner:
                    self._record(unit, copy, self.time)
            self._finished = self.facts
        return self._finished


def publish_receipt(receipt):
    """Dynamic observation surface; observer returns never control settlement."""
    return receipt


def settle_authorized_item_gold(player, intent, result, side, rng):
    owned = {(c.unit_uid, c.item_index): c for c in intent.copies}
    own_uids = {c.unit_uid for c in intent.copies}
    eligible = set()
    seen = set()
    for fact in result.item_economy_facts:
        if not isinstance(fact, TacticianEligibility):
            raise ValueError("malformed item eligibility fact")
        identity = (fact.unit_uid, fact.item_index)
        full = (identity, fact.team, fact.event)
        if full in seen:
            raise ValueError("duplicate item eligibility fact")
        seen.add(full)
        if fact.team != side:
            if fact.unit_uid in own_uids:
                raise ValueError("owned fact has incorrect side")
            continue
        copy = owned.get(identity)
        if copy is None or (fact.item_id, fact.effect_id, fact.event) != (copy.item_id, copy.effect_id, copy.event):
            raise ValueError("item eligibility does not match pre-fight owned copy")
        eligible.add(identity)
    receipts = []
    for copy in intent.copies:
        before = player.gold
        has_event = (copy.unit_uid, copy.item_index) in eligible
        attempted = has_event and player.alive
        roll = rng.random() if attempted else None
        success = attempted and roll < copy.chance_percent / 100
        delivered = copy.gold_per_proc if success else 0
        player.gold += delivered
        reason = "no_event" if not has_event else "owner_dead" if not player.alive else "delivered" if success else "roll_failed"
        receipt = ItemGoldReceipt(intent.owner_id, intent.round_id, intent.kind, copy.unit_uid, copy.item_index, copy.item_id,
                                  copy.effect_id, copy.event, has_event, attempted, copy.chance_percent, roll, success,
                                  copy.gold_per_proc if attempted else 0, delivered, before, player.gold, reason)
        receipts.append(receipt)
        publish_receipt(receipt)
    return tuple(receipts)
