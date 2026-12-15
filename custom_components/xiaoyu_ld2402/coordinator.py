"""Read back radar settings while reusing Matter's telemetry subscription."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import MatterApi, MatterApiError, RadarNode, attribute_path, check_write_status
from .const import (Attr, CONF_ENABLE_WRITES, CONF_ENDPOINT, CONF_ENTITY_NODE_ID,
                    CONF_FABRIC, CONF_NODE_ID, CONF_SERIAL, DOMAIN, FRESH_ATTRIBUTES,
                    REFRESH_SECONDS, SETTINGS, SETTING_STAGES, WRITE_CONFIRM_INTERVAL, WRITE_CONFIRM_SECONDS,
                    WRITABLE_RANGES, DEFAULT_SENSITIVITY, calibration_condition,
                    calibration_ready, recovery_ready)

_LOGGER = logging.getLogger(__name__)


class RadarCoordinator(DataUpdateCoordinator[RadarNode]):
    """Keep reads/writes serialized and display confirmed device values."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, always_update=False,
                         update_interval=timedelta(seconds=REFRESH_SECONDS))
        self.entry = entry
        self.api = MatterApi(async_get_clientsession(hass), entry.data[CONF_URL])
        self.node_id = entry.data[CONF_NODE_ID]
        self.entity_node_id = entry.data.get(CONF_ENTITY_NODE_ID, self.node_id)
        self.endpoint = entry.data[CONF_ENDPOINT]
        self.serial = entry.data[CONF_SERIAL]
        self.fabric = entry.data[CONF_FABRIC]
        self.writes_enabled = entry.options.get(CONF_ENABLE_WRITES, False)
        self.sensitivity = DEFAULT_SENSITIVITY
        self._write_lock = asyncio.Lock()
        self._identity_checked = False

    @property
    def calibration_condition(self) -> str:
        condition = calibration_condition(self.data.values)
        if condition in ("unsupported", "running"):
            return condition
        if not self.serial:
            return "no_serial"
        if not self.writes_enabled:
            return "read_only"
        return condition

    async def _get_node(self) -> RadarNode:
        try:
            node = RadarNode.from_server(await self.api.request(
                "get_node", node_id=self.node_id, expected_fabric=self.fabric))
        except MatterApiError:
            node = None
        if (node is not None and node.node_id == self.node_id and node.endpoint == self.endpoint
                and node.serial == self.serial and node.available):
            return node
        if not self.serial:
            raise MatterApiError("The commissioned LD2402 identity or endpoint changed")
        nodes = await self.api.request("get_nodes", only_available=False, expected_fabric=self.fabric)
        if not isinstance(nodes, list):
            raise MatterApiError("Matter Server returned an invalid node list")
        matches = [radar for item in nodes if (radar := RadarNode.from_server(item))
                   and radar.serial == self.serial and radar.available]
        if len(matches) > 1:
            raise MatterApiError("More than one online LD2402 has this serial number; select the correct device manually")
        if not matches:
            if node is not None and node.serial == self.serial and node.endpoint == self.endpoint:
                return node  # Keep diagnostic entities unavailable while the device is offline.
            raise MatterApiError("The commissioned LD2402 could not be rediscovered on this fabric")
        node = matches[0]
        self._identity_checked = False
        self.node_id, self.endpoint = node.node_id, node.endpoint
        if (self.entry.data[CONF_NODE_ID] != self.node_id
                or self.entry.data[CONF_ENDPOINT] != self.endpoint):
            # Preserve the old entity/device registry identifiers and history.
            data = {**self.entry.data, CONF_ENTITY_NODE_ID: self.entity_node_id,
                    CONF_NODE_ID: self.node_id, CONF_ENDPOINT: self.endpoint}
            self.hass.config_entries.async_update_entry(self.entry, data=data)
        return node

    async def _read_device(self, node: RadarNode, attributes: tuple[Attr, ...], *,
                           verify_identity: bool = False, optional: tuple[Attr, ...] = ()) -> RadarNode:
        if not node.available:
            raise MatterApiError("The selected LD2402 is offline")
        attributes = tuple(attr for attr in attributes if attr in node.values or attr in node.stage_attributes)
        if not attributes:
            raise MatterApiError("The selected LD2402 does not expose the requested settings")
        paths = [attribute_path(node.endpoint, attr) for attr in attributes]
        if verify_identity:
            paths += ["0/40/3", "0/40/15", f"{node.endpoint}/29/0", f"{node.endpoint}/29/1"]
        extra = {stage: attribute_path(node.endpoint, stage) for stage in optional}
        try:
            result = await self.api.request(
                "read_attribute", node_id=node.node_id, expected_fabric=self.fabric,
                attribute_path=[*paths, *extra.values()])
        except MatterApiError:
            # Some servers reject a whole batch containing unregistered paths.
            # Retry only the base read, never a write or a write confirmation.
            if not extra:
                raise
            return await self._read_device(node, attributes, verify_identity=verify_identity)
        if isinstance(result, dict):
            attributes += tuple(stage for stage, path in extra.items() if type(result.get(path)) is int)
        return node.with_readback(result, attributes, verify_identity=verify_identity)

    async def _fresh_node(self, *, verify_identity: bool = False) -> RadarNode:
        node = await self._get_node()
        if not node.available:
            self._identity_checked = False
            return node
        node = await self._read_device(
            node, FRESH_ATTRIBUTES, verify_identity=verify_identity or not self._identity_checked,
            optional=node.stage_attributes,
        )
        self._identity_checked = True
        return node

    async def _async_update_data(self) -> RadarNode:
        async with self._write_lock:
            try:
                return await self._fresh_node()
            except MatterApiError as err:
                raise UpdateFailed(str(err)) from err

    async def async_recover_radar(self) -> None:
        """Read the current request token immediately before the one-shot write."""
        await self.async_set_radar_attribute(Attr.RECOVERY_REQUEST, None)

    async def async_set_radar_attribute(self, attr: Attr, value: int | None) -> None:
        if not self.writes_enabled or attr not in WRITABLE_RANGES:
            raise HomeAssistantError("Xiaoyu parameter writes are disabled")
        if not self.serial:
            raise HomeAssistantError("The device has no verified Matter serial number")
        minimum, maximum = WRITABLE_RANGES[attr]
        if attr != Attr.RECOVERY_REQUEST and (type(value) is not int or not minimum <= value <= maximum):
            raise HomeAssistantError(f"Allowed values are {minimum}–{maximum}")
        if attr == Attr.CALIBRATION_REQUEST and any(
            not 10 <= (value >> shift) & 0xFF <= 200 for shift in (0, 8, 16)
        ):
            raise HomeAssistantError("Calibration factors must be between 1.0 and 20.0")

        async with self._write_lock:
            try:
                node = await self._fresh_node(verify_identity=True)
                if not node.available or attr not in node.values:
                    raise MatterApiError("This parameter is unavailable on the selected LD2402")
                if attr in SETTINGS:
                    if (node.values.get(Attr.CONFIG_STATUS) == 1
                            or node.values.get(Attr.CALIBRATION_STATUS) == 1
                            or node.values.get(Attr.ENGINEERING_ACTIVE) is True
                            or node.values.get(Attr.ENGINEERING_SECONDS)):
                        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="settings_busy")
                    if (node.values.get(Attr.SETTINGS_VALID) is not True
                            or type(node.values.get(Attr.CONFIG_REVISION)) is not int
                            or type(node.values.get(Attr.CONFIG_STATUS)) is not int):
                        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="settings_not_ready")
                if attr == Attr.CALIBRATION_REQUEST and not calibration_ready(node.values):
                    raise MatterApiError("Wait for valid UART data and end other radar operations before calibration")
                if attr == Attr.RECOVERY_REQUEST:
                    if not recovery_ready(node.values):
                        raise MatterApiError("Wait for identified UART pins and end other radar operations before recovery")
                    node = await self._read_device(node, (Attr.RECOVERY_REQUEST,))
                    token = node.values.get(Attr.RECOVERY_REQUEST)
                    if type(token) is not int or not 0 <= token <= 0xFFFFFFFF:
                        raise MatterApiError("The radar returned an invalid recovery request token")
                    value = token + 1 if token < 0xFFFFFFFF else 1
                path = attribute_path(node.endpoint, attr)
                reply = await self.api.request("write_attribute", node_id=node.node_id, attribute_path=path,
                                               value=value, expected_fabric=self.fabric)
                check_write_status(reply)
                # A successful write only confirms enqueueing. Use fresh device
                # values plus a new revision, never the server's cached revision.
                if attr in SETTINGS:
                    await self._confirm_settings(node, attr, value)
                    return
                async with asyncio.timeout(WRITE_CONFIRM_SECONDS):
                    await self._confirm_write(node, attr, value)
            except MatterApiError as err:
                raise HomeAssistantError(str(err)) from err
            except TimeoutError as err:
                raise HomeAssistantError("The radar has not confirmed this operation; check its apply status before retrying") from err

    async def _confirm_settings(self, before: RadarNode, attr: Attr, value: int) -> None:
        """Confirm range or hold time. Never resend a write after an ambiguous result."""
        # Old firmware and some servers expose none of the three stages. If
        # any are advertised, require all three in the same fresh response.
        staged = bool(before.stage_attributes) or any(stage in before.values for stage in SETTING_STAGES)
        attributes = (attr, Attr.CONFIG_STATUS, Attr.CONFIG_REVISION, Attr.SETTINGS_VALID)
        if staged:
            attributes += SETTING_STAGES
        matched = False
        delay = WRITE_CONFIRM_INTERVAL
        previous = before.values[Attr.CONFIG_REVISION]
        pending_seen = False
        error_reports = 0
        try:
            async with asyncio.timeout(WRITE_CONFIRM_SECONDS):
                while True:
                    node = await self._read_device(before, attributes)
                    self.async_set_updated_data(node)
                    values = node.values
                    status = values[Attr.CONFIG_STATUS]
                    revision = values[Attr.CONFIG_REVISION]
                    matched = (values[Attr.SETTINGS_VALID] is True
                               and type(values[attr]) is int and values[attr] == value)
                    stages_ok = not staged or all(
                        type(values.get(stage)) is int and values[stage] == 2 for stage in SETTING_STAGES
                    )
                    if (matched and stages_ok and type(status) is int and status == 2
                            and type(revision) is int and revision != previous):
                        return
                    # A previous calibration can leave the shared status in
                    # error. Wait for evidence of this operation and allow
                    # staggered reports to settle. Periodic refresh continues
                    # after this call, including recovery of the actual value.
                    pending_seen |= status == 1
                    new_error = status == 3 and (pending_seen or before.values[Attr.CONFIG_STATUS] != 3)
                    error_reports = error_reports + 1 if new_error else 0
                    if error_reports >= 3:
                        break
                    await asyncio.sleep(delay)
                    delay = min(2.0, delay * 2)
        except TimeoutError:
            pass
        except MatterApiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="settings_no_reply") from err
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="settings_current_only" if matched else "settings_unconfirmed",
        )

    async def _confirm_write(self, before: RadarNode, attr: Attr, value: int) -> None:
        attributes = (attr, Attr.CONFIG_STATUS, Attr.CONFIG_REVISION, Attr.SETTINGS_VALID,
                      Attr.ENGINEERING_ACTIVE, Attr.CALIBRATION_STATUS)
        if attr == Attr.RECOVERY_REQUEST:
            attributes += (Attr.DATA_VALID, Attr.UART_READY)
        pending_seen = False
        while True:
            node = await self._read_device(before, attributes)
            self.async_set_updated_data(node)
            values = node.values
            revision = values.get(Attr.CONFIG_REVISION)
            previous = before.values.get(Attr.CONFIG_REVISION)
            new_revision = (type(revision) is int and type(previous) is int and revision != previous)
            status = values.get(Attr.CONFIG_STATUS)
            pending_seen |= status == 1
            if attr == Attr.CALIBRATION_REQUEST:
                # Generation runs for much longer than a HA button service call.
                # Confirm that this request started; completion remains diagnostic state.
                if values.get(Attr.CALIBRATION_STATUS) == 1 and values.get(attr) == value:
                    return
            elif status == 2 and new_revision:
                if attr == Attr.RECOVERY_REQUEST:
                    if (values.get(attr) == value and values.get(Attr.SETTINGS_VALID) is True
                            and values.get(Attr.UART_READY) is True):
                        return
                elif attr == Attr.ENGINEERING_SECONDS:
                    actual = values.get(attr)
                    if ((value == 0 and actual == 0 and values.get(Attr.ENGINEERING_ACTIVE) is False)
                            or (type(actual) is int and 0 < actual <= value
                                and values.get(Attr.ENGINEERING_ACTIVE) is True)):
                        return
            if attr == Attr.SOURCE_MODE and new_revision and values.get(attr) == value:
                return
            if (status == 3 and (pending_seen or before.values.get(Attr.CONFIG_STATUS) != 3)):
                raise MatterApiError("The radar failed to apply or read back this operation")
            if (attr == Attr.CALIBRATION_REQUEST and values.get(Attr.CALIBRATION_STATUS) == 3
                    and before.values.get(Attr.CALIBRATION_STATUS) != 3):
                raise MatterApiError("The radar failed to start threshold generation")
            await asyncio.sleep(WRITE_CONFIRM_INTERVAL)
