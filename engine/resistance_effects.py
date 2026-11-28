"""Fight-owned proportional resistance auras (161.46)."""
from __future__ import annotations

from engine.hexgrid import distance
from engine.unit import StatusEffect

_AURAS = {
    "item_TFT_Item_IonicSpark": ("MRShred", "shred_pct", "ionic_spark_shred"),
    "item_TFT_Item_SpectralGauntlet": ("ARReductionAmount", "sunder_pct", "evenshroud_sunder"),
}
_SOURCES = {"ionic_spark_shred", "evenshroud_sunder"}


class ResistanceEffects:
    def __init__(self, sim):
        self.sim = sim
        self.providers = []
        for unit in sim.units:
            self.register_unit(unit)

    def register_unit(self, unit):
        for index, item in enumerate(unit.items):
            spec = _AURAS.get(item.effect_id)
            if spec is None:
                continue
            key, field, label = spec
            fraction = float(item.params.get(key, 0)) / 100
            radius = int(item.params.get("HexRange", 0))
            if fraction > 0:
                self.providers.append((unit, unit._combat_generation, index, field, fraction, radius, label))

    def refresh(self):
        if not self.providers:
            return
        for target in self.sim.units:
            wanted = []
            for source, generation, index, field, fraction, radius, label in self.providers:
                if (source._combat_generation == generation and source.alive and target.alive
                        and source.team != target.team and source.position is not None and target.position is not None
                        and distance(source.position, target.position) <= radius):
                    wanted.append((source.uid, index, field, fraction, label))
            existing = [(s.provider_uid, s.item_index, "shred_pct" if s.shred_pct else "sunder_pct", s.shred_pct or s.sunder_pct, s.source)
                        for s in target.status_effects if s.source in _SOURCES]
            if existing == wanted:
                continue
            target.status_effects = [s for s in target.status_effects if s.source not in _SOURCES]
            for uid, index, field, fraction, label in wanted:
                target.status_effects.append(StatusEffect(label, provider_uid=uid, item_index=index, **{field: fraction}))
            target._invalidate()
