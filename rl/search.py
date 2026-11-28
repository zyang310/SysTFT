"""Choose a board by simulating the fight, not by scoring units (doc 99 46).

Every improvement this project has ever measured came from making the teacher
better or from supplying a quantity the observation lacked, and both are now
capped: imitation cannot exceed its teacher, the teacher is at 3.030, and
45.6 showed that raising imitation agreement no longer raises placement.

What has never been tried is **search**. The engine is a fast deterministic
simulator, which is precisely the object a rollout method needs and which most
RL projects do not have. A teacher that picks its board by simulating the
fight optimises placement directly, rather than through a hand-written
lexicographic `(star, cost)` guess about what makes a unit good.

This is the cheapest honest test of that: one ply, one decision. At the end of
planning, consider swapping each benched unit onto the board, simulate the
resulting board against a panel of opponents, and keep the swap only if it
measurably wins more. Everything else about the teacher is untouched, so any
difference is attributable to the search.

**The match RNG is never touched.** `Match._simulate` draws its combat seed
from `self.rng`, so calling it during planning would consume draws the real
game expects and desynchronise everything downstream. Search runs its fights
through a private `random.Random`, which keeps the host game bit-identical to
what it would have been -- verified by a test that plays a full game with the
search running and discards its result.
"""

from __future__ import annotations

import hashlib
import math
import random
from enum import Enum
from typing import Callable, Sequence

from engine.combat import CombatSimulator
from engine.items import ItemError, validate_generated_item_projection
from engine.player import IllegalAction, PlayerState
from engine.rival import (
    assess_rival_board,
    compile_rival_capability,
    validate_rival_policy_projection,
)
from engine.shop_offers import (
    ShopOffer,
    UnknownShopOffer,
    compile_shop_offer_capabilities,
    validate_shop_offer_policy_projection,
)
from engine.shop_traits import (
    compile_shop_capabilities,
    validate_shop_policy_projection,
)
from engine.unit import UnitInstance
from engine.wisp_effects import (
    compile_wisp_effect_capabilities,
    validate_wisp_effect_policy_projection,
)
from engine.wisp_ownership import (
    compile_wisp_ownership_capabilities,
    temporary_unit_policy_facts,
    validate_wisp_ownership_policy_projection,
)
from engine.wisp_rewards import (
    compile_wisp_reward_capabilities,
    validate_wisp_reward_policy_projection,
)
from engine.wisps import validate_wisp_policy_projection


class RivalSearchMode(Enum):
    """Declared Rival/Wisp combat domain; this grants no settlement authority."""

    PUBLIC_OBSERVATION = "public-observation"
    PRIVATE_MATCH = "privileged-combat-teacher"


def rival_search_mode(side) -> RivalSearchMode:
    mode = getattr(side, "rival_search_mode", RivalSearchMode.PUBLIC_OBSERVATION)
    if not isinstance(mode, RivalSearchMode):
        raise ValueError("Rival search mode must be an explicit RivalSearchMode")
    return mode


def clone_opponent(match, opponent, perspective, mode=RivalSearchMode.PUBLIC_OBSERVATION):
    """A hero mirror owns its history; an external public opponent does not."""
    return clone_board(match, opponent, 1, rival_search_mode=mode,
                       external_opponent=opponent is not perspective)


def clone_board(
    match,
    player: PlayerState,
    team: int,
    extra: Sequence[tuple[UnitInstance, object]] = (),
    drop: object = None,
    drops: Sequence = (),
    *,
    rival_search_mode: RivalSearchMode = RivalSearchMode.PUBLIC_OBSERVATION,
    external_opponent: bool = False,
) -> list[UnitInstance]:
    """Copy a player's fielded board for a hypothetical fight.

    Delegates to ``Match._clone_board`` rather than re-deriving the own-frame to
    battlefield mapping. A first version duplicated that geometry and mirrored
    one team wrong, putting an enemy on top of one of our own units -- the
    engine raised `two units occupy Hex(2,7)` and the bug was entirely in the
    copy. The mapping is subtle enough to be worth having exactly one of, and
    the engine's is the one real ghost fights already use.

    ``drop`` and ``extra`` express a candidate swap. The player's board is
    mutated *and restored* around the call, which is the price of reusing the
    engine's mapping; the restore is unconditional so an exception cannot leave
    the board altered.
    """
    from engine import sprykin_ownership

    sprykin_ownership.validate_player(player)
    rider_state = player.sprykin_rider_state
    board = dict(player.board)
    try:
        if drop is not None:
            player.board.pop(drop, None)
        # `drops` is the multi-swap form (entry 106). Kept separate from
        # `drop` rather than overloading it: a Hex is tuple-like, so
        # "is this one hex or a sequence of hexes" cannot be decided by
        # isinstance without a latent bug.
        for extra_drop in drops:
            player.board.pop(extra_drop, None)
        for unit, own_hex in extra:
            player.board[own_hex] = unit
        if sprykin_ownership.native_enabled(player.data):
            player.sprykin_rider_state = sprykin_ownership.prune_state(
                player.data, rider_state, player.board, augments=player.augments
            )
        if not isinstance(rival_search_mode, RivalSearchMode):
            raise ValueError("Rival search mode must be explicit")
        from engine.fae import TRAIT as FAE_TRAIT
        from engine.fae import compile_fae_capability
        from engine.traits import active_traits

        if (external_opponent and rival_search_mode is RivalSearchMode.PUBLIC_OBSERVATION
                and sprykin_ownership.native_enabled(player.data)
                and "DA_18_Sprykin" in active_traits(player.board_units, player.data)):
            raise ValueError("Sprykin public projection cannot use private external Rider history")
        if (external_opponent and rival_search_mode is RivalSearchMode.PUBLIC_OBSERVATION
                and compile_fae_capability(player.data) is not None
                and FAE_TRAIT in active_traits(player.board_units, player.data)):
            raise ValueError("Fae public combat projection cannot use private external opponent history")
        if (
            external_opponent
            and rival_search_mode is RivalSearchMode.PUBLIC_OBSERVATION
            and (compile_wisp_effect_capabilities(player.data) or compile_wisp_ownership_capabilities(player.data).enabled)
        ):
            raise ValueError(
                "Wisp public combat projection cannot use private external opponent effect history"
            )
        if (external_opponent and rival_search_mode is RivalSearchMode.PUBLIC_OBSERVATION
                and compile_rival_capability(player.data) is not None
                and assess_rival_board(player.data, player.board_units, augments=player.augments).supported):
            raise ValueError("Rival public combat projection cannot use private external opponent history")
        return match._clone_board(player, team)
    finally:
        player.board.clear()
        player.board.update(board)
        player.sprykin_rider_state = rider_state


def fight_value(
    data, board, team0: list[UnitInstance], team1: list[UnitInstance], seed: int
) -> float:
    """Score one hypothetical fight from team 0's point of view.

    Survivors rather than a win flag: a board that wins with four units left is
    better than one that wins with one, and the loser's surviving count is what
    the damage rule charges. Using the margin makes single fights far less noisy
    than a binary outcome, which matters because this is a one-ply search and
    every extra trial costs a full combat simulation.
    """
    if any(item.native_artifact is not None
           for unit in (*team0, *team1) for item in unit.items):
        from engine.native_artifacts import UnknownArtifactContext

        raise UnknownArtifactContext(
            "native artifact search combat requires authenticated counterfactual owner/runtime binding"
        )
    if not team0:
        return -99.0
    if not team1:
        return 99.0
    sim = CombatSimulator(team0, team1, data, seed=seed, board=board)
    result = sim.run()
    ours = sum(1 for u in result.survivors if u.team == 0)
    theirs = sum(1 for u in result.survivors if u.team == 1)
    return float(ours - theirs)


