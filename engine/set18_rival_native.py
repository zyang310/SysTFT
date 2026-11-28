"""Persistent owner-side Kha'Zix evolution from the pinned Rival contract."""

from dataclasses import dataclass, replace

TRAIT = "DA_18_Rival"
KHAZIX = "DA_18_KhaZix"
NAMESPACE = "RivalEvolutionNative"
TROPHY_EFFECT = "wisp_combat_trophy_hunter"


@dataclass(frozen=True)
class EvolutionState:
    takedowns: int = 0
    choices: tuple[str, ...] = ()
    last_round: object | None = None


def program_for(data):
    trait = data.traits.get(TRAIT)
    program = trait.breakpoints[0].params.get(NAMESPACE) if trait and trait.breakpoints else None
    if program is not None and program.get("Version") != 1:
        raise ValueError("unsupported Rival evolution program")
    return program


def trophy_program(data):
    trait = data.traits.get(TRAIT)
    return trait.breakpoints[0].params.get("TrophyHunterNative") if trait and trait.breakpoints else None


def trophy_definitions(source):
    from engine.schema import WispDef

    if source is None:
        return {}
    if (set(source) != {"ArmyTag", "StackMultiplier", "NextPlayerCombat", "Variants"}
            or source["ArmyTag"] != "Charm.Set18.TrophyHunter.Double"
            or source["StackMultiplier"] != 2 or source["NextPlayerCombat"] is not True):
        raise ValueError("invalid Trophy Hunter source program")
    expected = {"DA_TrophyHunter18": "base", "DA_TrophyHunter18_Upgrade": "upgraded"}
    if (set(source["Variants"]) != set(expected)
            or any(row["Variant"] != expected[identity] or type(row["PriceGold"]) is not int or row["PriceGold"] < 0
                   for identity, row in source["Variants"].items())):
        raise ValueError("invalid Trophy Hunter source variants")
    return {identity: WispDef(id=identity, display_name="Trophy Hunter", variant=row["Variant"],
                              effect_id=TROPHY_EFFECT, price_gold=row["PriceGold"],
                              params={"StackMultiplier": source["StackMultiplier"]})
            for identity, row in source["Variants"].items()}


def trophy_multiplier(player):
    source = trophy_program(player.data)
    state = getattr(player, "wisp_effect_state", None)
    if source is None or state is None or getattr(state, "next_player_combat", None) is None:
        return 1
    return source["StackMultiplier"]


def capture(player, round_id):
    from engine.rival import UNRIVALED
    from engine.traits import unit_traits

    program = program_for(player.data)
    if program is None:
        return None
    state = player.rival_evolution or EvolutionState()
    if state.last_round == round_id:
        return None
    rivals = [unit for unit in player.board.values() if not unit.is_summon and TRAIT in unit_traits(unit)]
    identities = {unit.champion.id for unit in rivals}
    augmented = any(augment.effect_id == UNRIVALED for augment in player.augments)
    if len(identities) != (2 if augmented else 1):
        return None
    candidates = (unit for unit in rivals if unit.champion.id == KHAZIX)
    order = program.get("ProviderOrder", {}).get("Unrivaled" if augmented else "Ordinary")

    def rank(unit):
        level = 4 if unit.owned_fourth_star else unit.star_level
        if order == "Items":
            return -len(unit.items), unit.uid
        if order == "ItemsThenLevel":
            return -len(unit.items), -level, unit.uid
        return -level, unit.uid

    unit = min(candidates, key=rank, default=None)
    return (state, unit.uid, trophy_multiplier(player)) if unit is not None else None


def settle(player, round_id, result, side, intent):
    from engine.combat import EventKind

    state, uid, multiplier = intent
    if not player.alive or (player.rival_evolution is not None and player.rival_evolution is not state):
        return
    entrants = {entrant.uid: entrant for entrant in result.participants}
    source = entrants.get(uid)
    if source is None or source.team != side or source.champion_id != KHAZIX or source.is_summon:
        return
    program = program_for(player.data)
    latest_hit = {}
    credit = 0
    for event in result.log.events:
        if event.kind is EventKind.DAMAGE and event.actor == uid and event.detail.get("hp_lost", 0) > 0:
            latest_hit[event.target] = event.t
        if event.kind is not EventKind.DEATH:
            continue
        hit = latest_hit.pop(event.actor, None)
        victim = entrants.get(event.actor)
        if victim is None or victim.team == side or victim.is_summon:
            continue
        champion = player.data.champions.get(victim.champion_id)
        if champion is None or not 1 <= champion.cost <= 5:
            continue
        if event.target == uid or (hit is not None and 0 <= event.t - hit <= program["TakedownWindow"]):
            credit += program["RivalCredit"] if TRAIT in champion.traits else program["NormalCredit"]
    player.rival_evolution = replace(state, takedowns=state.takedowns + credit * multiplier, last_round=round_id)


def project_unit(player, unit):
    if unit.champion.id == KHAZIX and player.rival_evolution is not None:
        unit.granted_traits = frozenset(player.rival_evolution.choices)


def resolve_offers(player, chooser=None, *, rng=None):
    state = player.rival_evolution
    if state is None:
        return
    program = program_for(player.data)
    choices = state.choices
    for threshold in program["Thresholds"][len(choices):]:
        if state.takedowns < threshold:
            break
        candidates = [identity for identity in program["Choices"] if identity not in choices]
        if not candidates:
            break
        if rng is not None:
            rng.shuffle(candidates)
        available = tuple(candidates)
        choice = available[0] if chooser is None else chooser(available)
        if choice not in available:
            raise ValueError("Rival evolution choice must be in the current armory")
        choices += (choice,)
    if choices != state.choices:
        player.rival_evolution = replace(state, choices=choices)
        for unit in player.all_units:
            project_unit(player, unit)
        returned = program.get("ReturnEmblems")
        if returned:
            _return_emblems(player, tuple(returned[choice] for choice in choices[len(state.choices):]))


def _return_emblems(player, identities):
    from engine.board_transitions import commit_owned_transition, plan_owned_transition
    from engine.player import IllegalAction

    if not any(unit.champion.id == KHAZIX and any(item.id in identities for item in unit.items)
               for unit in player.all_units):
        return
    try:
        plan = plan_owned_transition(player, "return_rival_emblems", emblem_ids=identities)
    except IllegalAction:
        # The evolution still stands when the army cannot receive the emblem.
        return
    commit_owned_transition(player, plan)
