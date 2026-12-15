"""Python mirror of the NavGuard wire protocol (protocol v1).

This module must encode byte-for-byte identically to ``qnx/common/ng_protocol.c``
(cross-checked by ``host/tests/test_ngproto.py`` against the C ``golden``
binary). Framing, byte order, fixed payload sizes, validation order and error
codes are copied from the C implementation; errors are raised as
``NgError(code)`` carrying the same negative ``ng_err`` value.

Wire layout (all big-endian):

    [0..19]   header (magic, version, msg_type, seq, t_us, payload_len, reserved)
    [20..]    payload (payload_len bytes)
    [..+4]    u32 crc32 over header + payload

CRC-32/IEEE (``zlib.crc32``), floats are IEEE-754 binary32.
"""

import struct
import zlib
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Constants (ng_protocol.h)
# ---------------------------------------------------------------------------

DEV_BANNER = "DEV STAND-IN (not QNX)"
MAGIC = 0x4E47  # "NG"
VERSION = 1
HEADER_SIZE = 20
CRC_SIZE = 4
MAX_PAYLOAD = 1024

TELEMETRY_PAYLOAD = 36
PROPOSAL_PAYLOAD = 24
DECISION_PAYLOAD = 24

MSG_TELEMETRY = 1
MSG_PROPOSAL = 2
MSG_DECISION = 3
MSG_STATUS = 4
MSG_FAULT = 5

MSG_NAMES = {
    MSG_TELEMETRY: "TELEMETRY",
    MSG_PROPOSAL: "PROPOSAL",
    MSG_DECISION: "DECISION",
    MSG_STATUS: "STATUS",
    MSG_FAULT: "FAULT",
}

FIXED_PAYLOAD = {
    MSG_TELEMETRY: TELEMETRY_PAYLOAD,
    MSG_PROPOSAL: PROPOSAL_PAYLOAD,
    MSG_DECISION: DECISION_PAYLOAD,
}

# ng_err
OK = 0
E_SHORT = -1
E_MAGIC = -2
E_VERSION = -3
E_TYPE = -4
E_LEN = -5
E_CRC = -6
E_RANGE = -7
E_NONFINITE = -8

ERROR_NAMES = {
    OK: "OK",
    E_SHORT: "NG_E_SHORT",
    E_MAGIC: "NG_E_MAGIC",
    E_VERSION: "NG_E_VERSION",
    E_TYPE: "NG_E_TYPE",
    E_LEN: "NG_E_LEN",
    E_CRC: "NG_E_CRC",
    E_RANGE: "NG_E_RANGE",
    E_NONFINITE: "NG_E_NONFINITE",
}

# Safety vocabulary (ng_safety_types.h)
ST_INIT = 0
ST_NORMAL = 1
ST_DEGRADED = 2
ST_FAILSAFE = 3
ST_LOCKOUT = 4

ACT_PASS = 0
ACT_CLAMP = 1
ACT_HOLD = 2
ACT_LAND = 3
ACT_RTL = 4
ACT_DISARM = 5

R_NONE = 0
R_NONFINITE = 1
R_STATE = 2
R_STALE_PROPOSAL = 3
R_SPEED = 4
R_ATTITUDE = 5
R_YAW = 6
R_TELEM_STALE = 7
R_HB_STALE = 8
R_GPS = 9
R_CONF = 10
R_EST_FAILED = 11
R_WORKER_CRASH = 12
R_LOCKOUT = 13
R_OPERATOR = 14
R_GEOFENCE = 15

STATE_NAMES = {
    ST_INIT: "INIT",
    ST_NORMAL: "NORMAL",
    ST_DEGRADED: "DEGRADED",
    ST_FAILSAFE: "FAILSAFE",
    ST_LOCKOUT: "RECOVERY_LOCKOUT",
}
STATE_VALUES = {v: k for k, v in STATE_NAMES.items()}

