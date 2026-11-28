"""Authenticated shared-core primitives for physical artifact programs.

The holder capture and HP-zero dead-tag projections are explicit L5 models;
source qualification is recorded in doc99 entry161.70. Unknown GE lifetime,
relationship, query and attribute-base protocols fail before mutation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from types import MappingProxyType

from engine import native_artifacts as artifacts
from engine.native_stats import NativeStatModifier, reduce_modifiers
from engine.unit import StatusEffect


@dataclass(frozen=True)
class ArtifactActorBinding:
    original: object
    generation: int
    army_uid: int
    owned_uid: int | None
    is_hero: bool
    identity_scope: str | None = None

    def __post_init__(self):
        if self.original is None or type(self.is_hero) is not bool:
            raise ValueError(
                "artifact actor binding requires original and explicit hero fact"
            )
        if (
            self.identity_scope not in (None, "owned", "combat")
            or (self.identity_scope == "owned" and self.owned_uid is None)
            or (self.identity_scope == "combat" and self.owned_uid is not None)
        ):
            raise ValueError("artifact actor binding identity scope conflicts")
        for value in (self.generation, self.army_uid):
            if type(value) is not int or value < 0:
                raise ValueError("artifact actor binding requires nonnegative identity")
        if self.owned_uid is not None and (
            type(self.owned_uid) is not int or self.owned_uid < 0
        ):
            raise ValueError("artifact actor binding requires explicit owned identity")


@dataclass(frozen=True)
class _StatusHandle:
    unit: object
    generation: int
    status: StatusEffect
    item_instance_uid: int


@dataclass(frozen=True)
class _ItemModifierHandle:
    instance_uid: int
    modifier: NativeStatModifier
    deadline: float | None


class NativeArtifactPort:
    """One prepared fight, immutable actor bindings, exact active commands."""

    def __init__(self, sim, bindings, *, query_handlers=None):
        parsed = dict(bindings)
        for uid, binding in parsed.items():
            if (
                type(uid) is not int
                or type(binding) is not ArtifactActorBinding
                or sim.by_uid.get(uid) is not binding.original
                or binding.original.uid != uid
                or sim._prepared_unit_generations.get(uid)
                != (binding.original, binding.generation)
                or binding.original._combat_generation != binding.generation
            ):
                raise ValueError(
                    "artifact port requires actual prepared original actors"
                )
        known = [v.owned_uid for v in parsed.values() if v.owned_uid is not None]
        if len(known) != len(set(known)):
            raise ValueError("artifact port repeated owned actor binding")
        handlers = {} if query_handlers is None else dict(query_handlers)
        if any(
            type(key) is not str or not key or not callable(value)
            for key, value in handlers.items()
        ):
            raise ValueError("artifact port query handlers must be explicit callables")
        self.sim = sim
        self.bindings = MappingProxyType(parsed)
        self.query_handlers = MappingProxyType(handlers)
        self.runtime = None
        self._closed = False
        self._handles = {}
        self._scheduled = {}
        self._schedule_sequence = 0
        self._executed = set()
        self.item_modifiers = []
        self._item_bases = {}
        self._item_handles = {}
        self._item_providers = {}
        self._world_requests = []
        self._immunity_handles = {}
        self._projectiles = None
        self._loose_tags = {}
        self._removal_requirements = {}
        self._status_observers = {}
        self._protocol_qualifications = set()

    def bind_runtime(self, runtime):
        if (
            self._closed
            or self.runtime is not None
            or type(runtime) is not artifacts.NativeArtifactRuntime
            or runtime.sim is not self.sim
            or runtime.port is not self
        ):
            raise ValueError("artifact port runtime binding differs")
        actual = {}
        for uid in self.bindings:
            unit = self._original(uid)
            if unit is None:
                raise ValueError(
                    "artifact runtime original actor changed before binding"
                )
            if len(unit.items) != len(unit.native_artifact_refs):
                raise ValueError("artifact runtime physical occurrence shape differs")
            for item, physical_uid in zip(
                unit.items, unit.native_artifact_refs, strict=True
            ):
                if item.native_artifact is None:
                    if physical_uid is not None:
                        raise ValueError(
                            "artifact runtime ordinary occurrence carries physical UID"
                        )
                    continue
                if physical_uid is None:
                    raise artifacts.UnknownArtifactContext(
                        "artifact runtime physical occurrence is unobserved"
                    )
                if (
                    physical_uid in actual
                    or item.id not in runtime.catalog.profiles
                    or item.native_artifact is not runtime.catalog.profiles[item.id]
                ):
                    raise ValueError(
                        "artifact runtime physical profile/occurrence binding differs"
                    )
                actual[physical_uid] = (unit, item)
        if set(actual) != set(runtime.views):
            raise ValueError("artifact runtime active physical occurrence set differs")
        for physical_uid, (unit, item) in actual.items():
            instance = runtime.views[physical_uid].instance
            binding = self.bindings[unit.uid]
            if (
                instance.item_id != item.id
                or instance.holder_uid != binding.owned_uid
                or instance.owner_army_uid != binding.army_uid
            ):
                raise ValueError(
                    "artifact runtime physical item definition/holder binding differs"
                )
        for binding in self.bindings.values():
            if binding.original.native_status_change_observer is not None:
                raise ValueError("artifact status observation already owned")
        self.runtime = runtime
        fields = runtime.catalog.constructor_defaults["item_attributes"]
        for physical_uid, view in runtime.views.items():
            self._item_bases[physical_uid] = {
                key: artifacts._number(view.instance.history[key], "known item " + key)
                for key in fields
                if key in view.instance.history
            }
        ports = getattr(self.sim, "_native_artifact_ports", None)
        if ports is not None and any(
            not port._closed for port in ports if port is not self
        ):
            raise ValueError("artifact fight already has an active physical runtime")
        for unit_uid, binding in self.bindings.items():
            if not any(
                view.instance.holder_uid == binding.owned_uid
                and view.instance.owner_army_uid == binding.army_uid
                for view in runtime.views.values()
            ):
                continue
            unit = binding.original

            def provider(physical_uid, unit=unit, binding=binding):
                view = runtime.views.get(physical_uid)
                if (
                    self._original(unit.uid) is not unit
                    or view is None
                    or view.instance.holder_uid != binding.owned_uid
                    or view.instance.owner_army_uid != binding.army_uid
                    or physical_uid not in unit.native_artifact_refs
                ):
                    raise artifacts.UnknownArtifactContext(
                        "artifact live provider original holder is unavailable"
                    )
                return self.item_attributes(physical_uid)

            self._item_providers[unit_uid] = provider
            unit.native_artifact_item_attribute_provider = provider
        if ports is None:
            ports = []
            self.sim._native_artifact_ports = ports
        ports.append(self)
        for unit_uid, binding in self.bindings.items():
            unit = binding.original

            def observer(changed, unit=unit):
                if (
                    changed is unit
                    and not self._closed
                    and self._original(unit.uid) is unit
                ):
                    self.refresh_relationships(unit)

            self._status_observers[unit_uid] = observer
            unit.native_status_change_observer = observer

    @property
    def projectiles(self):
        if self._projectiles is None:
            from engine.native_artifact_projectiles import NativeArtifactProjectiles

            self._projectiles = NativeArtifactProjectiles(self)
        return self._projectiles

    def retarget_projectile(self, handle, new_original_unit):
        if self._projectiles is None:
            return False
        return self._projectiles.retarget(handle, new_original_unit)

    def owns_item(self, unit, item_index):
        """Exact active physical occurrence delegated away from legacy dispatch."""
        if (
            self.runtime is None
            or self.runtime._closed
            or self._original(unit.uid) is not unit
            or type(item_index) is not int
            or not 0 <= item_index < len(unit.items)
        ):
            return False
        physical = unit.native_artifact_refs[item_index]
        view = self.runtime.views.get(physical)
        binding = self.bindings[unit.uid]
        item = unit.items[item_index]
        return (
            view is not None
            and item.native_artifact is not None
            and self.runtime.catalog.profiles.get(item.id) is item.native_artifact
            and view.instance.item_id == item.id
            and view.instance.holder_uid == binding.owned_uid
            and view.instance.owner_army_uid == binding.army_uid
        )

    def _instance_view(self, uid, instance_view=None):
        if instance_view is None and self.runtime is not None:
            instance_view = self.runtime.views.get(uid)
        if instance_view is None or instance_view.instance.instance_uid != uid:
            raise artifacts.UnknownArtifactContext(
                "artifact physical instance view is unavailable"
            )
        return instance_view

    def planning_fact(self, uid, *, instance_view=None):
        from engine.native_hull import HISTORY_KEY, parse_fact

        view = self._instance_view(uid, instance_view)
        profile = self.sim.data.native_artifacts.profiles[view.instance.item_id]
        fact = parse_fact(
            profile, view.instance, view.instance.history.get(HISTORY_KEY)
        )
        if not fact.known:
            raise artifacts.UnknownArtifactContext(
                "native Hull combat planning fact is unknown"
            )
        return fact

    def source_context(self, uid, *, instance_view=None):
        from dataclasses import replace

        view = self._instance_view(uid, instance_view)
        context = view.source_context
        if not view.economic_authority or context.army_gold is None:
            return context
        matches = [
            binding.original
            for binding in self.bindings.values()
            if binding.owned_uid == view.instance.holder_uid
            and binding.army_uid == view.instance.owner_army_uid
        ]
        if len(matches) != 1 or self._original(matches[0].uid) is not matches[0]:
            raise artifacts.UnknownArtifactContext(
                "artifact live source owner is unavailable"
            )
        live = matches[0]._combat_artifact_context()
        if live is None or live.army_gold is None:
            raise artifacts.UnknownArtifactContext(
                "artifact live source Gold is unobserved"
            )
        return replace(context, army_gold=live.army_gold)

    def item_program_state(self, uid, program_id, *, required=(), instance_view=None):
        view = self._instance_view(uid, instance_view)
        if type(program_id) is not str or not program_id:
            raise ValueError("artifact program identity must be explicit")
        programs = view.instance.history.get("program_state")
        if programs is None or program_id not in programs:
            raise artifacts.UnknownArtifactContext(
                "artifact imported program history is unobserved"
            )
        state = programs[program_id]
        from collections.abc import Mapping

        if not isinstance(state, Mapping) or any(key not in state for key in required):
            raise artifacts.UnknownArtifactContext(
                "artifact required program state is unobserved"
            )
        return artifacts.freeze_json(state)

    def item_attributes(self, uid, *, required=(), instance_view=None):
        view = self._instance_view(uid, instance_view)
        fields = self.sim.data.native_artifacts.constructor_defaults["item_attributes"]
        if self.runtime is None:
            bases = {
                key: artifacts._number(view.instance.history[key], "known item " + key)
                for key in fields
                if key in view.instance.history
            }
        else:
            bases = self._item_bases[uid]
        values = {}
        for key, value in bases.items():
            modifiers = [
                handle.modifier
                for handle in self._item_handles.values()
                if handle.instance_uid == uid and handle.modifier.attribute == key
            ]
            values[key] = reduce_modifiers(value, modifiers)
        if any(key not in values for key in required):
            raise artifacts.UnknownArtifactContext(
                "artifact imported item attribute is unobserved"
            )
        return artifacts.freeze_json(values)

    def history_updates(self):
        if self.runtime is None:
            return MappingProxyType({})
        programs = self.runtime.program_state_updates()
        updates = {}
        for uid, view in self.runtime.views.items():
            if not view.economic_authority:
                continue
            changed = {
                key: value
                for key, value in self._item_bases[uid].items()
                if view.instance.history.get(key) != value
            }
            if uid in programs:
                changed["program_state"] = {
                    **view.instance.history.get("program_state", {}),
                    **programs[uid],
                }
            if changed:
                updates[uid] = changed
        return MappingProxyType(
            {uid: artifacts.freeze_json(value) for uid, value in updates.items()}
        )

    def _original(self, uid):
        binding = self.bindings.get(uid)
        if binding is None or type(uid) is not int or uid < 0:
            return None
        unit = binding.original
        if (
            self._closed
            or self.sim.by_uid.get(uid) is not unit
            or unit._combat_generation != binding.generation
            or (
                binding.owned_uid is not None
                and unit.native_owned_actor_id != binding.owned_uid
            )
            or self.sim._prepared_unit_generations.get(uid)
            != (unit, binding.generation)
        ):
            return None
        return unit

    def actor(self, uid):
        unit = self._original(uid)
        if unit is None:
            return None
        from engine.native_artifact_stats import current_unit_attributes

        binding = self.bindings[uid]
        tags = {"Combat.InCombat"}
        # Qualified settled-HP projection; no early _kill or death-bookkeeping mutation.
        if unit.current_hp <= 0:
            tags.add("Damage.Status.Dead")
        if unit.mana_locked_until > self.sim.t or any(
            s.mana_lock for s in unit.status_effects
        ):
            tags.add("Mana.Locked")
        if unit.is_cc_immune:
            tags.add("Buff.CCImmune")
        for status in unit.status_effects:
            if status.native_granted_tags is not None and not status.expired:
                tags.update(status.native_granted_tags)
        for original, generation, _physical_uid, loose in self._loose_tags.values():
            if original is unit and generation == binding.generation:
                tags.update(loose)
        return artifacts.NativeArtifactActor(
            unit,
            uid,
            binding.generation,
            binding.owned_uid,
            binding.army_uid,
            unit.alive,
            not unit.is_untargetable,
            binding.is_hero,
            unit.is_summon,
            "board",
            unit.position,
            current_unit_attributes(unit, unit.derived_stats()),
            frozenset(tags),
            binding.identity_scope,
        )

    def actor_for_owned_uid(self, uid):
        matches = [
            key for key, binding in self.bindings.items() if binding.owned_uid == uid
        ]
        if len(matches) > 1:
            raise ValueError("artifact owned UID is ambiguous across actual armies")
        return self.actor(matches[0]) if matches else None

    def _admit_command(self, command):
        runtime = self.runtime
        if (
            self._closed
            or type(command) is not artifacts.NativeArtifactCommand
            or runtime is None
            or not runtime.is_active_command(command)
            or command.command_uid in self._executed
        ):
            raise ValueError("artifact command is not the exact active application")
        view = runtime.views.get(command.item_instance_uid)
        holder = self._original(command.holder_combat_uid)
        if (
            view is None
            or holder is not command.holder_original_object
            or holder is None
            or holder._combat_generation != command.holder_generation
            or view.combat_epoch != command.combat_epoch
            or view.instance.holder_uid != self.bindings[holder.uid].owned_uid
            or view.instance.owner_army_uid != self.bindings[holder.uid].army_uid
        ):
            raise ValueError("artifact command original holder/item ownership differs")
        target = (
            self._original(command.target_combat_uid)
            if command.target_combat_uid is not None
            else None
        )
        if (
            command.target_combat_uid is not None
            and target is not command.target_original_object
        ):
            raise ValueError("artifact command original target differs")
        return holder, target

    @staticmethod
    def _duration(payload):
        policy, duration = payload["duration_policy"], payload["duration"]
        if policy == "EGameplayEffectDurationType::Infinite" and duration is None:
            return None
        if (
            policy == "EGameplayEffectDurationType::HasDuration"
            and type(duration) in (int, float)
            and math.isfinite(duration)
            and duration >= 0
        ):
            return None if duration == 0 else float(duration)
        raise artifacts.UnknownArtifactContext(
            "artifact GE lifetime protocol is unsupported"
        )

    def _health_commit(self, unit, before):
        current = unit.derived_stats()
        if current.max_health != before.max_health:
            self.sim.allocate_max_health_delta(unit, before.max_health)
        # This is the separate native HealthMin PostAttributeChange setter path.
        if (
            current.health_min != before.health_min
            and unit.current_hp < current.health_min
        ):
            unit.current_hp = min(current.max_health, current.health_min)
            if not self.sim._disposing_native_levels:
                self.sim._notify_unit_health_changed(unit)

    @staticmethod
    def _preview_status(unit, status, provider=None):
        # Validate the complete derived projection before installing a status or
        # publishing its accepted-event callback. This copy allocates no actor UID.
        probe = object.__new__(type(unit))
        probe.__dict__ = dict(unit.__dict__)
        probe.status_effects = [*unit.status_effects, status]
        if provider is not None:
            probe.native_artifact_item_attribute_provider = provider
        probe._native_status_modifiers_seen = (
            unit._native_status_modifiers_seen or bool(status.native_modifiers)
        )
        probe._cached_key = None
        probe._cached_stats = None
        return probe.derived_stats()

    def _modifier(self, command, *, instance_view=None):
        payload = command.payload
        magnitude = payload.get("raw_magnitude")
        live = (
            magnitude is not None
            and magnitude.get("MagnitudeCalculationType")
            == "EGameplayEffectMagnitudeCalculation::AttributeBased"
            and magnitude["AttributeBasedMagnitude"]["BackingAttribute"].get(
                "bSnapshot"
            )
            is False
        )
        if not live:
            return NativeStatModifier(
                payload["attribute"],
                payload["operation"],
                payload["channel"],
                payload["value"],
                attribute_owner=payload["attribute_owner"],
            )
        if command.target_original_object is not command.holder_original_object:
            raise artifacts.UnknownArtifactContext(
                "artifact live capture requires same original holder"
            )
        view = self._instance_view(command.item_instance_uid, instance_view)
        profile = self.sim.data.native_artifacts.profiles[view.instance.item_id]
        return artifacts.NativeArtifactLiveModifier(
            profile=profile,
            effect_package=payload["effect_package"],
            attribute=payload["attribute"],
            operation=payload["operation"],
            channel=payload["channel"],
            magnitude=magnitude,
            source_item_instance_uid=command.item_instance_uid,
            attribute_owner=payload["attribute_owner"],
            level=payload.get("level"),
            set_by_caller=payload.get("set_by_caller"),
        )

    def _ongoing_satisfied(self, unit, requirements):
        if requirements is None:
            return True
        if set(requirements) - {"RequireTags", "IgnoreTags"} or any(
            type(tags) is not tuple
            or any(type(tag) is not str or not tag for tag in tags)
            for tags in requirements.values()
        ):
            raise ValueError(
                "artifact ongoing requirements require explicit typed tags"
            )
        requirements = {
            "RequireTags": requirements.get("RequireTags", ()),
            "IgnoreTags": requirements.get("IgnoreTags", ()),
        }
        if any(
            tag != "Combat.InCombat" for tags in requirements.values() for tag in tags
        ):
            raise artifacts.UnknownArtifactContext(
                "artifact ongoing tag dependency is unsupported"
            )
        if not any(requirements.values()):
            return True
        combat = self.query("IsActorInCombat", unit.uid)
        return (not requirements["RequireTags"] or combat) and (
            not requirements["IgnoreTags"] or not combat
        )

    @staticmethod
    def _validate_blocked_actions(payload):
        tags = payload["blocked_ability_tags"]
        if not tags:
            return
        standard = {
            "Combat.Attacking",
            "Combat.Casting",
            "Combat.Moving",
            "Combat.Targeting",
        }
        if set(tags) == standard and artifacts.tag_matches(
            payload["granted_tags"], "Debuff.Stun"
        ):
            return
        from engine.native_immunity import (
            parse_application_immunity_queries,
            query_blocks,
        )

        queries = parse_application_immunity_queries(
            payload.get("application_immunity_queries", ())
        )
        if all(
            tag.startswith("Debuff.")
            and query_blocks(queries, asset_tags=(), granted_tags=(tag,))
            for tag in tags
        ):
            return
        raise artifacts.UnknownArtifactContext(
            "native blocked ability tag protocol is unsupported"
        )

    @staticmethod
    def _targetability(payload):
        tags = payload["granted_tags"]
        channels = tuple(
            artifacts.tag_matches(tags, tag)
            for tag in (
                "Combat.Status.UntargetableByEnemies",
                "Combat.Status.UntargetableByAllies",
            )
        )
        if any(channels) and not all(channels):
            raise artifacts.UnknownArtifactContext(
                "native asymmetric targetability audience is unsupported"
            )
        return all(channels)

    @property
    def protocol_qualifications(self):
        return frozenset(self._protocol_qualifications)

    def _requirements(self, raw, kind):
        from collections.abc import Mapping

        if raw is None:
            return {"RequireTags": (), "IgnoreTags": ()}
        if not isinstance(raw, Mapping) or set(raw) - {"RequireTags", "IgnoreTags"}:
            raise artifacts.UnknownArtifactContext(
                "unsupported native " + kind + " tag requirements"
            )
        defaults = self.sim.data.native_artifacts.constructor_defaults.get(
            "gameplay_effect", {}
        ).get(kind + "_tag_requirements", {})
        result = {}
        for key in ("RequireTags", "IgnoreTags"):
            if key not in raw and key not in defaults:
                raise artifacts.UnknownArtifactContext(
                    "native " + kind + " tag constructor default is unknown"
                )
            values = raw.get(key, defaults.get(key))
            if not isinstance(values, (tuple, list)) or any(
                type(tag) is not str or not tag or tag.strip() != tag for tag in values
            ):
                raise ValueError("native tag requirements require typed arrays")
            result[key] = tuple(values)
        return result

    def _requirements_match(self, unit, requirements):
        if not any(requirements.values()):
            return True
        actor = self.actor(unit.uid)
        if actor is None:
            return False
        return all(
            artifacts.tag_matches(actor.tags, tag)
            for tag in requirements["RequireTags"]
        ) and not any(
            artifacts.tag_matches(actor.tags, tag) for tag in requirements["IgnoreTags"]
        )

    def refresh_relationships(self, unit=None):
        if self._closed or not self._removal_requirements:
            return
        units = (
            (unit,)
            if unit is not None
            else tuple(binding.original for binding in self.bindings.values())
        )
        for original in units:
            if self._original(original.uid) is not original:
                continue
            while True:
                selected = {
                    token: self._handles[token]
                    for token, requirements in tuple(self._removal_requirements.items())
                    if token in self._handles
                    and self._handles[token].unit is original
                    and self._handles[token].generation == original._combat_generation
                    and any(
                        actual is self._handles[token].status
                        for actual in original.status_effects
                    )
                    and self._requirements_match(original, requirements)
                }
                if not selected:
                    break
                identities = {id(handle.status) for handle in selected.values()}
                statuses = [
                    status
                    for status in original.status_effects
                    if id(status) not in identities
                ]
                probe = object.__new__(type(original))
                probe.__dict__ = dict(original.__dict__)
                probe.status_effects = statuses
                probe._cached_key = probe._cached_stats = None
                probe.derived_stats()
                before = original.derived_stats() if original.alive else None
                for token in selected:
                    self._handles.pop(token)
                    self._removal_requirements.pop(token)
                    self._immunity_handles.pop(token, None)
                original.status_effects[:] = statuses
                original._invalidate()
                if before is not None:
                    self._health_commit(original, before)

    def can_apply_effect(
        self, target_uid, *, asset_tags, granted_tags, application_requirements=None
    ):
        from engine.native_immunity import query_blocks

        target = self._original(target_uid)
        if target is None:
            raise ValueError("artifact immunity requires actual original target")
        if not self._requirements_match(
            target, self._requirements(application_requirements, "application")
        ):
            return False
        for token, queries in self._immunity_handles.items():
            handle = self._handles.get(token)
            if (
                handle is not None
                and handle.unit is target
                and handle.generation == target._combat_generation
                and not handle.status.expired
                and any(actual is handle.status for actual in target.status_effects)
                and query_blocks(
                    queries, asset_tags=asset_tags, granted_tags=granted_tags
                )
            ):
                return False
        return True

    def preflight_command(self, command, *, instance_view=None):
        """Pure capability/context validation, including before runtime binding."""
        if type(command) is not artifacts.NativeArtifactCommand:
            raise ValueError("artifact preflight requires typed command")
        holder = self._original(command.holder_combat_uid)
        target = self._original(command.target_combat_uid)
        if (
            holder is not command.holder_original_object
            or holder is None
            or holder._combat_generation != command.holder_generation
            or target is None
            or target is not command.target_original_object
        ):
            raise ValueError("artifact preflight original actor differs")
        payload = command.payload
        if command.kind == "modifier":
            item_owner = payload["attribute_owner"] == "TFTItemAttributes"
            instant_item = (
                item_owner
                and payload["duration_policy"] == "EGameplayEffectDurationType::Instant"
            )
            duration = None if instant_item else self._duration(payload)
            modifier = self._modifier(command, instance_view=instance_view)
            if payload["attribute_owner"] == "TFTItemAttributes":
                if type(modifier) is artifacts.NativeArtifactLiveModifier:
                    raise artifacts.UnknownArtifactContext(
                        "artifact item-attribute feedback is unsupported"
                    )
                defaults = self.sim.data.native_artifacts.constructor_defaults.get(
                    "item_attributes", {}
                )
                if payload["attribute"] not in defaults:
                    raise artifacts.UnknownArtifactContext(
                        "artifact physical item attribute unavailable"
                    )
                self.item_attributes(
                    command.item_instance_uid,
                    required=(payload["attribute"],),
                    instance_view=instance_view,
                )
            else:
                self._preview_status(
                    target,
                    StatusEffect(
                        "native preflight", duration, native_modifiers=(modifier,)
                    ),
                    provider=lambda uid: self.item_attributes(
                        uid,
                        instance_view=instance_view
                        if instance_view is not None
                        and instance_view.instance.instance_uid == uid
                        else None,
                    ),
                )
        elif command.kind == "status":
            from engine.native_immunity import parse_application_immunity_queries

            parse_application_immunity_queries(
                payload.get("application_immunity_queries", ())
            )
            self._duration(payload)
            self._ongoing_satisfied(target, payload.get("ongoing_requirements"))
            self._requirements(payload.get("removal_requirements"), "removal")
            for key in ("immunity_query",):
                if payload.get(key):
                    raise artifacts.UnknownArtifactContext(
                        "artifact status relationship protocol is unsupported: " + key
                    )
            for key in ("granted_tags", "blocked_ability_tags"):
                if type(payload[key]) is not tuple or any(
                    type(tag) is not str or not tag for tag in payload[key]
                ):
                    raise ValueError(
                        "artifact status requires explicit typed tag arrays"
                    )
            self._validate_blocked_actions(payload)
            self._targetability(payload)
            self._requirements(payload.get("application_requirements"), "application")
        elif command.kind == "damage":
            from engine.native_damage import NativeDamageSpec

            app = payload["application"]
            required = {
                "DamageSource",
                "DamageType",
                "DamageTags",
                "DamageCritCondition",
            }
            if not required <= set(app):
                raise artifacts.UnknownArtifactContext(
                    "artifact authored damage metadata unavailable"
                )
            condition = app["DamageCritCondition"]["TagName"]
            NativeDamageSpec(
                app["DamageSource"]["TagName"],
                app["DamageType"]["TagName"],
                frozenset(app["DamageTags"]),
                None if condition == "None" else condition,
                source_item_instance_uid=command.item_instance_uid,
            )
            if command.amount_resolver is None:
                raise artifacts.UnknownArtifactContext(
                    "artifact lazy damage calculation unavailable"
                )
        elif command.kind == "add_loose_tags":
            tags = payload.get("tags")
            if (
                set(payload) != {"tags"}
                or type(tags) is not tuple
                or any(
                    type(tag) is not str or not tag or tag.strip() != tag
                    for tag in tags
                )
            ):
                raise ValueError("native loose tags require explicit typed tag tuple")
        elif command.kind == "forced_coordinate":
            from engine.native_coordinates import preflight

            preflight(self.sim, target, self._forced_destination(payload))
        elif command.kind == "projectile":
            self.projectiles.preflight(command)
        elif command.kind == "execute":
            from engine.native_execute import validate_execute_spec

            validate_execute_spec(self._execute_spec(command), payload["apply_damage"])
        elif command.kind == "shield":
            from engine.native_shields import NativeShieldSpec

            self._duration(payload)
            NativeShieldSpec(
                payload["application"]["ShieldSource"]["TagName"],
                source_item_instance_uid=command.item_instance_uid,
            )
            if command.amount_resolver is None:
                raise artifacts.UnknownArtifactContext(
                    "artifact lazy shield calculation unavailable"
                )
        elif command.kind in ("heal", "mana"):
            amount = payload["amount"]
            if type(amount) not in (int, float) or not math.isfinite(amount):
                raise ValueError("artifact current amount must be finite")
        elif command.kind in ("spawn_loot", "spawn_gold_coins"):
            from engine.native_artifact_loot import prepare_request

            if target is not holder:
                raise ValueError(
                    "artifact ground request requires actual holder target"
                )
            prepare_request(
                self.sim.data,
                command,
                self._instance_view(command.item_instance_uid, instance_view),
                position=holder.position,
            )
        elif command.kind == "remove_granted_tags":
            tags = payload["tags"]
            if type(tags) is not tuple or any(
                type(tag) is not str or not tag for tag in tags
            ):
                raise ValueError("artifact granted tag removal requires typed tags")
            statuses = [
                status
                for status in target.status_effects
                if status.native_granted_tags is None
                or not any(
                    artifacts.tag_matches(status.native_granted_tags, tag)
                    for tag in tags
                )
            ]
            probe = object.__new__(type(target))
            probe.__dict__ = dict(target.__dict__)
            probe.status_effects = statuses
            probe._cached_key = None
            probe._cached_stats = None
            probe.derived_stats()
        elif command.kind == "remove_modifier":
            if type(payload["handle"]) not in (str, int):
                raise ValueError("artifact removal requires exact opaque token")
        else:
            raise artifacts.UnknownArtifactContext(
                "artifact primitive is unsupported: " + command.kind
            )

    @staticmethod
    def _forced_destination(payload):
        from collections.abc import Mapping

        from engine.hexgrid import Hex

        if (
            set(payload) != {"destination"}
            or not isinstance(payload["destination"], Mapping)
            or set(payload["destination"]) != {"q", "r"}
            or any(type(value) is not int for value in payload["destination"].values())
        ):
            raise ValueError("forced coordinate requires strict axial destination")
        return Hex(payload["destination"]["q"], payload["destination"]["r"])

    @staticmethod
    def _execute_spec(command):
        from engine.native_damage import NativeDamageSpec

        app = command.payload["application"]
        condition = app["DamageCritCondition"]["TagName"]
        return NativeDamageSpec(
            app["DamageSource"]["TagName"],
            app["DamageType"]["TagName"],
            frozenset(app["DamageTags"]),
            None if condition == "None" else condition,
            causal_parent_application_id=getattr(
                command.authority_event, "application_id", None
            ),
            source_item_instance_uid=command.item_instance_uid,
        )

    def _install(self, command, unit, status):
        before = unit.derived_stats()
        self._preview_status(unit, status)
        self.sim.apply_status(
            unit,
            status,
            source=command.holder_original_object,
            granted_tags=command.payload.get(
                "effect_granted_tags", status.native_granted_tags
            ),
            effect_asset_tags=command.payload.get("effect_asset_tags"),
            application_id=getattr(command.authority_event, "application_id", None),
            source_item_instance_uid=command.item_instance_uid,
        )
        if not any(actual is status for actual in unit.status_effects):
            return None
        self._handles[command.command_uid] = _StatusHandle(
            unit, unit._combat_generation, status, command.item_instance_uid
        )
        removal = self._requirements(
            command.payload.get("removal_requirements"), "removal"
        )
        if any(removal.values()):
            self._removal_requirements[command.command_uid] = removal
        if command.payload.get("application_immunity_queries"):
            from engine.native_immunity import parse_application_immunity_queries

            self._immunity_handles[command.command_uid] = (
                parse_application_immunity_queries(
                    command.payload["application_immunity_queries"]
                )
            )
        self._health_commit(unit, before)
        self.refresh_relationships(unit)
        return command.command_uid if command.command_uid in self._handles else None

    def execute(self, command):
        holder, target = self._admit_command(command)
        self.preflight_command(command)
        payload = command.payload
        if target is None:
            raise ValueError("artifact primitive requires an actual target")
        if command.kind == "projectile":
            return self.projectiles.launch(command)
        self._executed.add(command.command_uid)
        if command.kind == "modifier":
            if payload["attribute_owner"] == "TFTItemAttributes":
                modifier = self._modifier(command)
                before = holder.derived_stats()
                self.item_modifiers.append(command)
                if payload["duration_policy"] == "EGameplayEffectDurationType::Instant":
                    bases = self._item_bases[command.item_instance_uid]
                    bases[payload["attribute"]] = reduce_modifiers(
                        bases[payload["attribute"]], (modifier,)
                    )
                    self._health_commit(holder, before)
                    return None
                duration = self._duration(payload)
                self._item_handles[command.command_uid] = _ItemModifierHandle(
                    command.item_instance_uid,
                    modifier,
                    None if duration is None else self.sim.t + duration,
                )
                self._health_commit(holder, before)
                return command.command_uid
            status = StatusEffect(
                command.command_uid,
                self._duration(payload),
                native_modifiers=(self._modifier(command),),
                native_item_instance_uid=command.item_instance_uid,
            )
            result = self._install(command, target, status)
        elif command.kind == "remove_modifier":
            token = payload["handle"]
            item_handle = self._item_handles.get(token)
            if item_handle is not None:
                if item_handle.instance_uid != command.item_instance_uid:
                    return False
                before = holder.derived_stats()
                self._item_handles.pop(token)
                self._health_commit(holder, before)
                return True
            handle = self._handles.get(token)
            if (
                handle is None
                or handle.item_instance_uid != command.item_instance_uid
                or handle.unit is not target
                or handle.generation != target._combat_generation
            ):
                result = False
            else:
                before = target.derived_stats()
                present = any(
                    actual is handle.status for actual in target.status_effects
                )
                if present:
                    target.status_effects[:] = [
                        actual
                        for actual in target.status_effects
                        if actual is not handle.status
                    ]
                    target._invalidate()
                    self._health_commit(target, before)
                self._handles.pop(token, None)
                result = present
        elif command.kind == "remove_granted_tags":
            before = target.derived_stats()
            removed = [
                status
                for status in target.status_effects
                if status.native_granted_tags is not None
                and any(
                    artifacts.tag_matches(status.native_granted_tags, tag)
                    for tag in payload["tags"]
                )
            ]
            if removed:
                identities = {id(status) for status in removed}
                target.status_effects[:] = [
                    status
                    for status in target.status_effects
                    if id(status) not in identities
                ]
                target._invalidate()
                self._health_commit(target, before)
                for token, handle in tuple(self._handles.items()):
                    if handle.unit is target and id(handle.status) in identities:
                        self._handles.pop(token)
            result = len(removed)
        elif command.kind == "status":
            if not self._ongoing_satisfied(target, payload.get("ongoing_requirements")):
                return None
            self._requirements(payload.get("removal_requirements"), "removal")
            for key in ("immunity_query",):
                if payload.get(key):
                    raise artifacts.UnknownArtifactContext(
                        "artifact status relationship protocol is unsupported: " + key
                    )
            self._validate_blocked_actions(payload)
            tags = frozenset(payload["granted_tags"])
            requirements = self._requirements(
                payload.get("application_requirements"), "application"
            )
            if not self._requirements_match(target, requirements):
                return None
            status = StatusEffect(
                command.command_uid,
                self._duration(payload),
                stun=artifacts.tag_matches(tags, "Debuff.Stun"),
                cc_immune=artifacts.tag_matches(tags, "Buff.CCImmune"),
                untargetable=self._targetability(payload),
                native_granted_tags=tags,
                native_blocked_ability_tags=frozenset(payload["blocked_ability_tags"]),
                native_item_instance_uid=command.item_instance_uid,
            )
            result = self._install(command, target, status)
            if result is not None:
                if payload["blocked_ability_tags"]:
                    qualification = (
                        "native_ability_tag_cancellation"
                        if status.stun
                        else "native_ability_tag_blocking"
                    )
                    self._protocol_qualifications.add(qualification)
                if payload.get("cancel_ability_components"):
                    self._protocol_qualifications.add("native_ability_tag_cancellation")
        elif command.kind == "damage":
            from engine.combat import DamageType
            from engine.native_damage import NativeDamageSpec

            app = payload["application"]
            damage_type = app["DamageType"]["TagName"]
            condition = app["DamageCritCondition"]["TagName"]
            spec = NativeDamageSpec(
                app["DamageSource"]["TagName"],
                damage_type,
                frozenset(app["DamageTags"]),
                None if condition == "None" else condition,
                causal_parent_application_id=getattr(
                    command.authority_event, "application_id", None
                ),
                source_item_instance_uid=command.item_instance_uid,
            )
            kind = {
                "Damage.Type.Physical": DamageType.PHYSICAL,
                "Damage.Type.Magic": DamageType.MAGIC,
                "Damage.Type.True": DamageType.TRUE,
            }.get(damage_type)
            if kind is None:
                raise artifacts.UnknownArtifactContext(
                    "artifact damage type is unsupported"
                )
            result = self.sim.deal_damage(
                holder,
                target,
                0,
                kind,
                trigger_effects=False,
                native_spec=spec,
                native_amount_resolver=command.amount_resolver,
                allow_omnivamp=not artifacts.tag_matches(
                    app["DamageTags"], "Damage.Specifiers.DoNotApplyOmnivamp"
                ),
            )
        elif command.kind == "add_loose_tags":
            self._loose_tags[command.command_uid] = (
                target,
                target._combat_generation,
                command.item_instance_uid,
                frozenset(payload["tags"]),
            )
            result = command.command_uid
        elif command.kind == "forced_coordinate":
            from engine.native_coordinates import force_coordinate

            result = force_coordinate(
                self.sim,
                target,
                self._forced_destination(payload),
                source_label=command.command_uid,
            )
        elif command.kind == "execute":
            from engine.native_execute import execute

            result = execute(
                self.sim,
                holder,
                target,
                native_spec=self._execute_spec(command),
                apply_damage=payload["apply_damage"],
            )
        elif command.kind == "shield":
            from engine.native_shields import NativeShieldSpec

            app = payload["application"]
            result = self.sim.apply_shield(
                target,
                0,
                duration=self._duration(payload),
                source_label=command.command_uid,
                source=holder,
                native_spec=NativeShieldSpec(
                    app["ShieldSource"]["TagName"],
                    source_item_instance_uid=command.item_instance_uid,
                ),
                native_amount_resolver=command.amount_resolver,
            )
        elif command.kind in ("spawn_loot", "spawn_gold_coins"):
            from engine.native_artifact_loot import prepare_request

            request = prepare_request(
                self.sim.data,
                command,
                self._instance_view(command.item_instance_uid),
                position=holder.position,
            )
            if request is not None:
                self._world_requests.append(request)
            result = request
        elif command.kind == "heal":
            result = self.sim.heal(
                target, payload["amount"], source_label=command.command_uid
            )
        elif command.kind == "mana":
            result = self.sim.grant_mana(
                target, payload["amount"], reason=command.command_uid
            )
        else:
            raise artifacts.UnknownArtifactContext(
                "artifact primitive is unsupported: " + command.kind
            )
        self._executed.add(command.command_uid)
        if command.kind in ("add_loose_tags", "remove_granted_tags", "remove_modifier"):
            self.refresh_relationships(target)
        return result

    def world_requests(self):
        """Observed immutable requests; only actual Match settlement may publish."""
        return tuple(self._world_requests)

    def query(self, rule, source_uid, *, origin_uid=None, params=None):
        if rule == "IsActorInCombat" and self._closed:
            return False
        if (
            type(source_uid) is not int
            or source_uid < 0
            or (
                origin_uid is not None
                and (type(origin_uid) is not int or origin_uid < 0)
            )
        ):
            raise ValueError("artifact query requires strict actual actor identities")
        if self._original(source_uid) is None or (
            origin_uid is not None and self._original(origin_uid) is None
        ):
            if rule == "ActorHasItemWithItemData":
                raise artifacts.UnknownArtifactContext(
                    "artifact equipment actor is no longer original"
                )
            return ()
        params = {} if params is None else params
        from collections.abc import Mapping

        if not isinstance(params, Mapping):
            raise ValueError("artifact query requires explicit parameter mapping")
        source = self._original(source_uid)
        if rule == "IsActorInCombat":
            if params:
                raise ValueError("artifact combat context query takes no parameters")
            context = source._native_artifact_combat_context
            phase = self.sim._native_combat_phase
            if phase is None:
                phase = context.phase if context is not None else None
            if phase is None or self.sim.data.native_ornn is None:
                raise artifacts.UnknownArtifactContext(
                    "artifact combat phase is unobserved"
                )
            return phase == self.sim.data.native_ornn.forge_program["combat_phase"]
        if rule == "ActorHasItemWithItemData":
            if set(params) != {"ItemData"} or type(params["ItemData"]) is not str:
                raise ValueError(
                    "artifact equipment query requires exact source ItemData"
                )
            rules = self.sim.data.native_armories
            if rules is None:
                raise artifacts.UnknownArtifactContext(
                    "artifact equipment source context unavailable"
                )
            rows = rules.raw["inventory_item_policies"]
            package = params["ItemData"]
            if package not in {row["native_package"] for row in rows.values()}:
                raise artifacts.UnknownArtifactContext(
                    "artifact equipment source ItemData is unknown"
                )
            actual = []
            for item in source.items:
                row = rows.get(item.id)
                if row is None:
                    raise artifacts.UnknownArtifactContext(
                        "artifact actual equipment source identity unknown"
                    )
                actual.append(row["native_package"])
            return package in actual
        if rule == "current_auto_attack_target":
            if params:
                raise ValueError("artifact current target query takes no parameters")
            target = self.sim.current_attack_target(source)
            return (
                ()
                if target is None or self._original(target.uid) is not target
                else (target.uid,)
            )
        geometric = (
            "all_enemies",
            "all_allies",
            "enemies_by_distance",
            "/Set_Shared/TargetRule/TR_Add/TR_Add_EnemiesWithinHexRange",
        )
        if rule in geometric:
            from engine.hexgrid import Hex, axial_to_offset, distance

            units = [
                unit
                for unit in self.sim.units
                if (
                    (unit.team != source.team)
                    if rule != "all_allies"
                    else (
                        unit is not source
                        and self.bindings.get(unit.uid) is not None
                        and self.bindings[unit.uid].army_uid
                        == self.bindings[source_uid].army_uid
                    )
                )
                and unit.alive
                and unit.current_hp > 0
                and self._original(unit.uid) is unit
            ]
            if rule in ("all_enemies", "all_allies"):
                if params:
                    raise ValueError("artifact all-enemy query takes no parameters")
                return tuple(unit.uid for unit in units)
            origin = self._original(origin_uid) if origin_uid is not None else source
            location = origin.position
            if rule == "enemies_by_distance":
                if (
                    set(params) - {"farthest_first", "location_override"}
                    or type(params.get("farthest_first")) is not bool
                ):
                    raise ValueError(
                        "artifact distance query requires explicit direction"
                    )
                location = params.get("location_override", location)
                if type(location) is not Hex or location not in self.sim.board:
                    raise ValueError(
                        "artifact distance query location is unrepresentable"
                    )
                direction = -1 if params["farthest_first"] else 1
                return tuple(
                    unit.uid
                    for unit in sorted(
                        units,
                        key=lambda unit: (
                            direction * distance(location, unit.position),
                            *axial_to_offset(unit.position),
                            unit.uid,
                        ),
                    )
                )
            if set(params) != {"HexRange"}:
                raise ValueError("artifact range query requires explicit HexRange")
            radius = params["HexRange"]
            if (
                type(radius) not in (int, float)
                or not math.isfinite(radius)
                or radius < 0
            ):
                raise ValueError(
                    "artifact range query requires finite nonnegative range"
                )
            return tuple(
                unit.uid
                for unit in units
                if distance(location, unit.position) <= radius
            )
        handler = self.query_handlers.get(rule)
        if handler is None:
            raise artifacts.UnknownArtifactContext(
                "artifact target query protocol is unavailable: " + rule
            )
        result = tuple(handler(self, source_uid, origin_uid, params))
        if any(type(uid) is not int or self._original(uid) is None for uid in result):
            raise ValueError("artifact target query returned nonoriginal actor")
        return result

    def schedule_at(self, time, callback):
        if (
            self._closed
            or type(time) not in (int, float)
            or not math.isfinite(time)
            or time < self.sim.t
            or not callable(callback)
        ):
            raise ValueError("artifact schedule requires finite current/future time")
        self._schedule_sequence += 1
        token = self._schedule_sequence
        self._scheduled[token] = callback

        def guarded():
            pending = self._scheduled.pop(token, None)
            if not self._closed and pending is callback:
                callback()

        self.sim.schedule_effect(time - self.sim.t, guarded)
        return token

    def cancel(self, token):
        return self._scheduled.pop(token, None) is not None

    def random(self):
        return self.sim.rng.random()

    def randint(self, low, high):
        return self.sim.rng.randint(low, high)

    def advance(self):
        self.refresh_relationships()
        expired = {
            token: handle
            for token, handle in self._item_handles.items()
            if handle.deadline is not None and handle.deadline <= self.sim.t
        }
        if not expired or self._closed:
            return
        affected = {}
        for handle in expired.values():
            actor = self.runtime.holders[handle.instance_uid]
            unit = self._original(actor.combat_uid)
            if unit is not None and unit.alive and unit.uid not in affected:
                affected[unit.uid] = (unit, unit.derived_stats())
        for token in expired:
            self._item_handles.pop(token)
        for unit, before in affected.values():
            self._health_commit(unit, before)

    def close(self):
        if self._closed:
            return
        if self._projectiles is not None:
            self._projectiles.close()
        if self.runtime is not None:
            self.runtime.close()
        self._scheduled.clear()
        previous = self.sim._disposing_native_levels
        self.sim._disposing_native_levels = True
        error = None
        try:
            for unit_uid, binding in self.bindings.items():
                unit = self._original(unit_uid)
                if unit is None:
                    # Release only our exact callback; a new generation's
                    # replacement provider and actor state retain ownership.
                    original = binding.original
                    if (
                        original.native_artifact_item_attribute_provider
                        is self._item_providers.get(unit_uid)
                    ):
                        original.native_artifact_item_attribute_provider = None
                    continue
                owned = {
                    id(handle.status)
                    for handle in self._handles.values()
                    if handle.unit is unit and handle.generation == binding.generation
                }
                item_tokens = {
                    token
                    for token, handle in self._item_handles.items()
                    if (
                        self.runtime.views[handle.instance_uid].instance.holder_uid
                        == binding.owned_uid
                        and self.runtime.views[
                            handle.instance_uid
                        ].instance.owner_army_uid
                        == binding.army_uid
                    )
                }
                before = None
                try:
                    if (owned or item_tokens) and unit.alive:
                        before = unit.derived_stats()
                except Exception as failure:
                    if error is None:
                        error = failure
                try:
                    if owned:
                        unit.status_effects[:] = [
                            status
                            for status in unit.status_effects
                            if id(status) not in owned
                        ]
                    for token in item_tokens:
                        self._item_handles.pop(token)
                    if owned or item_tokens:
                        unit._invalidate()
                    if before is not None:
                        self._health_commit(unit, before)
                except Exception as failure:
                    if error is None:
                        error = failure
                finally:
                    if (
                        unit.native_artifact_item_attribute_provider
                        is self._item_providers.get(unit_uid)
                    ):
                        unit.native_artifact_item_attribute_provider = None
            if error is not None:
                raise error
        finally:
            self._handles.clear()
            self._item_handles.clear()
            self._immunity_handles.clear()
            self._loose_tags.clear()
            self._removal_requirements.clear()
            for uid, observer in self._status_observers.items():
                original = self.bindings[uid].original
                if original.native_status_change_observer is observer:
                    original.native_status_change_observer = None
            self._status_observers.clear()
            self.sim._disposing_native_levels = previous
            self._closed = True
