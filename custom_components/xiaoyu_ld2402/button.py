"""Start LD2402 empty-room calibration by explicit request."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory

from .const import Attr, calibration_request, recovery_ready
from .entity import RadarEntity, register_entities


class RadarCalibrationButton(RadarEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, Attr.CALIBRATION_REQUEST, "calibrate_thresholds")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.calibration_condition == "ready"

    async def async_press(self) -> None:
        await self.coordinator.async_set_radar_attribute(
            Attr.CALIBRATION_REQUEST, calibration_request(self.coordinator.sensitivity)
        )


class RadarRecoveryButton(RadarEntity, ButtonEntity):
    """Request normal UART mode and verified readback without erasing settings."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, Attr.RECOVERY_REQUEST, "recover_communication")

    @property
    def available(self) -> bool:
        return super().available and recovery_ready(self.coordinator.data.values)

    async def async_press(self) -> None:
        await self.coordinator.async_recover_radar()


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    coordinator = entry.runtime_data
    # Show supported calibration controls even in read-only mode. Availability
    # and the coordinator's fresh pre-write checks independently block writes.
    factories = {Attr.CALIBRATION_REQUEST: lambda: RadarCalibrationButton(coordinator)}
    if coordinator.writes_enabled and coordinator.serial:
        factories[Attr.RECOVERY_REQUEST] = lambda: RadarRecoveryButton(coordinator)
    register_entities(entry, async_add_entities, factories)
