"""State -> fixed-size feature vector encoding (doc 03 sec 3.1).

Everything is packed into one flat ``float32`` vector so a plain MLP policy
works out of the box. The layout is built from the loaded data's dimensions
(champion count, trait count, board size), so swapping in the full Set 17
dataset at milestone 8 changes the vector's size but needs no code change.

Two champion encodings exist, and **the simple one measured better** --
``champion_encoding="index"`` is the default for that reason, not by inertia.

- ``index`` packs champion identity into a single normalised ordinal. In
  principle this is wrong: it implies champion *n* resembles champion *n+1*,
  and sorted by id that similarity is fictional. It also cannot express what a
  shop or bench unit would contribute to a trait.
- ``features`` fixes both, describing a champion by role, base stats and a
  multi-hot of its traits (47 floats per slot against 4, so 2056 observation
  dims against 240).

Measured on the real 63-champion set, behaviour-cloning the scripted policy
then evaluating over 60 unseen seeds:

===============  ==================  ====================
budget           index (match/place) features (match/place)
===============  ==================  ====================
150 ep, 25 epoch 62.4% / 7.78        64.4% / 7.58
150 ep, 50 epoch 71.6% / 6.78        90.3% / 7.42
400 ep, 50 epoch 80.4% / 6.05        91.8% / 6.95
===============  ==================  ====================

``features`` imitates the expert far more accurately at every budget and plays
*worse* at every budget, and 2.7x more expert data did not close the gap. The
richer encoding appears to fit the expert's state distribution and generalise
off it poorly -- most of its width is sparse trait bits across 28 mostly-empty
board slots. Keep this in mind before assuming a defect in the encoding is
what limits the agent: on this evidence it is not (doc 99 entry 6b.5).

The comparison was behaviour-cloning only, with no PPO phase, so it is
evidence about representation rather than about the final ceiling.

Doc 03 sec 3.1 notes a set/attention encoder is the natural upgrade beyond
either of these, and would address the sparsity these numbers point at.

Opponent visibility defaults to HP / level / streak, per doc 03 sec 3.1.
``scouting="full"`` adds the board-strength summary doc 03 lists as the v2
addition -- see :data:`SCOUTING_MODES` for what it exposes and why it is not
the default.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from gymnasium import spaces

from engine import alpha
from engine.augments import level_cap
from engine.economy import RoundId
from engine.items import validate_generated_item_projection
from engine.player import PlayerState
from engine.rival import (
    assess_rival_board,
    compile_rival_capability,
    validate_rival_policy_projection,
)
from engine.schema import ROLES, GameData
from engine.shop_offers import (
    compile_shop_offer_capabilities,
    validate_shop_offer_policy_projection,
)
from engine.shop_traits import (
    compile_shop_capabilities,
    validate_shop_policy_projection,
)
from engine.stats import BASE_ABILITY_POWER
from engine.traits import active_traits, trait_counts
from engine.wisp_effects import (
    compile_wisp_effect_capabilities,
    validate_wisp_effect_policy_projection,
    wisp_effect_types,
)
from engine.wisp_ownership import (
    compile_wisp_ownership_capabilities,
    validate_wisp_ownership_policy_projection,
    wisp_ownership_policy_facts,
)
from engine.wisp_rewards import (
    compile_wisp_reward_capabilities,
    validate_wisp_reward_policy_projection,
)
from engine.wisps import validate_wisp_policy_projection
from rl.ownership import temporary_observation_facts

CHAMPION_ENCODINGS = ("features", "index")

# How much of an opponent's board the agent may see (doc 03 sec 3.1).
#
# ``summary`` (default) is doc 03's v1: HP, level and streak only -- the
# information a TFT client shows without scouting.
# ``full`` adds the v2 scouting block: board size, total board value, best
# star level, average unit cost, item count, and the opponent's trait tiers.
#
# Scouting is *legal* in TFT -- you may visit any board between rounds -- so
# ``full`` is not cheating. It was once **measured harmful** (-0.303, t=-2.34,
# n=300; doc 99 entry 19.1), and that verdict has since been **withdrawn**.
# Re-measured against the frozen engine the sign reversed: +0.270 placement
# better than its control, t=-1.79, which does not reach significance (22.2).
#
# It stays off by default anyway, for a weaker but still sufficient reason: it
# has never been shown to help. Both arms remain worse than skipping PPO.
#
# What the reversal cost is the *generalisation*. 19.1 paired this with the
# champion-encoding A/B and concluded that widening this flat observation with
# sparse features is a known-harmful operation, with the burden of proof on any
# future widening. That claim now rests on one surviving data point. The likely
# reason this half moved: it was measured on a game whose boards carried no
# items, so the added features encoded far less than they do now.
#
# Single training seed -- needs 3-seed replication before it is quoted as a
# result in either direction (22.4).
SCOUTING_MODES = ("summary", "full")
SCOUT_TOKEN_MODE = "tokens"

# Per-opponent scouting block, before the trait multi-hot: board unit count,
# total board value, best star level, average unit cost, items on board, and
# whether the opponent is at their unit cap (i.e. cannot field more).
SCOUT_FEATURES = 6

# Legacy per-unit width: (champion index, cost, star level, item count).
UNIT_FEATURES = 4

# Feature encoding, per unit slot: cost, star level, item count, then a
# one-hot role, four normalised base stats, and a multi-hot of the champion's
# traits (width = number of traits, added at runtime).
UNIT_SCALAR_FEATURES = 3
UNIT_ROLE_FEATURES = len(ROLES)
UNIT_STAT_FEATURES = 4
# Per-opponent: (hp, level, streak count, streak is-win flag).
OPPONENT_FEATURES = 4
# Self scalars: gold, level, xp, hp, streak count, streak sign, stage, round,
# board count, bench count, item bag count, actions remaining, and whether the
# board is at its unit cap. The last is derivable from board count and level,
# but it is a *comparison* between two encoded values, and it switches the
# expert's placement rule between two regimes -- field into an empty hex, or
# evict the weakest fielded unit. A probe missing it fit 42.5% of PLACE labels
# on its own training set; with it, 81.4% (doc 99 entry 30).
SELF_FEATURES = 13
# Selection state for the two-step SELECT -> PLACE move interaction:
# (holding a unit, which slot, is it a board slot, then the held unit's
# champion / cost / star / attack range).
#
# Without this the policy cannot tell whether it is mid-move, nor what it is
# holding -- and attack range is what decides front-line vs back-line
# placement. The action mask gates *legality*, but the network still needs
# these as *features* to choose sensibly among the legal options.
SELECTION_FEATURES = 7

# Per shop slot, appended to whichever champion encoding is in use:
#
#   owned    -- does the player already hold a copy of this champion?
#   synergy  -- how many units the player owns share a trait with it?
#
# These are *relational*: each is a comparison between the shop slot and the
# current roster, not a property of the champion. Doc 99 entry 29 measured why
# that distinction matters. A 1281-parameter model given these two quantities
# (plus cost and slot) predicts the scripted expert's BUY choice with 91.2%
# accuracy; the trained agent, which must derive them from the flat vector,
# manages 48% -- unchanged by 3.75x more data, by DAgger, and by the `features`
# encoding's full trait multi-hot, which supplies the raw traits but not the
# comparison.
#
# Deriving them is not hard in principle and is apparently very hard in
# practice: `owned` needs an identity match against every board and bench slot,
# `synergy` a dot product between the champion's traits and the board's trait
# counts. Neither is a computation a flat MLP over a concatenated vector finds
# naturally.
SHOP_DERIVED_FEATURES = 2

# Per owned unit slot (board and bench), appended to the champion encoding:
#
#   star_rank -- this unit's star level as a rank among the player's units
#   cost_rank -- this unit's cost as a rank among the player's units
#
# Both are already *derivable*: star and cost are encoded per slot. The agent
# still scores 21.9% on SELECT, whose rule is `max(bench, key=(star, cost))` --
# a rule a 1281-parameter model predicts at **100%** given these quantities
# (doc 99 entry 30). What is missing is not the information but the
# *comparison*, which is the same failure mode BUY had.
#
# Deliberately two separate ranks rather than one composite "strength" score.
# The expert's notion of strength is lexicographic (star, cost); encoding that
# directly would hand over its policy rather than a fact about the board. Ranks
# are policy-neutral -- an ordering the player can see -- and leave the agent to
# discover how to combine them.
UNIT_RANK_FEATURES = 2

# Optionally appended after the ranks, per owned unit slot:
#
#   copies -- how many copies of this champion the player holds at this unit's
#             star level, normalised by the 3 needed to combine.
#
# The ranks above supply the *ordering* the SELECT rule needs. The SELL rule
# needs one operation more: it refuses to sell combine progress, so it must
# know which units are a pair. That is an **identity match across slots** --
# comparing champion ids between units in different slots -- and doc 99's
# observation rule names it alongside the ranking as something a flat MLP does
# not derive.
#
# Measured before adding it (doc 99 entry 38.6): five hand-computed per-slot
# floats predict the teacher's sell choice at 100% on held-out data, while the
# real observation manages 20.7%. Drop `copies` from those five and the probe
# cannot fit even its own training set (34.7%), because without it the label
# is not a function of the features at all.
#
# This is a *count the player can read off their own board*, not a strength
# score. The line from doc 99 entry 38.4 holds: facts yes, the expert's
# lexicographic combination of them no.
UNIT_COPY_FEATURES = 1
UNIT_RANGE_FEATURES = 1


@dataclass(frozen=True)
class ObservationSpec:
    """The layout and dimensions of the observation vector."""

    n_champions: int
    n_traits: int
    board_slots: int
    bench_slots: int
    shop_slots: int
    n_opponents: int
    n_augments: int = 0
    augment_choices: int = 0
    champion_encoding: str = "index"
    scouting: str = "summary"
    copy_counts: bool = False
    unit_range: bool = False
    permanent_ap: bool = False
    permanent_health: bool = False
    alpha_slots: int = 0
    emerald_pairing: bool = False
    weighted_slots: bool = False
    grant_programs: bool = False
    finite_program_steps: int = 0
    shop_traits: bool = False
    rival_progress: bool = False
    fae_progress: bool | Literal[2] = False
    sprykin_riders: bool = False
    native_trait_grants: int = 0
    free_reroll_source: bool = False
    wisp_combat_rewards: bool = False
    wisp_combat_effects: int = 0
    shop_offer_stars: bool = False
    shop_guarantee: bool = False
    wisp_ownership: bool = False
    wisp_commerce: bool = False
    public_temporary: bool = False
    ownership_threshold: int = 0
    ownership_choices: int = 0
    ordered_item_slots: int = 0
    bag_item_slots: int = 0
    native_teemo: bool = False
    native_armory_choices: int = 0
    lucky_chest_choices: int = 0
    elderwood_slots: int = 0

    @property
    def opponent_width(self) -> int:
        """Width of one opponent's block, which the scouting mode decides."""
        if self.scouting == "summary":
            return (
                3 * self.board_slots * int(self.public_temporary)
                + 2 * int(self.emerald_pairing)
                + OPPONENT_FEATURES
                + 2 * int(self.weighted_slots)
                + int(self.permanent_ap)
                + int(self.permanent_health)
                + (2 if self.alpha_slots else 0)
            )
        return (
            3 * self.board_slots * int(self.public_temporary)
            + 2 * int(self.emerald_pairing)
            + OPPONENT_FEATURES
            + 2 * int(self.weighted_slots)
            + SCOUT_FEATURES
            + self.n_traits
            + int(self.permanent_ap)
            + int(self.permanent_health)
            + (2 if self.alpha_slots else 0)
        )

    @property
    def unit_width(self) -> int:
        """Width of one unit slot, which the champion encoding decides.

        Both encodings then append :data:`UNIT_RANK_FEATURES`.
        """
        if self.champion_encoding == "index":
            base = UNIT_FEATURES
        else:
            base = (
                UNIT_SCALAR_FEATURES
                + UNIT_ROLE_FEATURES
                + UNIT_STAT_FEATURES
                + self.n_traits
            )
        return (
            base
            + UNIT_RANK_FEATURES
            + (UNIT_COPY_FEATURES if self.copy_counts else 0)
            # Doc 99 entry 83: the teacher's whole placement rule thresholds on
            # `attack_range <= 1`, and under the `index` encoding a unit's range
            # is recoverable only by memorising champion id -> range. CLAUDE.md:
            # a quantity behind an identity match will not be derived by a flat
            # MLP, so it is supplied. One float per slot, against ~1800 for the
            # `features` encoding that carries it (rejected three times, §44).
            + (UNIT_RANGE_FEATURES if self.unit_range else 0)
            + int(self.weighted_slots)
            + int(self.permanent_ap)
            + int(self.permanent_health)
            + (2 if self.alpha_slots else 0)
            + 3 * int(self.emerald_pairing)
            + 3 * int(self.wisp_ownership)
            + 2 * int(self.sprykin_riders)
        )

    @property
    def shop_width(self) -> int:
        """Shop slots hold an un-owned champion: no star level or items.

        Under the feature encoding they reuse the full unit layout (star and
        item count simply stay 0), so the policy can compare a shop unit
        against a benched one feature-for-feature.

        Both encodings then append :data:`SHOP_DERIVED_FEATURES` -- ``owned``
        and ``synergy``. See the module comment: these are *relational* facts
        about the slot and the current board, and no amount of raw champion
        description substitutes for them.
        """
        base = (
            2
            if self.champion_encoding == "index"
            else self.unit_width
            - UNIT_RANK_FEATURES
            - (UNIT_COPY_FEATURES if self.copy_counts else 0)
            - int(self.weighted_slots)
            - int(self.permanent_ap)
            - int(self.permanent_health)
            - (2 if self.alpha_slots else 0)
            - 3 * int(self.emerald_pairing)
            - 3 * int(self.wisp_ownership)
            - 2 * int(self.sprykin_riders)
        )
        return base + int(self.shop_offer_stars and self.champion_encoding == "index") + int(self.weighted_slots) + SHOP_DERIVED_FEATURES

    @property
    def augment_width(self) -> int:
        """Held augments (multi-hot) plus a one-hot per offered choice.

        One-hot rather than an ordinal, because augment ids have no meaningful
        order -- and unlike champions there are few enough of them that the
        one-hot stays small. Zero when the dataset ships no augments, so the
        section vanishes entirely rather than padding with dead floats.
        """
        if not self.n_augments:
            return 0
        return self.n_augments * (1 + self.augment_choices)

    @property
    def augment_program_width(self) -> int:
        """Owned free rerolls and finite economic inventories (161.43)."""
        return int(self.grant_programs or self.free_reroll_source) + (
            2 * self.finite_program_steps if self.grant_programs else 0
        )

    @property
    def shop_trait_width(self) -> int:
        """Seven owned facts for the admitted shop-state domain (161.45)."""
        return 7 if self.shop_traits else 0

    @property
    def size(self) -> int:
        return sum(width for _, width in self.describe())

    @property
    def rival_width(self) -> int:
        return 4 if self.rival_progress else 0

    @property
    def fae_width(self) -> int:
        return 5 if type(self.fae_progress) is int and self.fae_progress == 2 else 4 if self.fae_progress else 0

    @property
    def wisp_combat_rewards_width(self) -> int:
        return 4 if self.wisp_combat_rewards else 0

    @property
    def wisp_combat_effects_width(self) -> int:
        return 1 + self.wisp_combat_effects if self.wisp_combat_effects else 0

    @property
    def wisp_ownership_width(self) -> int:
        return 3 + self.ownership_threshold + self.ownership_choices if self.wisp_ownership else 0

    @property
    def native_armory_width(self) -> int:
        return 8+self.bench_slots+self.native_armory_choices if self.native_armory_choices else 0

    @property
    def owned_item_identity_width(self) -> int:
        return (self.board_slots + self.bench_slots) * self.ordered_item_slots + self.bag_item_slots

    @property
    def shop_guarantee_width(self) -> int:
        return 2 if self.shop_guarantee else 0

    def describe(self) -> list[tuple[str, int]]:
        """Section name and width, in layout order. Also used to locate sections."""
        return [
            ("self", SELF_FEATURES),
            ("selection", SELECTION_FEATURES),
            ("capacity", int(self.weighted_slots)),
            ("alpha", 3 if self.alpha_slots else 0),
            ("board", self.board_slots * self.unit_width),
            ("bench", self.bench_slots * self.unit_width),
            ("shop", self.shop_slots * self.shop_width),
            ("traits", self.n_traits),
            ("augments", self.augment_width),
            ("augment_program", self.augment_program_width),
            ("shop_traits", self.shop_trait_width),
            ("rival_progress", self.rival_width),
            *([("fae_progress", self.fae_width)] if self.fae_progress else []),
            *([("sprykin_riders", 1)] if self.sprykin_riders else []),
            *([("native_trait_grants", self.native_trait_grants)] if self.native_trait_grants else []),
            ("wisp_combat_rewards", self.wisp_combat_rewards_width),
            ("wisp_combat_effects", self.wisp_combat_effects_width),
            ("shop_guarantee", self.shop_guarantee_width),
            *([("wisp_ownership", self.wisp_ownership_width)] if self.wisp_ownership else []),
            *([("wisp_commerce", 8)] if self.wisp_commerce else []),
            *([("owned_item_identity", self.owned_item_identity_width)] if self.owned_item_identity_width else []),
            *([("native_teemo", 13)] if self.native_teemo else []),
            *([("native_armory",self.native_armory_width)] if self.native_armory_choices else []),
            *([("lucky_chest", self.lucky_chest_choices)] if self.lucky_chest_choices else []),
            *([("elderwood_placements", 2 * self.elderwood_slots)] if self.elderwood_slots else []),
            ("opponents", self.n_opponents * self.opponent_width),
        ]

    def offset_of(self, section: str) -> int:
        """Index where ``section`` starts. Keeps tests off hard-coded offsets."""
        cursor = 0
        for name, width in self.describe():
            if name == section:
                return cursor
            cursor += width
        raise KeyError(f"unknown observation section {section!r}")


