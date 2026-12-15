"""Read LD2402 state through the existing Matter Server WebSocket."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import json
from typing import Any
from uuid import uuid4

import aiohttp
from yarl import URL

from .const import Attr, CLUSTER, SETTING_STAGES


class MatterApiError(Exception):
    """Matter Server rejected an operation or could not be reached."""


def normalize_url(value: str) -> str:
    """Use a local Matter Server endpoint without credentials in the URL."""
    try:
        url = URL(value.strip())
        if (url.scheme not in ("ws", "wss") or not url.host or url.user is not None
                or url.query_string or url.fragment):
            raise ValueError
        if url.path in ("", "/"):
            url = url.with_path("/ws")
        if not url.path.rstrip("/").endswith("/ws"):
            raise ValueError
        return str(url)
    except (ValueError, TypeError) as err:
        raise ValueError("Expected a Matter Server ws:// or wss:// URL ending in /ws") from err


def attribute_path(endpoint: int, attribute: int) -> str:
    """Return a decimal Matter Server attribute path."""
    return f"{endpoint}/{CLUSTER}/{attribute:d}"


def advertised_stages(attributes: dict[str, Any], endpoint: int) -> tuple[Attr, ...]:
    """Older server models can drop unknown values but retain the cluster's global metadata."""
    listed = attributes.get(attribute_path(endpoint, 0xFFFB))  # AttributeList
    revision = attributes.get(attribute_path(endpoint, 0xFFFD))  # ClusterRevision
    if type(revision) is int and revision >= 5:
        return SETTING_STAGES
    if isinstance(listed, list):
        supported = {value for value in listed if type(value) is int}
        return tuple(stage for stage in SETTING_STAGES if stage in supported)
    return ()


def radar_endpoint(attributes: dict[str, Any], endpoint: int) -> bool:
    """Require the real Occupancy Sensor endpoint and its vendor cluster."""
    types = attributes.get(f"{endpoint}/29/0")
    servers = attributes.get(f"{endpoint}/29/1")
    return (isinstance(types, list) and any(
        isinstance(item, dict) and type(device_type := item.get("deviceType", item.get("0"))) is int
        and device_type == 0x0107 for item in types)
        and isinstance(servers, list) and CLUSTER in servers and 0x0406 in servers)


@dataclass(frozen=True)
class RadarNode:
    """An interviewed, standalone Xiaoyu LD2402."""

    node_id: int
    endpoint: int
    serial: str
    available: bool
    values: dict[Attr, Any]
    stage_attributes: tuple[Attr, ...] = ()

    def with_readback(self, result: Any, attributes: tuple[Attr, ...], *, verify_identity: bool = False) -> RadarNode:
        """Use values returned by the device, never a pre-read server cache."""
        paths = {attr: attribute_path(self.endpoint, attr) for attr in attributes}
        if not isinstance(result, dict) or any(path not in result for path in paths.values()):
            raise MatterApiError("The radar returned incomplete attribute readback")
        if verify_identity and (result.get("0/40/3") not in ("Xiaoyu LD2402", "Xiaoyu LD2402 Test")
                                or result.get("0/40/15") != self.serial
                                or not radar_endpoint(result, self.endpoint)):
            raise MatterApiError("The device is no longer the selected LD2402; interview it after changing firmware")
        return replace(self, values={**self.values, **{attr: result[path] for attr, path in paths.items()}})

    @classmethod
    def from_server(cls, node: Any) -> RadarNode | None:
        """Recognize standalone firmware by name and vendor attribute signature."""
        if not isinstance(node, dict) or not isinstance(attributes := node.get("attributes"), dict):
            return None
        if attributes.get("0/40/3") not in ("Xiaoyu LD2402", "Xiaoyu LD2402 Test"):
            return None
        node_id = node.get("node_id")
        if type(node_id) is not int or node_id <= 0:
            return None
        suffix = f"/{CLUSTER}/{Attr.SOURCE:d}"
        for path in attributes:
            if not isinstance(path, str) or not path.endswith(suffix):
                continue
            endpoint_id = path.partition("/")[0]
            if not endpoint_id.isascii() or not endpoint_id.isdigit():
                continue
            endpoint = int(endpoint_id)
            if not 0 < endpoint < 65535 or not radar_endpoint(attributes, endpoint):
                continue
            values = {attr: attributes[key] for attr in Attr if (key := attribute_path(endpoint, attr)) in attributes}
            if Attr.DATA_VALID in values and Attr.DISTANCE in values:
                serial = attributes.get("0/40/15")
                return cls(node_id, endpoint, serial if isinstance(serial, str) else "",
                           node.get("available") is True, values, advertised_stages(attributes, endpoint))
        return None


class MatterApi:
    """Serialize requests on a reusable local socket and match replies by ID."""

    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self.session = session
        self.url = normalize_url(url)
        self._socket: aiohttp.ClientWebSocketResponse | None = None
        self._lock = asyncio.Lock()
        self.fabric: str | None = None

    async def _close_socket(self) -> None:
        if self._socket is not None:
            await self._socket.close()
            self._socket = None
        self.fabric = None

    async def close(self) -> None:
        async with self._lock:
            await self._close_socket()

    async def _receive(self) -> dict[str, Any]:
        assert self._socket is not None
        message = await self._socket.receive()
        if message.type != aiohttp.WSMsgType.TEXT:
            raise MatterApiError("Matter Server closed the WebSocket")
        response = json.loads(message.data)
        if not isinstance(response, dict):
            raise MatterApiError("Unexpected Matter Server reply")
        return response

    async def request(self, command: str, *, expected_fabric: str | None = None, **args: Any) -> Any:
        """Send one command. A disconnected write is never retried automatically."""
        async with self._lock:
            try:
                async with asyncio.timeout(12):
                    if self._socket is None or self._socket.closed:
                        self._socket = await self.session.ws_connect(self.url, heartbeat=30)
                        server = await self._receive()
                        fabric = server.get("compressed_fabric_id")
                        if type(fabric) is not int or fabric < 0 or not server.get("schema_version"):
                            raise MatterApiError("The endpoint did not identify a Matter Server fabric")
                        self.fabric = str(fabric)
                    if expected_fabric is not None and self.fabric != expected_fabric:
                        raise MatterApiError("Matter Server fabric changed")
                    message_id = uuid4().hex
                    await self._socket.send_json({"message_id": message_id, "command": command, "args": args})
                    while True:
                        response = await self._receive()
                        if response.get("message_id") == message_id:
                            break
            except asyncio.CancelledError:
                # A timed-out write has an unknown outcome. Drop the socket and
                # never replay that write when the next refresh reconnects.
                await self._close_socket()
                raise
            except (aiohttp.ClientError, TimeoutError, ValueError, MatterApiError) as err:
                await self._close_socket()
                if isinstance(err, MatterApiError):
                    raise
                raise MatterApiError("Could not communicate with Matter Server") from err
            if "error_code" in response:
                details = response.get("details")
                raise MatterApiError(str(details) if details else f"Matter Server error {response['error_code']}")
            if "result" not in response:
                raise MatterApiError("Matter Server response has no result")
            return response["result"]


def check_write_status(result: Any) -> None:
    """Require a positive status from the single addressed endpoint."""
    if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict):
        raise MatterApiError("Matter Server did not confirm the attribute write")
    status = result[0].get("Status", result[0].get("status"))
    if type(status) is not int or status != 0:
        raise MatterApiError(f"The radar rejected the attribute write (status {status})")
