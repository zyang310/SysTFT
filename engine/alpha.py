"""Optional owned Alpha designation and fight projection (doc 99 entry 161.35)."""

from engine.traits import active_traits

TRAIT = "DA_Riftbeast18"
ADDITIONAL_CAPACITY_PARAM = "AlphaAdditionalCapacity"


def base_capacity(data):
    trait = data.traits.get(TRAIT)
    return (
        max(
            (int(bp.params.get("AlphaCapacity", 0)) for bp in trait.breakpoints),
            default=0,
        )
        if trait
        else 0
    )


def max_capacity(data):
    if not base_capacity(data):
        return 0
    return base_capacity(data) + sum(
        int(a.params.get(ADDITIONAL_CAPACITY_PARAM, 0)) for a in data.augments.values()
    )


def capacity(player):
    if not base_capacity(player.data):
        return 0
    return base_capacity(player.data) + sum(
        int(a.params.get(ADDITIONAL_CAPACITY_PARAM, 0)) for a in player.augments
    )


def native(unit):
    return unit is not None and not unit.is_summon and TRAIT in unit.champion.traits


def gate(player):
    return bool(base_capacity(player.data)) and TRAIT in active_traits(
        player.board_units, player.data
    )


def can_set(player, slot, unit):
    if (
        not isinstance(slot, int)
        or isinstance(slot, bool)
        or slot < 0
        or not player.alive
    ):
        return False
    owned = player.all_units
    if unit is None:
        return any(u.alpha_choice == slot for u in owned)
    return (
        slot < capacity(player)
        and gate(player)
        and native(unit)
        and any(u is unit for u in owned)
        and unit.alpha_choice is None
    )


def set_choice(player, slot, unit):
    from engine.player import IllegalAction

    if not can_set(player, slot, unit):
        raise IllegalAction("illegal Alpha designation")
    for other in player.all_units:
        if other.alpha_choice == slot:
            other.alpha_choice = None
    if unit is not None:
        unit.alpha_choice = slot


def project(original, clone, player):
    clone.alpha_choice = original.alpha_choice
    clone.alpha_capacity = capacity(player)


def activate(team, data):
    """Use this actual combat board; never the source owner's earlier board."""
    if not any(u.alpha_choice is not None for u in team):
        return
    if TRAIT not in active_traits(team, data):
        return
    claimed = set()
    for unit in sorted(team, key=lambda u: u.uid):
        choice = unit.alpha_choice
        if (
            native(unit)
            and isinstance(choice, int)
            and not isinstance(choice, bool)
            and 0 <= choice < unit.alpha_capacity
            and choice not in claimed
        ):
            unit.alpha_active = True
            claimed.add(choice)


def preferred_choices(player):
    """Optional teacher policy: fielded native copies by star, cost, position."""
    if not gate(player):
        return []
    candidates = [(h, u) for h, u in player.board.items() if native(u)]
    candidates.sort(
        key=lambda pair: (-pair[1].star_level, -pair[1].champion.cost, pair[0])
    )
    desired = [u for _, u in candidates[: capacity(player)]]
    return [(slot, u) for slot, u in enumerate(desired)]


def next_choice(player):
    """Clear conflicting assignments first; one shared direct/action schedule."""
    desired = preferred_choices(player)
    if not desired:
        return None
    for slot, unit in desired:
        if unit.alpha_choice is not None and unit.alpha_choice != slot:
            return unit.alpha_choice, None
    for slot, unit in desired:
        if unit.alpha_choice != slot and can_set(player, slot, unit):
            return slot, unit
    return None


def choose_for_teacher(player):
    for _ in range(2 * max_capacity(player.data)):
        change = next_choice(player)
        if change is None:
            return
        set_choice(player, *change)
