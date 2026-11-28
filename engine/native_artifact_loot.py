"""Physical artifact ground requests; spawning carries no collection credit."""

from dataclasses import dataclass, replace

from engine import native_loot as loot
from engine.native_artifacts import UnknownArtifactContext, freeze_json


@dataclass(frozen=True)
class ArtifactLootRequest:
    command_uid: str
    item_instance_uid: int
    owner_army_uid: int
    combat_epoch: int
    loot_key: str
    count: int
    position: object
    source_kind: str
    source_payload: object

    def __post_init__(self):
        for name in ("command_uid", "loot_key", "source_kind"):
            if type(getattr(self, name)) is not str or not getattr(self, name):
                raise ValueError("artifact loot request requires explicit identity")
        for name in ("item_instance_uid", "owner_army_uid", "combat_epoch"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                raise ValueError("artifact loot request requires strict identity")
        if type(self.count) is not int or not 1 <= self.count <= 2**31 - 1:
            raise ValueError("artifact loot count requires positive int32")
        from collections.abc import Mapping

        from engine.hexgrid import Hex

        if type(self.position) is not Hex or not isinstance(
            self.source_payload, Mapping
        ):
            raise ValueError("artifact loot source position/payload is unknown")
        object.__setattr__(self, "source_payload", freeze_json(self.source_payload))


def _orb_key(policy, reference):
    if type(reference) is not str or not reference.startswith("/"):
        raise ValueError("artifact loot requires actual source reference")
    matches = [
        key
        for key in policy.orbs
        if key == reference or key.partition(".")[0] == reference
    ]
    if len(matches) != 1:
        raise UnknownArtifactContext(
            "artifact loot source reference is unknown or ambiguous"
        )
    return matches[0]


def prepare_request(data, command, view, *, position):
    """Pure source/capability check; read-only ghost views produce no requests."""
    if type(view.economic_authority) is not bool:
        raise ValueError("artifact loot economic authority must be explicit")
    policy = data.loot_rules
    if policy is None:
        raise UnknownArtifactContext("artifact loot policy is unobserved")
    payload = command.payload
    if command.kind == "spawn_gold_coins":
        if set(payload) != {"count", "collection_timing"}:
            raise ValueError("artifact gold request shape differs")
        rules = data.native_armories
        routes = rules.raw.get("currency_loot_routes", {}) if rules is not None else {}
        reference = routes.get("TFTArmyAttributes.Gold")
        timing = (
            rules.native_defaults.get("loot_collection_timing", {})
            if rules is not None
            else {}
        )
        if reference is None or "Default" not in timing:
            raise UnknownArtifactContext("artifact currency loot route is unobserved")
        if type(payload["collection_timing"]) is not int:
            raise ValueError("artifact collection timing requires strict enum")
        if payload["collection_timing"] != timing["Default"]:
            raise UnknownArtifactContext(
                "artifact immediate collection protocol is unsupported"
            )
        count = payload["count"]
    elif command.kind == "spawn_loot":
        if set(payload) != {"loot_data", "placement_params", "placement_mode"}:
            raise ValueError("artifact loot placement request shape differs")
        if type(payload["placement_mode"]) is not int or payload[
            "placement_mode"
        ] not in (0, 1):
            raise ValueError("artifact loot placement mode differs")
        # Complete source placement metadata is retained; no random position is
        # selected here and the enum is never interpreted as CollectionTiming.
        from collections.abc import Mapping

        if not isinstance(payload["placement_params"], Mapping):
            raise ValueError("artifact loot requires typed placement parameters")
        reference, count = payload["loot_data"], 1
    else:
        raise ValueError("artifact world request kind differs")
    if type(count) is not int or count < 1 or count > 2**31 - 1:
        raise ValueError("artifact loot count requires positive int32")
    key = _orb_key(policy, reference)
    if not view.economic_authority:
        return None
    return ArtifactLootRequest(
        command.command_uid,
        command.item_instance_uid,
        view.instance.owner_army_uid,
        command.combat_epoch,
        key,
        count,
        position,
        command.kind,
        freeze_json(payload),
    )


def project_requests(policy, state, requests, *, owner_army_uid):
    """Pure once-only enqueue, after the coordinator authenticates its result."""
    loot._admit(policy, state)
    if (
        type(owner_army_uid) is not int
        or state.owner_id != owner_army_uid
        or type(state.owner_id) is not int
    ):
        raise ValueError("artifact loot actual owner differs")
    requests = tuple(requests)
    if any(
        type(row) is not ArtifactLootRequest
        or row.owner_army_uid != owner_army_uid
        or row.loot_key not in policy.orbs
        or type(row.count) is not int
        or row.count < 1
        for row in requests
    ):
        raise ValueError("artifact loot request cohort differs")
    ids = [row.command_uid for row in requests]
    if len(ids) != len(set(ids)):
        raise ValueError("artifact loot repeated command in cohort")
    result = state
    for row in requests:
        receipt = "artifact-ground:" + row.command_uid
        if receipt in result.receipts:
            continue
        for _ in range(row.count):
            result = loot._enqueue(result, row.loot_key, tracked=False)
        result = replace(
            result, receipts=(*result.receipts, receipt), revision=result.revision + 1
        )
    return result