# Every ObservationEncoder option that changes the observation layout. Kept
# beside the class and pinned to its signature by
# `test_layout_options_covers_every_encoder_option`, because the failure mode
# for an omission is a shape error thrown deep inside torch, hours into a run.
LAYOUT_OPTIONS = ("champion_encoding", "scouting", "copy_counts", "unit_range")


class ObservationEncoder:
    """Turns a :class:`PlayerState` and its match context into a feature vector."""

    def __init__(
        self,
        data: GameData,
        board_slots: int,
        n_opponents: int,
        champion_encoding: str = "index",
        scouting: str = "summary",
        copy_counts: bool = False,
        unit_range: bool = False,
    ) -> None:
        if champion_encoding not in CHAMPION_ENCODINGS:
            raise ValueError(
                f"champion_encoding must be one of {CHAMPION_ENCODINGS}, "
                f"got {champion_encoding!r}"
            )
        if scouting not in SCOUTING_MODES:
            raise ValueError(
                f"scouting must be one of {SCOUTING_MODES}, got {scouting!r}"
            )
        self.data = data
        self.champion_encoding = champion_encoding
        self.scouting = scouting
        self.copy_counts = copy_counts
        self.unit_range = unit_range
        self.champion_ids = tuple(sorted(data.champions))
        self.trait_ids = tuple(sorted(data.traits))
        self.augment_ids = tuple(sorted(data.augments))
        self._champion_index = {cid: i for i, cid in enumerate(self.champion_ids)}
        self._trait_index = {tid: i for i, tid in enumerate(self.trait_ids)}
        self._augment_index = {aid: i for i, aid in enumerate(self.augment_ids)}
        self._role_index = {role: i for i, role in enumerate(sorted(ROLES))}
        from engine.augment_programs import compile_program

        programs = {
            aid: compile_program(data.augments[aid])
            for aid in self.augment_ids
            if "GrantProgram" in data.augments[aid].params
        }
        self._finite_program_steps = tuple(
            (aid, ordinal, step.limit + step.delay)
            for aid, steps in programs.items()
            for ordinal, step in enumerate(steps)
            if step.limit is not None
        )
        self._shop_offer_capabilities = compile_shop_offer_capabilities(data)
        self._wisp_reward_capabilities = compile_wisp_reward_capabilities(data)
        self._wisp_effect_capabilities = compile_wisp_effect_capabilities(data)
        self._wisp_effect_types = wisp_effect_types(data)
        self._wisp_ownership_capabilities = compile_wisp_ownership_capabilities(data)
        from engine.wisp_commerce import enabled

        self._wisp_commerce_enabled = enabled(data)
        self.item_ids = tuple(sorted(data.items))
        self._ordered_item_index = {key: (i + 1)/(len(self.item_ids) + 1) for i,key in enumerate(self.item_ids)}
        self._rival_capability = compile_rival_capability(data)
        from engine.fae import compile_fae_capability

        self._fae_capability = compile_fae_capability(data)
        from engine.sprykin_ownership import enabled as riders_enabled
        self._sprykin_riders_enabled = riders_enabled(data)
        from engine.native_trait_grants import observation_catalog
        self._native_grant_catalog = observation_catalog(data)
        from engine.set18_teemo import native_profile

        self._native_teemo_enabled = native_profile(data) is not None
        from engine.native_armory_planning import policy_dimensions
        from engine.set18_elderwood import planning_slot_count
        self._native_armory_dimensions=policy_dimensions(data)
        self._shop_capabilities = compile_shop_capabilities(data)
        self.spec = ObservationSpec(
            native_teemo=self._native_teemo_enabled,
            native_armory_choices=self._native_armory_dimensions.choices,
            lucky_chest_choices=self._native_armory_dimensions.lucky_chest_choices,
            elderwood_slots=planning_slot_count(data),
            wisp_ownership=self._wisp_ownership_capabilities.enabled,
            wisp_commerce=self._wisp_commerce_enabled,
            public_temporary=self._wisp_ownership_capabilities.enabled,
            ownership_threshold=self._wisp_ownership_capabilities.blood_threshold or 0,
            ownership_choices=self._wisp_ownership_capabilities.choices_per_anvil or 0,
            ordered_item_slots=data.config.max_items_per_unit if (self._wisp_ownership_capabilities.enabled or self._native_armory_dimensions.choices) else 0,
            bag_item_slots=self._native_armory_dimensions.bag_slots if (self._wisp_ownership_capabilities.enabled or self._native_armory_dimensions.choices) else 0,
            shop_traits=self._shop_capabilities.enabled,
            rival_progress=self._rival_capability is not None,
            fae_progress=(2 if self._fae_capability and self._fae_capability.native else self._fae_capability is not None),
            sprykin_riders=self._sprykin_riders_enabled,
            native_trait_grants=(2+len(self._native_grant_catalog) if self._native_grant_catalog else 0),
            wisp_combat_rewards=bool(self._wisp_reward_capabilities),
            wisp_combat_effects=len(self._wisp_effect_types),
            shop_offer_stars=self._shop_offer_capabilities.starred_enabled,
            shop_guarantee=self._shop_offer_capabilities.guarantee_enabled,
            free_reroll_source=self._native_teemo_enabled or any(c.resource == "free_rerolls" for c in self._wisp_reward_capabilities.values()),
            n_champions=len(self.champion_ids),
            grant_programs=bool(programs),
            finite_program_steps=len(self._finite_program_steps),
            n_traits=len(self.trait_ids),
            board_slots=board_slots,
            bench_slots=data.config.bench_size,
            shop_slots=data.config.shop_slots,
            n_opponents=n_opponents,
            n_augments=len(self.augment_ids),
            augment_choices=data.config.augments.choices,
            champion_encoding=champion_encoding,
            scouting=scouting,
            copy_counts=copy_counts,
            unit_range=unit_range,
            alpha_slots=alpha.max_capacity(data),
            emerald_pairing="DA_Emerald18" in data.traits,
            weighted_slots=any(c.team_slots != 1 or c.trait_contributions
                               for c in data.champions.values()),
            permanent_health=any(
                "UniqueTraitHealthPerStack" in bp.params
                for trait in data.traits.values()
                for bp in trait.breakpoints
            ),
            permanent_ap=any(
                c.ability and "APOnKill" in c.ability.params
                for c in data.champions.values()
            ),
        )
        # Normalisers keep every feature roughly in [0, 1].
        cfg = data.config
        self._max_hp = float(cfg.starting_hp)
        self._max_level = float(level_cap(cfg, data.augments.values()))
        self._max_team_slots = max((c.team_slots for c in data.champions.values()), default=1)
        self._max_cost = float(max(cfg.pool_sizes)) if cfg.pool_sizes else 5.0
        # Synergy counts owned units sharing a trait with a shop unit, summed
        # over the champion's traits. Normalised by max_level -- the board cap
        # at max level -- so it usually lands in [0, 1]; a multi-trait champion
        # on a full board can exceed that, hence the clamp at the write site.
        self._synergy_scale = float(level_cap(cfg, data.augments.values())) or 1.0
        self._max_stage = float(cfg.round_structure.max_stages)
        self._max_rounds = float(cfg.round_structure.rounds_per_stage)
        self._max_items = float(cfg.max_items_per_unit)
        self._max_range = float(
            max((c.stats.attack_range for c in data.champions.values()), default=1)
        )
        self._max_trait_tier = float(
            max(
                (bp.count for t in data.traits.values() for bp in t.breakpoints),
                default=1,
            )
        )
        # Base-stat normalisers, taken over the 3-star values so a 3-star unit
        # lands near 1.0 rather than off the top of the scale.
        champions = list(data.champions.values())
        self._max_health = (
            max((_owned_health(c, 3) for c in champions), default=1.0) or 1.0
        )
        self._max_attack_damage = (
            max((_owned_attack(c, 3) for c in champions), default=1.0) or 1.0
        )
        self._max_attack_speed = (
            max((c.stats.attack_speed for c in champions), default=1.0) or 1.0
        )

    @property
    def size(self) -> int:
        return self.spec.size

    @property
    def observation_space(self):
        """Only the two unbounded Rival facts widen their numeric bounds."""
        high = np.ones(self.size, dtype=np.float32)
        if self.spec.rival_width:
            start = self.spec.offset_of("rival_progress")
            high[[start + 1, start + 3]] = np.inf
        low = -np.ones(self.size, dtype=np.float32)
        if self.spec.native_teemo:
            start = self.spec.offset_of("native_teemo")
            low[start:start + 13] = 0
        if self.spec.native_armory_width:
            start=self.spec.offset_of("native_armory")
            low[start:start+self.spec.native_armory_width]=0
        if self.spec.lucky_chest_choices:
            start = self.spec.offset_of("lucky_chest")
            low[start:start + self.spec.lucky_chest_choices] = 0
            high[start+6:start+8]=np.inf
        if self.spec.elderwood_slots:
            start = self.spec.offset_of("elderwood_placements")
            low[start:start + 2 * self.spec.elderwood_slots] = 0
        if self.spec.owned_item_identity_width:
            start=self.spec.offset_of("owned_item_identity")
            low[start:start+self.spec.owned_item_identity_width]=0
        if self.spec.fae_width:
            start = self.spec.offset_of("fae_progress")
            low[start:start + self.spec.fae_width] = 0
            high[start + 1] = np.inf
        if self.spec.native_trait_grants:
            start = self.spec.offset_of("native_trait_grants")
            low[start:start+self.spec.native_trait_grants] = 0
        if self.spec.sprykin_riders:
            low[self.spec.offset_of("sprykin_riders")] = 0
            for section, slots in (("board", self.spec.board_slots), ("bench", self.spec.bench_slots)):
                start = self.spec.offset_of(section)
                for slot in range(slots):
                    end = start + (slot + 1) * self.spec.unit_width
                    low[end-2:end] = 0
        if self.spec.wisp_ownership:
            start = self.spec.offset_of("wisp_ownership")
            low[start:start+self.spec.wisp_ownership_width] = 0
            high[start+1:start+2+self.spec.ownership_threshold] = np.inf
            if self.spec.owned_item_identity_width:
                start = self.spec.offset_of("owned_item_identity")
                low[start:start+self.spec.owned_item_identity_width] = 0
        if self.spec.wisp_commerce:
            start = self.spec.offset_of("wisp_commerce")
            low[start:start+8] = 0
        if self.spec.wisp_combat_rewards_width:
            start = self.spec.offset_of("wisp_combat_rewards")
            low[start:start + 4] = 0
        if self.spec.wisp_combat_effects_width:
            start = self.spec.offset_of("wisp_combat_effects")
            low[start:start + self.spec.wisp_combat_effects_width] = 0
        if self.spec.shop_guarantee_width:
            start = self.spec.offset_of("shop_guarantee")
            low[start:start + 2] = 0
        if self.spec.shop_offer_stars and self.champion_encoding == "index":
            start = self.spec.offset_of("shop")
            for slot in range(self.spec.shop_slots):
                low[start + slot * self.spec.shop_width + 2] = 0
        return spaces.Box(low, high, dtype=np.float32)

    def layout_settings(self) -> dict:
        """The options that determine this encoder's observation layout.

        Anything rebuilding an encoder to match another one -- a self-play
        snapshot seat, most importantly -- must copy *all* of these, and
        hand-enumerating them at the call site does not survive a new option
        being added. `snapshot_factory` copied `champion_encoding` and
        `scouting` but not `copy_counts`, so every self-play run after
        `copy_counts` landed built 381-wide opponent observations for a
        418-wide policy and died mid-training (doc 99 entry 48).

        Derived from :data:`LAYOUT_OPTIONS`, which a test pins against this
        class's own signature so a future option cannot be silently omitted.
        """
        return {name: getattr(self, name) for name in LAYOUT_OPTIONS}

    # -- encoding ---------------------------------------------------------

    def encode(
        self,
        player: PlayerState,
        round_id: RoundId,
        opponents: list[PlayerState],
        board_hexes: tuple,
        actions_remaining: int = 0,
        max_actions: int = 1,
        selected_slot: int | None = None,
        selected_unit=None,
    ) -> np.ndarray:
        validate_generated_item_projection(player.all_units)
        validate_wisp_policy_projection(player, round_id)
        validate_rival_policy_projection(player)
        if self.spec.fae_width:
            from engine.fae import validate_fae_projection

            validate_fae_projection(player, policy=True)
        rider_state = None
        if self.spec.sprykin_riders:
            from engine.sprykin_ownership import validate_player
            validate_player(player)
            rider_state = player.sprykin_rider_state
        grant_facts = ()
        if self.spec.native_trait_grants:
            from engine.native_trait_grants import observation_facts
            grant_facts = observation_facts(player)
        validate_wisp_reward_policy_projection(player, round_id)
        validate_wisp_effect_policy_projection(player, round_id)
        validate_wisp_ownership_policy_projection(player, round_id,bag_limit=self._native_armory_dimensions.bag_slots)
        validate_shop_offer_policy_projection(player, round_id)
        validate_shop_policy_projection(player, round_id)
        native_armory_facts=()
        if self.spec.native_armory_choices:
            from engine.native_armory_planning import (
                policy_facts as native_armory_policy_facts,
            )
            native_armory_facts=native_armory_policy_facts(player)
        out = np.zeros(self.spec.size, dtype=np.float32)
        cursor = 0

        # -- self ---------------------------------------------------------
        streak_sign = {"win": 1.0, "loss": -1.0, "none": 0.0}[player.streak_type]
        out[cursor : cursor + SELF_FEATURES] = [
            min(player.gold / 100.0, 1.0),
            player.level / self._max_level,
            player.xp / 100.0,
            player.hp / self._max_hp,
            min(player.streak_count / 8.0, 1.0),
            streak_sign,
            round_id.stage / self._max_stage,
            round_id.round / self._max_rounds,
            len(player.board) / max(self.spec.board_slots, 1),
            len(player.bench_units) / max(self.spec.bench_slots, 1),
            min(len(player.item_bag) / self._native_armory_dimensions.bag_slots, 1.0),
            actions_remaining / max(max_actions, 1),
            float(player.board_slots_used >= player.max_board_units),
        ]
        cursor += SELF_FEATURES

        # -- selection (mid-move state) -----------------------------------
        unit_slots = max(self.spec.board_slots + self.spec.bench_slots, 1)
        if selected_slot is not None:
            out[cursor] = 1.0
            out[cursor + 1] = (selected_slot + 1) / unit_slots
            out[cursor + 2] = 1.0 if selected_slot < self.spec.board_slots else 0.0
            if selected_unit is not None:
                out[cursor + 3] = (
                    self._champion_index[selected_unit.champion.id] + 1
                ) / self.spec.n_champions
                out[cursor + 4] = selected_unit.champion.cost / self._max_cost
                out[cursor + 5] = selected_unit.star_level / 3.0
                out[cursor + 6] = min(
                    selected_unit.derived_stats().attack_range / self._max_range, 1.0
                )
        cursor += SELECTION_FEATURES

        slot_scale = self._slot_scale(player) if self.spec.weighted_slots else 1.0
        if self.spec.weighted_slots:
            out[cursor] = max(player.max_board_units - player.board_slots_used, 0) / slot_scale
            cursor += 1

        alpha_gate = False
        if self.spec.alpha_slots:
            alpha_gate = alpha.gate(player)
            cap = player.alpha_capacity
            selected = sum(
                u.alpha_choice is not None and u.alpha_choice < cap
                for u in player.all_units
            )
            out[cursor : cursor + 3] = [
                float(alpha_gate),
                cap / self.spec.alpha_slots,
                max(0, cap - selected) / self.spec.alpha_slots,
            ]
            cursor += 3

        from engine import emerald_pairing

        emerald_source = (
            emerald_pairing.source_for(player) if self.spec.emerald_pairing else None
        )

        # -- board --------------------------------------------------------
        # Ranks are over *all* owned units, board and bench together, so a
        # bench unit's rank is directly comparable with a fielded one -- which
        # is exactly the comparison the swap rule makes.
        ranks = self._unit_ranks(player)
        copies = self._copy_counts(player) if self.spec.copy_counts else None
        unit_width = self.spec.unit_width
        for hex_ in sorted(board_hexes):
            self._write_unit(
                out,
                cursor,
                player.board.get(hex_),
                ranks,
                copies,
                alpha_gate=alpha_gate,
                emerald_player=player,
                emerald_source=emerald_source,
                slot_scale=slot_scale,
                rider_state=rider_state,
            )
            cursor += unit_width

        # -- bench --------------------------------------------------------
        for index in range(self.spec.bench_slots):
            unit = player.bench[index] if index < len(player.bench) else None
            self._write_unit(
                out,
                cursor,
                unit,
                ranks,
                copies,
                alpha_gate=alpha_gate,
                emerald_player=player,
                emerald_source=emerald_source,
                slot_scale=slot_scale,
                rider_state=rider_state,
            )
            cursor += unit_width

        # -- shop ---------------------------------------------------------
        owned_ids = {unit.champion.id for unit in player.all_units}
        board_counts = trait_counts(player.all_units)
        for slot in range(self.spec.shop_slots):
            champion_id = (
                player.shop.slots[slot] if slot < len(player.shop.slots) else None
            )
            if slot == len(player.shop.slots) - 1 and player.wisp_state.offer is not None:
                champion_id = None
            if champion_id is not None:
                champion = self.data.champions[champion_id]
                offer = player.shop.offer_at(slot)
                if self.champion_encoding == "index":
                    out[cursor] = (
                        self._champion_index[champion_id] + 1
                    ) / self.spec.n_champions
                    out[cursor + 1] = champion.cost / self._max_cost
                    if self.spec.shop_offer_stars:
                        out[cursor + 2] = offer.star_level / self._shop_offer_capabilities.max_offer_star
                else:
                    # Authored shop stars use the same factual stat features as owned units.
                    self._write_champion_features(
                        out, cursor, champion, star_level=offer.star_level, item_count=0
                    )
                # Derived, relational, and the reason this section exists in
                # this shape -- see the module comment on SHOP_DERIVED_FEATURES.
                base = self.spec.shop_width - SHOP_DERIVED_FEATURES
                if self.spec.weighted_slots:
                    out[cursor + base - 1] = champion.team_slots / slot_scale
                out[cursor + base] = float(champion_id in owned_ids)
                out[cursor + base + 1] = min(
                    sum(board_counts.get(t, 0) for t in champion.traits)
                    / self._synergy_scale,
                    1.0,
                )
            cursor += self.spec.shop_width

        # -- active traits ------------------------------------------------
        active = active_traits(player.board_units, self.data)
        for trait_id, breakpoint_ in active.items():
            index = self._trait_index.get(trait_id)
            if index is not None:
                out[cursor + index] = breakpoint_.count / self._max_trait_tier
        cursor += self.spec.n_traits

        # -- augments: what is held, and what is on offer right now --------
        if self.spec.augment_width:
            for augment in player.augments:
                index = self._augment_index.get(augment.id)
                if index is not None:
                    out[cursor + index] = 1.0
            cursor += self.spec.n_augments
            for choice in range(self.spec.augment_choices):
                if choice < len(player.augment_offer):
                    index = self._augment_index.get(player.augment_offer[choice].id)
                    if index is not None:
                        out[cursor + index] = 1.0
                cursor += self.spec.n_augments

        # Owner knows remaining finite payouts; an imported missing ledger is
        # unknown, never a freshly acquired augment (doc 99 entry 161.43).
        if self.spec.augment_program_width:
            rerolls = player.available_free_rerolls
            out[cursor] = rerolls / (1 + rerolls)
            cursor += 1
            held = {augment.id for augment in player.augments}
            for aid, ordinal, limit in self._finite_program_steps:
                progress = player.augment_progress.get(aid)
                if aid in held and progress is not None and progress.known:
                    out[cursor] = 1.0
                    out[cursor + 1] = max(limit - progress.step_uses[ordinal], 0) / limit
                cursor += 2

        if self.spec.shop_trait_width:
            state = player.shop_trait_state
            caps = self._shop_capabilities
            if caps.rift_cadence is not None:
                out[cursor:cursor + 4] = [
                    state.rift_cadence_known,
                    state.rift_residual / caps.rift_cadence if state.rift_cadence_known else 0,
                    state.rift_pending_history_known,
                    bool(state.rift_pending),
                ]
            if caps.inferno_max_slots is not None:
                out[cursor + 4:cursor + 7] = [
                    state.inferno_pending_history_known,
                    bool(state.inferno_pending),
                    state.inferno_pending[0].slots / caps.inferno_max_slots if state.inferno_pending else 0,
                ]
            cursor += self.spec.shop_trait_width

        if self.spec.rival_width:
            count = player.rival_progress.takedowns
            caps = self._rival_capability
            try:
                ratio = count / caps.threshold
                residual = (count % caps.interval) / caps.interval
                eligible = assess_rival_board(self.data, player.board_units, augments=player.augments).supported
                ad = (caps.threshold_ad + (count - caps.threshold) * caps.ad_per_stack
                      if eligible and count >= caps.threshold else 0.0)
                facts = [1.0, ratio, residual, ad]
                if any(not math.isfinite(v) or abs(v) > np.finfo(np.float32).max for v in facts):
                    raise ValueError("Rival numeric projection must remain finite float32")
            except OverflowError as error:
                raise ValueError("Rival numeric projection must remain finite float32") from error
            out[cursor:cursor + 4] = facts
            cursor += 4

        if self.spec.fae_width:
            progress, caps = player.fae_progress, self._fae_capability
            if self.spec.fae_progress == 2:
                facts = [1.0, progress.attraction / caps.thresholds[0],
                         progress.ordinary_pixies / len(caps.thresholds),
                         progress.golden_pixies / len(caps.golden_thresholds),
                         progress.golden_paid / len(caps.golden_thresholds)]
            else:
                facts = [1.0, progress.attraction / caps.thresholds[0],
                         sum(progress.attraction >= t for t in caps.thresholds) / len(caps.thresholds),
                         progress.golden_paid / len(caps.golden_thresholds)]
            if any(not math.isfinite(v) or abs(v) > np.finfo(np.float32).max for v in facts):
                raise ValueError("Fae numeric projection must remain finite float32")
            out[cursor:cursor + self.spec.fae_width] = facts
            cursor += self.spec.fae_width

        if self.spec.sprykin_riders:
            out[cursor] = float(rider_state.history_known)
            cursor += 1

        if self.spec.native_trait_grants:
            out[cursor:cursor+self.spec.native_trait_grants] = grant_facts
            cursor += self.spec.native_trait_grants
        if self.spec.wisp_combat_rewards_width:
            state = player.wisp_combat_state
            kind = (self._wisp_reward_capabilities[state.pending.definition_id].effect_id
                    if state.pending is not None else None)
            out[cursor:cursor + 4] = [state.history_known, *[
                kind == effect for effect in (
                    "wisp_survivor_gold", "wisp_timer_xp", "wisp_timer_rerolls"
                )
            ]]
            cursor += 4

        if self.spec.wisp_combat_effects_width:
            state = player.wisp_effect_state
            kinds = {self._wisp_effect_capabilities[pending.definition_id].semantic_type
                     for pending in (*state.round_purchases, state.next_player_combat) if pending is not None}
            width = self.spec.wisp_combat_effects_width
            out[cursor : cursor + width] = [
                state.history_known,
                *[effect in kinds for effect in self._wisp_effect_types],
            ]
            cursor += width

        if self.spec.shop_guarantee_width:
            state = player.shop.guarantee_state
            out[cursor:cursor + 2] = [state.history_known, state.pending is not None]
            cursor += 2

        if self.spec.wisp_ownership:
            facts = wisp_ownership_policy_facts(player, round_id)
            options = facts.head_options or ()
            values = [float(facts.known), *facts.blood_remaining_counts, facts.earned_anvils, float(facts.head_open), *[self._ordered_item_index[k] for k in options]]
            out[cursor:cursor+len(values)] = values
            cursor += self.spec.wisp_ownership_width
        if self.spec.wisp_commerce:
            from engine.wisp_commerce import policy_facts

            out[cursor:cursor+8] = policy_facts(player)
            cursor += 8
        if self.spec.owned_item_identity_width:
            owned = [player.board.get(h) for h in board_hexes] + list(player.bench)
            for unit in owned:
                if unit is not None:
                    for index,item in enumerate(unit.items):
                        out[cursor+index] = self._ordered_item_index[item.id]
                cursor += self.spec.ordered_item_slots
            for index,item in enumerate(player.item_bag):
                out[cursor+index] = self._ordered_item_index[item.id]
            cursor += self.spec.bag_item_slots

        if self.spec.native_teemo:
            from engine.teemo_policy import policy_facts

            out[cursor:cursor + 13] = policy_facts(player)
            cursor += 13

        if self.spec.native_armory_choices:
            prefix=8+self.spec.bench_slots
            values=[*native_armory_facts[:prefix],*[0 if identity is None else self._ordered_item_index[identity]
                for identity in native_armory_facts[prefix:]]]
            out[cursor:cursor+self.spec.native_armory_width]=values
            cursor+=self.spec.native_armory_width

        if self.spec.lucky_chest_choices:
            from engine.set18_lucky_chests import validate_offer

            offer = player.lucky_chest_offer
            validate_offer(self.data, offer)
            if offer is not None:
                out[cursor:cursor + len(offer.options)] = [self._ordered_item_index[key] for key in offer.options]
            cursor += self.spec.lucky_chest_choices

        if self.spec.elderwood_slots:
            from engine.set18_elderwood import project_placements

            placement = project_placements(player)
            slots = {cell: (index + 1) / (len(board_hexes) + 1) for index, cell in enumerate(board_hexes)}
            out[cursor:cursor + 2 * self.spec.elderwood_slots] = [
                slots[cell] if cell is not None else 0
                for cell in (*placement.active, *placement.remembered)
            ]
            cursor += 2 * self.spec.elderwood_slots

        # -- opponents (doc 03 sec 3.1) -----------------------------------
        for i in range(self.spec.n_opponents):
            if i < len(opponents):
                opponent = opponents[i]
                if self.spec.public_temporary:
                    temp_start = cursor + self.spec.opponent_width - 3 * self.spec.board_slots
                    for slot,h in enumerate(board_hexes):
                        unit = opponent.board.get(h)
                        if unit is not None:
                            out[temp_start+slot*3:temp_start+slot*3+3] = temporary_observation_facts(self.data,unit)
                out[cursor] = opponent.hp / self._max_hp
                out[cursor + 1] = opponent.level / self._max_level
                out[cursor + 2] = min(opponent.streak_count / 8.0, 1.0)
                out[cursor + 3] = 1.0 if opponent.streak_type == "win" else 0.0
                if self.scouting == "full":
                    self._write_scout(out, cursor + OPPONENT_FEATURES, opponent)
                if self.spec.weighted_slots:
                    state_tail = (
                        int(self.spec.permanent_ap) + int(self.spec.permanent_health)
                        + (2 if self.spec.alpha_slots else 0)
                        + 2 * int(self.spec.emerald_pairing)
                    )
                    start = cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary)) - state_tail - 2
                    scale = self._slot_scale(opponent)
                    out[start : start + 2] = [
                        min(opponent.board_slots_used / scale, 1.0),
                        max(opponent.max_board_units - opponent.board_slots_used, 0) / scale,
                    ]
                if self.spec.permanent_ap:
                    out[
                        cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary))
                        - 1
                        - int(self.spec.permanent_health)
                        - (2 if self.spec.alpha_slots else 0)
                        - 2 * int(self.spec.emerald_pairing)
                    ] = _bounded_ap_total(
                        u.permanent_bonuses.get("ability_power")
                        for u in opponent.board_units
                    )
                if self.spec.permanent_health:
                    out[
                        cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary))
                        - 1
                        - (2 if self.spec.alpha_slots else 0)
                        - 2 * int(self.spec.emerald_pairing)
                    ] = _bounded_health_total(opponent.board_units)
                if self.spec.alpha_slots:
                    chosen = [
                        u for u in opponent.board_units if u.alpha_choice is not None
                    ]
                    out[
                        cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary)) - 2
                        - 2 * int(self.spec.emerald_pairing)
                    ] = len(chosen) / self.spec.alpha_slots
                    out[
                        cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary))
                        - 1
                        - 2 * int(self.spec.emerald_pairing)
                    ] = (
                        sum(u.alpha_choice < opponent.alpha_capacity for u in chosen)
                        / self.spec.alpha_slots
                        if alpha.gate(opponent)
                        else 0.0
                    )
                if self.spec.emerald_pairing:
                    ps = emerald_pairing.source_for(opponent)
                    chosen = [u for u in opponent.board_units if u.emerald_choice]
                    out[
                        cursor + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary)) - 2 : cursor
                        + (self.spec.opponent_width - 3 * self.spec.board_slots * int(self.spec.public_temporary))
                    ] = [
                        float(bool(chosen)),
                        float(ps is not None and any(u is not ps for u in chosen)),
                    ]
            cursor += self.spec.opponent_width

        assert cursor == self.spec.size, (
            f"encoded {cursor} of {self.spec.size} features"
        )
        return out

    def _write_scout(self, out: np.ndarray, cursor: int, opponent) -> None:
        """Summarise an opponent's board: what scouting them would reveal.

        A *summary* rather than a slot-by-slot copy of their board. Encoding
        28 hexes per opponent would multiply the observation by roughly eight,
        and position matters far less to the decision this feeds ("is their
        board stronger than mine, and which traits are they contesting?") than
        composition does.
        """
        units = opponent.board_units
        if units:
            value = sum(u.champion.cost * u.star_level for u in units)
            reference = max(len(units) * self._max_cost * 3.0, 1.0)
            out[cursor] = min(len(units) / max(self.spec.board_slots, 1), 1.0)
            out[cursor + 1] = min(value / reference, 1.0)
            out[cursor + 2] = max(u.star_level for u in units) / 3.0
            out[cursor + 3] = (
                sum(u.champion.cost for u in units) / len(units)
            ) / self._max_cost
            out[cursor + 4] = min(
                sum(len(u.items) for u in units) / (len(units) * self._max_items), 1.0
            )
        out[cursor + 5] = (
            1.0 if opponent.board_slots_used >= opponent.max_board_units else 0.0
        )
        cursor += SCOUT_FEATURES

        # Their active traits, so the agent can see what is being contested.
        for trait_id, breakpoint_ in active_traits(units, self.data).items():
            index = self._trait_index.get(trait_id)
            if index is not None:
                out[cursor + index] = breakpoint_.count / self._max_trait_tier

    def _unit_ranks(self, player: PlayerState) -> dict:
        """Normalised star and cost ranks over every unit the player owns.

        Ties share a rank, and a single unit ranks 1.0 rather than 0.0 -- the
        top of an ordering of one is still the top, and mapping it to 0 would
        make "my only unit" look like "my worst unit".
        """
        units = list(player.all_units)
        if not units:
            return {}

        def rank_map(values):
            ordered = sorted(set(values))
            span = max(len(ordered) - 1, 1)
            return {
                v: (ordered.index(v) / span if len(ordered) > 1 else 1.0)
                for v in ordered
            }

        star_rank = rank_map([u.star_level for u in units])
        cost_rank = rank_map([u.champion.cost for u in units])
        return {
            id(u): (star_rank[u.star_level], cost_rank[u.champion.cost]) for u in units
        }

    def _copy_counts(self, player: PlayerState) -> dict:
        """Copies held of each unit's champion *at that unit's star level*.

        Star level matters: three 1-stars combine, a 1-star and a 2-star do
        not, so a count that ignored it would mark a unit as combine progress
        when it is nothing of the kind.
        """
        counts: dict[tuple[str, int], int] = {}
        units = list(player.all_units)
        for unit in units:
            key = (unit.champion.id, unit.star_level)
            counts[key] = counts.get(key, 0) + 1
        return {id(u): counts[(u.champion.id, u.star_level)] / 3.0 for u in units}

    def _slot_scale(self, player) -> float:
        """Use the same bounded scale for a body cost and free capacity (161.42)."""
        return float(max(player.max_board_units, self._max_team_slots, 1))

    def _write_unit(
        self,
        out: np.ndarray,
        cursor: int,
        unit,
        ranks=None,
        copies=None,
        *,
        alpha_gate=False,
        emerald_player=None,
        emerald_source=None,
        slot_scale=1.0,
        rider_state=None,
    ) -> None:
        if unit is None:
            return
        if self.champion_encoding == "index":
            out[cursor] = (
                self._champion_index[unit.champion.id] + 1
            ) / self.spec.n_champions
            out[cursor + 1] = unit.champion.cost / self._max_cost
            out[cursor + 2] = unit.star_level / 3.0
            out[cursor + 3] = len(unit.items) / self._max_items
        else:
            self._write_champion_features(
                out,
                cursor,
                unit.champion,
                star_level=unit.star_level,
                item_count=len(unit.items),
            )
        width = (
            UNIT_RANK_FEATURES
            + (UNIT_COPY_FEATURES if self.spec.copy_counts else 0)
            + (UNIT_RANGE_FEATURES if self.spec.unit_range else 0)
            + int(self.spec.weighted_slots)
            + int(self.spec.permanent_ap)
            + int(self.spec.permanent_health)
            + (2 if self.spec.alpha_slots else 0)
            + 3 * int(self.spec.emerald_pairing)
            + 3 * int(self.spec.wisp_ownership)
            + 2 * int(self.spec.sprykin_riders)
        )
        tail = cursor + self.spec.unit_width - width
        star, cost = (ranks or {}).get(id(unit), (0.0, 0.0))
        out[tail] = star
        out[tail + 1] = cost
        tail += UNIT_RANK_FEATURES
        if self.spec.copy_counts:
            out[tail] = (copies or {}).get(id(unit), 0.0)
            tail += UNIT_COPY_FEATURES
        if self.spec.unit_range:
            # `derived_stats()` rather than `champion.stats`: items and traits
            # can change range, and the teacher reads the derived value.
            out[tail] = min(unit.derived_stats().attack_range / self._max_range, 1.0)
            tail += UNIT_RANGE_FEATURES
        if self.spec.weighted_slots:
            out[tail] = unit.champion.team_slots / slot_scale
            tail += 1
        if self.spec.permanent_ap:
            out[tail] = _bounded_ap(unit.permanent_bonuses.get("ability_power"))
            tail += 1
        if self.spec.permanent_health:
            out[tail] = _bounded_health(unit)
            tail += 1
        if self.spec.alpha_slots:
            out[tail] = (
                (unit.alpha_choice + 1) / self.spec.alpha_slots
                if unit.alpha_choice is not None
                else 0
            )
            out[tail + 1] = float(alpha_gate and alpha.native(unit))
            tail += 2
        if self.spec.emerald_pairing:
            out[tail : tail + 3] = [
                float(unit.emerald_choice),
                float(unit is emerald_source),
                float(
                    emerald_player is not None
                    and emerald_player.can_set_emerald_partner(unit)
                ),
            ]

        if self.spec.wisp_ownership:
            start = cursor + self.spec.unit_width - 3 - 2 * int(self.spec.sprykin_riders)
            out[start:start+3] = temporary_observation_facts(self.data,unit)
        if self.spec.sprykin_riders and rider_state is not None and rider_state.history_known:
            start = cursor + self.spec.unit_width - 2
            out[start:start+2] = [float(unit.uid == rider_state.ordinary_uid), float(unit.uid == rider_state.augment_uid)]

    def _write_champion_features(
        self, out: np.ndarray, cursor: int, champion, star_level: int, item_count: int
    ) -> None:
        """Describe a champion by role, stats and traits rather than by id.

        Star level scales the stats it actually scales, so a 2-star unit reads
        as the stronger thing it is instead of relying on the policy to
        multiply the star feature through itself.
        """
        stats = champion.stats
        out[cursor] = champion.cost / self._max_cost
        out[cursor + 1] = star_level / 3.0
        out[cursor + 2] = item_count / self._max_items
        cursor += UNIT_SCALAR_FEATURES

        role_index = self._role_index.get(champion.role)
        if role_index is not None:
            out[cursor + role_index] = 1.0
        cursor += UNIT_ROLE_FEATURES

        star = max(1, min(star_level, 3))
        out[cursor] = min(_owned_health(champion, star) / self._max_health, 1.0)
        out[cursor + 1] = min(
            _owned_attack(champion, star) / self._max_attack_damage, 1.0
        )
        out[cursor + 2] = min(stats.attack_range / self._max_range, 1.0)
        out[cursor + 3] = min(stats.attack_speed / self._max_attack_speed, 1.0)
        cursor += UNIT_STAT_FEATURES

        # Multi-hot traits: what this unit would contribute to a synergy. This
        # is the signal the index encoding could not express at all.
        for trait_id in champion.traits:
            index = self._trait_index.get(trait_id)
            if index is not None:
                out[cursor + index] = 1.0