# How a tie between equally ranked board hexes is broken. "hex" breaks it by
# hex order, a visible fact. "insertion" is the teacher as 160.152 measured
# it: the board dict's insertion order -- the order units happened to enter
# the board, which no observer can see -- decided the tie (doc 99 entry
# 160.155). The legacy mode exists only so the retention check can pair both
# teachers in one run (doc 99 entry 160.156); that check returned outcome A,
# so "hex" ships as the teacher (doc 99 entry 160.157).
BOARD_TIE_BREAK = "hex"


def _board_order(player: PlayerState) -> list:
    """The player's board hexes, in the order ties between them resolve."""
    if BOARD_TIE_BREAK == "hex":
        return sorted(player.board)
    if BOARD_TIE_BREAK == "insertion":
        return list(player.board)
    raise ValueError(f"unknown BOARD_TIE_BREAK {BOARD_TIE_BREAK!r}")


def _visible_unit_signature(hex_, unit: UnitInstance) -> tuple:
    """Sortable public owned facts; the zero-fact base preserves legacy seeds (161.44)."""
    signature = (
        hex_.q,
        hex_.r,
        unit.champion.id,
        unit.star_level,
        tuple(item.id for item in unit.items),
    )
    ap = unit.permanent_bonuses.get("ability_power")
    health = unit.permanent_bonuses.get("health")
    if ap or health or unit.alpha_choice is not None or unit.emerald_choice:
        signature += ((ap, health, unit.alpha_choice if unit.alpha_choice is not None else -1,
                       unit.emerald_choice),)
    return signature


def opponent_panel(match, player: PlayerState, size: int) -> list[PlayerState]:
    """Living opponents to test a candidate board against.

    Deliberately *not* the actual next opponent: the pairing is not known during
    planning, and a teacher that used it would be optimising against information
    the student's observation does not contain. Today's repeated finding is that
    a student follows a teacher only where its observation supports the decision
    (38.7, 44.4), so a teacher that cheats is a teacher that cannot be cloned.

    Strongest opponents first -- they discriminate between candidate boards more
    sharply than a nearly-dead seat with two units.
    """

    def visible_board_signature(opponent: PlayerState):
        """Canonical tie-break made only of facts present in scout tokens."""
        return (
            tuple(
                _visible_unit_signature(hex_, unit)
                for hex_, unit in sorted(opponent.board.items())
            ),
            tuple(augment.id for augment in opponent.augments),
        )

    others = [
        p
        for p in match.players
        if p.player_id != player.player_id and p.alive and p.board
    ]
    # The earlier final ``player_id`` tie-break made the teacher's label depend
    # on an arbitrary hidden implementation field.  When equal-HP, equal-size
    # boards exchanged ids, the token observation was identical but ``best_buy``
    # changed (doc 99 entry 160.25).  The signature is purely visible board
    # data, so it retains deterministic selection without leaking a policy
    # score or an unobservable seat feature into the student.
    others.sort(key=lambda p: (-len(p.board), -p.hp, visible_board_signature(p)))
    return others[:size]


def _validate_projection(player, match):
    """Fixed search/advice requires the same owned-state domain as its policy."""
    from engine import fae, native_trait_grants, sprykin_ownership

    sprykin_ownership.validate_player(player)
    native_trait_grants.validate_player(player)
    if fae.native_fae_enabled(player.data):
        fae.validate_fae_projection(player, policy=True)
    validate_generated_item_projection(player.all_units)
    validate_wisp_policy_projection(player, getattr(match, "round_id", None))
    validate_rival_policy_projection(player)
    validate_wisp_reward_policy_projection(player, getattr(match, "round_id", None))
    validate_wisp_effect_policy_projection(player, getattr(match, "round_id", None))
    validate_wisp_ownership_policy_projection(player, getattr(match, "round_id", None))
    validate_shop_offer_policy_projection(player, getattr(match, "round_id", None))
    if compile_shop_capabilities(player.data).enabled:
        if match is None or not hasattr(match, "round_id"):
            raise ValueError("fixed-policy shop projection requires the actual current RoundId")
        validate_shop_policy_projection(player, match.round_id)


def _fork_owner(player, match):
    """Isolate complete ownership for counterfactual engine execution."""
    from rl.planning_snapshot import PlanningSnapshot

    snapshot = PlanningSnapshot.capture(player, match.pool, match.rng)
    projected, pool, rng = snapshot.restore(player.data, player.registry)
    if BOARD_TIE_BREAK == "insertion":
        projected.board = {h: projected.board[h] for h in player.board}
    return projected, pool, rng


def placement_for(player, unit, *, board=None, blocked=()):
    """First engine-feasible physical home; include complete reflow legality."""
    if board is not None and board != player.board:
        raise ValueError("virtual placement needs a complete isolated owner, not only a board mapping")
    index = next((i for i, owned in enumerate(player.bench) if owned is unit), None)
    if index is None:
        return None
    for hex_ in sorted(player._own_hexes):
        if hex_ not in player.board and hex_ not in blocked and player.can_move_to_board(index, hex_):
            return hex_, None
    order = sorted(player.board) if BOARD_TIE_BREAK == "hex" else list(player.board)
    for hex_ in sorted(order, key=lambda h: (
        player.board[h].star_level, player.board[h].champion.cost
    )):
        if hex_ not in blocked and player.can_move_to_board(index, hex_):
            return hex_, hex_
    return None


def best_swap(
    env,
    rng: random.Random,
    max_candidates: int = 4,
    panel_size: int = 2,
    margin: float = 0.5,
    trials: int = 3,
) -> tuple[int, object] | None:
    """The one-ply search: is any bench unit worth fielding, and for whom?

    Returns ``(bench_index, own_hex_to_replace_or_None)``, or ``None`` when no
    candidate beats the current board by more than ``margin``. The margin is a
    hysteresis term -- without it, noise in a single fight is enough to make the
    teacher churn its board every round.
    """
    player = env.player
    match = env.match
    projection_mode = rival_search_mode(env)
    _validate_projection(player, match)
    if match is None or not player.board:
        return None

    panel = opponent_panel(match, player, panel_size)
    if not panel:
        return None

    board = player.hex_board
    data = player.data
    # One seed set per (opponent, trial), drawn once and reused across
    # candidates: comparing candidates on *different* fights would reintroduce
    # the noise this is here to remove.
    seeds = [[rng.randrange(2**31) for _ in range(trials)] for _ in panel]

    def score(owner=None) -> float:
        owner = player if owner is None else owner
        total = 0.0
        for other, trial_seeds in zip(panel, seeds, strict=True):
            for seed in trial_seeds:
                total += fight_value(data, board, clone_board(match, owner, 0),
                                     clone_opponent(match, other, player, projection_mode), seed)
        return total / max(trials, 1)

    baseline = score()

    benched = [
        (index, unit) for index, unit in enumerate(player.bench) if unit is not None
    ]
    if not benched:
        return None
    # Cost is one full combat simulation per candidate per panel member, so the
    # branching factor is kept small and spent on the units most likely to help.
    benched.sort(key=lambda pair: (-pair[1].star_level, -pair[1].champion.cost))
    benched = [pair for pair in benched if placement_for(player, pair[1]) is not None]
    benched = benched[:max_candidates]

    best: tuple[float, int, object] | None = None
    for index, unit in benched:
        placement = placement_for(player, unit)
        if placement is None:
            continue
        target, drop = placement
        projected, _pool, _rng = _fork_owner(player, match)
        projected.move_to_board(index, target)
        value = score(projected)
        if best is None or value > best[0]:
            best = (value, index, drop)

    if best is None or best[0] <= baseline + margin:
        return None
    return best[1], best[2]


