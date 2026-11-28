"""Dataset-aware structural passives, separate from combat hooks (161.42)."""

from dataclasses import dataclass

from engine import trait_effects

OWNED_SYSTEM_MODES = frozenset({"owned_combat_system", "owned_planning_system"})


@dataclass(frozen=True)
class TraitCapability:
    mode: str
    missing_requirements: tuple[str, ...] = ()


RIVAL_MISSING_REQUIREMENTS = (
    "Kha evolution thresholds and choice order remain unimplemented",
    "Unrivaled mutual ability bonuses remain unimplemented",
    "multi-provider and exact multi-copy progress ownership remain unimplemented",
)


def bounded_trait_capabilities(data):
    """Report a source-gated leaf without changing whole-trait registration."""
    from engine.rival import compile_rival_capability

    capability = compile_rival_capability(data)
    result = ({capability.trait_id: TraitCapability(
        "bounded_rengar_leaf", RIVAL_MISSING_REQUIREMENTS,
    )} if capability is not None else {})
    from engine.fae import TRAIT, compile_fae_capability, native_fae_enabled

    if compile_fae_capability(data) is not None and not native_fae_enabled(data):
        result[TRAIT] = TraitCapability("bounded_owned_fae", (
            "Embiggen and seventh Golden capstone remain excluded",
            "18.3 threshold inference and live-client accounting/timing remain qualified",
        ))
    return result


def trait_capability(data, trait_id):
    """Identity dispatch selects a rule; magnitudes remain authored data."""
    if trait_id not in data.traits:
        return TraitCapability("unimplemented", ("trait absent from dataset",))
    from engine.fae import compile_fae_capability, native_fae_enabled
    from engine.set18_avatar import TRAIT as AVATAR_TRAIT
    from engine.set18_avatar import program_for as avatar_program_for
    from engine.set18_draven_trait import TRAIT as DRAVEN_TRAIT
    from engine.set18_draven_trait import program_for as draven_program_for
    from engine.set18_rival_native import TRAIT as RIVAL_TRAIT
    from engine.set18_rival_native import program_for as rival_evolution_program_for
    from engine.sprykin_ownership import native_enabled

    if trait_id == AVATAR_TRAIT:
        program = avatar_program_for(data)
        if program is not None and all(form in data.champions for form in program.forms):
            return TraitCapability("owned_planning_system")
    if trait_id == DRAVEN_TRAIT and draven_program_for(data) is not None:
        return TraitCapability("owned_planning_system")
    if trait_id == RIVAL_TRAIT and rival_evolution_program_for(data) is not None:
        return TraitCapability("owned_planning_system")
    if trait_id == "DA_18_Sprykin" and native_enabled(data):
        return TraitCapability("owned_combat_system")
    if trait_id == "DA_18_Fae" and native_fae_enabled(data):
        compile_fae_capability(data)
        return TraitCapability("owned_combat_system")
    if trait_id == "DA_18_Summoner":
        from engine.set18_child_integration import summoner_requirements

        missing = summoner_requirements(data)
        return TraitCapability("unimplemented", missing) if missing else TraitCapability("owned_combat_system")
    if trait_effects.is_trait_implemented(trait_id):
        return TraitCapability("combat_hook")
    if trait_id != "DA_18_ApexPredator":
        return TraitCapability("unimplemented", ("no registered behavior",))
    carriers = [c for c in data.champions.values() if trait_id in c.traits]
    missing = []
    if not carriers:
        missing.append("no native Apex carrier")
    for champion in carriers:
        if champion.team_slots <= 1:
            missing.append(champion.id + ": authored weighted team slots missing")
        if ("DA_Riftbeast18" not in champion.traits
                or champion.trait_contributions.get("DA_Riftbeast18", 1) <= 1):
            missing.append(champion.id + ": authored native Rift contribution missing")
    return TraitCapability("unimplemented", tuple(missing)) if missing else TraitCapability("data_passive")
