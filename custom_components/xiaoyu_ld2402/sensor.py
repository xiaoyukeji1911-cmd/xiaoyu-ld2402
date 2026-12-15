"""Distance and diagnostics from the LD2402's vendor cluster."""

from dataclasses import dataclass

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfInformation, UnitOfLength, UnitOfTime

from .const import (Attr, CALIBRATION_FACTORS, CALIBRATION_INTERFERENCE, CALIBRATION_STATUS, CONFIG_STATUS,
                    POWER_INTERFERENCE, SOURCE, SOURCE_MODE, STAGE_STATUS, TARGET_STATE, UNKNOWN_AGE,
                    calibration_request)
from .entity import RadarEntity, register_entities


@dataclass(frozen=True)
class SensorSpec:
    key: str
    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    options: dict[int, str] | None = None
    enabled: bool = True


SENSORS = {
    Attr.DISTANCE: SensorSpec("distance", UnitOfLength.CENTIMETERS, SensorDeviceClass.DISTANCE),
    Attr.SOURCE: SensorSpec("source", options=SOURCE),
    Attr.FIRMWARE: SensorSpec("radar_firmware"),
    Attr.CONFIG_STATUS: SensorSpec("config_status", options=CONFIG_STATUS),
    Attr.SETTINGS_WRITE: SensorSpec("settings_write", options=STAGE_STATUS),
    Attr.SETTINGS_SAVE: SensorSpec("settings_save", options=STAGE_STATUS),
    Attr.SETTINGS_READBACK: SensorSpec("settings_readback", options=STAGE_STATUS),
    Attr.CONFIG_REVISION: SensorSpec("config_revision", enabled=False),
    Attr.HOLD_SECONDS: SensorSpec("actual_hold", UnitOfTime.SECONDS, SensorDeviceClass.DURATION),
    Attr.MAX_RANGE_DM: SensorSpec("actual_range", UnitOfLength.METERS, SensorDeviceClass.DISTANCE),
    Attr.LAST_FRAME_AGE: SensorSpec("last_frame_age", UnitOfTime.MILLISECONDS, SensorDeviceClass.DURATION, enabled=False),
    Attr.RX_BYTES: SensorSpec("rx_bytes", UnitOfInformation.BYTES, SensorDeviceClass.DATA_SIZE, enabled=False),
    Attr.FRAME_COUNT: SensorSpec("frame_count", enabled=False),
    Attr.RX_GPIO: SensorSpec("rx_gpio", enabled=False),
    Attr.TX_GPIO: SensorSpec("tx_gpio", enabled=False),
    Attr.SOURCE_MODE: SensorSpec("source_mode", options=SOURCE_MODE, enabled=False),
    Attr.ENGINEERING_SECONDS: SensorSpec("engineering_remaining", UnitOfTime.SECONDS, SensorDeviceClass.DURATION, enabled=False),
    Attr.TARGET_STATE: SensorSpec("target_state", options=TARGET_STATE),
    Attr.RADAR_SERIAL: SensorSpec("radar_serial", enabled=False),
    Attr.MOTION_ENERGY: SensorSpec("motion_energy", enabled=False),
    Attr.STATIC_ENERGY: SensorSpec("static_energy", enabled=False),
    Attr.CALIBRATION_STATUS: SensorSpec("calibration_status", options=CALIBRATION_STATUS),
    Attr.CALIBRATION_PROGRESS: SensorSpec("calibration_progress", PERCENTAGE),
    Attr.CALIBRATION_INTERFERENCE: SensorSpec("calibration_interference", options=CALIBRATION_INTERFERENCE),
    Attr.CALIBRATION_INTERFERENCE_GATES: SensorSpec("calibration_interference_gates"),
    Attr.POWER_INTERFERENCE: SensorSpec("power_interference", options=POWER_INTERFERENCE),
    Attr.MOTION_THRESHOLD: SensorSpec("motion_threshold"),
    Attr.MICRO_THRESHOLD: SensorSpec("micro_threshold"),
}