def blind_swap(
    env,
    rng: random.Random,
    max_candidates: int = 4,
    panel_size: int = 2,
    accept_rate: float = 0.353,
) -> tuple[int, object] | None:
    """Matched-volume control for :func:`best_swap`: same churn, no simulation.

    A search that changes ~12 boards a game cannot be credited with the
    placement it gains until a policy that changes the *same* boards at the
    *same* rate by no judgement at all has been measured -- lesson 6's rule
    that a rate is uninterpretable without its achievable maximum, applied to
    a placement gain rather than to a fit (doc 99 entry 160.141).

    Every structural gate, the candidate shortlist and the target/drop rule are
    ``best_swap``'s, character for character. Only the choice among candidates
    and the accept decision are replaced -- uniform, and a coin at
    ``accept_rate``. Makes **zero** ``fight_value`` calls by construction.
    """
    player = env.player
    match = env.match
    _validate_projection(player, match)
    if match is None or not player.board:
        return None

    # Kept even though nothing is simulated: ``best_swap`` declines outright
    # when the panel is empty, and the control has to decline in the same
    # states or its volume would not match.
    if not opponent_panel(match, player, panel_size):
        return None

    benched = [
        (index, unit) for index, unit in enumerate(player.bench) if unit is not None
    ]
    if not benched:
        return None
    benched.sort(key=lambda pair: (-pair[1].star_level, -pair[1].champion.cost))
    benched = [pair for pair in benched if placement_for(player, pair[1]) is not None]
    benched = benched[:max_candidates]

    candidates = [(index, placement_for(player, unit)) for index, unit in benched]
    candidates = [(index, placement) for index, placement in candidates if placement is not None]
    if not candidates:
        return None

    # Drawn before the accept test so the stream advances identically whether
    # or not the coin lands, which keeps the candidate distribution unbiased.
    index, (_target, drop) = candidates[rng.randrange(len(candidates))]
    if rng.random() >= accept_rate:
        return None
    return index, drop


def best_board(
    env,
    rng: random.Random,
    max_swaps: int = 3,
    max_candidates: int = 6,
    panel_size: int = 2,
    margin: float = 0.5,
    trials: int = 3,
    panel_fn=None,
) -> list[tuple[UnitInstance, object]] | None:
    """Multi-action board search: change several units at once, not one.

    `best_swap` moves a single bench unit onto the board. That is *one action*,
    and entry 91 measured 1,098 single-action counterfactuals at max |t| = 1.82
    -- single actions do not move placement. So 54's +0.307 is roughly the
    ceiling of that shape of search, and widening it buys precision on a
    decision that does not matter (105.3).

    91 only tested single actions. This changes up to ``max_swaps`` at once for
    the same **one combat per candidate**, which is the untested hypothesis: that
    placement responds to board-level changes while being insensitive to
    unit-level ones, as "board size dominates" (67, 68, 72) would predict.

    Returns the swaps as ``(unit, target_hex)`` pairs -- by *unit*, not bench
    index, because executing the first swap displaces a board unit back onto the
    bench and renumbers everything after it.
    """
    player = env.player
    match = env.match
    projection_mode = rival_search_mode(env)
    _validate_projection(player, match)
    if match is None or not player.board:
        return None

    # `panel_fn` lets a caller supply opponents it did not have to observe --
    # the bridge uses it to fight a mirror of the player's own board when no
    # opponents were entered (entry 137.2). Defaults to the real field, so the
    # teacher's behaviour is unchanged.
    panel = (panel_fn or opponent_panel)(match, player, panel_size)
    if not panel:
        return None

    board = player.hex_board
    data = player.data
    seeds = [[rng.randrange(2**31) for _ in range(trials)] for _ in panel]

    def score(owner=None) -> float:
        owner = player if owner is None else owner
        total = 0.0
        for other, trial_seeds in zip(panel, seeds, strict=True):
            for seed in trial_seeds:
                total += fight_value(data, board, clone_board(match, owner, 0),
                                     clone_opponent(match, other, player, projection_mode), seed)
        return total / max(trials, 1)

    benched = [u for u in player.bench if u is not None]
    if not benched:
        return None
    benched.sort(key=lambda u: (
        placement_for(player, u) is None, -u.star_level, -u.champion.cost
    ))
    benched = benched[:max_candidates]

    def build(units):
        projected, _pool, _rng = _fork_owner(player, match)
        refs = {id(original): projected.bench[i] for i, original in enumerate(player.bench)
                if original is not None}
        requests, blocked = [], set()
        for unit in units:
            incoming = refs[id(unit)]
            placement = placement_for(projected, incoming, blocked=blocked)
            if placement is None:
                return None
            hex_, _drop = placement
            index = next(i for i, owned in enumerate(projected.bench) if owned is incoming)
            projected.move_to_board(index, hex_)
            requests.append((unit, hex_))
            blocked.add(hex_)
        return projected, tuple(requests)

    baseline = score()
    best: tuple[float, tuple] | None = None
    seen: set[tuple] = set()
    for size in range(1, min(max_swaps, len(benched)) + 1):
        # The strongest `size` benched units, plus one random subset of the same
        # size for diversity -- greedy-by-strength alone would never try a
        # trait-completing combination of weaker units.
        subsets = [tuple(benched[:size])]
        if len(benched) > size:
            subsets.append(tuple(rng.sample(benched, size)))
        for units in subsets:
            key = tuple(id(u) for u in units)
            if key in seen:
                continue
            seen.add(key)
            built = build(units)
            if built is None:
                continue
            projected, requests = built
            value = score(projected)
            if best is None or value > best[0]:
                best = (value, requests)

    if best is None or best[0] <= baseline + margin:
        return None
    return list(best[1])


def buy_candidates(player: PlayerState, match, max_candidates: int = 5):
    """Legal first-shop purchases as their exact hypothetical board changes.

    This is intentionally a fact-level expansion of a legal action, not a
    score.  Search, advisors, and candidate-value supervision must construct
    the identical resulting board (including a pair completion) before they
    can make comparable decisions (doc 99 entry 160.33).
    """
    from rl.planning_snapshot import PlanningSnapshot

    _validate_projection(player, match)
    snapshot = PlanningSnapshot.capture(player, match.pool, random.Random(0))
    before = {row.position: row for row in snapshot.board}
    for slot, champion_id in enumerate(player.shop.slots[:max_candidates]):
        if champion_id not in player.data.champions or not player.can_buy(slot):
            continue
        projected, pool, _rng = snapshot.restore(player.data, player.registry)
        if BOARD_TIE_BREAK == "insertion":
            projected.board = {h: projected.board[h] for h in player.board}
        initial_stars = {id(unit): unit.star_level for unit in projected.all_units}
        receipt = projected.buy(slot, pool)
        # The legacy buy return can name an older equal/higher-star copy.
        # Identify the survivor actually created/upgraded by this purchase.
        affected = [unit for unit in projected.all_units
                    if unit.champion.id == champion_id
                    and initial_stars.get(id(unit)) != unit.star_level]
        unit = receipt if receipt in affected else max(affected, key=lambda u: u.star_level)
        if not any(unit is placed for placed in projected.board_units):
            placement = placement_for(projected, unit)
            if placement is None:
                continue
            target, _drop = placement
            projected.move_to_board(projected.bench.index(unit), target)
        # Emit the minimal durable delta of the exact resulting board.
        after = {h: PlanningSnapshot._unit(u, h, data=player.data) for h, u in projected.board.items()}
        drops = tuple(h for h, row in before.items() if after.get(h) != row)
        extra = tuple((projected.board[h], h) for h in sorted(after)
                      if before.get(h) != after[h])
        yield slot, extra, drops


