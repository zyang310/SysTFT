"""Source-native hostile damage admission over known original-actor tag facts.

Prepared combat identities and opposing teams project native TFTActor ownership
and AreEnemyActors. Unknown legacy labels and source-less environmental packets
supply no native source-ASC claim. Execute's separate health setter is unrelated.
"""

from engine.native_damage import tag_matches


def enemy_invulnerable(sim, source, target):
    if source is None:
        return False
    required = "Combat.Status.InvulnerableToEnemies"
    protected = any(
        status.native_granted_tags is not None
        and not status.expired
        and tag_matches(status.native_granted_tags, required)
        for status in target.status_effects
    )
    if not protected:
        for port in getattr(sim, "_native_artifact_ports", ()):
            if port._original(target.uid) is not target:
                continue
            if any(
                original is target
                and generation == target._combat_generation
                and tag_matches(tags, required)
                for original, generation, _, tags in port._loose_tags.values()
            ):
                protected = True
                break
    return (
        protected
        and sim._native_event_actor_current(source)
        and sim._native_event_actor_current(target)
        and source.team != target.team
    )
