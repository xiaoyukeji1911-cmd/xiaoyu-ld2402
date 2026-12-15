"""Xiaoyu LD2402 companion for Home Assistant."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import RadarCoordinator

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SELECT, Platform.BUTTON)
type RadarConfigEntry = ConfigEntry[RadarCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: RadarConfigEntry) -> bool:
    coordinator = RadarCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await coordinator.api.close()
        raise
    entry.async_on_unload(entry.add_update_listener(_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RadarConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.api.close()
    return True


async def _reload_entry(hass: HomeAssistant, entry: RadarConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
