"""Optional selection of the configured LD2402 detection source."""

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .const import Attr, SOURCE_MODE
from .entity import RadarEntity, register_entities

SOURCE_CODES = {name: code for code, name in SOURCE_MODE.items()}


class RadarSourceMode(RadarEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(SOURCE_CODES)

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, Attr.SOURCE_MODE, "set_source_mode", enabled=False)

    @property
    def current_option(self) -> str | None:
        value = self.radar_value
        return SOURCE_MODE.get(value) if type(value) is int else None

    async def async_select_option(self, option: str) -> None:
        if option not in SOURCE_CODES:
            raise HomeAssistantError("Unknown radar source mode")
        await self.coordinator.async_set_radar_attribute(Attr.SOURCE_MODE, SOURCE_CODES[option])


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    if coordinator.writes_enabled and coordinator.serial:
        register_entities(entry, async_add_entities, {Attr.SOURCE_MODE: lambda: RadarSourceMode(coordinator)})