ACTION_NAMES = {
    ACT_PASS: "PASS",
    ACT_CLAMP: "CLAMP",
    ACT_HOLD: "HOLD",
    ACT_LAND: "LAND",
    ACT_RTL: "RTL",
    ACT_DISARM: "DISARM",
}

REASON_NAMES = {
    R_NONE: "NONE",
    R_NONFINITE: "NONFINITE",
    R_STATE: "STATE",
    R_STALE_PROPOSAL: "STALE_PROPOSAL",
    R_SPEED: "SPEED",
    R_ATTITUDE: "ATTITUDE",
    R_YAW: "YAW",
    R_TELEM_STALE: "TELEM_STALE",
    R_HB_STALE: "HB_STALE",
    R_GPS: "GPS",
    R_CONF: "CONF",
    R_EST_FAILED: "EST_FAILED",
    R_WORKER_CRASH: "WORKER_CRASH",
    R_LOCKOUT: "LOCKOUT",
    R_OPERATOR: "OPERATOR",
    R_GEOFENCE: "GEOFENCE",
}

# Flight modes (enum in message_schema.md section 3)
MODE_GROUND = 0
MODE_TAKEOFF = 1
MODE_MISSION = 2
MODE_HOLD = 3
MODE_LAND = 4
MODE_RTL = 5

MODE_NAMES = {
    MODE_GROUND: "GROUND",
    MODE_TAKEOFF: "TAKEOFF",
    MODE_MISSION: "MISSION",
    MODE_HOLD: "HOLD",
    MODE_LAND: "LAND",
    MODE_RTL: "RTL",
}

# Estimator health values
EST_OK = 0
EST_DEGRADED = 1
EST_FAILED = 2

# Recognized NG_MSG_FAULT command words
FAULT_WORDS = (
    "estimator_freeze",
    "estimator_crash",
    "estimator_nan",
    "estimator_inf",
    "estimator_extreme",
    "worker_restart",
    "cpu_stress_on",
    "cpu_stress_off",
    "operator_reset",
    "timing_reset",
    "safety_rm_crash",
    "estimator_startup_hang",
    "safety_rm_stall",
)


class NgError(Exception):
    """Decode/validation failure carrying the C ``ng_err`` code."""

    def __init__(self, code, detail=""):
        self.code = code
        self.detail = detail
        name = ERROR_NAMES.get(code, f"NG_E_UNKNOWN({code})")
        msg = name if not detail else f"{name}: {detail}"
        super().__init__(msg)


# ---------------------------------------------------------------------------
# Payload types
# ---------------------------------------------------------------------------


@dataclass
class Header:
    magic: int
    version: int
    msg_type: int
    seq: int
    t_us: int
    payload_len: int
    reserved: int = 0


@dataclass
class Telemetry:
    pos_n: float = 0.0
    pos_e: float = 0.0
    pos_d: float = 0.0
    vel_n: float = 0.0
    vel_e: float = 0.0
    vel_d: float = 0.0
    alt_m: float = 0.0
    gps_quality: int = 0
    nav_confidence: int = 0
    estimator_health: int = EST_OK
    flight_mode: int = MODE_GROUND
    status_flags: int = 0


@dataclass
class Proposal:
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    yaw_rate: float = 0.0
    roll: float = 0.0
    pitch: float = 0.0


@dataclass
class Decision:
    state: int = ST_INIT
    action: int = ACT_PASS
    reason: int = R_NONE
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    yaw_rate: float = 0.0
    loop_seq: int = 0


# ---------------------------------------------------------------------------
# CRC and primitives
# ---------------------------------------------------------------------------


def crc32(data):
    """CRC-32/IEEE, identical to the C ng_crc32 and to zlib.crc32."""
    return zlib.crc32(bytes(data)) & 0xFFFFFFFF


_HEADER = struct.Struct(">HBBIQHH")
_TELEMETRY = struct.Struct(">7f4BI")
_PROPOSAL = struct.Struct(">ffffff")
_DECISION = struct.Struct(">BBHffffI")


def _check_range(value, lo, hi, field):
    if not lo <= value <= hi:
        raise NgError(E_RANGE, f"{field}={value} outside {lo}..{hi}")


