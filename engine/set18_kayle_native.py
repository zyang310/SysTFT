"""Source-gated Kayle principal; persistent activation and projected projectiles.

Physics, targetability, attack-session and death lifetime conventions are
declared in batch70. Source-owned stars remain unchanged. Registration is root
integration's responsibility; the released54 module remains separate.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from engine.native_damage import NativeDamageSpec, tag_matches
from engine.native_levels import native_level
from engine.offgrid_companions import hex_point
from engine.stats import StatBonuses
from engine.unit import StatusEffect

NAMESPACE_FIELDS = frozenset((
    "Version", "DataID", "OrdinaryDamageByLevel", "PassiveMagicDamageByLevel", "WaveMagicDamageByLevel",
    "ShredPercentByLevel", "ShredDurationByLevel", "LargeWavePeriodByLevel", "ShredMinimumLevel",
    "WaveMinimumLevel", "LargeWaveLevel", "RangeMinimumLevel", "RangeBonus", "Projectiles",
    "WaveEndpointBehindTarget", "WaveLifeSpan", "DamageApplications", "LiveOrdinaryDamageAttribute",
    "LaunchSetByCallerAssignedButNotConsumedBySelectedGE", "PhysicalCritCondition", "MagicCritCondition",
    "PassiveFilterSource", "PassiveFilterTag", "NativeInstancingPolicy", "NativeInstancingPolicyValue",
    "PrimaryPassedCritTag", "ActualCritResultTag", "CritMultiplierAttribute", "CritMultiplierReadPoint",
    "PrimarySpecReadPoint", "CritRollReadPoint", "NativeDefaultBoardSlotSize", "SourceContractFingerprint"))


def _number(value, *, positive=False):
    if type(value) not in (int, float):
        raise ValueError("Kayle native quantity must be a real number")
    try:
        number = float(value)
    except (OverflowError, ValueError) as error:
        raise ValueError("Kayle native quantity must be finite") from error
    if not math.isfinite(number) or number < 0 or (positive and number <= 0):
        raise ValueError("Kayle native quantity outside finite nonnegative domain")
    return number


def _integer(value, low=1, high=None):
    value = _number(value)
    if not value.is_integer() or value < low or (high is not None and value > high):
        raise ValueError("Kayle native count outside integral domain")
    return int(value)


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key:_freeze(part) for key,part in value.items()})
    if isinstance(value, (tuple,list)):
        return tuple(_freeze(part) for part in value)
    return value


def parse_parameters(params):
    """Validate typed data, supported readpoints and descriptor bindings before mutation."""
    if not isinstance(params, Mapping):
        raise ValueError("Kayle native parameters must be a mapping")
    if "KayleNative" not in params:
        return None
    try:
        n = params["KayleNative"]
        descriptor = params["NativeFourthPrincipal"]
        if not isinstance(n, Mapping) or not isinstance(descriptor, Mapping):
            raise ValueError("Kayle native namespace/descriptor must be mappings")
        if set(n) != NAMESPACE_FIELDS:
            raise ValueError("Kayle native namespace fields differ")
        if type(n["Version"]) is not int or n["Version"] != 1:
            raise ValueError("Kayle native version differs")
        if type(n["DataID"]) is not str or not n["DataID"] or n["DataID"].strip() != n["DataID"]:
            raise ValueError("Kayle native actor identity invalid")
        fingerprint = n["SourceContractFingerprint"]
        if (type(fingerprint) is not str or len(fingerprint) != 64
                or any(value not in "0123456789abcdef" for value in fingerprint)
                or type(descriptor.get("Version")) is not int
                or descriptor != {"Version":1,"DataID":n["DataID"],
                                   "SourceContractFingerprint":fingerprint}):
            raise ValueError("Kayle source fingerprint/descriptor differs")
        for key in ("OrdinaryDamageByLevel", "PassiveMagicDamageByLevel", "WaveMagicDamageByLevel",
                    "ShredPercentByLevel", "ShredDurationByLevel", "LargeWavePeriodByLevel"):
            vector = n[key]
            if not isinstance(vector, (tuple,list)) or len(vector) != 4:
                raise ValueError("Kayle native vector requires four levels")
            for value in vector:
                _number(value, positive=key in ("ShredDurationByLevel", "LargeWavePeriodByLevel"))
                if key == "LargeWavePeriodByLevel":
                    _integer(value)
                if key == "ShredPercentByLevel" and value > 100:
                    raise ValueError("Kayle shred percent exceeds complete percent")
        for key in ("ShredMinimumLevel", "WaveMinimumLevel", "LargeWaveLevel", "RangeMinimumLevel"):
            _integer(n[key], 1, 4)
        _integer(n["RangeBonus"])
        for key in ("NativeDefaultBoardSlotSize", "WaveEndpointBehindTarget", "WaveLifeSpan"):
            _number(n[key], positive=True)
        if set(n["Projectiles"]) != {"Ordinary", "Wave", "LargeWave"}:
            raise ValueError("Kayle native projectile set differs")
        for mode, projectile in n["Projectiles"].items():
            _number(projectile["MoveSpeed"], positive=True)
            if projectile["Linger"] is not None:
                _number(projectile["Linger"])
            shape = projectile["CollisionShape"]
            if mode == "Ordinary":
                if projectile["ResolvedNativeCollisionShape"] != "Sphere":
                    raise ValueError("Kayle ordinary shape differs")
                _number(shape["SphereRadius"], positive=True)
            else:
                if projectile["ResolvedNativeCollisionShape"] != "Box":
                    raise ValueError("Kayle wave shape differs")
                if set(shape["BoxExtent"]) != {"X", "Y", "Z"}:
                    raise ValueError("Kayle wave extent incomplete")
                for value in shape["BoxExtent"].values():
                    _number(value, positive=True)
        for mode, attribute in (("Ordinary","BasicAttackDamage"), ("Passive","MagicDamageCalc1"),
                                ("WaveCollateral","MagicDamageCalc2")):
            applications = n["DamageApplications"][mode]
            if len(applications) != 1:
                raise ValueError("Kayle native damage application count differs")
            app = applications[0]
            if len(app["DamageCalculation"]) != 1:
                raise ValueError("Kayle supports one live attribute calculation")
            part = app["DamageCalculation"][0]
            magnitude = part["Value"]["AttributeBasedMagnitude"]
            capture = magnitude["BackingAttribute"]
            if (capture["AttributeToCapture"]["AttributeName"] != attribute
                    or capture["AttributeSource"] != "EGameplayEffectAttributeCaptureSource::Source"
                    or capture["bSnapshot"] is not False
                    or part["Value"]["MagnitudeCalculationType"] != "EGameplayEffectMagnitudeCalculation::AttributeBased"
                    or part["Operation"] != "EGameplayModOp::Additive"
                    or magnitude["AttributeCalculationType"] != "EAttributeBasedFloatCalculationType::AttributeMagnitude"
                    or magnitude["AttributeCurve"]["CurveTable"] is not None
                    or magnitude["SourceTagFilter"] or magnitude["TargetTagFilter"]):
                raise ValueError("Kayle native live calculation binding differs")
            for key in ("Coefficient", "PreMultiplyAdditiveValue", "PostMultiplyAdditiveValue"):
                _number(magnitude[key]["Value"])
                if magnitude[key]["Curve"]["CurveTable"] is not None:
                    raise ValueError("Kayle scalar magnitude curves are unsupported")
            NativeDamageSpec(app["DamageSource"]["TagName"], app["DamageType"]["TagName"],
                             frozenset(app["DamageTags"]), app["DamageCritCondition"]["TagName"])
            if app["DamageCritCondition"]["TagName"] not in {
                    "Damage.CritCondition.Always", "Damage.CritCondition.RollAlways",
                    "Damage.CritCondition.RollIfCanSpellCrit", "Damage.CritCondition.PassInCritResult",
                    "Damage.CritCondition.Never"}:
                raise ValueError("Kayle native crit operation unsupported")
            _damage_type(n,mode)
        if (n["LiveOrdinaryDamageAttribute"] != "BasicAttackDamage"
                or n["NativeInstancingPolicy"] != "InstancedPerExecution"
                or type(n["NativeInstancingPolicyValue"]) is not int
                or n["NativeInstancingPolicyValue"] != 2
                or n["CritMultiplierAttribute"] != "CritDamage"
                or n["ActualCritResultTag"] != "Damage.Result.WasCrit"
                or n["CritMultiplierReadPoint"] != "SourceCurrentAtNativeCritMultiplierStep"
                or n["PrimarySpecReadPoint"] != "LatestPersistentActivationDamageSpecAtOverlap"
                or n["CritRollReadPoint"] != "InitialAttackActivationThenAfterEachEmittedLaunch"):
            raise ValueError("Kayle native supported readpoint/operator differs")
        ordinary_condition = n["DamageApplications"]["Ordinary"][0]["DamageCritCondition"]["TagName"]
        if (n["PhysicalCritCondition"] != ordinary_condition or n["PrimaryPassedCritTag"] != ordinary_condition
                or any(n["DamageApplications"][mode][0]["DamageCritCondition"]["TagName"] != n["MagicCritCondition"]
                       for mode in ("Passive","WaveCollateral"))):
            raise ValueError("Kayle native crit descriptor binding differs")
        for key,prefix in (("PassiveFilterSource","Damage.Source."),
                           ("PassiveFilterTag","Damage.Specifiers."),
                           ("PrimaryPassedCritTag","Damage.CritCondition.")):
            if type(n[key]) is not str or not n[key].startswith(prefix):
                raise ValueError("Kayle native tag filter invalid")
        return _freeze(n)
    except (KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError("Kayle complete native source parameters required") from error


def supports_fourth(unit):
    """Pure source-data check; root additionally binds actual registered hooks."""
    ability = unit.champion.ability
    if ability is None:
        return False
    try:
        n = parse_parameters(ability.params)
    except ValueError:
        return False
    profile = unit.champion.native_level_profile
    return (n is not None and n["DataID"] == unit.champion.id and profile is not None
            and tuple(profile.ordinary_damage_by_level) == tuple(n["OrdinaryDamageByLevel"]))


def _params(source):
    ability = source.champion.ability
    return ability.params if ability is not None else {}


def _current(sim, source, generation, death_serial):
    prepared = sim._prepared_unit_generations.get(source.uid)
    return (prepared is not None and prepared[0] is source and prepared[1] == generation
            and source._combat_generation == generation and sim.by_uid.get(source.uid) is source
            and any(body is source for body in sim.units) and source.team in (0,1)
            and any(body is source for body in sim.teams[source.team])
            and source.alive and source.current_hp > 0 and source.position in sim.board
            and sim._death_serials.get(source.uid, 0) == death_serial)


def _target(sim, source, target, generation=None, death_serial=None):
    prepared = sim._prepared_unit_generations.get(target.uid) if target is not None else None
    return (target is not None and prepared is not None and prepared[0] is target
            and prepared[1] == target._combat_generation
            and any(body is target for body in sim.units)
            and target.team in (0,1) and any(body is target for body in sim.teams[target.team])
            and target.team != source.team and target.alive and target.current_hp > 0
            and not target.is_untargetable and target.position in sim.board
            and sim.by_uid.get(target.uid) is target
            and (generation is None or target._combat_generation == generation)
            and (death_serial is None or sim._death_serials.get(target.uid,0) == death_serial))


def _remove_status(source, status):
    if status is not None:
        source.status_effects = [current for current in source.status_effects if current is not status]
        source._invalidate()


def _spec(n, mode, *, spec_tags=(), parent=None):
    app = n["DamageApplications"][mode][0]
    return NativeDamageSpec(app["DamageSource"]["TagName"], app["DamageType"]["TagName"],
                            frozenset(app["DamageTags"]), app["DamageCritCondition"]["TagName"],
                            frozenset(spec_tags), parent)


def _damage_type(n, mode):
    from engine.combat import DamageType
    tag = n["DamageApplications"][mode][0]["DamageType"]["TagName"]
    return DamageType(tag.rsplit(".",1)[-1].lower())


def _magnitude(n, mode, attribute_value):
    m = n["DamageApplications"][mode][0]["DamageCalculation"][0]["Value"]["AttributeBasedMagnitude"]
    return ((attribute_value + m["PreMultiplyAdditiveValue"]["Value"])
            * m["Coefficient"]["Value"] + m["PostMultiplyAdditiveValue"]["Value"])


@dataclass(eq=False)
class _Projectile:
    witness: object
    target: object
    target_generation: int
    target_death_serial: int
    data: Mapping
    wave: bool
    origin: tuple[float,float]
    point: tuple[float,float]
    endpoint: tuple[float,float]
    direction: tuple[float,float]
    length: float
    created: float
    along: float = 0
    seen: set = field(default_factory=set)


class KayleController:
    def __init__(self, manager, source, params):
        self.manager, self.sim, self.source, self.n = manager, manager.sim, source, params
        self.generation = source._combat_generation
        self.death_serial = self.sim._death_serials.get(source.uid,0)
        self.closed = False
        self.latest_target = None
        self.latest_level = native_level(source)
        self.latest_spec = None
        self.counter = 0
        self.session = None
        self.next_crit = None
        self.projectiles = []
        self.seen_applications = set()
        self.range_status = None
        self.level_callback = self._level_changed
        self.sim.native_levels.subscribe(source, self.level_callback)
        self._update_range()

    def valid(self):
        return not self.closed and _current(self.sim,self.source,self.generation,self.death_serial)

    def point(self, position):
        return hex_point(self.sim.board, position, self.n["NativeDefaultBoardSlotSize"])

    def _roll(self):
        return self.sim.rng.random() < self.source.derived_stats().crit_chance

    def session_started(self, session):
        if self.valid():
            self.session = session
            self.next_crit = self._roll()

    def _level_changed(self, event):
        if event.unit is self.source and self.valid():
            self._update_range()

    def _update_range(self):
        desired = native_level(self.source) >= self.n["RangeMinimumLevel"]
        if desired and self.range_status is None:
            self.range_status = StatusEffect("native_kayle_range", provider_uid=self.source.uid,
                bonuses=StatBonuses({"attack_range":self.n["RangeBonus"]}))
            self.source.add_status(self.range_status)
        elif not desired:
            _remove_status(self.source, self.range_status)
            self.range_status = None

    def command(self, target):
        from engine.combat import AttackCommand, DamageType
        session = self.sim.current_attack_session(self.source)
        ready = self.valid() and _target(self.sim,self.source,target) and session is not None
        if ready and session is not self.session:
            # Normally the genuine session observer has already prepared this roll.
            self.session_started(session)
        if not ready:
            self.session = None
            self.next_crit = None
        return AttackCommand(self.source.derived_stats().attack_damage, DamageType.PHYSICAL,
                             "native_kayle", lambda witness:self.launch(witness,target),
                             ready=bool(ready), preview_is_crit=bool(self.next_crit) if ready else False)

    def launch(self, witness, target):
        if (not self.valid() or not _target(self.sim,self.source,target) or self.next_crit is None
                or not self.sim.command_launch_admitted(witness,target)):
            return
        from engine.combat import EventKind
        previous = (self.latest_target,self.latest_level,self.latest_spec,self.counter)
        self.latest_target = target
        self.latest_level = native_level(self.source)
        tags = (self.n["PrimaryPassedCritTag"],) if self.next_crit else ()
        self.latest_spec = _spec(self.n,"Ordinary",spec_tags=tags)
        self.counter += 1
        wave = self.latest_level >= self.n["WaveMinimumLevel"]
        large = (self.latest_level == self.n["LargeWaveLevel"]
                 and self.counter % _integer(self.n["LargeWavePeriodByLevel"][self.latest_level-1]) == 0)
        data = self.n["Projectiles"]["LargeWave" if large else "Wave" if wave else "Ordinary"]
        origin, toward = self.point(self.source.position), self.point(target.position)
        dx,dy = toward[0]-origin[0], toward[1]-origin[1]
        span = math.hypot(dx,dy)
        direction = (dx/span,dy/span) if span else (0.0,0.0)
        length = span + (self.n["WaveEndpointBehindTarget"] if wave else 0)
        endpoint = (origin[0]+direction[0]*length,origin[1]+direction[1]*length)
        job = _Projectile(witness,target,target._combat_generation,self.sim._death_serials.get(target.uid,0),
                          data,wave,origin,origin,endpoint,direction,length,self.sim.t)
        self.projectiles.append(job)
        self.sim.log.add(self.sim.t,self.sim.tick_index,EventKind.PROJECTILE_LAUNCH,self.source,target,
                         via="native_kayle",data_id=data["DataID"],wave=wave,large=large)
        # Native emits the current launch tags before rolling the NEXT attack.
        if not self.sim.emit_attack_launch(witness,target):
            if job in self.projectiles:
                self.projectiles.remove(job)
            if not self.closed:
                self.latest_target,self.latest_level,self.latest_spec,self.counter = previous
            return
        if self.valid() and self.sim.attack_session_active(self.session):
            self.next_crit = self._roll()
        else:
            self.session = self.next_crit = None

    def _shred(self, target, level):
        if level < self.n["ShredMinimumLevel"] or not _target(self.sim,self.source,target):
            return
        source = self.source
        target.status_effects = [s for s in target.status_effects
            if not (s.source == "native_kayle_shred" and s.provider_uid == source.uid)]
        target._invalidate()
        self.sim.apply_status(target, StatusEffect("native_kayle_shred", provider_uid=source.uid,
            remaining=self.n["ShredDurationByLevel"][level-1],
            shred_pct=self.n["ShredPercentByLevel"][level-1] / 100))

    def passive(self, event):
        if (not self.valid() or not self.sim.native_damage.is_active_event(event)
                or event.phase != "PreCalculation" or event.source is not self.source
                or not event.source_effects_allowed or not _target(self.sim,self.source,event.target)
                or not tag_matches((event.native_spec.source_tag,),self.n["PassiveFilterSource"])
                or not tag_matches(event.damage_specifier_tags,self.n["PassiveFilterTag"])
                or event.application_id in self.seen_applications):
            return
        self.seen_applications.add(event.application_id)
        self.sim.deal_damage(self.source,event.target,0,_damage_type(self.n,"Passive"),source_label="native_kayle_passive",
            native_spec=_spec(self.n,"Passive",parent=event.application_id),
            native_amount_resolver=lambda:_magnitude(self.n,"Passive",
                self.n["PassiveMagicDamageByLevel"][native_level(self.source)-1]
                * self.source.derived_stats().ability_power_multiplier))
        if self.valid():
            self._shred(event.target,native_level(self.source))

    def _hit(self, job, target):
        if not self.valid() or not _target(self.sim,self.source,target):
            return
        self._shred(target,self.latest_level)
        # The field is selected now; the native packet freezes its tags before callbacks.
        if not job.wave or target is self.latest_target:
            spec = self.latest_spec
            if spec is not None:
                self.sim.command_damage(job.witness,target,0,_damage_type(self.n,"Ordinary"),
                    source_label="native_kayle_primary",attack_applying=True,
                    damage_source_tag=spec.source_tag,native_spec=spec,
                    native_amount_resolver=lambda:_magnitude(self.n,"Ordinary",self.source.derived_stats().attack_damage))
        else:
            spec = _spec(self.n,"WaveCollateral")
            self.sim.command_damage(job.witness,target,0,_damage_type(self.n,"WaveCollateral"),
                source_label="native_kayle_wave",attack_applying=False,
                damage_source_tag=spec.source_tag,native_spec=spec,
                native_amount_resolver=lambda:_magnitude(self.n,"WaveCollateral",
                    self.n["WaveMagicDamageByLevel"][native_level(self.source)-1]
                    * self.source.derived_stats().ability_power_multiplier))

    def advance(self, dt):
        if not self.valid():
            self.close()
            return
        if self.session is not None and not self.sim.attack_session_active(self.session):
            self.session = self.next_crit = None
        for job in tuple(self.projectiles):
            if not self.valid():
                break
            keep = True
            if job.wave:
                if self.sim.t-job.created >= self.n["WaveLifeSpan"]:
                    keep = False
                else:
                    before = job.along
                    job.along = min(job.length,job.along+dt*job.data["MoveSpeed"])
                    half = job.data["CollisionShape"]["BoxExtent"]
                    cohort = []
                    for target in self.sim.targetable_enemies_of(self.source):
                        identity = (id(target),target._combat_generation)
                        if identity in job.seen or target.position not in self.sim.board:
                            continue
                        point = self.point(target.position)
                        dx,dy = point[0]-job.origin[0],point[1]-job.origin[1]
                        along = dx*job.direction[0]+dy*job.direction[1]
                        across = abs(dx*job.direction[1]-dy*job.direction[0])
                        if across <= half["Y"] and before-half["X"] <= along <= job.along+half["X"]:
                            cohort.append((max(before,along-half["X"]),target.uid,target,identity))
                    for _,_,target,identity in sorted(cohort):
                        if not self.valid():
                            break
                        job.seen.add(identity)
                        self._hit(job,target)
                    # Declared params-zero model: no asset-linger wait or arrival payload.
                    keep = job.along < job.length
            elif not _target(self.sim,self.source,job.target,job.target_generation,job.target_death_serial):
                keep = False
            else:
                destination = self.point(job.target.position)
                dx,dy = destination[0]-job.point[0],destination[1]-job.point[1]
                span = math.hypot(dx,dy)
                travel = min(span,dt*job.data["MoveSpeed"])
                if span:
                    job.point = (job.point[0]+dx/span*travel,job.point[1]+dy/span*travel)
                if span-travel <= job.data["CollisionShape"]["SphereRadius"]:
                    self._hit(job,job.target)
                    keep = False
            if not keep and job in self.projectiles:
                self.projectiles.remove(job)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.projectiles.clear()
        self.session = self.next_crit = self.latest_spec = None
        self.sim.native_levels.unsubscribe(self.source,self.level_callback)
        _remove_status(self.source,self.range_status)
        self.range_status = None


class _Manager:
    def __init__(self, sim):
        self.sim, self.controllers = sim, {}
        self.closed = False
        self.last_time = sim.t
        self.last_tick = sim.tick_index
        self.session_callback = self.session_started
        self.damage_callback = self.damage
        sim._attack_session_observers.append(self.session_callback)
        sim.native_damage.subscribe(self.damage_callback)

    def session_started(self, sim, source, target, session):
        controller = self.controllers.get(source.uid)
        if controller is not None and controller.source is source:
            controller.session_started(session)

    def damage(self, event):
        if event.source is not None:
            controller = self.controllers.get(event.source.uid)
            if controller is not None and controller.source is event.source:
                controller.passive(event)

    def advance(self):
        if self.closed or self.last_tick == self.sim.tick_index:
            return
        dt = self.sim.t-self.last_time
        self.last_tick,self.last_time = self.sim.tick_index,self.sim.t
        for controller in tuple(self.controllers.values()):
            controller.advance(dt)

    def close(self):
        if self.closed:
            return
        self.closed = True
        for controller in tuple(self.controllers.values()):
            controller.close()
        self.sim.native_damage.unsubscribe(self.damage_callback)
        self.sim._attack_session_observers[:] = [observer for observer in self.sim._attack_session_observers
                                                  if observer is not self.session_callback]


def combat_start(ctx):
    n = parse_parameters(ctx.params)
    if n is None:
        return None
    source,sim = ctx.source,ctx.sim
    if (sim.native_levels is None or not supports_fourth(source)
            or n["DataID"] != source.champion.id
            or not _current(sim,source,source._combat_generation,sim._death_serials.get(source.uid,0))):
        raise ValueError("Kayle native start requires actual admitted profile/source")
    manager = getattr(sim,"_native_kayle",None)
    if manager is None:
        manager = sim._native_kayle = _Manager(sim)
    if manager.closed:
        raise ValueError("Kayle native phase is closed")
    old = manager.controllers.get(source.uid)
    if old is not None and old.source is source and old.valid():
        return old
    if old is not None:
        old.close()
    controller = KayleController(manager,source,n)
    manager.controllers[source.uid] = controller
    return controller


def prepare_attack(ctx):
    if "KayleNative" not in ctx.params:
        return None
    parse_parameters(ctx.params)
    if not _current(ctx.sim,ctx.source,ctx.source._combat_generation,
                    ctx.sim._death_serials.get(ctx.source.uid,0)):
        from engine.combat import AttackCommand, DamageType
        return AttackCommand(0,DamageType.PHYSICAL,"native_kayle",lambda witness:None,ready=False)
    controller = combat_start(ctx)
    return controller.command(ctx.target)


def pre_calculation(event):
    manager = getattr(event.sim,"_native_kayle",None)
    if manager is not None:
        manager.damage(event)


def periodic(ctx):
    manager = getattr(ctx.sim,"_native_kayle",None)
    if ("KayleNative" in ctx.params and manager is not None and not manager.closed
            and _current(ctx.sim,ctx.source,ctx.source._combat_generation,
                         ctx.sim._death_serials.get(ctx.source.uid,0))):
        current = manager.controllers.get(ctx.source.uid)
        if current is None or not current.valid():
            combat_start(ctx)
    if manager is not None:
        manager.advance()


def unit_died(ctx):
    manager = getattr(ctx.sim,"_native_kayle",None)
    if manager is not None:
        controller = manager.controllers.get(ctx.source.uid)
        if controller is not None and controller.source is ctx.source:
            controller.close()


def close(sim):
    manager = getattr(sim,"_native_kayle",None)
    if manager is not None:
        manager.close()