def _owned_health(champion, star):
    profile = champion.native_level_profile
    return profile.health(star) if profile is not None else champion.stats.health_at(star)


def _owned_attack(champion, star):
    profile = champion.native_level_profile
    return profile.attack_damage(star) if profile is not None else champion.stats.attack_damage_at(star)


def _bounded_ap(value: float) -> float:
    """A visible stat delta in baseline-AP units, bounded without clipping (161.34)."""
    return value / (BASE_ABILITY_POWER + abs(value))


def _bounded_ap_total(values) -> float:
    """Normalize a sum without overflowing finite per-unit grants (161.34)."""
    values = tuple(values)
    scale = max(BASE_ABILITY_POWER, max(map(abs, values), default=0.0))
    total = math.fsum(value / scale for value in values)
    return total / (BASE_ABILITY_POWER / scale + abs(total))


def _bounded_health(unit) -> float:
    """Earned health relative to this copy's sourced star health (161.41)."""
    value = unit.permanent_bonuses.get("health")
    base = _owned_health(unit.champion, unit.star_level)
    scale = max(base, abs(value))
    return (value / scale) / (base / scale + abs(value / scale)) if scale else 0.0


def _bounded_health_total(units) -> float:
    """Board total health gain versus board base health, without overflow."""
    pairs = tuple((u.permanent_bonuses.get("health"),
                   _owned_health(u.champion, u.star_level)) for u in units)
    scale = max((max(abs(value), base) for value, base in pairs), default=0.0)
    if not scale:
        return 0.0
    total = math.fsum(value / scale for value, _ in pairs)
    base = math.fsum(base / scale for _, base in pairs)
    return total / (base + abs(total)) if base or total else 0.0


