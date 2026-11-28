"""Augment offering and the player-scoped effect hooks they apply (doc 01 sec 8).

Doc 01 sec 8 recommends building the augment *system* -- offer 3, apply a
persistent hook -- and wiring up only a handful of simple augments. That is
exactly what this module is: the offering machinery is complete and general,
while the shipped ``data/augments.json`` covers stat and econ effects only.

**Why a second registry rather than reusing** :mod:`engine.effects`. That
registry's implementations all take a combat context and fire on a tick; an
augment hook takes a :class:`~engine.player.PlayerState` and fires on a round
boundary. Sharing one table would mean two incompatible call signatures behind
one lookup, so a data typo would surface as a ``TypeError`` deep inside combat
instead of as a missing effect. The two registries follow the same discipline:
an unregistered id warns **once** and no-ops, never crashes (doc 02 sec 2).

Stat-granting augments need no hook at all. Any ``params`` key naming a
modelled stat is applied to the player's whole board by
:func:`board_bonuses`, the same way a trait breakpoint's params work -- so a
purely statistical augment is pure data.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Sequence, TypeVar

from engine.items import ItemError
from engine.native_trait_grants import SOURCES as NATIVE_TRAIT_GRANT_SOURCES
from engine.schema import AugmentDef, GameData
from engine.stats import StatBonuses, bonuses_from_params

if TYPE_CHECKING:  # avoids a runtime cycle (player -> augments -> player)
    from engine.player import PlayerState
    from engine.shop import SharedPool

log = logging.getLogger(__name__)

# When a hook runs.
ON_PICK = "on_pick"
ON_ROUND_END = "on_round_end"

# (effect_id, when) -> implementation, populated by @register at import time.
AUGMENT_EFFECTS: dict[tuple[str, str], Callable] = {}
POOL_REQUIRED_EFFECTS: set[str] = set()
NATIVE_TRAIT_GRANT_EFFECTS = {effect: namespace for namespace, effect in NATIVE_TRAIT_GRANT_SOURCES.values()}

# Pool/overflow rules are simulator conventions, not sourced client behavior.
AUGMENT_CAVEATS = {
    "augment_DA_18_SprykinAugment": "Actual native namespace only; source onecopy/entry gifts use model shared-pool conservation and pending retry. Unknown imported history grants nothing; unknown exception outcome retains reservation and blocks replay.",
    "augment_DA_18_FaeTraitAugment": "Actual native namespace only; source onecopy/entry gifts use model shared-pool conservation and pending retry. Unknown imported history grants nothing; unknown exception outcome retains reservation and blocks replay.",
    "augment_grant_program": (
        "Grant schedules use model conventions for current-round DA reroll "
        "catchup, already-met level rewards, draw as nonwin, dead-owner "
        "suppression, unknown imported finite history and consume-on-delivery-"
        "exception without retry. Stage/round timing and pre-reward bench "
        "eligibility follow the named lifecycle model, not verified client "
        "execution (161.43)."
    ),
    "augment_DA_18_RiftbeastTraitAugment": (
        "Pool-backed fresh one-star gifts in printed order; unavailable or "
        "full-bench entries skip independently without retry, inventory or "
        "compensation. Immediate upgrades allowed; no automatic Alpha choice. "
        "These pool/overflow conventions are unverified (161.38)."
    )
}


@dataclass(frozen=True)
class ChampionRewardReceipt:
    champion_id: str
    delivered: bool


# Ids already reported as missing, so the warning fires once per id.
_reported_missing: set[str] = set()

F = TypeVar("F", bound=Callable)


def register(
    effect_id: str, when: str = ON_PICK, *, requires_pool: bool = False
) -> Callable[[F], F]:
    """Register an augment hook for ``effect_id``, firing at ``when``."""

    def decorator(fn: F) -> F:
        if requires_pool and when != ON_PICK:
            raise ValueError("pool context is only supported for on-pick hooks")
        key = (effect_id, when)
        if key in AUGMENT_EFFECTS:
            raise ValueError(
                f"augment effect {effect_id!r} ({when}) already registered"
            )
        AUGMENT_EFFECTS[key] = fn
        if requires_pool:
            POOL_REQUIRED_EFFECTS.add(effect_id)
        return fn

    return decorator


def is_implemented(effect_id: str | None, *, augment=None, data=None) -> bool:
    if effect_id in NATIVE_TRAIT_GRANT_EFFECTS:
        if augment is None or data is None or augment.effect_id != effect_id:
            return False
        from engine.native_trait_grants import _requests
        return (_requests(augment, data) is not None
                and callable(AUGMENT_EFFECTS.get((effect_id, ON_PICK))))
    return effect_id is not None and any(key[0] == effect_id for key in AUGMENT_EFFECTS)


def _resolve(effect_id: str | None, when: str, *, augment=None, data=None) -> Callable | None:
    """Look up a hook, warning once if the id has no implementation at all.

    An id that *is* implemented but simply has no hook for this phase is not a
    problem -- an on-pick augment legitimately does nothing at round end -- so
    only a wholly unknown id warns.
    """
    if effect_id is None:
        return None
    fn = AUGMENT_EFFECTS.get((effect_id, when))
    implemented = is_implemented(effect_id, augment=augment, data=data)
    if effect_id in NATIVE_TRAIT_GRANT_EFFECTS and not implemented:
        fn = None
    if fn is None and not implemented:
        if effect_id not in _reported_missing:
            _reported_missing.add(effect_id)
            log.warning(
                "augment effect_id %r has no implementation -- skipping it. "
                "Stats granted by the same augment still apply; only its "
                "special behaviour is missing.",
                effect_id,
            )
    return fn


# --- application ---------------------------------------------------------


def board_bonuses(augments: Sequence[AugmentDef], *, player=None) -> StatBonuses:
    """Stat bonuses every unit on the player's board receives.

    Only ``params`` keys that name a modelled stat contribute; everything else
    belongs to the augment's ``effect_id`` and is ignored here. That is what
    lets an augment with an unimplemented hook still deliver its stat half.
    """
    bonuses = StatBonuses()
    for augment in augments:
        if "CovenAugmentNative" not in augment.params:
            bonuses = bonuses.merged_with(bonuses_from_params(augment.params))
        if player is not None:
            bonuses = bonuses.merged_with(_growth_bonuses(player, augment))
    if player is not None and any("OwnedAugment" in a.params for a in augments):
        from engine.augment_lifecycle import bonus_stats

        bonuses = bonuses.merged_with(bonus_stats(player))
    return bonuses


def _growth_bonuses(player, augment):
    result = StatBonuses()
    if "OwnedStatScaling" in augment.params:
        scaling = augment.params["OwnedStatScaling"]
        if "per_level" in scaling:
            for stat, amount in scaling["per_level"].items():
                result.add(stat, amount * player.level)
        if "per_missing_health" in scaling and player.native_max_hp is not None:
            for stat, amount in scaling["per_missing_health"].items():
                result.add(stat, amount * (player.native_max_hp - player.hp))
        if "per_equipped_item" in scaling:
            equipped = sum(len(unit.owned_items) for unit in player.all_units)
            for stat, amount in scaling["per_equipped_item"].items():
                result.add(stat, amount * equipped)
    record = player.augment_progress.get(augment.id)
    if record is not None and record.known and "GrantProgram" in augment.params:
        steps = augment.params.get("GrantProgram", ())
        for step, uses in zip(steps, record.step_uses, strict=True):
            count = max(0, uses - step.get("delay", 0))
            for stat, amount in step["grants"].get("growth", {}).items():
                result.add(stat, amount * count)
    return result


def unit_bonuses(augments, unit, *, player=None) -> StatBonuses:
    """Combat-start bonuses whose eligibility depends on the holder."""
    equipped = bool(unit.owned_items)
    emblem = any(item.category == "emblem" for item in unit.owned_items)
    selectors = ["equipped" if equipped else "unequipped", f"cost_{unit.champion.cost}"]
    if emblem or unit.champion.cost == 3:
        selectors.append("cost_3_or_emblem")
    result = StatBonuses()
    for augment in augments:
        bonuses = augment.params.get("AugmentUnitBonuses", {})
        for selector in selectors:
            result = result.merged_with(bonuses_from_params(bonuses.get(selector, {})))
        if player is not None and augment.params.get("DoubleGrowthAtCost") == unit.champion.cost:
            result = result.merged_with(bonuses_from_params(augment.params), _growth_bonuses(player, augment))
    return result


def next_offer_tier(tier, held):
    if not held:
        return tier
    tiers = ("silver", "gold", "prismatic")
    delta = int(held[-1].params.get("next_augment_tier_delta", 0))
    return tiers[min(len(tiers) - 1, max(0, tiers.index(tier) + delta))]


@register("augment_unit_bonuses")
@register("augment_offer_tier")
@register("augment_combat_rules")
@register("augment_owned_economy")
def _read_during_play(player, augment):
    """Combat projection and owned planning operations read these definitions."""


def after_reroll(player, rng):
    for augment in player.augments:
        chance = augment.params.get("RerollRefundChance", 0)
        if chance and rng.random() < chance:
            player.free_rerolls += 1


def on_craft(player, incoming, completed):
    if incoming is not None and incoming.is_component and not completed.is_component and incoming.id in completed.recipe:
        player.free_rerolls += sum(int(augment.params.get("CraftedRerolls", 0))
                                   for augment in player.augments)


def pvp_loss_damage(player, damage):
    limits = []
    for augment in player.augments:
        if augment.params.get("PvpLossDamageMultiplier"):
            damage *= int(augment.params["PvpLossDamageMultiplier"])
        if "PvpLossDamageLimit" in augment.params:
            limits.append(int(augment.params["PvpLossDamageLimit"]))
    return min(damage, *limits) if limits else damage


def validate_on_pick(augment: AugmentDef, pool: "SharedPool | None", *, data=None, player=None, committed=False) -> None:
    """Reject missing required context before a pick commits (161.38)."""
    from engine import augment_programs

    if augment.effect_id == augment_programs.EFFECT_ID:
        steps = augment_programs.compile_program(augment, data)
        if pool is None and any(step.grants.champions for step in steps):
            from engine.player import IllegalAction

            raise IllegalAction("this augment pick requires the shared pool")
    native = augment.effect_id in NATIVE_TRAIT_GRANT_EFFECTS
    if native:
        from engine.native_trait_grants import _requests, validate_pick
        if data is None:
            if NATIVE_TRAIT_GRANT_EFFECTS[augment.effect_id] in augment.params:
                raise ValueError("native trait grant source data required")
            return
        if _requests(augment, data) is None:
            return
        if player is None:
            raise ValueError("native trait grant owner history required")
        validate_pick(player, augment, pool, committed=committed)
    if augment.effect_id in POOL_REQUIRED_EFFECTS and pool is None:
        from engine.player import IllegalAction

        raise IllegalAction("this augment pick requires the shared pool")
    if augment.effect_id == "augment_lifecycle" and player is not None and not committed:
        from engine.augment_lifecycle import prepare_pick

        prepare_pick(player, augment, pool)


@register("augment_lifecycle", requires_pool=True)
def _owned_lifecycle(player, augment, pool):
    from engine.augment_lifecycle import on_pick

    on_pick(player, augment, pool)


def apply_on_pick(
    player: "PlayerState", augment: AugmentDef, pool: "SharedPool | None" = None
) -> tuple[ChampionRewardReceipt, ...] | None:
    """Fire ``augment``'s one-shot effect, the moment it is chosen."""
    validate_on_pick(augment, pool, data=getattr(player, "data", None), player=player, committed=True)
    fn = _resolve(augment.effect_id, ON_PICK, augment=augment, data=getattr(player, "data", None))
    if fn is not None:
        if augment.effect_id in POOL_REQUIRED_EFFECTS:
            return fn(player, augment, pool)
        if augment.effect_id == "augment_grant_program":
            return fn(player, augment, pool)
        return fn(player, augment)
    return None


