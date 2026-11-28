"""Pure, source-bound incoming-effect immunity queries (161.70).

Only version-zero AnyTags OwningTagQuery is supported. Its input is the union
of the incoming spec's asset and granted tags, including their parents. This
module neither admits effects nor owns immunity lifetimes. ``None`` input tags
are unknown; empty containers are explicitly known empty.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


class UnknownEffectTags(ValueError):
    """A nonconstant immunity predicate needs unknown incoming effect tags."""


def _require(condition, message):
    if not condition:
        raise ValueError("native application immunity: " + message)


def _mapping(value, keys, label):
    _require(isinstance(value, Mapping) and set(value) == keys,
             label + " requires its complete supported fields")
    return value


def _sequence(value, label):
    _require(type(value) in (tuple, list), label + " requires a list or tuple")
    return value


def _tag(value):
    _require(type(value) is str and bool(value) and value != "None"
             and value.strip() == value and not any(c.isspace() for c in value)
             and all(value.split(".")), "an explicit valid gameplay tag is required")
    return value


def _owning_tags(value):
    _require(value is None or type(value) is tuple,
             "parsed owning tags must be an immutable tuple or absent")
    if value is not None:
        for tag in value:
            _tag(tag)
    return value


@dataclass(frozen=True)
class ApplicationImmunityQuery:
    """Validated AnyTags operands; absent and constant-false remain distinct."""

    owning_tags: tuple[str, ...] | None

    def __post_init__(self):
        _owning_tags(self.owning_tags)


_TAG_QUERY_FIELDS = {
    "TokenStreamVersion", "TagDictionary", "QueryTokenStream",
    "UserDescription", "AutoDescription",
}
_EFFECT_QUERY_FIELDS = {
    "CustomMatchDelegate_BP", "OwningTagQuery", "EffectTagQuery",
    "SourceTagQuery", "SourceAggregateTagQuery", "ModifyingAttribute",
    "EffectSource", "EffectDefinition",
}


def _tag_query(raw):
    raw = _mapping(raw, _TAG_QUERY_FIELDS, "tag query")
    _require(type(raw["TokenStreamVersion"]) is int
             and raw["TokenStreamVersion"] == 0, "unsupported tag query version")
    for key in ("UserDescription", "AutoDescription"):
        _require(type(raw[key]) is str, "query descriptions must be strings")
    dictionary = []
    for entry in _sequence(raw["TagDictionary"], "tag dictionary"):
        entry = _mapping(entry, {"TagName"}, "dictionary entry")
        dictionary.append(_tag(entry["TagName"]))
    stream = _sequence(raw["QueryTokenStream"], "query token stream")
    _require(all(type(token) is int and 0 <= token <= 255 for token in stream),
             "query tokens must be nonboolean bytes")
    if not stream:
        _require(not dictionary, "absent query must have an empty dictionary")
        return None
    _require(len(stream) >= 2 and stream[0] == 0 and stream[1] in (0, 1),
             "unsupported query header")
    if stream[1] == 0:
        _require(len(stream) == 2, "rootless query has trailing tokens")
        return ()
    _require(len(stream) >= 4 and stream[2] == 1,
             "only AnyTags owning queries are supported")
    count = stream[3]
    _require(len(stream) == 4 + count, "query token count or trailing data is invalid")
    indices = stream[4:]
    _require(all(index < len(dictionary) for index in indices),
             "query dictionary index is out of bounds")
    return tuple(dictionary[index] for index in indices)


def _unused_attribute(raw):
    raw = _mapping(raw, {"AttributeName", "Attribute", "AttributeOwner"},
                   "modifying attribute")
    field = _mapping(raw["Attribute"], {"Path", "ResolvedOwner"}, "attribute field")
    _require(type(raw["AttributeName"]) is str and raw["AttributeName"] == ""
             and raw["AttributeOwner"] is None and field["ResolvedOwner"] is None
             and not _sequence(field["Path"], "attribute path"),
             "modifying-attribute predicates are unsupported")


def parse_application_immunity_queries(raw_tuple):
    """Validate every raw field before returning alias-free immutable queries."""
    result = []
    for raw in _sequence(raw_tuple, "application immunity queries"):
        raw = _mapping(raw, _EFFECT_QUERY_FIELDS, "effect query")
        delegate = _mapping(raw["CustomMatchDelegate_BP"], {"Object", "FunctionName"},
                            "custom match delegate")
        _require(delegate["Object"] is None and type(delegate["FunctionName"]) is str
                 and delegate["FunctionName"] == "None", "custom match delegates are unsupported")
        owning = _tag_query(raw["OwningTagQuery"])
        for key in ("EffectTagQuery", "SourceTagQuery", "SourceAggregateTagQuery"):
            _require(_tag_query(raw[key]) is None, "nonempty " + key + " is unsupported")
        _unused_attribute(raw["ModifyingAttribute"])
        _require(raw["EffectSource"] is None and raw["EffectDefinition"] is None,
                 "effect-source and definition predicates are unsupported")
        result.append(ApplicationImmunityQuery(owning))
    return tuple(result)


def _effect_tags(value):
    if value is None:
        return None
    _require(type(value) in (tuple, list, set, frozenset),
             "incoming effect tags require an explicit container or unknown None")
    return frozenset(_tag(tag) for tag in value)


def query_blocks(parsed, *, asset_tags, granted_tags):
    """Match any nonempty query against explicit incoming asset ∪ granted tags.

    Callers must separately authenticate an active, uninhibited immunity owner.
    The result is pure: no effects, statuses, events, resources or RNG mutate.
    """
    _require(type(parsed) is tuple, "parsed application queries must be a tuple")
    for query in parsed:
        _require(type(query) is ApplicationImmunityQuery, "invalid parsed query type")
        _owning_tags(getattr(query, "owning_tags", object()))
    assets = _effect_tags(asset_tags)
    granted = _effect_tags(granted_tags)
    predicates = tuple(query.owning_tags for query in parsed if query.owning_tags)
    if not predicates:
        return False
    if assets is None or granted is None:
        raise UnknownEffectTags("incoming asset and granted tags must both be known")
    incoming = assets | granted
    return any(actual == required or actual.startswith(required + ".")
               for tags in predicates for required in tags for actual in incoming)
