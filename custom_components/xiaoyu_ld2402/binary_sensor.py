"""LD2402 diagnostics with on/off values."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory

from .const import Attr
from .entity import RadarEntity, register_entities

SENSORS = {
    Attr.DATA_VALID: ("data_valid", True),
    Attr.UART_READY: ("uart_ready", True),
    Attr.SETTINGS_VALID: ("settings_valid", True),
    Attr.RAW_GPIO: ("raw_gpio", False),
    Attr.ENGINEERING_ACTIVE: ("engineering_active", False),
    Attr.ENERGY_VALID: ("energy_valid", False),
}


class RadarBinarySensor(RadarEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        value = self.radar_value
        return value if type(value) is bool else None


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    factories = {attr: lambda attr=attr, key=key, enabled=enabled: RadarBinarySensor(
        coordinator, attr, key, enabled=enabled) for attr, (key, enabled) in SENSORS.items()}
    register_entities(entry, async_add_entities, factories)