def item_candidates(player: PlayerState, max_candidates: int = 4):
    """First bagged item and bounded legal board targets, without a score.

    This is the candidate contract for both the existing direct item search and
    item-value supervision: component combination is evaluated only after the
    item is equipped on a clone, never approximated by an item-strength rule
    (doc 99 entry 160.58).
    """
    if not player.item_bag or not player.board:
        return None
    item = player.item_bag[0]
    cap = player.config.max_items_per_unit
    targets = [
        hex_
        for hex_ in sorted(player.board)
        if len(player.board[hex_].items) < cap
        and player.can_equip_from_bag(item.id, player.board[hex_])
    ]
    targets.sort(
        key=lambda hex_: (
            -player.board[hex_].star_level,
            -player.board[hex_].champion.cost,
        )
    )
    if not targets:
        return None
    return item, tuple(targets[:max_candidates])


def _item_candidate_owner(player: PlayerState, match, prefix, *, finish: bool):
    """Execute item actions on a complete isolated owner, including reflow."""
    from rl.opponents import _strength

    _validate_projection(player, match)
    projected, _pool, _rng = _fork_owner(player, match)
    remaining = list(enumerate(player.item_bag))
    for token, own_hex in prefix:
        item = next((item for original, item in remaining if original == token), None)
        if item is None:
            raise IllegalAction("item prefix token was consumed")
        # Execution addresses an item ID and removes its first matching bag
        # copy, even if a prefix named a later identical token.
        position = next(i for i, (_original, candidate) in enumerate(remaining) if candidate.id == item.id)
        remaining.pop(position)
        if own_hex not in projected.board:
            raise IllegalAction("item prefix target was displaced")
        projected.equip_from_bag(item.id, projected.board[own_hex])

    if finish:
        cap = player.config.max_items_per_unit
        while remaining:
            targets = [h for h in _board_order(projected)
                       if len(projected.board[h].items) < cap]
            if not targets:
                break
            target = max(targets, key=lambda h: _strength(projected.board[h]))
            _token, item = remaining[0]
            if not projected.can_equip_from_bag(item.id, projected.board[target]):
                break
            projected.equip_from_bag(item.id, projected.board[target])
            remaining.pop(0)
    return projected, remaining


def item_candidate_team(player: PlayerState, match, prefix, *, finish: bool):
    """Clone the complete executable board after an item prefix and finish.

    Prefix entries are ``(original_bag_index, own_hex)``. ``finish`` applies
    the shipped strongest-unit rule to the remainder on the resulting board.
    """
    projected, remaining = _item_candidate_owner(player, match, prefix, finish=finish)
    return clone_board(match, projected, 0), remaining


def _complete_item_signature(team):
    # Identity and position matter when an equip changes effective traits and
    # displaces additional bodies. Keep item IDs directly iterable in each row.
    return tuple((u.champion.id, u.star_level, u.position, *(i.id for i in u.items)) for u in team)


def item_layout_signature(team) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(item.id for item in unit.items) for unit in team)


def _fae_seed_fact(player):
    from engine.fae import compile_fae_capability

    if compile_fae_capability(player.data) is None:
        return None
    p = player.fae_progress
    from engine.fae import native_fae_enabled, validate_fae_progress

    if native_fae_enabled(player.data):
        validate_fae_progress(player.data, p)
        return ("native-fae-v2", p.history_known, p.attraction, p.ordinary_pixies,
                p.golden_pixies, p.golden_paid, p.pending_gold)
    return None if p.history_known and p.attraction == 0 and p.golden_paid == 0 else (
        p.history_known, p.attraction, p.golden_paid,
    )


def _rider_seed_fact(player):
    from engine import sprykin_ownership

    if not sprykin_ownership.native_enabled(player.data):
        return None
    raw = sprykin_ownership.to_primitive(player)
    return ("sprykin-riders-v1", raw["history_known"],
            tuple(raw["ordinary"]) if raw["ordinary"] is not None else None,
            tuple(raw["augment"]) if raw["augment"] is not None else None)


def _native_grant_seed_fact(player):
    from collections import Counter

    from engine import native_trait_grants

    state = native_trait_grants.validate_player(player)
    if state is None:
        return None
    ids = sorted({r.champion_id for requests in native_trait_grants.catalog(player.data).values()
                  for r in requests})
    counts = Counter(r.champion_id for r in state.pending)
    return ("native-trait-grants-v1", state.history_known, state.inflight is None,
            tuple((identity, counts[identity]) for identity in ids))


def _shop_offer_seed_fact(player):
    """Public nondefault owned semantics, excluding covered offers and issuance IDs."""
    if not compile_shop_offer_capabilities(player.data).enabled:
        return ()
    covered = (player.wisp_state.offer is not None or player.wisp_state.hidden_reservation == "unknown")
    offers = tuple(
        (i, offer.champion_id, offer.star_level if isinstance(offer, ShopOffer) else "unknown")
        for i, offer in enumerate(player.shop.offers)
        if not (covered and i == len(player.shop.offers) - 1)
        and (isinstance(offer, UnknownShopOffer) or isinstance(offer, ShopOffer) and offer.star_level != 1)
    )
    state = player.shop.guarantee_state
    if not offers and state.history_known and state.pending is None:
        return ()
    return (offers, state.history_known, state.pending is not None)


def _wisp_commerce_seed_fact(player):
    from engine.wisp_commerce import seed_fact

    return seed_fact(player)


def _wisp_reward_seed_fact(player):
    """Only owned policy-visible semantics; issuance identity is private bookkeeping."""
    caps = compile_wisp_reward_capabilities(player.data)
    state = player.wisp_combat_state
    if not caps or (state.history_known and state.pending is None):
        return ()
    return (state.history_known, caps[state.pending.definition_id].effect_id if state.pending else None)


def _wisp_effect_seed_fact(player):
    """Own observable type only; no issuance identity or enemy private state."""
    caps = compile_wisp_effect_capabilities(player.data)
    if not caps:
        return ()
    state = player.wisp_effect_state
    if state.history_known and state.pending is None and state.next_player_combat is None:
        return ()
    facts = (
        state.history_known,
        caps[state.pending.definition_id].semantic_type if state.pending else None,
    )
    return facts if state.next_player_combat is None else (*facts, caps[state.next_player_combat.definition_id].semantic_type)


def _wisp_ownership_seed_fact(player):
    caps = compile_wisp_ownership_capabilities(player.data)
    if not caps.enabled:
        return ()
    state = player.wisp_ownership_state
    if state.history_known and state.temporary_purchase is None and not state.blood_contracts and not state.earned_anvils:
        return ()
    # Only source-dependent owned semantic facts, never opaque earned/purchase keys.
    counts = [0] * (caps.blood_threshold or 0)
    for contract in state.blood_contracts:
        counts[caps.blood_threshold - contract.deaths - 1] += 1
    return (state.history_known, tuple(counts), len(state.earned_anvils),
            state.earned_anvils[0].options if state.earned_anvils else None,
            tuple(temporary_unit_policy_facts(player.data,u) for u in player.all_units))


