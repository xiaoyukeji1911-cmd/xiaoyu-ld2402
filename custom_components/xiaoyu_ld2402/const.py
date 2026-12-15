"""LD2402 vendor cluster contract."""

from enum import IntEnum

DOMAIN = "xiaoyu_ld2402"
CLUSTER = 0x115FFC01
CONF_NODE_ID = "node_id"
CONF_ENDPOINT = "endpoint"
CONF_ENTITY_NODE_ID = "entity_node_id"
CONF_SERIAL = "serial"
CONF_FABRIC = "fabric"
CONF_ENABLE_WRITES = "enable_writes"
DEFAULT_URL = "ws://localhost:5580/ws"
REFRESH_SECONDS = 5
WRITE_CONFIRM_SECONDS = 20
WRITE_CONFIRM_INTERVAL = 0.5


class Attr(IntEnum):
    DATA_VALID = 0x01
    DISTANCE = 0x02
    HOLD_SECONDS = 0x03
    MAX_RANGE_DM = 0x04
    FIRMWARE = 0x05
    LAST_FRAME_AGE = 0x06
    CONFIG_STATUS = 0x07
    CONFIG_REVISION = 0x08
    SETTINGS_VALID = 0x09
    SOURCE = 0x20
    RX_BYTES = 0x21
    FRAME_COUNT = 0x22
    RX_GPIO = 0x23
    TX_GPIO = 0x24
    UART_READY = 0x25
    RAW_GPIO = 0x26
    SOURCE_MODE = 0x27
    ENGINEERING_SECONDS = 0x28
    ENGINEERING_ACTIVE = 0x29
    ENERGY_VALID = 0x2A
    TARGET_STATE = 0x2B
    RADAR_SERIAL = 0x2C
    MOTION_ENERGY = 0x2D
    STATIC_ENERGY = 0x2E
    CALIBRATION_REQUEST = 0x2F
    CALIBRATION_STATUS = 0x30
    CALIBRATION_PROGRESS = 0x31
    CALIBRATION_INTERFERENCE = 0x32
    CALIBRATION_INTERFERENCE_GATES = 0x33
    POWER_INTERFERENCE = 0x34
    MOTION_THRESHOLD = 0x35
    MICRO_THRESHOLD = 0x36
    RECOVERY_REQUEST = 0x37
    SETTINGS_WRITE = 0x38
    SETTINGS_SAVE = 0x39
    SETTINGS_READBACK = 0x3A


SOURCE = {0: "gpio", 1: "uart"}
SOURCE_MODE = {0: "auto", 1: "uart", 2: "gpio"}
CONFIG_STATUS = {0: "idle", 1: "pending", 2: "applied", 3: "error"}
SETTINGS = (Attr.HOLD_SECONDS, Attr.MAX_RANGE_DM)
SETTING_STAGES = (Attr.SETTINGS_WRITE, Attr.SETTINGS_SAVE, Attr.SETTINGS_READBACK)
STAGE_STATUS = {0: "idle", 1: "pending", 2: "confirmed", 3: "error", 4: "unconfirmed"}
CALIBRATION_STATUS = {0: "idle", 1: "running", 2: "applied", 3: "error"}
CALIBRATION_INTERFERENCE = {0: "clear", 1: "interference"}
POWER_INTERFERENCE = {0: "not_checked", 1: "clear", 2: "interference"}
# Integration presets, in tenths. Trigger, hold and micro-motion coefficients
# are packed into the low three bytes of one uint32 by the Xiaoyu firmware.
# Lower coefficients aim for a lower detection threshold. Level 3 preserves
# the exact 0.3.0 request. This is NOT a live gain control.
DEFAULT_SENSITIVITY = 3
CALIBRATION_FACTORS = {
    1: (42, 28, 42),
    2: (36, 24, 36),
    3: (30, 20, 30),
    4: (27, 18, 27),
    5: (24, 16, 24),
}


def calibration_request(level: int) -> int:
    if type(level) is not int or level not in CALIBRATION_FACTORS:
        raise ValueError("Invalid sensitivity level")
    trigger, hold, micro = CALIBRATION_FACTORS[level]
    return trigger | (hold << 8) | (micro << 16)


DEFAULT_CALIBRATION_REQUEST = calibration_request(DEFAULT_SENSITIVITY)
TARGET_STATE = {0: "empty", 1: "occupied", 2: "stationary", 255: "unknown"}
UNKNOWN_AGE = 0xFFFFFFFF
WRITABLE_RANGES = {
    Attr.HOLD_SECONDS: (0, 65535),
    Attr.MAX_RANGE_DM: (7, 100),
    Attr.SOURCE_MODE: (0, 2),
    Attr.ENGINEERING_SECONDS: (0, 600),
    Attr.CALIBRATION_REQUEST: (0, 0xFFFFFF),
    Attr.RECOVERY_REQUEST: (1, 0xFFFFFFFF),
}

# Some servers advertise optional attributes but omit them from a grouped read.
# Use the subscription for stages and calibration tokens outside write confirmation.
FRESH_ATTRIBUTES = (
    Attr.DATA_VALID, Attr.HOLD_SECONDS, Attr.MAX_RANGE_DM, Attr.LAST_FRAME_AGE,
    Attr.CONFIG_STATUS, Attr.CONFIG_REVISION, Attr.SETTINGS_VALID,
    Attr.SOURCE, Attr.RX_GPIO, Attr.TX_GPIO, Attr.UART_READY, Attr.SOURCE_MODE,
    Attr.ENGINEERING_SECONDS, Attr.ENGINEERING_ACTIVE, Attr.CALIBRATION_STATUS,
)


def recovery_ready(values: dict[Attr, object]) -> bool:
    """Recovery is intentionally usable with stale observations/settings."""
    return (all(type(values.get(attr)) is int and 0 <= values[attr] <= 30
                for attr in (Attr.RX_GPIO, Attr.TX_GPIO))
            and values[Attr.RX_GPIO] != values[Attr.TX_GPIO]
            and values.get(Attr.CONFIG_STATUS) in (0, 2, 3)
            and values.get(Attr.CALIBRATION_STATUS) in (0, 2, 3))


def calibration_condition(values: dict[Attr, object]) -> str:
    """Return a reason suitable for both the button and the diagnostic entity."""
    if Attr.CALIBRATION_REQUEST not in values or Attr.CALIBRATION_STATUS not in values:
        return "unsupported"
    if values[Attr.CALIBRATION_STATUS] == 1:
        return "running"
    if values.get(Attr.CONFIG_STATUS) == 1:
        return "busy"
    if values.get(Attr.SOURCE) != 1 or values.get(Attr.UART_READY) is not True:
        return "uart"
    if values.get(Attr.ENGINEERING_ACTIVE) is not False or values.get(Attr.ENGINEERING_SECONDS) != 0:
        return "engineering"
    age = values.get(Attr.LAST_FRAME_AGE)
    if (values.get(Attr.DATA_VALID) is not True or type(age) is not int or not 0 <= age <= 3000
            or values.get(Attr.CONFIG_STATUS) not in (0, 2, 3)
            or values[Attr.CALIBRATION_STATUS] not in (0, 2, 3)):
        return "stale"
    return "ready"


def calibration_ready(values: dict[Attr, object]) -> bool:
    return calibration_condition(values) == "ready"
