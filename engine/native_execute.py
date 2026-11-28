"""Source-bound execute packet followed by a separately bounded health setter."""

import math
import struct
from dataclasses import dataclass

from engine.native_damage import NativeDamageSpec, amount_value
from engine.native_stats import _float

# Actual compare operand at native145979fef, retained in execute source proof.
NATIVE_EXECUTE_MINIMUM = struct.unpack("<f", bytes.fromhex("17b7d138"))[0]


@dataclass(frozen=True)
class NativeExecuteOutcome:
    snapshot_amount: float
    damage_applied: bool
    packet_hp_lost: float
    health_set: bool


def _original(sim, unit, generation):
    return (
        unit is not None
        and sim.by_uid.get(unit.uid) is unit
        and unit._combat_generation == generation
        and sim._prepared_unit_generations.get(unit.uid) == (unit, generation)
    )


def validate_execute_spec(spec, apply_damage):
    if type(apply_damage) is not bool or type(spec) is not NativeDamageSpec:
        raise ValueError(
            "native execute requires typed spec and explicit packet policy"
        )
    if spec.type_tag != "Damage.Type.True" or any(
        tag.startswith("Damage.Type.") and tag != "Damage.Type.True"
        for tag in spec.specifier_tags
    ):
        raise ValueError(
            "native execute requires source True type without mixed type tags"
        )


def execute(sim, source, target, *, native_spec, apply_damage):
    """An actual caller supplies instigator/spec; no implicit Unit or proc tags."""
    validate_execute_spec(native_spec, apply_damage)
    generation = target._combat_generation
    if not _original(sim, target, generation) or (
        source is not None and not _original(sim, source, source._combat_generation)
    ):
        raise ValueError("native execute requires actual prepared actors")
    before = target.derived_stats()
    if (
        not all(
            type(value) in (int, float) and math.isfinite(value)
            for value in (
                target.current_hp,
                target.shield_amount,
                before.max_health,
                before.health_min,
            )
        )
        or not 0 <= before.health_min <= before.max_health
    ):
        raise ValueError("native execute requires finite bounded health")
    if not target.alive:
        return NativeExecuteOutcome(0.0, False, 0.0, False)
    snapshot = amount_value(
        _float(_float(target.current_hp) + _float(target.shield_amount))
    )
    packet = apply_damage and snapshot > NATIVE_EXECUTE_MINIMUM
    lost = 0.0
    if packet:
        from engine.combat import DamageType

        lost = sim.deal_damage(
            source,
            target,
            snapshot,
            DamageType.TRUE,
            trigger_effects=False,
            native_spec=native_spec,
            allow_omnivamp=not any(
                t == "Damage.Specifiers.DoNotApplyOmnivamp"
                or t.startswith("Damage.Specifiers.DoNotApplyOmnivamp.")
                for t in native_spec.specifier_tags
            ),
        )
    # A callback may reconstruct the actor or terminate the fight. Never apply
    # the trailing setter to another generation or revive a settled dead body.
    if not _original(sim, target, generation) or not target.alive:
        return NativeExecuteOutcome(snapshot, packet, lost, False)
    stats = target.derived_stats()
    if not (
        math.isfinite(stats.health_min)
        and math.isfinite(stats.max_health)
        and 0 <= stats.health_min <= stats.max_health
    ):
        raise ValueError("native execute live health bounds differ")
    target.current_hp = min(stats.max_health, max(0.0, stats.health_min))
    sim._notify_unit_health_changed(target)
    if target.current_hp <= 0:
        # This is the separate health setter, not a fabricated damage packet.
        sim._kill(target, source)
    return NativeExecuteOutcome(snapshot, packet, lost, True)
