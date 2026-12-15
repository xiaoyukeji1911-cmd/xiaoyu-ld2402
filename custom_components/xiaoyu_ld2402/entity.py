"""Entity identity and discovery shared by all LD2402 platforms."""

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import Attr, DOMAIN
from .coordinator import RadarCoordinator


class RadarEntity(CoordinatorEntity[RadarCoordinator]):
    """An attribute on the selected, already commissioned radar."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RadarCoordinator, attr: Attr, key: str, *, enabled: bool = True) -> None:
        super().__init__(coordinator)
        self.radar_attribute = attr
        identity_node = getattr(coordinator, "entity_node_id", coordinator.node_id)
        self._attr_unique_id = f"{coordinator.fabric}:{identity_node}:{key}"
        self._attr_translation_key = key
        self._attr_entity_registry_enabled_default = enabled
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coordinator.fabric}:{identity_node}")},
            name="Xiaoyu LD2402 Radar", manufacturer="Xiaoyu Technology Co., Ltd.", model="LD2402",
            serial_number=coordinator.serial or None,
        )

    @property
    def available(self) -> bool:
        return (super().available and self.coordinator.data.available
                and self.radar_attribute in self.coordinator.data.values)

    @property
    def radar_value(self):
        return self.coordinator.data.values.get(self.radar_attribute)


def register_entities(entry, async_add_entities, factories) -> None:
    """Discover more attributes after an OTA without re-adding existing entities."""
    coordinator = entry.runtime_data
    added = set()

    @callback
    def add_new() -> None:
        if not coordinator.last_update_success:
            return
        new = set(factories) & coordinator.data.values.keys() - added
        if new:
            async_add_entities([factories[attr]() for attr in sorted(new)])
            added.update(new)

    entry.async_on_unload(coordinator.async_add_listener(add_new))
    add_new()