# ---------------------------------------------------------------------------
# Payload packing / unpacking
# ---------------------------------------------------------------------------


def _pack_telemetry(t):
    _check_range(int(t.gps_quality), 0, 255, "gps_quality")
    _check_range(int(t.nav_confidence), 0, 255, "nav_confidence")
    _check_range(int(t.estimator_health), 0, 255, "estimator_health")
    _check_range(int(t.flight_mode), 0, 255, "flight_mode")
    _check_range(int(t.status_flags), 0, 0xFFFFFFFF, "status_flags")
    return _TELEMETRY.pack(
        float(t.pos_n), float(t.pos_e), float(t.pos_d),
        float(t.vel_n), float(t.vel_e), float(t.vel_d),
        float(t.alt_m),
        int(t.gps_quality), int(t.nav_confidence),
        int(t.estimator_health), int(t.flight_mode),
        int(t.status_flags),
    )


def _pack_proposal(p):
    return _PROPOSAL.pack(
        float(p.vx), float(p.vy), float(p.vz),
        float(p.yaw_rate), float(p.roll), float(p.pitch),
    )


def _pack_decision(d):
    _check_range(int(d.state), 0, 255, "state")
    _check_range(int(d.action), 0, 255, "action")
    _check_range(int(d.reason), 0, 0xFFFF, "reason")
    _check_range(int(d.loop_seq), 0, 0xFFFFFFFF, "loop_seq")
    return _DECISION.pack(
        int(d.state), int(d.action), int(d.reason),
        float(d.vx), float(d.vy), float(d.vz), float(d.yaw_rate),
        int(d.loop_seq),
    )


def _payload_bytes(msg_type, payload):
    if msg_type == MSG_TELEMETRY:
        if not isinstance(payload, Telemetry):
            raise TypeError("TELEMETRY payload must be a Telemetry")
        return _pack_telemetry(payload)
    if msg_type == MSG_PROPOSAL:
        if not isinstance(payload, Proposal):
            raise TypeError("PROPOSAL payload must be a Proposal")
        return _pack_proposal(payload)
    if msg_type == MSG_DECISION:
        if not isinstance(payload, Decision):
            raise TypeError("DECISION payload must be a Decision")
        return _pack_decision(payload)
    raise TypeError(f"message type {msg_type} is not encodable")


# ---------------------------------------------------------------------------
# Frame encode / decode
# ---------------------------------------------------------------------------


def encode(msg_type, seq, t_us, payload, cap=None):
    """Encode one frame, mirroring ``ng_encode``.

    Returns the frame bytes, or ``b""`` when ``cap`` is too small or the
    message type is not encodable (same contract as the C function).
    """
    if msg_type not in FIXED_PAYLOAD:
        return b""
    try:
        body = _payload_bytes(msg_type, payload)
    except (TypeError, NgError):
        # Range checks raise NgError; ng_encode() returns 0 instead of
        # propagating an error, so keep the same b"" contract here.
        return b""

    frame = _HEADER.pack(
        MAGIC, VERSION, msg_type,
        int(seq) & 0xFFFFFFFF, int(t_us) & 0xFFFFFFFFFFFFFFFF,
        len(body), 0,
    ) + body
    frame += struct.pack(">I", crc32(frame))

    if cap is not None and len(frame) > cap:
        return b""
    return frame


def encode_telemetry(seq, t_us, telemetry):
    return encode(MSG_TELEMETRY, seq, t_us, telemetry)


def encode_proposal(seq, t_us, proposal):
    return encode(MSG_PROPOSAL, seq, t_us, proposal)


def encode_decision(seq, t_us, decision):
    return encode(MSG_DECISION, seq, t_us, decision)


def encode_variable(msg_type, seq, t_us, body):
    """Encode a variable-length frame (MSG_STATUS / MSG_FAULT) with header and CRC."""
    data = bytes(body)[:MAX_PAYLOAD]
    frame = _HEADER.pack(
        MAGIC,
        VERSION,
        msg_type,
        int(seq) & 0xFFFFFFFF,
        int(t_us) & 0xFFFFFFFFFFFFFFFF,
        len(data),
        0,
    ) + data
    return frame + struct.pack(">I", crc32(frame))


