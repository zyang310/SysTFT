"""Pure optional native loot model and owned receipts (doc99 entry161.68).

Native selection mathematics and content identities are data. RNG sequence,
planning-entry pickup and inventory adapters are declared model projections.
The module never creates inventory, withdraws champion copies or reads files.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from types import MappingProxyType
from typing import Callable

STRATEGIES = frozenset({'Normal', 'All', 'Unique', 'Repeat'})
KINDS = frozenset({'table', 'orb', 'pick', 'champion', 'item', 'payload', 'anvil', 'unknown'})


def _require(condition, message):
    if not condition:
        raise ValueError('native loot: '+message)


def _integer(value, minimum=0):
    _require(type(value) is int and minimum <= value <= 2**31-1, 'invalid integer')
    return value


def _number(value, minimum=0):
    try:
        good = type(value) in (int, float) and math.isfinite(value) and value >= minimum
    except (OverflowError, ValueError):
        good = False
    _require(good, 'invalid finite number')
    return value


def _identity(value):
    _require(type(value) is str and bool(value) and value.strip()==value, 'invalid identity')
    return value


def _owner(value):
    _require((type(value) is int and value >= 0) or
             (type(value) is str and bool(value) and value.strip()==value), 'invalid owner')
    return value


def _path(value):
    _identity(value)
    _require(value.startswith('/') and '.' in value and not any(c.isspace() for c in value),
             'expected full native object path')
    return value


def _keys(raw, names):
    _require(type(raw) is dict and set(raw)==set(names), 'missing/unknown fields')


def _list(value):
    _require(type(value) is list, 'expected JSON array')
    return value


def _boolean(value):
    _require(type(value) is bool, 'expected actual boolean')
    return value


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _placement(value):
    if value is None:
        return None
    _require(isinstance(value, (list, tuple)) and len(value) == 2, 'invalid loot placement')
    return tuple(_integer(axis, -(2**31)) for axis in value)


def _dump(value):
    if is_dataclass(value):
        return {f.name:_dump(getattr(value, f.name)) for f in fields(value)
                if f.name != 'origin' or getattr(value, f.name) is not None}
    if isinstance(value, Mapping):
        return {k:_dump(v) for k,v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_dump(v) for v in value]
    return value


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k:_freeze(v) for k,v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class DataRef:
    key: str
    kind: str
    id: str

    def __post_init__(self):
        _path(self.key)
        _require(self.kind in KINDS, 'unknown content kind')
        _identity(self.id)


def _reference(raw):
    _keys(raw, ('key', 'kind', 'id'))
    return DataRef(**raw)


@dataclass(frozen=True)
class LootFilter:
    kind: str
    values: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()


def _filters(raw):
    out=[]
    for value in _list(raw):
        _require(type(value) is dict, 'invalid filter')
        kind=value.get('kind')
        names={'tier':('kind','values'), 'item_tags':('kind','required','excluded'),
               'registered_champion':('kind',)}
        _require(kind in names, 'unsupported filter')
        _keys(value,names[kind])
        args={}
        for key in names[kind][1:]:
            array=[_identity(v) for v in _list(value[key])]
            _require(len(array)==len(set(array)), 'duplicate filter entries')
            args[key]=tuple(_identity(v) for v in array)
        out.append(LootFilter(kind,**args))
    return tuple(out)


@dataclass(frozen=True)
class LootRow:
    data: DataRef | None
    strategy: str
    count: int
    weight_kind: str
    weight: float
    filters: tuple[LootFilter, ...]


@dataclass(frozen=True)
class LootTable:
    key: str
    rows: tuple[LootRow, ...]
    filters: tuple[LootFilter, ...]
    deferred_properties: Mapping | None = None


@dataclass(frozen=True)
class LootOrb:
    key: str
    table: str | None
    strategy: str
    count: int
    filters: tuple[LootFilter, ...]
    specific: tuple[DataRef, ...]
    convert_to_currency: bool
    equivalent_gold: float
    tags: tuple[str, ...]
    return_behavior: str


@dataclass(frozen=True)
class PickWrapper:
    key: str
    table: str
    strategy: str
    count: int
    filters: tuple[LootFilter, ...]


@dataclass(frozen=True)
class NativeLootOperation:
    op: str
    attribute: str
    amount: float
    source_effect: str
    duration_policy: str


@dataclass(frozen=True)
class NativeLootPolicy:
    schema_version: int
    source_epoch: str
    record_count: int
    tables: Mapping[str, LootTable]
    support_tables: Mapping[str, Mapping]
    native_item_tags: Mapping[str, frozenset[str]]
    leaf_operations: Mapping[str, tuple[NativeLootOperation,...]]
    orbs: Mapping[str, LootOrb]
    picks: Mapping[str, PickWrapper]
    rounds: Mapping[tuple[int, int], Mapping]
    config: Mapping
    qualifications: tuple[str, ...]
    digest: str

    def __deepcopy__(self,memo):
        # Every reachable authored mapping/sequence was frozen by the parser.
        return self


def _strategy(value):
    _require(type(value) is str and value in STRATEGIES, 'invalid pick strategy')
    return value


def _parse_loot_rules(raw):
    """Parse a supplied policy strictly; absence is handled by the caller."""
    _keys(raw,('schema_version','source_epoch','record_count','tables','support_tables','native_item_tags','leaf_operations','orbs','picks','config','rounds','qualifications'))
    _require(type(raw['schema_version']) is int and raw['schema_version']==1, 'unsupported policy version')
    _identity(raw['source_epoch'])
    tables={}
    orbs={}
    picks={}
    for entry in _list(raw['tables']):
        _keys(entry,('key','rows','filters','deferred_properties'))
        key=_path(entry['key'])
        _require(key not in tables, 'duplicate table path')
        rows=[]
        for row in _list(entry['rows']):
            _keys(row,('data','strategy','count','weight','filters'))
            _keys(row['weight'],('kind','value'))
            _require(row['weight']['kind'] in ('constant','item_pool'), 'unsupported weight calculator')
            rows.append(LootRow(_reference(row['data']) if row['data'] is not None else None,
                                _strategy(row['strategy']),_integer(row['count']),row['weight']['kind'],
                                _number(row['weight']['value']),_filters(row['filters'])))
        deferred=entry['deferred_properties']
        _require(deferred is None or type(deferred) is dict,'invalid deferred table properties')
        tables[key]=LootTable(key,tuple(rows),_filters(entry['filters']),
                               None if deferred is None else _freeze(deferred))
    for entry in _list(raw['orbs']):
        _keys(entry,('key','table','strategy','count','filters','specific','convert_to_currency',
                     'equivalent_gold','tags','return_behavior'))
        key=_path(entry['key'])
        _require(key not in orbs and key not in tables,'duplicate orb path')
        _require(entry['return_behavior'] in ('MoveToHomeArena','Collect'), 'unsupported return behavior')
        tags=tuple(_identity(t) for t in _list(entry['tags']))
        _require(len(tags)==len(set(tags)), 'duplicate orb tags')
        orbs[key]=LootOrb(key,_path(entry['table']) if entry['table'] is not None else None,
                          _strategy(entry['strategy']),_integer(entry['count']),_filters(entry['filters']),
                          tuple(_reference(v) for v in _list(entry['specific'])),
                          _boolean(entry['convert_to_currency']),_number(entry['equivalent_gold']),tags,
                          entry['return_behavior'])
    for entry in _list(raw['picks']):
        _keys(entry,('key','table','strategy','count','filters','fallbacks'))
        key=_path(entry['key'])
        _require(key not in picks and key not in tables and key not in orbs,'duplicate wrapper path')
        _require(entry['fallbacks']==[], 'unreviewed wrapper fallback program')
        picks[key]=PickWrapper(key,_path(entry['table']),_strategy(entry['strategy']),
                               _integer(entry['count']),_filters(entry['filters']))
    _require(_integer(raw['record_count'],1)==len(tables)+len(orbs), 'catalog count differs')
    support={}
    for entry in _list(raw['support_tables']):
        _keys(entry,('key','native_type','properties','qualification'))
        key=_path(entry['key'])
        _require(key not in support and key not in tables and key not in orbs and key not in picks,
                 'duplicate support table')
        _require(entry['native_type']=='TFTDataTable' and type(entry['properties']) is dict,
                 'invalid native support table')
        _identity(entry['qualification'])
        support[key]=_freeze(entry)
    for table in tables.values():
        for row in table.rows:
            if row.data is not None and row.data.kind=='table':
                _require(row.data.key in tables or row.data.key in support,'missing referenced table')
            if row.data is not None and row.data.kind=='pick':
                _require(row.data.key in picks,'missing referenced wrapper')
    for obj in (*orbs.values(),*picks.values()):
        _require(obj.table is None or obj.table in tables or obj.table in support,'missing root table')
    config=raw['config']
    _keys(config,('global_initializer','constraints_enabled','min_item_orbs','max_item_orbs',
                  'min_bonus_value','max_bonus_value','global_attempts','initial_cap','cap_lower_by',
                  'duplicate_threshold','collection_delay','duplicate_rewards','currency_to_loot'))
    _require(config['global_initializer'] in tables,'missing global initializer')
    _boolean(config['constraints_enabled'])
    for key in ('min_item_orbs','max_item_orbs','min_bonus_value','max_bonus_value'):
        _integer(config[key])
    _require(config['min_item_orbs']<=config['max_item_orbs'] and config['min_bonus_value']<=config['max_bonus_value'],
             'inverted global constraints')
    for key in ('global_attempts','initial_cap','cap_lower_by','duplicate_threshold'):
        _integer(config[key],1)
    _require(config['cap_lower_by']<config['initial_cap'],'invalid cap reduction')
    duplicate=tuple(_reference(v) for v in _list(config['duplicate_rewards']))
    _require(type(config['currency_to_loot']) is dict,'invalid currency map')
    for key,value in config['currency_to_loot'].items():
        _identity(key)
        _require(value in orbs, 'missing currency orb')
    parsed_config={**config,'duplicate_rewards':duplicate}
    rounds={}
    for entry in _list(raw['rounds']):
        _keys(entry,('stage','round','modifiers','remaining_loot_modifiers'))
        key=(_integer(entry['stage'],1),_integer(entry['round'],1))
        _require(key not in rounds,'duplicate native round')
        _integer(entry['remaining_loot_modifiers'])
        mods=[]
        for mod in _list(entry['modifiers']):
            _require(type(mod) is dict,'invalid round modifier')
            kind=mod.get('kind')
            if kind=='loot':
                _keys(mod,('kind','health','included','replacing'))
                mods.append(dict(kind=kind,health=_boolean(mod['health']),
                                 included=tuple(_reference(v) for v in _list(mod['included'])),
                                 replacing=tuple(_reference(v) for v in _list(mod['replacing']))))
            elif kind=='specific_health':
                _keys(mod,('kind','rewards'))
                rewards=[]
                for reward in _list(mod['rewards']):
                    _keys(reward,('data','threshold'))
                    threshold=_number(reward['threshold'])
                    _require(threshold<=100,'health percentage exceeds100')
                    rewards.append((_reference(reward['data']),threshold))
                _require(all(rewards[i][1]>=rewards[i+1][1] for i in range(len(rewards)-1)),
                         'threshold order differs')
                mods.append(dict(kind=kind,rewards=tuple(rewards)))
            elif kind=='pool_update':
                _keys(mod,('kind','updates'))
                updates=[]
                for update in _list(mod['updates']):
                    _keys(update,('filters','count'))
                    updates.append((_filters(update['filters']),_integer(update['count'])))
                mods.append(dict(kind=kind,updates=tuple(updates)))
            else:
                raise ValueError('native loot: unsupported round modifier')
        rounds[key]=_freeze(dict(modifiers=tuple(mods),remaining=entry['remaining_loot_modifiers']))
    visiting=set()
    done=set()

    def acyclic(key):
        _require(key not in visiting,'cyclic loot table')
        if key in done:
            return
        visiting.add(key)
        for row in tables[key].rows:
            if row.data is not None and row.data.kind=='table' and row.data.key in tables:
                acyclic(row.data.key)
        visiting.remove(key)
        done.add(key)

    for key in tables:
        acyclic(key)
    qualifications=tuple(_identity(v) for v in _list(raw['qualifications']))
    tagmap=raw['native_item_tags']
    _require(type(tagmap) is dict,'invalid native item-tag universe')
    tags={}
    for key,values in tagmap.items():
        _path(key)
        parsed=tuple(_identity(v) for v in _list(values))
        _require(len(parsed)==len(set(parsed)),'duplicate native item tags')
        tags[key]=frozenset(parsed)
    leafops=raw['leaf_operations']
    _require(type(leafops) is dict,'invalid leaf operation map')
    operations={}
    for key,values in leafops.items():
        _path(key)
        parsed=[]
        for operation in _list(values):
            _keys(operation,('op','attribute','amount','source_effect','duration_policy'))
            _require(operation['op']=='army_attribute_add' and operation['attribute'] in ('Gold','Exp','HealthMax')
                     and operation['duration_policy']=='Instant','unsupported leaf operation')
            amount=_number(operation['amount'])
            _require(amount>0,'leaf amount must be positive')
            parsed.append(NativeLootOperation(operation['op'],operation['attribute'],amount,
                                              _path(operation['source_effect']),operation['duration_policy']))
        _require(bool(parsed),'empty leaf operation program')
        operations[key]=tuple(parsed)
    return NativeLootPolicy(1,raw['source_epoch'],raw['record_count'],_freeze(tables),_freeze(support),_freeze(tags),_freeze(operations),_freeze(orbs),
                             _freeze(picks),_freeze(rounds),_freeze(parsed_config),qualifications,
                             hashlib.sha256(_canonical(raw)).hexdigest())


def parse_loot_rules(raw):
    """Strict public boundary: malformed JSON shapes always reject as ValueError."""
    try:
        return _parse_loot_rules(raw)
    except (KeyError,IndexError,TypeError,OverflowError,RecursionError) as exc:
        raise ValueError('native loot: malformed policy') from exc


@dataclass(frozen=True)
class LootContext:
    # None means unavailable knowledge; explicit empty means a known empty universe.
    registered_champions: frozenset[str] | None = None
    shop_tiers: Mapping[str,str] | None = None
    item_tags: Mapping[str,frozenset[str]] | None = None
    item_pool: Mapping[str,int] | None = None
    champion_pool: Mapping[str,int] | None = None
    support_tables: Mapping[str,LootTable] | None = None

    def __deepcopy__(self,memo):
        return self

    def __post_init__(self):
        _require(self.registered_champions is None or type(self.registered_champions) in
                 (set,frozenset,tuple,list),'invalid registered context')
        if self.registered_champions is not None:
            object.__setattr__(self,'registered_champions',frozenset(_path(k) for k in self.registered_champions))
        for name in ('shop_tiers','item_tags','item_pool','champion_pool','support_tables'):
            raw=getattr(self,name)
            _require(raw is None or isinstance(raw,Mapping),'invalid live context mapping')
            if raw is None:
                continue
            value=dict(raw)
            for key,item in value.items():
                _path(key)
                if name in ('item_pool','champion_pool'):
                    _integer(item)
                elif name=='support_tables':
                    _require(type(item) is LootTable and item.key==key,'invalid resolved support table')
                elif name=='shop_tiers':
                    _identity(item)
                else:
                    _require(type(item) in (set,frozenset,tuple,list),'invalid item tag container')
                    value[key]=frozenset(_identity(tag) for tag in item)
            object.__setattr__(self,name,_freeze(value))


def parse_support_tables(raw):
    _keys({key: value for key, value in raw.items() if key not in ('coven', 'combat_orbs')},
          ('version','source_epoch','source_sha256','tables','anvils'))
    _require(type(raw['version']) is int and raw['version']==1,'unsupported loot support version')
    _identity(raw['source_epoch'])
    _require(isinstance(raw['tables'],Mapping),'loot support tables must be keyed by path')
    tables={}
    for table, rows in raw['tables'].items():
        key=_path(table)
        compiled=[]
        for row in _list(rows):
            _keys(row,('key','id','kind','weight_kind','weight'))
            kind, weight_kind=row['kind'], row['weight_kind']
            _require(kind in ('champion','item') and weight_kind in ('champion_pool','item_pool','constant'),
                     'unexpected support kind or weight')
            expected='champion' if weight_kind=='champion_pool' else 'item'
            _require(kind==expected,'table weight belongs to another kind')
            data=DataRef(_path(row['key']),kind,_identity(row['id']))
            compiled.append(LootRow(data,'Normal',1,weight_kind,_number(row['weight']),()))
        tables[key]=LootTable(key,tuple(compiled),())
    anvils={}
    for key,groups in raw['anvils'].items():
        for group in _list(groups):
            _keys(group,('Count','Required','Excluded','ExcludedItems'))
            _integer(group['Count'],1)
            for name in ('Required','Excluded','ExcludedItems'):
                for value in _list(group[name]):
                    _identity(value)
        anvils[_path(key)]=groups
    return _freeze(tables),_freeze(anvils)


def with_supported_reward_sources(raw, support):
    """Append authored non-PvE sources before the standard policy validator."""
    extra = support.get('coven', {'tables': [], 'orbs': [], 'levels': {}})
    combat_orbs = _list(support.get('combat_orbs', []))
    if 'coven' not in support and not combat_orbs:
        return raw
    _keys(extra,('tables','orbs','levels'))
    _require(support['source_epoch'] == 'Native 18.3/B revision 5599856 release 85BF576176126CA2'
             and raw['source_epoch'] == 'Native18.3B-Sep28-85BF576176126CA2',
             'reward catalog source epoch differs')
    tables, orbs = _list(extra['tables']), [*_list(extra['orbs']), *combat_orbs]
    return {**raw, 'tables': [*raw['tables'], *tables], 'orbs': [*raw['orbs'], *orbs],
            'record_count': raw['record_count'] + len(tables) + len(orbs)}


def _tag(actual,required):
    return actual==required or actual.startswith(required+'.')


def _passes(data,filters,context):
    if data.kind in ('table','pick'):
        return True
    for rule in filters:
        if rule.kind=='registered_champion':
            if data.kind not in ('champion','unknown'):
                return False
            if context.registered_champions is None:
                return None
            if data.key not in context.registered_champions:
                return False
            if data.kind=='unknown':
                return None
        elif rule.kind=='tier':
            if rule.values and context.shop_tiers is None:
                return None
            if rule.values and context.shop_tiers.get(data.key) not in rule.values:
                return False
        elif rule.kind=='item_tags':
            if data.kind not in ('item','unknown'):
                return False
            if data.kind=='unknown' or ((rule.required or rule.excluded) and context.item_tags is None):
                return None
            if not rule.required and not rule.excluded:
                continue
            tags=context.item_tags.get(data.key,frozenset())
            if (not all(any(_tag(actual,required) for actual in tags) for required in rule.required)
                    or any(any(_tag(actual,excluded) for actual in tags) for excluded in rule.excluded)):
                return False
    return True


def weighted_index(weights,unit):
    """Native inclusive cumulative boundary; all-zero total produces no pick."""
    _number(unit)
    _require(unit<=1,'random unit exceeds1')
    values=tuple(_number(v) for v in weights)
    total=sum(values)
    _require(math.isfinite(total),'weight sum overflow')
    if total<=0:
        return None
    selected=unit*total
    cumulative=0.0
    for index,value in enumerate(values):
        cumulative+=value
        if selected<=cumulative:
            return index
    return None


@dataclass(frozen=True)
class DeferredSelection:
    key: str
    strategy: str
    count: int
    filters: tuple[LootFilter,...]


def sample_table(policy,table_key,*,strategy='Normal',count=1,context=None,rng=None,filters=()):
    """Pure content output, consuming only the explicitly supplied model RNG."""
    _require(type(policy) is NativeLootPolicy and (table_key in policy.tables or table_key in policy.support_tables),
             'unknown typed table')
    _strategy(strategy)
    _integer(count)
    context=LootContext() if context is None else context
    _require(type(context) is LootContext,'invalid live context')
    _require(rng is not None and callable(getattr(rng,'randrange',None)),'explicit RNG required')
    output=[]
    excluded=set()

    def lookup(key):
        return (context.support_tables or {}).get(key,policy.tables.get(key))

    def context_known(key,inherited):
        table=lookup(key)
        if table is None or table.deferred_properties is not None:
            return True  # These expressions defer separately; their programs are not interpreted.
        for row in table.rows:
            if row.data is None:
                continue
            rules=(*inherited,*table.filters,*row.filters)
            match=_passes(row.data,rules,context)
            if match is None:
                return False
            if match and row.data.kind=='table' and not context_known(row.data.key,rules):
                return False
        return True

    if not context_known(table_key,tuple(filters)):
        return (DeferredSelection(table_key,strategy,count,tuple(filters)),) if count>0 else ()

    def visit(key,mode,number,inherited,depth):
        _require(depth<128,'excessive recursive loot traversal')
        table=lookup(key)
        if table is None or table.deferred_properties is not None:
            output.append(DeferredSelection(key,mode,number,tuple(inherited)))
            return
        iterations=1 if mode in ('All','Repeat') else number
        for _ in range(iterations):
            candidates=[row for row in table.rows if row.data is not None
                        and row.data.key not in excluded
                        and _passes(row.data,(*inherited,*table.filters,*row.filters),context)]
            if mode=='All':
                chosen=candidates
            else:
                values=[]
                for row in candidates:
                    if row.weight_kind=='item_pool':
                        values.append((context.item_pool or {}).get(row.data.key,row.weight))
                    elif row.weight_kind=='champion_pool':
                        values.append((context.champion_pool or {}).get(row.data.key,0))
                    else:
                        values.append(row.weight)
                index=weighted_index(values,rng.randrange(32768)/32767)
                chosen=[] if index is None else [candidates[index]]
            for row in chosen:
                data=row.data
                if data.kind=='table':
                    child_mode='Unique' if mode=='Unique' and row.strategy!='All' else row.strategy
                    child_count=row.count*number if mode=='Repeat' else row.count
                    visit(data.key,child_mode,child_count,(*inherited,*table.filters,*row.filters),depth+1)
                else:
                    output.extend([data]*(number if mode=='Repeat' else 1))
                    if mode=='Unique':
                        excluded.add(data.key)
    if count>0:
        visit(table_key,strategy,count,tuple(filters),0)
    return tuple(output)


@dataclass(frozen=True)
class LootWorldState:
    policy_digest: str
    stage_pools: tuple[tuple[str,...],...]
    chosen_payloads: tuple[str,...]
    attempts: int
    constraints_met: bool
    rng_state: tuple


def create_world(policy,seed,context=None):
    _require(type(policy) is NativeLootPolicy,'typed policy required')
    _integer(seed)
    rng=random.Random(seed)
    pools=()
    payloads=()
    valid=False
    for _attempt in range(1,policy.config['global_attempts']+1):
        selected=sample_table(policy,policy.config['global_initializer'],context=context,rng=rng)
        _require(all(v.kind=='pick' and v.key in policy.picks for v in selected),'world initializer did not return stage payloads')
        payloads=tuple(v.key for v in selected)
        stages=[]
        for value in selected:
            wrapper=policy.picks[value.key]
            stage=sample_table(policy,wrapper.table,strategy=wrapper.strategy,count=wrapper.count,
                               context=context,rng=rng,filters=wrapper.filters)
            _require(all(v.key in policy.orbs for v in stage),'world stage contains nonorb data')
            stages.append(tuple(v.key for v in stage))
        pools=tuple(stages)
        orbs=[policy.orbs[key] for stage in pools for key in stage]
        item_count=sum(any(_tag(tag,'Loot.Type.Orb.Item') for tag in orb.tags) for orb in orbs)
        gold=sum(orb.equivalent_gold for orb in orbs)
        valid=(not policy.config['constraints_enabled'] or
               policy.config['min_item_orbs']<=item_count<=policy.config['max_item_orbs']
               and policy.config['min_bonus_value']<=gold<=policy.config['max_bonus_value'])
        if valid:
            break
    return LootWorldState(policy.digest,pools,payloads,_attempt,valid,rng.getstate())


@dataclass(frozen=True)
class ItemPoolEntry:
    count: int = 0
    dropped: int = 0
    at_cap: bool = False
    by_round: tuple[tuple[int,int],...] = ()


@dataclass(frozen=True)
class SpawnRequest:
    request_id: str
    key: str
    round_index: int
    attached: tuple[DataRef,...] = ()
    attach_global: bool = False
    tracked: bool = True
    origin: tuple[int, int] | None = None


@dataclass(frozen=True)
class OrbState:
    serial: int
    key: str
    round_index: int
    tracked: bool
    convert_allowed: bool
    resolved: bool = False
    pending: tuple[DataRef,...] = ()
    phase: str = 'active'
    reservation: str | None = None
    skip_round_tracking: bool = False
    deferred: tuple[DeferredSelection,...] = ()
    origin: tuple[int, int] | None = None


@dataclass(frozen=True)
class OwnedLootState:
    owner_id: int | str
    policy_digest: str
    revision: int
    stage_pools: tuple[tuple[str,...],...]
    item_pool: tuple[tuple[str,ItemPoolEntry],...]
    current_cap: int
    death_queue: tuple[str,...]
    added_rewards: tuple[DataRef,...]
    auto_thresholds: tuple[tuple[float,str],...]
    specific_thresholds: tuple[tuple[float,str],...]
    bodies: tuple[tuple[int | str,float,float,bool],...]
    pending_spawns: tuple[SpawnRequest,...]
    active_orbs: tuple[OrbState,...]
    receipts: tuple[str,...]
    next_serial: int
    rng_state: tuple
    round_id: tuple[int,int] = (0,0)
    round_index: int = -1
    known: bool = True


def create_owned_state(policy,owner_id,world,seed):
    _owner(owner_id)
    _integer(seed)
    _require(type(world) is LootWorldState and world.policy_digest==policy.digest,'foreign world loot')
    return OwnedLootState(owner_id,policy.digest,0,tuple(tuple(stage) for stage in world.stage_pools),(),
                           policy.config['initial_cap'],(),(),(),(),(),(),(),(),1,random.Random(seed).getstate())


def _admit(policy,state):
    _require(type(policy) is NativeLootPolicy and type(state) is OwnedLootState
             and state.policy_digest==policy.digest and state.known is True,'unknown/foreign owned loot')


def _authority(state,owner_id,authority):
    _require(type(authority) is bool and authority and owner_id==state.owner_id
             and type(owner_id) is type(state.owner_id),'loot authority/owner differs')


def _rng(state):
    rng=random.Random()
    rng.setstate(state.rng_state)
    return rng


def _enqueue(state,key,*,attached=(),attach_global=False,tracked=True,origin=None):
    request=SpawnRequest(f'{state.owner_id}:spawn:{state.next_serial}',key,state.round_index,
                          tuple(attached),attach_global,tracked,_placement(origin))
    return replace(state,pending_spawns=(*state.pending_spawns,request),next_serial=state.next_serial+1)


def prepare_round(policy,state,stage,round_,bodies,context=None):
    _admit(policy,state)
    key=(_integer(stage,1),_integer(round_,1))
    receipt=f'round:{stage}:{round_}'
    if receipt in state.receipts or key not in policy.rounds:
        return state
    context=LootContext() if context is None else context
    _require(type(context) is LootContext,'invalid live context')
    members=[]
    for ident,hp,maximum in bodies:
        _owner(ident)
        _number(hp)
        _number(maximum)
        _require(maximum>0 and ident not in {v[0] for v in members},'invalid original army body')
        members.append((ident,hp,maximum,False))
    result=replace(state,bodies=tuple(members),round_id=key,round_index=state.round_index+1,
                   receipts=(*state.receipts,receipt),revision=state.revision+1)
    rng=_rng(result)
    round_policy=policy.rounds[key]
    for modifier in round_policy['modifiers']:
        if modifier['kind']=='pool_update':
            _require(context.item_tags is not None,'native item-tag universe unavailable for pool update')
            pool=dict(result.item_pool)
            for filters,count in modifier['updates']:
                for item in context.item_tags:
                    if _passes(DataRef(item,'item',item.rsplit('.',1)[1]),filters,context):
                        entry=pool.get(item,ItemPoolEntry())
                        if not entry.at_cap:
                            pool[item]=replace(entry,count=entry.count+count)
            result=replace(result,item_pool=tuple(sorted(pool.items())))
        elif modifier['kind']=='specific_health':
            result=replace(result,specific_thresholds=(*result.specific_thresholds,
                *((threshold,data.key) for data,threshold in modifier['rewards'])))
        else:
            pools=[list(v) for v in result.stage_pools]
            available=pools[stage-1] if stage<=len(pools) else []
            if modifier['replacing']:
                chosen=[v.key for v in modifier['replacing']]
            else:
                remaining=round_policy['remaining']
                quota=len(available) if remaining<=1 else len(available)//remaining
                remainder=0 if remaining<=1 else len(available)%remaining
                if remainder and len(members)>quota and rng.randrange(remaining)<remainder:
                    quota+=1
                chosen=[]
                for index in range(quota):
                    chosen.append(available.pop(0 if index==0 else rng.randrange(len(available))))
            result=replace(result,stage_pools=tuple(tuple(v) for v in pools),
                           added_rewards=(*result.added_rewards,*modifier['included']))
            if modifier['health']:
                pending=[key for _,key in result.auto_thresholds]
                pending.extend(key for _,key in result.specific_thresholds)
                pending.extend(result.death_queue)
                pending.extend(chosen)
                size=len(pending)
                thresholds=tuple(((size-1-index)*100/size,key) for index,key in enumerate(pending))
                result=replace(result,auto_thresholds=thresholds,specific_thresholds=(),death_queue=())
            else:
                result=replace(result,death_queue=(*result.death_queue,*chosen))
    return replace(result,rng_state=rng.getstate())


def observe_health(policy,state,body_id,hp,max_hp):
    _admit(policy,state)
    _number(hp)
    _number(max_hp)
    _require(max_hp>0,'invalid body maximum')
    members=list(state.bodies)
    matches=[i for i,v in enumerate(members) if type(v[0]) is type(body_id) and v[0]==body_id]
    _require(len(matches)==1,'foreign original army body')
    index=matches[0]
    old=members[index]
    if old[3] or (old[1],old[2])==(hp,max_hp):
        return state
    members[index]=(body_id,hp,max_hp,old[3])
    result=replace(state,bodies=tuple(members),revision=state.revision+1)
    percentage=100*sum(v[1] for v in members)/sum(v[2] for v in members)
    for name in ('auto_thresholds','specific_thresholds'):
        entries=list(getattr(result,name))
        while entries and (percentage<=entries[0][0] or percentage<=0):
            _,key=entries.pop(0)
            result=_enqueue(result,key,attach_global=True)
        result=replace(result,**{name:tuple(entries)})
    return result


def observe_death(policy,state,body_id):
    _admit(policy,state)
    members=list(state.bodies)
    matches=[i for i,v in enumerate(members) if type(v[0]) is type(body_id) and v[0]==body_id]
    _require(len(matches)==1,'foreign original army death')
    index=matches[0]
    if members[index][3]:
        return state
    alive=sum(not v[3] for v in members)
    rng=_rng(state)
    number=len(state.death_queue)//alive
    remainder=len(state.death_queue)%alive
    if remainder and rng.randrange(alive)<remainder:
        number+=1
    queue=list(state.death_queue)
    result=state
    for _ in range(number):
        result=_enqueue(result,queue.pop(),attach_global=True)
    old=members[index]
    members[index]=(old[0],0,old[2],True)
    return replace(result,bodies=tuple(members),death_queue=tuple(queue),rng_state=rng.getstate(),
                   revision=state.revision+1)


def plan_spawns(state):
    _require(type(state) is OwnedLootState,'typed owned state required')
    return state.pending_spawns


def apply_spawn_results(policy,state,outcomes,*,owner_id,authority):
    _admit(policy,state)
    _authority(state,owner_id,authority)
    _require(type(outcomes) is dict and all(type(v) is bool for v in outcomes.values()),'explicit spawn receipts required')
    known={v.request_id for v in state.pending_spawns}
    _require(set(outcomes)<=known,'foreign spawn result')
    result=state
    pending=[]
    orbs=list(state.active_orbs)
    for request in state.pending_spawns:
        if not outcomes.get(request.request_id,False):
            pending.append(request)
            continue
        _require(request.key in policy.orbs,'unsupported orb cannot report spawn success')
        attached=request.attached
        if request.attach_global:
            attached=(*attached,*result.added_rewards)
            result=replace(result,added_rewards=())
        serial=result.next_serial
        orb=policy.orbs[request.key]
        orbs.append(OrbState(serial,request.key,request.round_index,request.tracked,
                             orb.convert_to_currency,pending=tuple(attached),origin=request.origin))
        result=replace(result,next_serial=serial+1)
    if tuple(pending)==state.pending_spawns:
        return state
    return replace(result,pending_spawns=tuple(pending),active_orbs=tuple(orbs),revision=state.revision+1)


@dataclass(frozen=True)
class GrantRequest:
    request_id: str
    owner_id: int | str
    data: DataRef
    round_index: int


@dataclass(frozen=True)
class GrantOutcome:
    success: bool
    reason: str
    cost_currency: str | None = None
    cost_amount: float | None = None

    def __post_init__(self):
        _boolean(self.success)
        _require(self.reason in ('success','unsupported','deferred','rejected'),'invalid grant reason')
        _require(self.success==(self.reason=='success'),'grant success/reason differs')
        _require((self.cost_currency is None)==(self.cost_amount is None),'partial reward cost')
        if self.cost_currency is not None:
            _identity(self.cost_currency)
            _number(self.cost_amount)


@dataclass(frozen=True)
class CollectionPlan:
    plan_id: str
    owner_id: int | str
    policy_digest: str
    revision: int
    state_digest: str
    orb_serial: int
    pending: tuple[DataRef,...]
    grants: tuple[GrantRequest,...]
    spawns: tuple[SpawnRequest,...]
    rng_state: tuple
    deferred: tuple[DeferredSelection,...] = ()


@dataclass(frozen=True)
class CollectionOutcomes:
    grants: tuple[tuple[str,GrantOutcome],...]
    spawns: tuple[tuple[str,bool],...]
    threshold_grants: tuple[tuple[str,GrantOutcome],...] | None = None


@dataclass(frozen=True)
class SettlementPlan:
    plan_id: str
    owner_id: int | str
    revision: int
    state_digest: str
    result: OwnedLootState


def _fingerprint(state):
    return hashlib.sha256(_canonical(_dump(state))).hexdigest()


def prepare_collection(policy,state,orb_serial,context=None):
    """Resolve once without granting. Reserve this plan before external adapters."""
    _admit(policy,state)
    _integer(orb_serial,1)
    orb=next((v for v in state.active_orbs if v.serial==orb_serial),None)
    _require(orb is not None and orb.phase=='active','orb unavailable for collection')
    context=LootContext() if context is None else context
    _require(type(context) is LootContext,'invalid collection context')
    rng=_rng(state)
    pending=orb.pending
    pool={key:entry.count for key,entry in state.item_pool}
    live=replace(context,item_pool=pool)
    deferred=[]
    retried=[]
    for selection in orb.deferred:
        sampled=sample_table(policy,selection.key,strategy=selection.strategy,count=selection.count,
                             context=live,rng=rng,filters=selection.filters)
        deferred.extend(v for v in sampled if type(v) is DeferredSelection)
        retried.extend(v for v in sampled if type(v) is DataRef)
    pending=(*pending,*retried)
    if not orb.resolved:
        definition=policy.orbs[orb.key]
        sampled=() if definition.table is None else sample_table(
            policy,definition.table,strategy=definition.strategy,count=definition.count,
            context=live,rng=rng,filters=definition.filters)
        deferred.extend(v for v in sampled if type(v) is DeferredSelection)
        pending=(*pending,*definition.specific,*(v for v in sampled if type(v) is DataRef))
    plan_id=f'{state.owner_id}:collect:{orb.serial}:{state.revision}'
    grants=[]
    spawns=[]
    for index,data in enumerate(pending):
        request_id=f'{plan_id}:{index}'
        if data.kind=='orb':
            spawns.append(SpawnRequest(request_id,data.key,orb.round_index,tracked=orb.tracked))
        else:
            grants.append(GrantRequest(request_id,state.owner_id,data,orb.round_index))
    return CollectionPlan(plan_id,state.owner_id,policy.digest,state.revision,_fingerprint(state),
                          orb.serial,tuple(pending),tuple(grants),tuple(spawns),rng.getstate(),tuple(deferred))


def reserve_collection(state,plan,*,owner_id,authority):
    _authority(state,owner_id,authority)
    _require(type(plan) is CollectionPlan and plan.owner_id==state.owner_id
             and type(plan.owner_id) is type(state.owner_id) and plan.policy_digest==state.policy_digest
             and plan.revision==state.revision and plan.state_digest==_fingerprint(state),
             'stale/foreign collection plan')
    _require(plan.plan_id not in state.receipts,'collection already settled')
    found=False
    orbs=[]
    for orb in state.active_orbs:
        if orb.serial==plan.orb_serial:
            _require(orb.phase=='active','collection already reserved')
            orb=replace(orb,resolved=True,pending=plan.pending,phase='collecting',reservation=plan.plan_id,
                        deferred=plan.deferred)
            found=True
        orbs.append(orb)
    _require(found,'missing owned orb')
    return replace(state,active_orbs=tuple(orbs),rng_state=plan.rng_state,revision=state.revision+1)


def evaluate_outcomes(plan,grant_adapter: Callable,spawn_adapter: Callable,*,threshold_context=None):
    """Explicit effect boundary. Caller must durably reserve before calling."""
    _require(type(plan) is CollectionPlan and callable(grant_adapter) and callable(spawn_adapter),
             'explicit collection adapters required')
    grants=[]
    spawns=[]
    awards=None
    if threshold_context is not None:
        policy,tracking=threshold_context
        orb=_reserved_collection_orb(policy,tracking,plan)
        awards=[]
    for request in plan.grants:
        value=grant_adapter(request)
        _require(type(value) is GrantOutcome,'typed grant outcome required')
        grants.append((request.request_id,value))
        if awards is not None and value.success:
            tracking,rewards=_track_item(policy,tracking,orb,request.data)
            for index,reward in enumerate(rewards):
                if reward.kind!='item':
                    continue
                award_id=_threshold_grant_id(request.request_id,index)
                outcome=grant_adapter(GrantRequest(award_id,plan.owner_id,reward,orb.round_index))
                _require(type(outcome) is GrantOutcome,'typed threshold outcome required')
                awards.append((award_id,outcome))
    for request in plan.spawns:
        value=spawn_adapter(request)
        _boolean(value)
        spawns.append((request.request_id,value))
    return CollectionOutcomes(tuple(grants),tuple(spawns),None if awards is None else tuple(awards))


def _track_item(policy,state,orb,data):
    pool=dict(state.item_pool)
    entry=pool.get(data.key)
    if not orb.tracked or data.kind!='item' or entry is None:
        return state,()
    rewards=()
    if not orb.skip_round_tracking:
        rounds=dict(entry.by_round)
        rounds[orb.round_index]=rounds.get(orb.round_index,0)+1
        entry=replace(entry,by_round=tuple(sorted(rounds.items())))
        if rounds[orb.round_index]>=policy.config['duplicate_threshold']:
            rewards=policy.config['duplicate_rewards']
    cap=state.current_cap
    if entry.count>0:
        entry=replace(entry,dropped=entry.dropped+1,count=entry.count-1)
        if entry.dropped>=cap:
            entry=replace(entry,count=0,at_cap=True)
            if cap>1 and cap==policy.config['initial_cap']:
                cap-=policy.config['cap_lower_by']
    pool[data.key]=entry
    if cap!=state.current_cap:
        pool={key:replace(value,count=0,at_cap=True) if value.dropped>=cap else value
              for key,value in pool.items()}
    return replace(state,item_pool=tuple(sorted(pool.items())),current_cap=cap),rewards


def _reserved_collection_orb(policy,state,plan):
    _admit(policy,state)
    _require(type(plan) is CollectionPlan and plan.policy_digest==policy.digest and plan.owner_id==state.owner_id
             and type(plan.owner_id) is type(state.owner_id) and state.revision==plan.revision+1,
             'foreign/stale settlement')
    orb=next((v for v in state.active_orbs if v.serial==plan.orb_serial),None)
    _require(orb is not None and orb.phase=='collecting' and orb.reservation==plan.plan_id
             and orb.pending==plan.pending and orb.deferred==plan.deferred,'collection was not reserved')
    return orb


def _threshold_grant_id(request_id,index):
    return f'{request_id}:threshold:{index}'


def settle_collection(policy,state,plan,outcomes):
    """Compute post-receipt state. Failed and unsupported work stays owned."""
    _require(type(outcomes) is CollectionOutcomes,'typed collection receipts required')
    orb=_reserved_collection_orb(policy,state,plan)
    grants=dict(outcomes.grants)
    spawns=dict(outcomes.spawns)
    _require(len(grants)==len(outcomes.grants) and set(grants)=={v.request_id for v in plan.grants}
             and all(type(v) is GrantOutcome for v in grants.values()),'grant receipt set differs')
    _require(len(spawns)==len(outcomes.spawns) and set(spawns)=={v.request_id for v in plan.spawns}
             and all(type(v) is bool for v in spawns.values()),'spawn receipt set differs')
    threshold_results=None
    if outcomes.threshold_grants is not None:
        _require(type(outcomes.threshold_grants) is tuple,'typed threshold receipts required')
        threshold_results=dict(outcomes.threshold_grants)
        _require(len(threshold_results)==len(outcomes.threshold_grants)
                 and all(type(value) is GrantOutcome for value in threshold_results.values()),
                 'threshold grant receipt set differs')
    result=state
    remaining=[]
    expected_awards=set()
    for index,data in enumerate(plan.pending):
        request_id=f'{plan.plan_id}:{index}'
        if data.kind=='orb':
            if not spawns[request_id]:
                remaining.append(data)
            elif data.key in policy.orbs:
                definition=policy.orbs[data.key]
                child=OrbState(result.next_serial,data.key,orb.round_index,orb.tracked,
                               definition.convert_to_currency)
                result=replace(result,active_orbs=(*result.active_orbs,child),next_serial=result.next_serial+1)
            else:
                raise ValueError('native loot: unsupported nested orb cannot report success')
            continue
        receipt=grants[request_id]
        if receipt.success:
            result,rewards=_track_item(policy,result,orb,data)
            if threshold_results is None:
                remaining.extend(rewards)
            else:
                for index,reward in enumerate(rewards):
                    if reward.kind!='item':
                        remaining.append(reward)
                        continue
                    award_id=_threshold_grant_id(request_id,index)
                    expected_awards.add(award_id)
                    if award_id not in threshold_results or not threshold_results[award_id].success:
                        remaining.append(reward)
            continue
        currency_key=policy.config['currency_to_loot'].get(receipt.cost_currency)
        if orb.convert_allowed and currency_key is not None and receipt.cost_amount is not None:
            amount=math.floor(receipt.cost_amount+0.5)
            _integer(amount)
            for _ in range(amount):
                result=_enqueue(result,currency_key,tracked=orb.tracked)
        else:
            remaining.append(data)
    if threshold_results is not None:
        _require(set(threshold_results)==expected_awards,
                 'threshold grant receipt set differs')
    orbs=[]
    for value in result.active_orbs:
        if value.serial==orb.serial:
            if not remaining and not orb.deferred:
                continue
            value=replace(value,pending=tuple(remaining),phase='active',reservation=None)
        orbs.append(value)
    result=replace(result,active_orbs=tuple(orbs),revision=state.revision+1,
                   receipts=(*state.receipts,plan.plan_id))
    return SettlementPlan(plan.plan_id,state.owner_id,state.revision,_fingerprint(state),result)


def apply_settlement(state,plan,*,owner_id,authority):
    _authority(state,owner_id,authority)
    _require(type(plan) is SettlementPlan and plan.owner_id==state.owner_id
             and type(plan.owner_id) is type(state.owner_id),'foreign settlement owner')
    if plan.plan_id in state.receipts:
        return state
    _require(state.revision==plan.revision and _fingerprint(state)==plan.state_digest,
             'stale settlement state')
    _require(plan.result.policy_digest==state.policy_digest
             and plan.result.owner_id==state.owner_id and plan.plan_id in plan.result.receipts,
             'invalid settlement result')
    return plan.result


def dump_owned_loot_state(state):
    _require(type(state) is OwnedLootState,'typed owned state required')
    return {'version':1,'state':_dump(state)}


def _parse_owned_loot_state(raw,policy,owner_id):
    """Strict versioned transport; missing owned history is never reconstructed."""
    _keys(raw,('version','state'))
    _require(type(raw['version']) is int and raw['version']==1,'unsupported state version')
    value=raw['state']
    _keys(value,tuple(f.name for f in fields(OwnedLootState)))
    _owner(owner_id)
    _require(value['owner_id']==owner_id and type(value['owner_id']) is type(owner_id),
             'transport owner differs')
    _require(type(policy) is NativeLootPolicy and value['policy_digest']==policy.digest,
             'transport policy differs')
    _boolean(value['known'])
    for key in ('revision','next_serial','current_cap'):
        _integer(value[key],1 if key!='revision' else 0)
    _require(value['current_cap'] in (policy.config['initial_cap'],
             policy.config['initial_cap']-policy.config['cap_lower_by']),'invalid owned cap')
    _integer(value['round_index'],-1)
    round_id=tuple(_integer(v) for v in _list(value['round_id']))
    _require(len(round_id)==2,'invalid round identity')
    pools=tuple(tuple(_path(v) for v in _list(stage)) for stage in _list(value['stage_pools']))
    _require(all(v in policy.orbs for stage in pools for v in stage),'unknown stage orb')
    pool=[]
    for key,entry in _list(value['item_pool']):
        _path(key)
        _keys(entry,tuple(f.name for f in fields(ItemPoolEntry)))
        rounds=tuple((_integer(r,-1),_integer(n)) for r,n in _list(entry['by_round']))
        _require(len(dict(rounds))==len(rounds),'duplicate round tracking')
        pool.append((key,ItemPoolEntry(_integer(entry['count']),_integer(entry['dropped']),
                                        _boolean(entry['at_cap']),rounds)))
    _require(len(dict(pool))==len(pool),'duplicate pool key')
    def thresholds(name):
        result=tuple((_number(v),_path(k)) for v,k in _list(value[name]))
        _require(all(v<=100 for v,_ in result),'invalid health threshold')
        return result
    bodies=[]
    for ident,hp,maximum,dead in _list(value['bodies']):
        _owner(ident)
        _number(hp)
        _number(maximum)
        _require(maximum>0,'invalid maximum HP')
        bodies.append((ident,hp,maximum,_boolean(dead)))
    _require(len({v[0] for v in bodies})==len(bodies),'duplicate original body')
    requests=[]
    for row in _list(value['pending_spawns']):
        _keys(row,tuple(f.name for f in fields(SpawnRequest) if f.name != 'origin' or 'origin' in row))
        requests.append(SpawnRequest(_identity(row['request_id']),_path(row['key']),
            _integer(row['round_index'],-1),tuple(_reference(v) for v in _list(row['attached'])),
            _boolean(row['attach_global']),_boolean(row['tracked']),_placement(row.get('origin'))))
    _require(len({v.request_id for v in requests})==len(requests),'duplicate spawn identity')
    orbs=[]
    for row in _list(value['active_orbs']):
        _keys(row,tuple(f.name for f in fields(OrbState) if f.name != 'origin' or 'origin' in row))
        _require(row['key'] in policy.orbs,'unknown active orb')
        _require(row['phase'] in ('active','collecting'),'invalid orb phase')
        _require((row['reservation'] is None)==(row['phase']=='active'),'invalid reservation phase')
        if row['reservation'] is not None:
            _identity(row['reservation'])
        deferred=[]
        for selection in _list(row['deferred']):
            _keys(selection,('key','strategy','count','filters'))
            _require(selection['key'] in policy.support_tables or selection['key'] in policy.tables,
                     'unknown deferred table')
            parsed=[]
            for filt in _list(selection['filters']):
                _keys(filt,('kind','values','required','excluded'))
                kind=filt['kind']
                _require(kind in ('tier','item_tags','registered_champion'),'invalid deferred filter')
                parsed.append(LootFilter(kind,tuple(_identity(v) for v in _list(filt['values'])),
                    tuple(_identity(v) for v in _list(filt['required'])),
                    tuple(_identity(v) for v in _list(filt['excluded']))))
            deferred.append(DeferredSelection(selection['key'],_strategy(selection['strategy']),
                                               _integer(selection['count']),tuple(parsed)))
        orbs.append(OrbState(_integer(row['serial'],1),row['key'],_integer(row['round_index'],-1),
            _boolean(row['tracked']),_boolean(row['convert_allowed']),_boolean(row['resolved']),
            tuple(_reference(v) for v in _list(row['pending'])),row['phase'],row['reservation'],
            _boolean(row['skip_round_tracking']),tuple(deferred),_placement(row.get('origin'))))
    _require(len({v.serial for v in orbs})==len(orbs),'duplicate orb serial')
    _require(not orbs or value['next_serial']>max(v.serial for v in orbs),'next orb serial collides')
    receipts=tuple(_identity(v) for v in _list(value['receipts']))
    _require(len(receipts)==len(set(receipts)),'duplicate receipt')
    def tuples(item):
        return tuple(tuples(v) for v in item) if type(item) is list else item
    rng_state=tuples(value['rng_state'])
    _require(type(rng_state) is tuple and len(rng_state)==3 and type(rng_state[0]) is int
             and rng_state[0]==3 and type(rng_state[1]) is tuple and len(rng_state[1])==625
             and all(type(v) is int and 0<=v<=2**32-1 for v in rng_state[1][:-1])
             and type(rng_state[1][-1]) is int and 0<=rng_state[1][-1]<=624
             and rng_state[2] is None,'invalid model RNG encoding')
    try:
        random.Random().setstate(rng_state)
    except (TypeError,ValueError,OverflowError) as exc:
        raise ValueError('native loot: invalid RNG state') from exc
    return OwnedLootState(owner_id,policy.digest,value['revision'],pools,tuple(pool),value['current_cap'],
        tuple(_path(v) for v in _list(value['death_queue'])),
        tuple(_reference(v) for v in _list(value['added_rewards'])),thresholds('auto_thresholds'),
        thresholds('specific_thresholds'),tuple(bodies),tuple(requests),tuple(orbs),receipts,
        value['next_serial'],rng_state,round_id,value['round_index'],value['known'])


def parse_owned_loot_state(raw,policy,owner_id):
    try:
        return _parse_owned_loot_state(raw,policy,owner_id)
    except (KeyError,IndexError,TypeError,OverflowError,RecursionError) as exc:
        raise ValueError('native loot: malformed owned history') from exc