def item_search_state_seed(player: PlayerState, panel) -> int:
    """Stable seed made only from facts exposed by the token observation.

    The old free-running private stream made an identical item state map to
    multiple EQUIP labels. Python's process-randomised ``hash`` is deliberately
    excluded; spawn workers must derive the same seed byte for byte.
    """

    def combat_signature(owner: PlayerState):
        return (
            owner.hp,
            tuple(augment.id for augment in owner.augments),
            tuple(
                _visible_unit_signature(hex_, unit)
                for hex_, unit in sorted(owner.board.items())
            ),
        )

    from engine.set18_elderwood import project_placements

    placement = project_placements(player)
    elderwood = () if placement is None or not any(placement.remembered) else (placement,)
    # Known zero has no additional earned fact; retain legacy seed routing.
    # Nonzero and unknown history stay distinct without consulting enemy history.
    key = hashlib.sha256(
        repr(
            (
                (combat_signature(player), (player.rival_progress.history_known, player.rival_progress.takedowns))
                if (compile_rival_capability(player.data) is not None
                    and (player.rival_progress.history_known, player.rival_progress.takedowns) != (True, 0))
                else combat_signature(player),
                tuple(item.id for item in player.item_bag),
                *([_fae_seed_fact(player)] if _fae_seed_fact(player) else []),
                *([_rider_seed_fact(player)] if _rider_seed_fact(player) else []),
                *([_native_grant_seed_fact(player)] if _native_grant_seed_fact(player) else []),
                tuple(combat_signature(opponent) for opponent in panel),
                *([_wisp_commerce_seed_fact(player)] if _wisp_commerce_seed_fact(player) else []),
                *([_wisp_reward_seed_fact(player)] if _wisp_reward_seed_fact(player) else []),
                *(
                    [_wisp_effect_seed_fact(player)]
                    if _wisp_effect_seed_fact(player) else []),
                *([_wisp_ownership_seed_fact(player)] if _wisp_ownership_seed_fact(player) else []),
                *([_shop_offer_seed_fact(player)] if _shop_offer_seed_fact(player) else []),
                *elderwood,
            )
        ).encode()
    ).digest()
    return int.from_bytes(key[:8], "big")


def item_candidate_layouts(
    player: PlayerState,
    match,
    depth: int,
    *,
    max_items: int | None = None,
):
    """Unique final boards reachable by changing at most ``depth`` equips."""
    allowed = set(range(len(player.item_bag)))
    if max_items is not None:
        allowed = set(range(min(len(player.item_bag), max_items)))
    prefixes: list[tuple] = [()]
    frontier: list[tuple] = [()]
    seen_states: set[tuple] = set()
    completion_candidates = 0

    for _ in range(depth):
        next_frontier: list[tuple] = []
        for prefix in frontier:
            before, remaining = _item_candidate_owner(player, match, prefix, finish=False)
            for token, item in remaining:
                if token not in allowed:
                    continue
                for own_hex in sorted(before.board):
                    child = prefix + ((token, own_hex),)
                    try:
                        after, child_remaining = _item_candidate_owner(
                            player, match, child, finish=False
                        )
                    except (ItemError, IllegalAction):
                        continue
                    if item.is_component and len(after.board[own_hex].items) <= len(
                        before.board[own_hex].items
                    ):
                        completion_candidates += 1
                    state = (
                        _complete_item_signature(clone_board(match, after, 0)),
                        tuple(original for original, _item in child_remaining),
                    )
                    if state in seen_states:
                        continue
                    seen_states.add(state)
                    prefixes.append(child)
                    next_frontier.append(child)
        frontier = next_frontier

    unique: dict[tuple, tuple] = {}
    for prefix in sorted(prefixes, key=len):
        try:
            team, _remaining = item_candidate_team(player, match, prefix, finish=True)
        except (ItemError, IllegalAction):
            continue
        unique.setdefault(_complete_item_signature(team), prefix)
    return unique, completion_candidates


def best_item_prefix(
    player: PlayerState,
    match,
    rng: random.Random,
    *,
    rival_mode: RivalSearchMode = RivalSearchMode.PUBLIC_OBSERVATION,
    depth: int = 1,
    panel_size: int = 2,
    trials: int = 2,
    max_items: int | None = None,
    state_seeded: bool = True,
    margin: float = 0.0,
    trace_callback: Callable[[tuple[tuple[tuple, float], ...]], None] | None = None,
):
    """Return a simulator-ranked item prefix and measurement diagnostics.

    The player and match RNG are untouched. Every candidate is a completed
    final loadout: after the searched prefix, the historical strongest-unit
    rule equips the rest of the bag. This is the deployable depth-1 planner
    validated in doc 99 entry 160.111.
    """
    _validate_projection(player, match)
    empty = {
        "search_decisions": 0,
        "changed_layouts": 0,
        "component_candidates": 0,
        "component_completions": 0,
        "candidate_boards": 0,
        "fight_calls": 0,
    }
    if not player.item_bag or not player.board:
        return (), empty
    panel = opponent_panel(match, player, panel_size)
    if not panel:
        return (), empty
    if state_seeded:
        rng = random.Random(item_search_state_seed(player, panel))

    layouts, completions = item_candidate_layouts(
        player, match, depth, max_items=max_items
    )
    if len(layouts) <= 1:
        return (), empty | {"component_candidates": completions}

    seeds = [[rng.randrange(2**31) for _ in range(trials)] for _ in panel]
    best_prefix = ()
    best_value = -math.inf
    fight_calls = 0
    scored_prefixes = []
    for prefix in layouts.values():
        total = 0.0
        for other, trial_seeds in zip(panel, seeds, strict=True):
            for seed in trial_seeds:
                ours, _remaining = item_candidate_team(
                    player, match, prefix, finish=True
                )
                total += fight_value(
                    player.data,
                    player.hex_board,
                    ours,
                    clone_opponent(match, other, player, rival_mode),
                    seed,
                )
                fight_calls += 1
        value = total / (len(panel) * trials)
        scored_prefixes.append((prefix, value))
        if value > best_value:
            best_value = value
            best_prefix = prefix

    baseline_value = next(value for prefix, value in scored_prefixes if not prefix)
    if best_value <= baseline_value + margin:
        best_prefix = ()

    if trace_callback is not None:
        trace_callback(tuple(scored_prefixes))

    baseline_signature = next(iter(layouts))
    selected_team, _remaining = item_candidate_team(
        player, match, best_prefix, finish=True
    )
    component_completions = 0
    prefix_owner, _remaining = _item_candidate_owner(player, match, (), finish=False)
    for index, (token, own_hex) in enumerate(best_prefix):
        before_owner = prefix_owner
        prefix_owner, _remaining = _item_candidate_owner(player, match, best_prefix[:index + 1], finish=False)
        old_items = before_owner.board[own_hex].items
        new_items = prefix_owner.board[own_hex].items
        item = player.item_bag[token]
        if item.is_component and len(new_items) <= len(old_items):
            component_completions += 1
    return best_prefix, {
        "search_decisions": 1,
        "changed_layouts": int(
            _complete_item_signature(selected_team) != baseline_signature
        ),
        "component_candidates": completions,
        "component_completions": component_completions,
        "candidate_boards": len(layouts),
        "fight_calls": fight_calls,
    }