def decode(buf):
    """Decode and structurally validate a frame.

    Returns ``(Header, payload_bytes)``. Raises ``NgError`` with the first
    failing check, in the same order as ``ng_decode``.
    """
    data = bytes(buf)
    n = len(data)

    if n < HEADER_SIZE:
        raise NgError(E_SHORT)

    magic, version, msg_type, seq, t_us, payload_len, reserved = _HEADER.unpack_from(data, 0)
    header = Header(magic, version, msg_type, seq, t_us, payload_len, reserved)

    if magic != MAGIC:
        raise NgError(E_MAGIC)
    if version != VERSION:
        raise NgError(E_VERSION)

    if msg_type in FIXED_PAYLOAD:
        plen = FIXED_PAYLOAD[msg_type]
        if payload_len != plen:
            raise NgError(E_LEN)
    elif msg_type in (MSG_STATUS, MSG_FAULT):
        if payload_len > MAX_PAYLOAD:
            raise NgError(E_LEN)
        plen = payload_len
    else:
        raise NgError(E_TYPE)

    total = HEADER_SIZE + plen + CRC_SIZE
    if n != total:
        raise NgError(E_LEN)

    want_crc = struct.unpack_from(">I", data, HEADER_SIZE + plen)[0]
    got_crc = crc32(data[: HEADER_SIZE + plen])
    if want_crc != got_crc:
        raise NgError(E_CRC)

    return header, data[HEADER_SIZE : HEADER_SIZE + plen]


def decode_telemetry(payload):
    if len(payload) != TELEMETRY_PAYLOAD:
        raise NgError(E_LEN)
    fields = _TELEMETRY.unpack(bytes(payload))
    return Telemetry(*fields)


def decode_proposal(payload):
    if len(payload) != PROPOSAL_PAYLOAD:
        raise NgError(E_LEN)
    fields = _PROPOSAL.unpack(bytes(payload))
    return Proposal(*fields)


def decode_decision(payload):
    if len(payload) != DECISION_PAYLOAD:
        raise NgError(E_LEN)
    fields = _DECISION.unpack(bytes(payload))
    return Decision(*fields)


def decode_frame_of_type(buf, msg_type):
    """Decode a frame and its payload in one call for a known message type."""
    header, payload = decode(buf)
    if header.msg_type != msg_type:
        raise NgError(E_TYPE, f"expected type {msg_type}, got {header.msg_type}")
    if msg_type == MSG_TELEMETRY:
        return header, decode_telemetry(payload)
    if msg_type == MSG_PROPOSAL:
        return header, decode_proposal(payload)
    if msg_type == MSG_DECISION:
        return header, decode_decision(payload)
    return header, payload


# ---------------------------------------------------------------------------
# Human-readable helpers used by the bridge, stand-in and fault runner
# ---------------------------------------------------------------------------


def state_name(value):
    return STATE_NAMES.get(value, f"UNKNOWN({value})")


def action_name(value):
    return ACTION_NAMES.get(value, f"UNKNOWN({value})")


def reason_name(value):
    return REASON_NAMES.get(value, f"UNKNOWN({value})")


def mode_name(value):
    return MODE_NAMES.get(value, f"UNKNOWN({value})")


def parse_kv(text):
    """Parse whitespace-separated ``key=value`` tokens into a dict of strings."""
    pairs = {}
    if not text:
        return pairs
    for token in str(text).split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        if key:
            pairs[key] = value
    return pairs


def read_target_label(status_text):
    """Extract target label only from the target's own STATUS self-report."""
    if not status_text:
        return None
    pairs = parse_kv(status_text)
    if pairs.get("target"):
        return pairs["target"]
    if DEV_BANNER in status_text:
        return "dev-stand-in"
    return "unknown-target"