def apply_on_round_end(player: "PlayerState") -> None:
    """Fire every held augment's per-round effect, after income is paid."""
    for augment in player.augments:
        fn = _resolve(augment.effect_id, ON_ROUND_END, augment=augment, data=getattr(player, "data", None))
        if fn is not None:
            fn(player, augment)


def level_cap(config, definitions) -> int:
    """Highest level a current or potential augment set can authorize."""
    cap = max((int(augment.params.get("PlayerLevelCap", 0)) for augment in definitions),
              default=config.max_level)
    available = max(config.shop_odds, default=config.max_level)
    return max(config.max_level, min(cap, available))


def extra_board_slots(augments: Sequence[AugmentDef]) -> int:
    """Additional units the player may field, summed over held augments.

    Read directly rather than through a hook because board size is queried
    constantly (every legality check) and must stay cheap and side-effect free.
    """
    return sum(int(a.params.get("board_slots", 0)) for a in augments)


# --- offering ------------------------------------------------------------


class AugmentOffer:
    """Draws augment choices, without repeats within a player's own game.

    Real TFT draws from a shared, per-player-independent pool; a player is
    never offered an augment they already hold. Offers are drawn from the
    match's seeded ``Random`` so a whole game still replays from its seed.
    """

    def __init__(self, data: GameData) -> None:
        self.data = data
        self._by_tier = {
            tier: data.augments_of_tier(tier)
            for tier in {a.tier for a in data.augments.values()}
        }

    def offer(
        self, tier: str, rng: random.Random, exclude: Sequence[AugmentDef] = (), *, stage: int | None = None,
        player: PlayerState | None = None,
    ) -> tuple[AugmentDef, ...]:
        """``config.augments.choices`` augments of ``tier``, or fewer if the
        tier is too small to fill the offer."""
        held = {a.id for a in exclude}
        available = [
            a for a in self._by_tier.get(tier, ())
            if a.id not in held
            and (stage is None or "PrimalAugmentNative" not in a.params
                 or a.params["PrimalAugmentNative"]["Stage"] == stage)
        ]
        if player is not None and any("RivalAugmentNative" in a.params for a in available):
            from engine.traits import trait_counts

            counts = trait_counts(player.board_units)
            available = [a for a in available if "RivalAugmentNative" not in a.params
                         or (stage in a.params["RivalAugmentNative"]["Stages"]
                             and counts.get(a.params["RivalAugmentNative"]["RequiredTrait"]) == 1)]
        count = min(self.data.config.augments.choices, len(available))
        if count == 0:
            return ()
        return tuple(rng.sample(available, count))