def best_buy(
    env,
    rng: random.Random,
    panel_size: int = 2,
    trials: int = 2,
    margin: float = 0.25,
    max_candidates: int = 5,
) -> int | None:
    """Which shop slot to buy, decided by simulating the fight (entry 150).

    Returns a shop slot index, or `None` when no affordable unit beats the
    current board by `margin` per fight. Mirrors `scripts/search_teacher_ab.py`'s
    `SearchBuyPolicy`, which measured −1.355 placement at n=200 (144), but
    expressed so it can be reached **through the action space** -- a teacher
    whose decisions cannot be emitted as actions is a teacher no student can
    imitate, which is the whole point of 75's 89% transmission.

    **A purchase is worth what it becomes.** Holding two 1-star copies makes the
    third a 2-star and consumes the pair, so a board copy leaves the board. A
    model that scored every buy as a 1-star would rank the pair-completing
    purchase alongside a filler, which is the most common real decision to get
    wrong (143.1).
    """
    player, match = env.player, env.match
    _validate_projection(player, match)
    if match is None or not player.board:
        return None
    panel = opponent_panel(match, player, panel_size)
    if not panel:
        return None

    seeds = [[rng.randrange(2**31) for _ in range(trials)] for _ in panel]
    scored = buy_candidate_values(player, match, panel, seeds, trials, max_candidates,
                                  rival_mode=rival_search_mode(env))
    return best_buy_from_scores(scored, margin, len(panel))


def buy_candidate_values(
    player, match, panel, seeds, trials: int = 2, max_candidates: int = 5,
    *, rival_mode: RivalSearchMode = RivalSearchMode.PUBLIC_OBSERVATION
):
    """Exact fight value of the unchanged board and of each legal buy candidate.

    Split out of ``best_buy`` so a study can read the same numbers the search
    decides on without an ``env`` (doc 99 entry 160.67). Legality comes from
    ``buy_candidates``, which asks ``player.can_buy`` including full-bench
    combines and complete reflow.

    Returns ``(baseline, [(slot, value, extra, drops), ...])``.
    """
    _validate_projection(player, match)
    board, data = player.hex_board, player.data

    def score(extra=(), drops=()) -> float:
        total = 0.0
        for other, trial_seeds in zip(panel, seeds, strict=True):
            for seed in trial_seeds:
                total += fight_value(
                    data,
                    board,
                    clone_board(match, player, 0, extra=extra, drops=drops),
                    clone_opponent(match, other, player, rival_mode),
                    seed,
                )
        return total / max(trials, 1)

    baseline = score()
    candidates = [
        (slot, score(extra=extra, drops=drops), extra, drops)
        for slot, extra, drops in buy_candidates(player, match, max_candidates)
    ]
    return baseline, candidates


def best_buy_from_scores(scored, margin: float, panel_size: int) -> int | None:
    """Apply ``best_buy``'s acceptance rule to ``buy_candidate_values`` output."""
    baseline, candidates = scored
    if not candidates:
        return None
    best = max(candidates, key=lambda candidate: candidate[1])
    if best[1] <= baseline + margin * panel_size:
        return None
    return best[0]


def search_policy(
    env,
    rng_seed: int = 0,
    base=None,
    mode: str = "swap",
    buy_search: bool = False,
    buy_kwargs: dict | None = None,
    **search_kwargs,
):
    """Wrap a scripted teacher with a one-ply board search.

    The search fires once per planning phase, at the moment the base policy
    would end it, and its result is executed **through the action space** as a
    SELECT then a PLACE. That matters: a teacher whose decisions cannot be
    expressed as actions is a teacher the student cannot imitate, however good
    its boards are.
    """
    from rl.action import ActionKind
    from rl.evaluate import scripted_policy

    space = env.action_space_helper
    inner = base if base is not None else scripted_policy(env)
    rng = random.Random(rng_seed)
    queued: list[int] = []
    searched_this_phase = [False]
    bought_this_phase = [False]
    # **Keyed off the round, not the mode's control flow.** A first version
    # cleared this inside the `searched_this_phase` branch, which `mode="none"`
    # returns before reaching -- so the flag latched on the episode's first
    # phase (board still empty, so `best_buy` correctly declined) and the buy
    # search never ran again. It measured +0.000 at t=0.00: byte-identical
    # games, which is what "the feature never fires" looks like (entry 150).
    last_round: list = [None]
    pending_swaps: list[tuple] = []
    move_stats = {"search_decisions": 0, "accepted_moves": 0}

    def _bench_index_of(unit) -> int | None:
        for index, candidate in enumerate(env.player.bench):
            if candidate is unit:
                return index
        return None

    def _next_swap_action(mask):
        """SELECT the next pending unit, queueing its PLACE. None if stuck."""
        while pending_swaps:
            unit, target_hex = pending_swaps.pop(0)
            index = _bench_index_of(unit)
            if index is None:
                continue  # already fielded, or combined away
            select = space.select_offset + space.slot_for_bench(index)
            if not mask[select] or not env.player.can_move_to_board(index, target_hex):
                continue
            queued.append(space.place_offset + space.slot_for_hex(target_hex))
            return select
        return None

    def act(obs, mask):
        _validate_projection(env.player, env.match)
        # Collection diagnostics need to distinguish the once-per-round combat
        # recommendation from ordinary greedy buys.  This is provenance only:
        # it is reset on every action call and never participates in choosing an
        # action (doc 99 entry 160.21).
        act.last_search_buy_slot = None
        here = env.match.round_id if env.match is not None else None
        if here != last_round[0]:
            last_round[0] = here
            bought_this_phase[0] = False
        if queued:
            action = queued.pop(0)
            return action if mask[action] else space.end_index
        if pending_swaps:
            follow_up = _next_swap_action(mask)
            if follow_up is not None:
                return follow_up

        # Direct Match policies resolve a carousel pick before calling
        # ``SearchBuyPolicy.plan``.  The Gym seat sees that pick as an action,
        # so delegate it to the base scheduler before evaluating a shop.  A
        # search buy while the offering is still pending is a different phase
        # order, not an action-space limitation (doc 99 entry 157).
        if env.player.has_pending_offering:
            return inner(obs, mask)

        # The buy is searched **first in the phase**, before the inner teacher
        # spends the gold. 144 measured this worth −1.355 placement, and 149
        # showed it stacks with the board search rather than substituting for
        # it. Emitted as a real BUY so a student can imitate it (entry 150).
        if buy_search and not bought_this_phase[0]:
            bought_this_phase[0] = True
            slot = best_buy(env, rng, **(buy_kwargs or {}))
            if slot is not None:
                act.last_search_buy_slot = slot
                index = space.buy_offset + slot
                if mask[index]:
                    return index

        action = inner(obs, mask)
        if space.decode(action).kind is not ActionKind.END_PLANNING:
            return action

        if searched_this_phase[0]:
            searched_this_phase[0] = False
            return action

        searched_this_phase[0] = True

        if mode == "board":
            swaps = best_board(env, rng, **search_kwargs)
            if not swaps:
                searched_this_phase[0] = False
                return action
            # Queue as (unit, hex) and resolve the bench index at execution
            # time: the first swap displaces a board unit back onto the bench
            # and renumbers every later slot, so indices computed up front go
            # stale mid-sequence.
            pending_swaps.clear()
            pending_swaps.extend(swaps)
            return _next_swap_action(mask) or action

        # **`none` must be explicit.** Any unrecognised mode falls through to
        # `best_swap` below, so a caller asking for "buy search only" silently
        # got a board search too -- which is exactly how a port validation can
        # measure the wrong thing (entry 150).
        if mode == "none":
            searched_this_phase[0] = False
            return action

        if mode == "move":
            move_stats["search_decisions"] += 1
            moved = best_move(env, rng, **search_kwargs)
            if moved is None:
                searched_this_phase[0] = False
                return action
            source, target = moved
            select = space.select_offset + space.slot_for_hex(source)
            place = space.place_offset + space.slot_for_hex(target)
            if not mask[select]:
                searched_this_phase[0] = False
                return action
            move_stats["accepted_moves"] += 1
            queued.append(place)
            return select

        found = best_swap(env, rng, **search_kwargs)
        if found is None:
            searched_this_phase[0] = False
            return action

        bench_index, drop_hex = found
        select = space.select_offset + space.slot_for_bench(bench_index)
        if not mask[select]:
            searched_this_phase[0] = False
            return action

        if drop_hex is not None:
            target = space.place_offset + space.slot_for_hex(drop_hex)
        else:
            free = [
                h for h in sorted(env.player._own_hexes) if h not in env.player.board
            ]
            if not free:
                searched_this_phase[0] = False
                return action
            target = space.place_offset + space.slot_for_hex(free[0])

        queued.append(target)
        return select

    # Exposed so callers can reseed per episode. The stream is created once per
    # policy, and `evaluate_scripted_parallel` builds one policy per *worker*;
    # with `imap_unordered` the episodes a worker takes -- and their order --
    # vary run to run, so the search's draws did too. Two runs of an identical
    # configuration returned 3.333 and 3.257 (doc 99 entry 54.1). Every search
    # number in 46, 47 and 53 carries that instability.
    act.rival_search_provenance = rival_search_mode(env).value
    act.rng = rng
    act.move_stats = move_stats
    return act