ENERGY_ATTRIBUTES = (Attr.MOTION_ENERGY, Attr.STATIC_ENERGY)
GATE_ARRAY_ATTRIBUTES = (*ENERGY_ATTRIBUTES, Attr.MOTION_THRESHOLD, Attr.MICRO_THRESHOLD)


class RadarSensor(RadarEntity, SensorEntity):
    def __init__(self, coordinator, attr: Attr, spec: SensorSpec) -> None:
        super().__init__(coordinator, attr, spec.key, enabled=spec.enabled)
        self.spec = spec
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_device_class = SensorDeviceClass.ENUM if spec.options else spec.device_class
        self._attr_options = list(spec.options.values()) if spec.options else None
        if attr == Attr.DISTANCE:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        value = self.radar_value
        if self.radar_attribute == Attr.DISTANCE and self.coordinator.data.values.get(Attr.DATA_VALID) is not True:
            return None
        if self.radar_attribute == Attr.LAST_FRAME_AGE and value == UNKNOWN_AGE:
            return None
        if (self.radar_attribute in (Attr.HOLD_SECONDS, Attr.MAX_RANGE_DM)
                and self.coordinator.data.values.get(Attr.SETTINGS_VALID) is not True):
            return None
        if self.radar_attribute == Attr.MAX_RANGE_DM:
            return value / 10 if type(value) is int else None
        if self.radar_attribute in GATE_ARRAY_ATTRIBUTES:
            gates = self._gate_values
            return max(gates) if gates is not None else None
        if self.radar_attribute == Attr.CALIBRATION_PROGRESS:
            return value if type(value) is int and 0 <= value <= 100 else None
        if self.radar_attribute == Attr.CALIBRATION_INTERFERENCE_GATES:
            return value.bit_count() if type(value) is int and 0 <= value <= 0xFFFF else None
        if self.spec.options is not None:
            return self.spec.options.get(value) if type(value) is int else None
        return value if type(value) in (int, str) else None

    @property
    def _gate_values(self) -> list[int] | None:
        if (self.radar_attribute in ENERGY_ATTRIBUTES
                and self.coordinator.data.values.get(Attr.ENERGY_VALID) is not True):
            return None
        values = self.radar_value
        if (isinstance(values, list) and len(values) == 16
                and all(type(value) is int and 0 <= value <= 0xFFFFFFFF for value in values)):
            return values
        return None

    @property
    def extra_state_attributes(self):
        if self.radar_attribute in GATE_ARRAY_ATTRIBUTES and (gates := self._gate_values) is not None:
            return {"gates": gates}
        value = self.radar_value
        if self.radar_attribute == Attr.CALIBRATION_INTERFERENCE_GATES and type(value) is int and 0 <= value <= 0xFFFF:
            return {"gate_mask": value, "gates": [gate for gate in range(16) if value & (1 << gate)]}
        if self.radar_attribute in (Attr.CALIBRATION_INTERFERENCE, Attr.POWER_INTERFERENCE) and type(value) is int:
            return {"code": value}
        return None


class CalibrationCondition(RadarEntity, SensorEntity):
    """Show what is blocking the button, independently of the previous result."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["read_only", "unsupported", "no_serial", "uart", "engineering",
                     "stale", "busy", "running", "ready"]

    def __init__(self, coordinator) -> None:
        # DATA_VALID is part of the base footprint even on old firmware.
        super().__init__(coordinator, Attr.DATA_VALID, "calibration_condition")

    @property
    def native_value(self):
        return self.coordinator.calibration_condition

    @property
    def extra_state_attributes(self):
        # An accepted request is not evidence that calibration completed.
        values = self.coordinator.data.values
        if values.get(Attr.CALIBRATION_STATUS) != 2:
            return {}
        for level in CALIBRATION_FACTORS:
            if values.get(Attr.CALIBRATION_REQUEST) == calibration_request(level):
                return {"last_completed_level": level}
        return {}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    factories = {attr: lambda attr=attr, spec=spec: RadarSensor(coordinator, attr, spec)
                 for attr, spec in SENSORS.items()}
    factories[Attr.DATA_VALID] = lambda: CalibrationCondition(coordinator)
    register_entities(entry, async_add_entities, factories)
