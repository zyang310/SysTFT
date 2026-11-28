"""Source-gated Teemo volleys and source-owned planar moving missiles (161.70)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import hypot, isfinite, sqrt

from engine.effects import consume_native_cast
from engine.native_fourth import COMBAT_LEVEL_MAX, level_value
from engine.schema import STAR_LEVELS
from engine.stats import BASE_ABILITY_POWER
from engine.unit import StatusEffect

ABILITY = 'ability_DA_18_Teemo'
NAMESPACE = 'TeemoNative'
_FIELDS = frozenset(('Version CombatLevels ThrowCount SmallVolleys ProjectilesPerSmallVolley Damage BigDamage '
 'DamageSourceTag DamageTypeTag DamageTags CritConditionTag LiveSourceAP NativeAbilityPowerIdentity EngineAPDivisor '
 'CastPhaseDuration SmallThrowOffsets BigThrowOffset UnlockOffset CastSpeed ThrowIgnoreTags NativeGridSlotSize '
 'StrongestModelKey SmallMissilePhaseDuration SmallMissiles BigMissileDataID BigMissilePhaseDuration '
 'BigMissileMoveSpeed SmallRetargetOnInvalid BigChronoRetargetOnInvalid SmallDamageOnArrivalOnly '
 'BigDamageOnArrivalOnly NumEnemiesHit Forage').split())
_FORAGE_FIELDS = frozenset(('Chance ColorWeights ColorOrder ThrowIndices MaxSelectedGreenPerGame StrongestTag RequirePvP '
 'GreenAtCapConvertsTo GreenCapCounterPhase ColorCounterPhase CopiesAvailable NativeDestinationByte NativeFallbackByte '
 'SlotIndex UseSourcePosition ReturnBehavior VacuumGreenOnly VacuumHealthBaseDamageOffset VacuumDelay '
 'VacuumEligibilitySample CollectionPhaseDuration Colors').split())


def _require(value, message):
    if not value:
        raise ValueError('Teemo native: ' + message)


def _number(value, *, positive=False):
    try:
        valid = type(value) in (int,float) and isfinite(value) and value >= 0 and (not positive or value > 0)
    except OverflowError:
        valid = False
    _require(valid, 'finite magnitude required')
    return float(value)


def validate_teemo_parameters(params, star_level):
    _require(isinstance(params, Mapping), 'parameter mapping required')
    if NAMESPACE not in params:
        _require(params.get('NativeOwnedCastLock') is not True, 'owned lock requires native namespace')
        return None
    # Combat level 4 is reachable only for an approved fourth principal (161.80);
    # CombatLevels stays the authored 1-3 table domain.
    _require(params.get('NativeOwnedCastLock') is True and type(star_level) is int and 1 <= star_level <= COMBAT_LEVEL_MAX, 'native integer combat levels1-4 required')
    n = params[NAMESPACE]
    _require(type(n) is dict and set(n) == _FIELDS and type(n['Version']) is int and n['Version'] == 1, 'exact native schema required')
    _require(type(n['CombatLevels']) is list and all(type(v) is int for v in n['CombatLevels'])
             and n['CombatLevels'] == list(range(1,STAR_LEVELS+1)), 'supported operational level domain required')
    for key in ('ThrowCount','ProjectilesPerSmallVolley','NumEnemiesHit'):
        _require(type(n[key]) is int and n[key] > 0, 'positive authored count required')
    _require(type(n['SmallVolleys']) is int and n['SmallVolleys'] >= 0
             and n['ThrowCount'] == n['SmallVolleys']+1, 'small volleys plus big throw topology differs')
    for key in ('Damage','BigDamage'):
        _require(type(n[key]) is list and len(n[key]) == len(n['CombatLevels']), 'authored level array required')
        for v in n[key]:
            _number(v)
    for key in ('NativeAbilityPowerIdentity','EngineAPDivisor','CastPhaseDuration','CastSpeed','NativeGridSlotSize',
                'SmallMissilePhaseDuration','BigMissilePhaseDuration','BigMissileMoveSpeed'):
        _number(n[key], positive=True)
    _require(n['EngineAPDivisor'] == BASE_ABILITY_POWER, 'generic engine AP representation bridge differs')
    _require(type(n['SmallThrowOffsets']) is list and len(n['SmallThrowOffsets']) == n['SmallVolleys'], 'one source clock per small volley required')
    offsets = [*n['SmallThrowOffsets'],n['BigThrowOffset'],n['UnlockOffset']]
    _require(all(_number(v) <= 1 for v in offsets) and offsets == sorted(offsets), 'ordered source phase clocks required')
    _require(n['DamageSourceTag'] == 'Damage.Source.Unit' and n['DamageTypeTag'] == 'Damage.Type.Magic'
             and n['DamageTags'] == ['Damage.Specifiers.AppliesOnSpell']
             and n['CritConditionTag'] == 'Damage.CritCondition.RollIfCanSpellCrit'
             and n['ThrowIgnoreTags'] == ['Damage.Status.Dead']
             and n['StrongestModelKey'] == ['star_level','champion.cost','negative_uid'], 'source packet/selection policy differs')
    for key in ('LiveSourceAP','SmallRetargetOnInvalid','BigChronoRetargetOnInvalid','SmallDamageOnArrivalOnly','BigDamageOnArrivalOnly'):
        _require(type(n[key]) is bool and n[key], 'source live arrival policy required')
    _require(type(n['SmallMissiles']) is list and n['SmallMissiles'], 'nonempty authored missile choices required')
    for v in n['SmallMissiles']:
        _require(type(v) is dict and set(v) == {'DataID','MoveSpeed','Height'} and type(v['DataID']) is str and v['DataID'], 'typed missile required')
        _number(v['MoveSpeed'],positive=True)
        _number(v['Height'])
    _require(len({v['DataID'] for v in n['SmallMissiles']}) == len(n['SmallMissiles']) and type(n['BigMissileDataID']) is str and n['BigMissileDataID'], 'distinct authored missiles required')
    f = n['Forage']
    _require(type(f) is dict and set(f) == _FORAGE_FIELDS, 'complete forage schema required')
    _require(type(f['Chance']) is list and len(f['Chance']) == len(n['CombatLevels']) and all(_number(v) <= 1 for v in f['Chance']), 'source forage chances required')
    _require(type(f['ColorWeights']) is list and len(f['ColorWeights']) == 3 and all(_number(v) <= 1 for v in f['ColorWeights'])
             and abs(sum(f['ColorWeights'])-1) < 1e-12 and f['ColorOrder'] == ['red','green','yellow']
             and type(f['ThrowIndices']) is list and all(type(v) is int for v in f['ThrowIndices'])
             and f['ThrowIndices'] == list(range(n['ThrowCount'])) and type(f['MaxSelectedGreenPerGame']) is int
             and f['MaxSelectedGreenPerGame'] >= 0, 'source color/cap policy differs')
    _require(f['StrongestTag'] == 'Strongest.OfSkin' and f['RequirePvP'] is True
             and f['GreenAtCapConvertsTo'] == 'red' and f['ReturnBehavior'] == 'Collect'
             and f['VacuumGreenOnly'] is True and f['UseSourcePosition'] is True, 'source ownership/pickup policy differs')
    for key in ('VacuumHealthBaseDamageOffset','VacuumDelay','CollectionPhaseDuration'):
        _number(f[key])
    _require(type(f['Colors']) is dict and set(f['Colors']) == {'red','green','yellow'}, 'all source payloads required')
    _require(f['GreenCapCounterPhase'] == 'successful_foraging_color_selection_before_grant'
             and f['ColorCounterPhase'] == 'after_grant_call_regardless_success'
             and f['VacuumEligibilitySample'] == 'immediately_after_grant_before_wait'
             and type(f['CopiesAvailable']) is int and f['CopiesAvailable'] == 1
             and type(f['NativeDestinationByte']) is int and f['NativeDestinationByte'] == 0
             and type(f['NativeFallbackByte']) is int and f['NativeFallbackByte'] == 1
             and type(f['SlotIndex']) is int and f['SlotIndex'] == -1, 'source grant/collection policy differs')
    fields = {
        'red': {'LootDataID','Payload','Effect','NativeLevel','NativeMissingSetByCallerFallback','EffectDuration',
                'Entitlements','Consume','OverrideTag','Priority'},
        'green': {'LootDataID','Payload','Effect','AttributeOwner','Attribute','Operation','Magnitude','CurrentHealthPolicy'},
        'yellow': {'LootDataID','Payload','Effect','AttributeOwner','Attribute','Operation','Magnitude'}}
    for color,v in f['Colors'].items():
        _require(type(v) is dict and set(v) == fields[color] and type(v['LootDataID']) is str and v['LootDataID']
                 and type(v['Payload']) is str and v['Payload'], 'complete source payload required')
    red,green,yellow = (f['Colors'][v] for v in ('red','green','yellow'))
    _require(red['Effect'] == 'GE_RerollCostMod' and type(red['NativeLevel']) is int and red['NativeLevel'] == 1
             and type(red['NativeMissingSetByCallerFallback']) is int and red['NativeMissingSetByCallerFallback'] == 0
             and red['EffectDuration'] == 'Infinite' and type(red['Entitlements']) is int and red['Entitlements'] == 1
             and red['Consume'] == 'one_uninhibited_level1_handle_on_actual_player_initiated_roll'
             and red['OverrideTag'] == 'Shop.RerollCostOverride' and red['Priority'] == 'ActiveIfLowest', 'native reroll policy differs')
    _require(green['Effect'] == 'GE_OneMaxHealth' and green['Attribute'] == 'HealthMax'
             and green['CurrentHealthPolicy'] == 'positive_max_delta_add_clamp_to_new_max'
             and yellow['Effect'] == 'GE_TwoXP' and yellow['Attribute'] == 'Exp', 'native Army effect differs')
    for v in (green,yellow):
        _require(v['AttributeOwner'] == 'TFTArmyAttributes' and v['Operation'] == 'Additive'
                 and type(v['Magnitude']) is int and v['Magnitude'] > 0, 'positive native Army magnitude required')
    return n


def native_profile(data):
    champion = data.champions.get('DA_18_Teemo')
    return validate_teemo_parameters(champion.ability.params,1) if champion is not None and champion.ability else None


def _present(sim, u, generation=None, serial=None):
    return (u is not None and sim.by_uid.get(u.uid) is u and u.team in (0,1) and any(v is u for v in sim.teams[u.team])
            and any(v is u for v in sim.units) and u.alive and u.current_hp > 0 and u.position in sim.board
            and (generation is None or u._combat_generation == generation)
            and (serial is None or sim._death_serials.get(u.uid,0) == serial))


def _enemy(sim, source, target):
    return _present(sim,target) and target.team == 1-source.team and not target.is_untargetable


def world(position, scale):
    return ((position.q + position.r/2)*scale, position.r*sqrt(3)/2*scale)


def _remove(source, lock):
    source.status_effects = [v for v in source.status_effects if v is not lock]
    source._invalidate()


@dataclass
class CastJob:
    source: object
    generation: int
    serial: int
    native: dict
    star: int
    lock: object
    cast_serial: int
    forage: object = None
    cancelled: bool = False
    unlocked: bool = False
    thrown: int = 0


@dataclass
class Missile:
    job: CastJob
    target: object
    x: float
    y: float
    speed: float
    big: bool
    data_id: str
    height: float
    launched_at: float
    last_at: float
    arrived: bool = False


class Runtime:
    def __init__(self, sim):
        self.sim = sim
        self.casts = []
        self.missiles = []
        self.economics_unavailable = 0
        self.closed = getattr(sim,'_native_teemo_closed',False) is True

    def valid(self, job):
        return not self.closed and not job.cancelled and _present(self.sim,job.source,job.generation,job.serial)

    def admit_cast(self, source):
        ability = source.champion.ability
        n = validate_teemo_parameters(ability.params,source.combat_level) if ability else None
        if n is None:
            return True
        coordinator = getattr(self.sim,'_teemo_coordinator',None)
        if coordinator is not None:
            coordinator.validate_source(self.sim,source)
        return (not self.closed and _present(self.sim,source) and not source.is_stunned and not any(
            v.source is source and self.valid(v) and not v.unlocked for v in self.casts))

    def cast(self, ctx):
        n = validate_teemo_parameters(ctx.params,ctx.star_level)
        if n is None:
            return False
        _require(ctx.sim is self.sim, 'actual simulation required')
        if not self.admit_cast(ctx.source) or not consume_native_cast(ctx):
            return False
        source = ctx.source
        duration = n['CastPhaseDuration']*n['UnlockOffset']/n['CastSpeed']
        lock = StatusEffect('teemo_native_cast',remaining=None,action_lock=True,mana_lock=True,provider_uid=source.uid)
        job = CastJob(source,source._combat_generation,self.sim._death_serials.get(source.uid,0),n,ctx.star_level,lock,len(self.casts)+1)
        self.casts.append(job)
        source.add_status(lock)
        coordinator = getattr(self.sim,'_teemo_coordinator',None)
        if coordinator is None:
            self.economics_unavailable += 1
        else:
            job.forage = coordinator.prepare_cast(self.sim,job)
        for offset in n['SmallThrowOffsets']:
            self.sim.schedule_effect(n['CastPhaseDuration']*offset/n['CastSpeed'],lambda j=job:self.throw(j,False))
        self.sim.schedule_effect(n['CastPhaseDuration']*n['BigThrowOffset']/n['CastSpeed'],lambda:self.throw(job,True))
        def unlock():
            job.unlocked = True
            _remove(source,lock)
        self.sim.schedule_effect(duration,unlock)
        return True

    def throw(self, job, big):
        if not self.valid(job):
            self.cancel(job)
            return
        n, source, sim = job.native, job.source, self.sim
        coordinator = getattr(sim,'_teemo_coordinator',None)
        index = job.thrown
        job.thrown += 1
        if coordinator is not None:
            coordinator.issue_throw(sim,job,index)
        if not self.valid(job):
            return
        if big:
            target = sim.current_attack_target(source)
            targets = [target] if _enemy(sim,source,target) else []
        else:
            sx,sy = world(source.position,n['NativeGridSlotSize'])
            choices = sorted((v for v in sim.enemies_of(source) if _enemy(sim,source,v)), key=lambda v:(
                abs(v.position.r-source.position.r),hypot(world(v.position,n['NativeGridSlotSize'])[0]-sx,
                world(v.position,n['NativeGridSlotSize'])[1]-sy),v.uid))[:n['NumEnemiesHit']]
            targets = [choices[i % len(choices)] for i in range(n['ProjectilesPerSmallVolley'])] if choices else []
        for target in targets:
            if big:
                data_id,speed,height = n['BigMissileDataID'],n['BigMissileMoveSpeed'],0
            else:
                definition = sim.rng.choice(n['SmallMissiles'])
                data_id,speed,height = definition['DataID'],definition['MoveSpeed'],definition['Height']
            x,y = world(source.position,n['NativeGridSlotSize'])
            self.missiles.append(Missile(job,target,x,y,speed,big,data_id,height,sim.t,sim.t))

    def cancel(self, job):
        job.cancelled = True
        _remove(job.source,job.lock)

    def close(self):
        self.sim._native_teemo_closed = True
        if self.closed:
            return False
        self.closed = True
        for job in self.casts:
            self.cancel(job)
        for missile in self.missiles:
            missile.arrived = True
        return True

    def on_death(self, unit):
        for job in self.casts:
            if job.source is unit:
                self.cancel(job)

    def tick(self, dt):
        _number(dt)
        if self.closed:
            return
        sim = self.sim
        for job in self.casts:
            if not self.valid(job):
                self.cancel(job)
        for missile in tuple(self.missiles):
            if missile.arrived:
                continue
            job = missile.job
            if not self.valid(job):
                missile.arrived = True
                continue
            source,n = job.source,job.native
            if not _enemy(sim,source,missile.target):
                if missile.big:
                    missile.target = sim.current_attack_target(source)
                else:
                    missile.target = min((v for v in sim.enemies_of(source) if _enemy(sim,source,v)),key=lambda v:(
                        hypot(world(v.position,n['NativeGridSlotSize'])[0]-missile.x,
                              world(v.position,n['NativeGridSlotSize'])[1]-missile.y),v.uid),default=None)
            if not _enemy(sim,source,missile.target):
                missile.arrived = True
                continue
            tx,ty = world(missile.target.position,n['NativeGridSlotSize'])
            length = hypot(tx-missile.x,ty-missile.y)
            elapsed = max(0,sim.t-missile.last_at)
            missile.last_at = sim.t
            travel = missile.speed*elapsed
            if length > travel:
                missile.x += (tx-missile.x)*travel/length
                missile.y += (ty-missile.y)*travel/length
                continue
            missile.arrived = True  # before reentrant proc/death callbacks
            from engine.combat import DamageType
            key = 'BigDamage' if missile.big else 'Damage'
            amount = level_value(self.sim,source,NAMESPACE,key,n[key],job.star)*source.derived_stats().ability_power/n['EngineAPDivisor']*n['NativeAbilityPowerIdentity']
            sim.deal_damage(source,missile.target,amount,DamageType.MAGIC,source_label='teemo_native_big' if missile.big else 'teemo_native_small',
                            trigger_effects=True,can_crit=True,damage_source_tag=n['DamageSourceTag'])


def runtime(sim):
    value = getattr(sim,'_teemo_runtime',None)
    if not isinstance(value,Runtime) or value.sim is not sim:
        value = Runtime(sim)
        sim._teemo_runtime = value
    return value


runtime_for = runtime


def cast(ctx):
    return runtime(ctx.sim).cast(ctx)


def admit_cast(sim, source):
    ability = source.champion.ability
    return True if ability is None or NAMESPACE not in ability.params else runtime(sim).admit_cast(source)


admit_teemo = admit_cast


def tick(sim, dt):
    value = getattr(sim,'_teemo_runtime',None)
    if value is not None:
        value.tick(dt)


def on_death(sim, unit):
    value = getattr(sim,'_teemo_runtime',None)
    if value is not None:
        value.on_death(unit)


def close(sim):
    sim._native_teemo_closed = True
    value = getattr(sim,'_teemo_runtime',None)
    return False if value is None else value.close()