def search_buy_greedy_policy(
    env,
    *,
    econ=None,
    rng_seed: int = 0,
    buy_kwargs: dict | None = None,
):
    """Action-space counterpart to the direct once-per-round search buyer.

    All non-search decisions remain the faithful ``GreedyActionPolicy``.  The
    wrapper adds only ``best_buy`` before that scheduler's first buy phase;
    this is the common-base port required by doc 99 entry 156.
    """
    from rl.evaluate import greedy_action_policy

    policy = search_policy(
        env,
        rng_seed=rng_seed,
        base=greedy_action_policy(env, econ=econ),
        mode="none",
        buy_search=True,
        buy_kwargs=buy_kwargs,
    )
    # SearchBuyPolicy inherits GreedyPolicy's low-HP anvil rule and consumes
    # the same RNG stream for its search draws and anvil tie-breaks. The action
    # wrapper must therefore not use the base scheduler's independent RNG.
    from rl.opponents import _carry_unit

    def choose_component(player, offered):
        carry = _carry_unit(player)
        if carry is not None:
            for component in (item for item in carry.items if item.is_component):
                completions = [
                    candidate
                    for candidate in offered
                    if player.registry.combine(component.id, candidate) is not None
                ]
                if completions:
                    return policy.rng.choice(sorted(completions))
        return policy.rng.choice(sorted(offered))

    policy.choose_component = choose_component
    env.register_external_policy(policy)
    return policy


def search_item_greedy_policy(
    env,
    *,
    econ=None,
    rng_seed: int = 0,
    depth: int = 1,
    panel_size: int = 2,
    trials: int = 2,
    state_seeded: bool = True,
    margin: float = 0.0,
    buy_search: bool = False,
    buy_kwargs: dict | None = None,
    swap_search: bool = False,
    swap_kwargs: dict | None = None,
    swap_before_items: bool = True,
    swap_mode: str = "exact",
    move_search: bool = False,
    move_kwargs: dict | None = None,
):
    """Faithful greedy scheduler plus post-board simulator-ranked ``EQUIP``.

    The planner returns only a prefix. :class:`GreedyActionPolicy` emits those
    assignments through the action space and then resumes its historical item
    loop, which is the action-space contract measured in doc 99 entry 160.112.
    """
    from rl.evaluate import greedy_action_policy

    rng = random.Random(rng_seed)
    totals = {
        "search_decisions": 0,
        "changed_layouts": 0,
        "component_candidates": 0,
        "component_completions": 0,
        "candidate_boards": 0,
        "fight_calls": 0,
    }
    latest_trace = []

    swap_rng = random.Random(rng_seed)
    swap_totals = {"search_decisions": 0, "accepted_swaps": 0}

    def board_planner():
        """One ``best_swap`` decision, resolved to (unit, target hex).

        ``best_swap`` and its matched-volume control :func:`blind_swap` both
        answer in bench indices and an optional hex to displace;
        the scheduler wants the unit itself, because the index it names can go
        stale before the SELECT is emitted. The free-hex fallback mirrors
        :func:`search_policy`'s ``mode="swap"`` branch exactly, so the two
        orderings differ only in when the search fires.
        """
        assert env.match is not None
        swap_totals["search_decisions"] += 1
        chooser = best_swap if swap_mode == "exact" else blind_swap
        found = chooser(env, swap_rng, **(swap_kwargs or {}))
        if found is None:
            return []
        bench_index, drop_hex = found
        unit = env.player.bench[bench_index]
        if unit is None:
            return []
        if drop_hex is None:
            free = [
                h for h in sorted(env.player._own_hexes) if h not in env.player.board
            ]
            if not free:
                return []
            drop_hex = free[0]
        swap_totals["accepted_swaps"] += 1
        return [(unit, drop_hex)]

    def planner():
        assert env.match is not None
        latest_trace.clear()
        original_bag = tuple(env.player.item_bag)
        prefix, diagnostics = best_item_prefix(
            env.player,
            env.match,
            rng,
            rival_mode=rival_search_mode(env),
            depth=depth,
            panel_size=panel_size,
            trials=trials,
            max_items=env.action_space_helper.item_bag_slots,
            state_seeded=state_seeded,
            margin=margin,
            trace_callback=latest_trace.extend,
        )
        for field, value in diagnostics.items():
            totals[field] += value
        return [(original_bag[token].id, own_hex) for token, own_hex in prefix]

    item_policy = greedy_action_policy(
        env,
        econ=econ,
        item_planner=planner,
        board_planner=board_planner if swap_search else None,
        board_planner_first=swap_before_items,
    )
    policy = item_policy
    if buy_search or move_search:
        # Positioning fires where ``search_policy`` has always fired it: once
        # the base scheduler ends the phase, i.e. after buys, the fielding
        # swap and the item plan. Units carry their items when they move, so
        # unlike the swap there is no settlement hazard in going last (doc 99
        # entry 160.147).
        policy = search_policy(
            env,
            rng_seed=rng_seed,
            base=item_policy,
            mode="move" if move_search else "none",
            buy_search=buy_search,
            buy_kwargs=buy_kwargs,
            **(move_kwargs or {}),
        )
    if buy_search:
        # Match the existing buy teacher's resolution-time hook. Its search
        # stream owns both combat candidates and anvil tie breaks.
        from rl.opponents import _carry_unit

        def choose_component(player, offered):
            carry = _carry_unit(player)
            if carry is not None:
                for component in (item for item in carry.items if item.is_component):
                    completions = [
                        candidate
                        for candidate in offered
                        if player.registry.combine(component.id, candidate) is not None
                    ]
                    if completions:
                        return policy.rng.choice(sorted(completions))
            return policy.rng.choice(sorted(offered))

        policy.choose_component = choose_component
        env.register_external_policy(policy)
    policy.rival_search_provenance = rival_search_mode(env).value
    policy.item_search_rng = rng
    policy.item_search_stats = totals
    policy.item_search_trace = latest_trace
    policy.swap_search_rng = swap_rng
    policy.swap_search_stats = swap_totals
    policy.move_search_stats = getattr(
        policy, "move_stats", {"search_decisions": 0, "accepted_moves": 0}
    )
    return policy