# --- shipped hooks -------------------------------------------------------
#
# Doc 01 sec 8's "handful of simple augments": econ tweaks and free items.
# Anything combat-shaped is expressed as stat params instead and needs no code.


@register("augment_DA_18_RiftbeastTraitAugment", requires_pool=True)
def _champion_rewards(
    player: "PlayerState", augment: AugmentDef, pool: "SharedPool"
) -> tuple[ChampionRewardReceipt, ...]:
    """Independent gifts, in declared order (doc 99 entry 161.38)."""
    return tuple(
        ChampionRewardReceipt(
            champion_id, player.grant_champion(champion_id, pool) is not None
        )
        for champion_id in augment.params.get("ChampionRewards", ())
    )


@register("augment_instant_gold")
def _instant_gold(player: "PlayerState", augment: AugmentDef) -> None:
    player.gold += int(augment.params.get("gold", 0))


@register("augment_instant_xp")
def _instant_xp(player: "PlayerState", augment: AugmentDef) -> None:
    player.grant_xp(int(augment.params.get("xp", 0)))


@register("augment_instant_items")
def _instant_items(player: "PlayerState", augment: AugmentDef) -> None:
    """Grant named items into the bag.

    Unknown item ids are skipped with a warning rather than raising: an
    augment referencing an item the current set does not ship should not take
    a match down (doc 03 sec 2.4).
    """
    for item_id in augment.params.get("items", ()):
        try:
            player.add_item(str(item_id))
        except ItemError:
            log.warning(
                "augment %r grants unknown item %r -- skipping", augment.id, item_id
            )


@register("augment_bonus_income", when=ON_ROUND_END)
def _bonus_income(player: "PlayerState", augment: AugmentDef) -> None:
    player.gold += int(augment.params.get("gold", 0))


@register("augment_extra_board_slot")
def _extra_board_slot(player: "PlayerState", augment: AugmentDef) -> None:
    """No-op on pick; :func:`extra_board_slots` reads ``params.board_slots``.

    Registered anyway so the id is *known* and does not trip the missing-effect
    warning -- the behaviour is real, it is just read rather than fired.
    """
    return None


@register("augment_grant_program")
def _grant_program(player: "PlayerState", augment: AugmentDef, pool=None):
    from engine import augment_programs

    return augment_programs.apply_on_pick(player, augment, pool)


def _native_trait_bench_grants(player, augment, pool):
    from engine.native_trait_grants import on_pick
    return on_pick(player, augment, pool)


for _effect in NATIVE_TRAIT_GRANT_EFFECTS:
    register(_effect, requires_pool=True)(_native_trait_bench_grants)