class ScoutedObservationEncoder:
    """Dict observation for a policy that can inspect opponent boards.

    The legacy ``full`` observation is intentionally a summary.  The search
    teacher, however, consumes opponent identity, item allocation and hexes;
    flattening them into its existing vector recreates the architecture that
    already failed.  This encoder keeps the normal self/shop state in
    ``global`` and supplies opponent board facts as categorical unit tokens.

    Storage order is not semantic: a consumer must use the token's coordinates
    and board grouping, not its array index.  ``ScoutSetExtractor`` in
    :mod:`rl.scout_policy` enforces that on the model side (doc 99 entry 160).
    """

    UNIT_TOKEN_WIDTH = 8
    BOARD_TOKEN_WIDTH = 5
    ITEM_BAG_SLOTS = 10

    def __init__(
        self,
        data: GameData,
        board_slots: int,
        n_opponents: int,
        item_bag_slots: int = ITEM_BAG_SLOTS,
        **layout_options,
    ) -> None:
        # Keep every existing self-facing layout option, but remove scouting:
        # the legacy opponent summary is zeroed from global below.
        layout_options.pop("scouting", None)
        self.base = ObservationEncoder(
            data,
            board_slots,
            n_opponents,
            scouting="summary",
            **layout_options,
        )
        if self.base.spec.wisp_ownership or self.base.spec.native_armory_choices:
            self.base.spec = replace(self.base.spec, ordered_item_slots=0, bag_item_slots=0, public_temporary=False)
        self.data = data
        self.spec = self.base.spec
        self.board_slots = board_slots
        self.unit_slots = board_slots + data.config.bench_size
        self.n_opponents = n_opponents
        from engine.native_armory_planning import policy_dimensions
        self.item_bag_slots = policy_dimensions(data,legacy_bag_slots=item_bag_slots).bag_slots
        self.champion_ids = tuple(sorted(data.champions))
        self.item_ids = tuple(sorted(data.items))
        self.augment_ids = tuple(sorted(data.augments))
        self._champion_index = {cid: i + 1 for i, cid in enumerate(self.champion_ids)}
        self._item_index = {item_id: i + 1 for i, item_id in enumerate(self.item_ids)}
        self._augment_index = {aid: i + 1 for i, aid in enumerate(self.augment_ids)}
        # An augment pick is permanent and the schedule determines the only
        # reachable maximum.  Keeping this as a separate token set avoids
        # pretending its arbitrary id has a scalar meaning.
        self.max_opponent_augments = len(data.config.augments.rounds)
        self._opponent_offset = self.spec.offset_of("opponents")
        self._max_hp = float(data.config.starting_hp) or 1.0
        self._max_level = float(level_cap(data.config, data.augments.values())) or 1.0
        self._max_items = data.config.max_items_per_unit

        # The board geometry has a stable finite coordinate range.  Encode the
        # coordinates *inside* each unit token so array row order is free to
        # permute at the model boundary.
        self._q_min = self._q_max = self._r_min = self._r_max = 0

    def layout_settings(self) -> dict:
        return {**self.base.layout_settings(), "scouting": SCOUT_TOKEN_MODE}

    @property
    def size(self) -> int:
        """Compatibility size of the unchanged global branch."""
        return self.base.size

    def bind_board_hexes(self, board_hexes) -> None:
        if len(board_hexes) != self.board_slots:
            raise ValueError(
                f"expected {self.board_slots} board hexes, got {len(board_hexes)}"
            )
        self.board_hexes = tuple(sorted(board_hexes))
        self._hex_index = {hex_: index for index, hex_ in enumerate(self.board_hexes)}
        self._q_min = min(hex_.q for hex_ in self.board_hexes)
        self._q_max = max(hex_.q for hex_ in self.board_hexes)
        self._r_min = min(hex_.r for hex_ in self.board_hexes)
        self._r_max = max(hex_.r for hex_ in self.board_hexes)

        token_high = max(
            len(self.champion_ids),
            len(self.item_ids),
            self._max_items,
            self._q_max - self._q_min,
            self._r_max - self._r_min,
            1,
        )
        self.observation_space = spaces.Dict(
            {
                "global": self.base.observation_space,
                # These arrays are ordered because their axes name actions. Bag row
                # i is EQUIP's item operand i; own row j is its board/bench operand
                # j. Held-item order is also rules-visible when a component consumes
                # the first eligible component (doc 99 entry 160.115).
                "item_bag": spaces.Box(
                    0,
                    len(self.item_ids),
                    shape=(self.item_bag_slots,),
                    dtype=np.int32,
                ),
                "own_items": spaces.Box(
                    0,
                    len(self.item_ids),
                    shape=(self.unit_slots, self._max_items),
                    dtype=np.int32,
                ),
                "opponent_units": spaces.Box(
                    0,
                    token_high,
                    shape=(self.n_opponents, self.board_slots, self.UNIT_TOKEN_WIDTH),
                    dtype=np.int32,
                ),
                "opponent_board": spaces.Box(
                    0.0,
                    1.0,
                    shape=(self.n_opponents, self.BOARD_TOKEN_WIDTH + 2 * int(self.spec.weighted_slots)),
                    dtype=np.float32,
                ),
                "opponent_augments": spaces.Box(
                    0,
                    len(self.augment_ids),
                    shape=(self.n_opponents, self.max_opponent_augments),
                    dtype=np.int32,
                ),
            }
        )
        if self.spec.wisp_ownership:
            self.observation_space.spaces["opponent_temporary"] = spaces.Box(0.0,1.0,shape=(self.n_opponents,self.board_slots,3),dtype=np.float32)
        if self.spec.weighted_slots:
            self.observation_space.spaces["opponent_slot_cost"] = spaces.Box(
                0.0, 1.0, shape=(self.n_opponents, self.board_slots), dtype=np.float32
            )
        if self.spec.emerald_pairing:
            self.observation_space.spaces["opponent_emerald"] = spaces.Box(
                0, 1, shape=(self.n_opponents, self.board_slots, 2), dtype=np.float32
            )
        if self.spec.alpha_slots:
            self.observation_space.spaces["opponent_alpha"] = spaces.Box(
                0,
                self.spec.alpha_slots,
                shape=(self.n_opponents, self.board_slots),
                dtype=np.int32,
            )
        if self.spec.permanent_ap:
            self.observation_space.spaces["opponent_permanent_ap"] = spaces.Box(
                -1.0, 1.0, shape=(self.n_opponents, self.board_slots), dtype=np.float32
            )

        if self.spec.permanent_health:
            self.observation_space.spaces["opponent_permanent_health"] = spaces.Box(
                -1.0, 1.0, shape=(self.n_opponents, self.board_slots), dtype=np.float32
            )

    def encode(
        self,
        player: PlayerState,
        round_id,
        opponents: list[PlayerState],
        board_hexes,
        **kwargs,
    ) -> dict[str, np.ndarray]:
        validate_wisp_ownership_policy_projection(player, round_id, bag_limit=self.item_bag_slots)
        if not hasattr(self, "board_hexes"):
            self.bind_board_hexes(board_hexes)
        global_obs = self.base.encode(
            player, round_id, opponents, board_hexes, **kwargs
        )
        # Opponent data belongs exclusively to the set branch.  Leaving the
        # legacy fixed-seat summaries here would make board permutation a false
        # invariant and reintroduce an arbitrary player-order feature.
        global_obs = global_obs.copy()
        global_obs[self._opponent_offset :] = 0.0

        units = np.zeros(
            (self.n_opponents, self.board_slots, self.UNIT_TOKEN_WIDTH), dtype=np.int32
        )
        boards = np.zeros((self.n_opponents, self.BOARD_TOKEN_WIDTH + 2 * int(self.spec.weighted_slots)), dtype=np.float32)
        augments = np.zeros(
            (self.n_opponents, self.max_opponent_augments), dtype=np.int32
        )
        slot_costs = (
            np.zeros((self.n_opponents, self.board_slots), dtype=np.float32)
            if self.spec.weighted_slots else None
        )
        emerald_choices = (
            np.zeros((self.n_opponents, self.board_slots, 2), dtype=np.float32)
            if self.spec.emerald_pairing
            else None
        )
        alpha_choices = (
            np.zeros((self.n_opponents, self.board_slots), dtype=np.int32)
            if self.spec.alpha_slots
            else None
        )
        permanent_ap = (
            np.zeros((self.n_opponents, self.board_slots), dtype=np.float32)
            if self.spec.permanent_ap
            else None
        )
        permanent_health = (
            np.zeros((self.n_opponents, self.board_slots), dtype=np.float32)
            if self.spec.permanent_health
            else None
        )
        item_bag = np.zeros(self.item_bag_slots, dtype=np.int32)
        for item_index, item in enumerate(player.item_bag[: self.item_bag_slots]):
            item_bag[item_index] = self._item_index[item.id]

        own_items = np.zeros((self.unit_slots, self._max_items), dtype=np.int32)
        for slot, hex_ in enumerate(self.board_hexes):
            unit = player.board.get(hex_)
            if unit is None:
                continue
            for item_index, item in enumerate(unit.items[: self._max_items]):
                own_items[slot, item_index] = self._item_index[item.id]
        bench_offset = self.board_slots
        for bench_index, unit in enumerate(player.bench):
            if unit is None:
                continue
            for item_index, item in enumerate(unit.items[: self._max_items]):
                own_items[bench_offset + bench_index, item_index] = self._item_index[
                    item.id
                ]
        temporary = np.zeros((self.n_opponents,self.board_slots,3),dtype=np.float32) if self.spec.wisp_ownership else None
        for opponent_index, opponent in enumerate(opponents[: self.n_opponents]):
            boards[opponent_index, :self.BOARD_TOKEN_WIDTH] = (
                opponent.hp / self._max_hp,
                opponent.level / self._max_level,
                min(opponent.streak_count / 8.0, 1.0),
                float(opponent.streak_type == "win"),
                float(opponent.alive),
            )
            slot_scale = self.base._slot_scale(opponent)
            if self.spec.weighted_slots:
                boards[opponent_index, self.BOARD_TOKEN_WIDTH:] = [
                    min(opponent.board_slots_used / slot_scale, 1.0),
                    max(opponent.max_board_units - opponent.board_slots_used, 0) / slot_scale,
                ]
            for augment_index, augment in enumerate(
                opponent.augments[: self.max_opponent_augments]
            ):
                augments[opponent_index, augment_index] = self._augment_index[
                    augment.id
                ]
            from engine.emerald_pairing import source_for

            emerald_source = source_for(opponent) if self.spec.emerald_pairing else None
            for hex_, unit in opponent.board.items():
                slot = self._hex_index.get(hex_)
                if slot is None:
                    continue
                if temporary is not None:
                    temporary[opponent_index,slot] = temporary_observation_facts(self.data,unit)
                token = units[opponent_index, slot]
                token[0] = 1
                token[1] = self._champion_index[unit.champion.id]
                token[2] = unit.star_level
                for item_index, item in enumerate(unit.items[: self._max_items]):
                    token[3 + item_index] = self._item_index[item.id]
                token[6] = hex_.q - self._q_min
                token[7] = hex_.r - self._r_min
                if slot_costs is not None:
                    slot_costs[opponent_index, slot] = unit.champion.team_slots / slot_scale
                if emerald_choices is not None:
                    emerald_choices[opponent_index, slot] = [
                        float(unit.emerald_choice),
                        float(unit is emerald_source),
                    ]
                if alpha_choices is not None and unit.alpha_choice is not None:
                    alpha_choices[opponent_index, slot] = unit.alpha_choice + 1
                if permanent_ap is not None:
                    permanent_ap[opponent_index, slot] = _bounded_ap(
                        unit.permanent_bonuses.get("ability_power")
                    )
                if permanent_health is not None:
                    permanent_health[opponent_index, slot] = _bounded_health(unit)
        result = {
            "global": global_obs,
            "item_bag": item_bag,
            "own_items": own_items,
            "opponent_units": units,
            "opponent_board": boards,
            "opponent_augments": augments,
        }
        if temporary is not None:
            result["opponent_temporary"] = temporary
        if slot_costs is not None:
            result["opponent_slot_cost"] = slot_costs
        if emerald_choices is not None:
            result["opponent_emerald"] = emerald_choices
        if alpha_choices is not None:
            result["opponent_alpha"] = alpha_choices
        if permanent_ap is not None:
            result["opponent_permanent_ap"] = permanent_ap
        if permanent_health is not None:
            result["opponent_permanent_health"] = permanent_health
        return result