def best_move(
    env,
    rng: random.Random,
    max_candidates: int = 6,
    panel_size: int = 1,
    margin: float = 0.5,
    trials: int = 3,
    state_seeded: bool = True,
    trace_callback: Callable[[tuple], None] | None = None,
) -> tuple[object, object] | None:
    """Search *where* a unit stands rather than *which* unit is fielded.

    Returns ``(from_hex, to_hex)`` or ``None``. One move per planning phase, so
    it is expressible as a single SELECT then PLACE and a clone can copy it.

    This is the axis 47.2 measured: rearranging the same units moves the fight
    outcome by 2.8x the engine's own noise, and the gap between the best and
    worst arrangement of one board averages 5.78 surviving units. The incumbent
    is `_preferred_hex` -- melee to the front rows, ranged to the back -- which
    is two rules against a space nobody has ever optimised.

    Candidates are sampled rather than enumerated: with 9 fielded units and 28
    own hexes the full move set is far larger than the simulation budget, and
    every candidate costs `panel_size * trials` full fights.
    """
    player = env.player
    match = env.match
    context = move_search_candidates(
        env,
        rng,
        max_candidates=max_candidates,
        panel_size=panel_size,
        trials=trials,
        state_seeded=state_seeded,
    )
    if context is None or match is None:
        return None
    panel, seeds, moves = context
    # `state_seeded` decides whether this teacher is a *function of the board*.
    #
    # The candidate set is sampled from ~200 legal moves (see below), and with
    # a free-running stream two calls on a byte-identical board consider
    # different candidates. Entry 79.3 measured the consequence: across five
    # streams the search returned five different answers on 55% of states, and
    # agreed with itself only 38.7% of the time. That 38.7% is a hard ceiling
    # on how well any student can imitate it -- the map from observation to
    # action is one-to-many, so cloning can only learn the marginal, which is a
    # blur over many good moves rather than a good move.
    #
    # That last sentence used to continue "...and it is why the search teacher
    # gained 0.330 (78.2) and its clone gained nothing (79.1)". Doc 99 entry
    # 107 refuted the causal half. With seeding on, self-agreement is 100.0%
    # (107.2) -- and the clone's SELECT/PLACE fit is unchanged at 47.7%/45.5%
    # against 79.2's 47.4%/44.5%, with placement still not transmitting. The
    # ceiling was real and worth lifting; it was never what bound the fit.
    #
    # Seeding from the board layout keeps the sampling distribution -- moves
    # are still drawn uniformly, so search *quality* is untouched -- while
    # making the draw reproducible for a given state. `rng` still supplies the
    # stream when `state_seeded=False`, which reproduces every pre-79 number.
    return _best_move_from_context(
        player,
        match,
        panel,
        seeds,
        moves,
        margin,
        trials,
        trace_callback=trace_callback,
        rival_mode=rival_search_mode(env),
    )


def move_search_candidates(
    env,
    rng: random.Random,
    max_candidates: int = 6,
    panel_size: int = 1,
    trials: int = 3,
    state_seeded: bool = True,
):
    """Exact legal layouts and matched combat seeds considered by ``best_move``.

    Candidate-value supervision must label the same sampled moves as the live
    teacher; this helper is the shared construction contract (doc 99 entry
    160.54).  It contains legal facts and random sampling only, never a score.
    """
    player, match = env.player, env.match
    _validate_projection(player, match)
    if match is None or len(player.board) < 2:
        return None
    panel = opponent_panel(match, player, panel_size)
    if not panel:
        return None
    occupied = sorted(player.board)
    free = [h for h in sorted(player._own_hexes) if h not in player.board]
    if state_seeded:
        # `hash()` is NOT usable here: Python randomises string hashing per
        # process via PYTHONHASHSEED, so the key would differ across the spawn
        # workers `evaluate_scripted_parallel` and `collect_expert_data` use --
        # reintroducing exactly the state-dependence this removes, while
        # looking deterministic in a single-process test.
        key = hashlib.sha256(
            repr(
                (
                    [
                        (
                            str(h),
                            player.board[h].champion.id,
                            player.board[h].star_level,
                        )
                        for h in occupied
                    ],
                    [str(h) for h in free],
                    [p.player_id for p in panel],
                    *([_wisp_commerce_seed_fact(player)] if _wisp_commerce_seed_fact(player) else []),
                *([_wisp_reward_seed_fact(player)] if _wisp_reward_seed_fact(player) else []),
                *([_wisp_ownership_seed_fact(player)] if _wisp_ownership_seed_fact(player) else []),
                *([_wisp_effect_seed_fact(player)]
                        if _wisp_effect_seed_fact(player)
                        else []
                    ),
                    *(
                        [_shop_offer_seed_fact(player)] if _shop_offer_seed_fact(player) else []),
                    *([_fae_seed_fact(player)] if _fae_seed_fact(player) else []),
                *([_rider_seed_fact(player)] if _rider_seed_fact(player) else []),
                *([_native_grant_seed_fact(player)] if _native_grant_seed_fact(player) else []),
                    *([(player.rival_progress.history_known, player.rival_progress.takedowns)]
                      if compile_rival_capability(player.data) is not None else []),
                )
            ).encode()
        ).digest()
        rng = random.Random(int.from_bytes(key[:8], "big"))
    seeds = [[rng.randrange(2**31) for _ in range(trials)] for _ in panel]

    moves: list[tuple[object, object]] = []
    raw_moves: list[tuple[object, object]] = []
    for source in occupied:
        for target in free:
            if player.can_move_on_board(source, target):
                raw_moves.append((source, target))
        for target in occupied:
            if target != source and player.can_move_on_board(source, target):
                raw_moves.append((source, target))
    rng.shuffle(raw_moves)
    moves.extend(raw_moves[:max_candidates])
    return panel, seeds, moves


def _best_move_from_context(
    player,
    match,
    panel,
    seeds,
    moves,
    margin,
    trials,
    *,
    trace_callback: Callable[[tuple], None] | None = None,
    rival_mode: RivalSearchMode = RivalSearchMode.PUBLIC_OBSERVATION,
):
    """Score a ``move_search_candidates`` result without resampling it."""
    board, data = player.hex_board, player.data

    def score(layout: dict) -> float:
        original = dict(player.board)
        try:
            player.board.clear()
            player.board.update(layout)
            total = 0.0
            for other, trial_seeds in zip(panel, seeds, strict=True):
                for seed in trial_seeds:
                    total += fight_value(
                        data,
                        board,
                        clone_board(match, player, 0),
                        clone_opponent(match, other, player, rival_mode),
                        seed,
                    )
            return total / max(trials, 1)
        finally:
            player.board.clear()
            player.board.update(original)

    baseline = score(dict(player.board))

    best: tuple[float, object, object] | None = None
    trace = [(None, baseline)]
    for source, target in moves:
        # Construct after the baseline just as the original ``best_move`` did.
        # Candidate dicts carry unit objects, so constructing them early risks
        # retaining state that a hypothetical combat clone has touched.
        layout = dict(player.board)
        moving = layout.pop(source)
        displaced = layout.pop(target, None)
        layout[target] = moving
        if displaced is not None:
            layout[source] = displaced
        value = score(layout)
        trace.append(((source, target), value))
        if best is None or value > best[0]:
            best = (value, source, target)

    if trace_callback is not None:
        trace_callback(tuple(trace))

    if best is None or best[0] <= baseline + margin:
        return None
    return best[1], best[2]
