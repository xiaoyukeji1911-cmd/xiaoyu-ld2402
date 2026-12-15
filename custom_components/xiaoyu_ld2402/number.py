"""Validated LD2402 parameter writes."""

import math

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfLength, UnitOfTime
from homeassistant.exceptions import HomeAssistantError

from .const import Attr, CALIBRATION_FACTORS, WRITABLE_RANGES
from .entity import RadarEntity, register_entities

NUMBERS = {
    Attr.HOLD_SECONDS: ("hold_time", UnitOfTime.SECONDS, NumberDeviceClass.DURATION, 1, True),
    Attr.MAX_RANGE_DM: ("max_range", UnitOfLength.METERS, NumberDeviceClass.DISTANCE, 10, True),
    Attr.ENGINEERING_SECONDS: ("engineering_time", UnitOfTime.SECONDS, NumberDeviceClass.DURATION, 1, False),
}


class CalibrationSensitivity(RadarEntity, RestoreNumber):
    """A per-radar HA preset. Neither restoring nor changing it writes to Matter."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = min(CALIBRATION_FACTORS)
    _attr_native_max_value = max(CALIBRATION_FACTORS)
    _attr_native_step = 1

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, Attr.CALIBRATION_REQUEST, "calibration_sensitivity")

    @staticmethod
    def _valid(value) -> bool:
        return type(value) in (int, float) and value in CALIBRATION_FACTORS

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        previous = await self.async_get_last_number_data()
        if previous is not None and self._valid(previous.native_value):
            self.coordinator.sensitivity = int(previous.native_value)

    @property
    def native_value(self) -> int:
        return self.coordinator.sensitivity

    @property
    def extra_state_attributes(self):
        trigger, hold, micro = CALIBRATION_FACTORS[self.native_value]
        return {"next_trigger_factor": trigger / 10, "next_hold_factor": hold / 10,
                "next_micro_motion_factor": micro / 10}

    async def async_set_native_value(self, value: float) -> None:
        if not self._valid(value):
            raise HomeAssistantError("Select a sensitivity level from 1 to 5")
        self.coordinator.sensitivity = int(value)
        self.async_write_ha_state()


class RadarNumber(RadarEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator, attr: Attr, spec: tuple) -> None:
        key, unit, device_class, self.scale, enabled = spec
        super().__init__(coordinator, attr, key, enabled=enabled)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        minimum, maximum = WRITABLE_RANGES[attr]
        self._attr_native_min_value = minimum / self.scale
        self._attr_native_max_value = maximum / self.scale
        self._attr_native_step = 1 / self.scale

    @property
    def available(self) -> bool:
        if self.radar_attribute in (Attr.HOLD_SECONDS, Attr.MAX_RANGE_DM):
            return super().available and self.coordinator.data.values.get(Attr.SETTINGS_VALID) is True
        return super().available

    @property
    def native_value(self) -> float | None:
        value = self.radar_value
        return value / self.scale if type(value) is int else None

    async def async_set_native_value(self, value: float) -> None:
        scaled = value * self.scale
        if not math.isfinite(scaled) or not math.isclose(scaled, round(scaled), rel_tol=0, abs_tol=1e-8):
            raise HomeAssistantError(f"Use a step of {1 / self.scale:g}")
        await self.coordinator.async_set_radar_attribute(self.radar_attribute, round(scaled))


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    factories = {Attr.CALIBRATION_REQUEST: lambda: CalibrationSensitivity(coordinator)}
    if coordinator.writes_enabled and coordinator.serial:
        factories.update({attr: lambda attr=attr, spec=spec: RadarNumber(coordinator, attr, spec)
                          for attr, spec in NUMBERS.items()})
    register_entities(entry, async_add_entities, factories)
