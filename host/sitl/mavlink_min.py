"""Minimal MAVLink v2 wire codec (Python stdlib only).

Supports only MAVLink v2 frames (STX ``0xFD``), little-endian, for the four
messages needed by the NavGuard PX4 SITL adapter:

- ``HEARTBEAT`` (id 0)
- ``GPS_RAW_INT`` (id 24)
- ``LOCAL_POSITION_NED`` (id 32)
- ``SET_POSITION_TARGET_LOCAL_NED`` (id 84)
"""

from dataclasses import dataclass
import struct

MAVLINK_V2_STX = 0xFD
MAVLINK_IFLAG_SIGNED = 0x01

MSG_HEARTBEAT = 0
MSG_GPS_RAW_INT = 24
MSG_LOCAL_POSITION_NED = 32
MSG_SET_POSITION_TARGET_LOCAL_NED = 84

MAV_FRAME_LOCAL_NED = 1
VELOCITY_YAW_RATE_MASK = 0x05C7


@dataclass(frozen=True)
class _MsgSpec:
    msgid: int
    name: str
    crc_extra: int
    base_len: int
    packer: struct.Struct
    fields: tuple


MESSAGES = {
    MSG_HEARTBEAT: _MsgSpec(
        msgid=MSG_HEARTBEAT,
        name="HEARTBEAT",
        crc_extra=50,
        base_len=9,
        packer=struct.Struct("<IBBBBB"),
        fields=(
            "custom_mode",
            "type",
            "autopilot",
            "base_mode",
            "system_status",
            "mavlink_version",
        ),
    ),
    MSG_GPS_RAW_INT: _MsgSpec(
        msgid=MSG_GPS_RAW_INT,
        name="GPS_RAW_INT",
        crc_extra=24,
        base_len=30,
        packer=struct.Struct("<QiiiHHHHBB"),
        fields=(
            "time_usec",
            "lat",
            "lon",
            "alt",
            "eph",
            "epv",
            "vel",
            "cog",
            "fix_type",
            "satellites_visible",
        ),
    ),
    MSG_LOCAL_POSITION_NED: _MsgSpec(
        msgid=MSG_LOCAL_POSITION_NED,
        name="LOCAL_POSITION_NED",
        crc_extra=185,
        base_len=28,
        packer=struct.Struct("<I6f"),
        fields=("time_boot_ms", "x", "y", "z", "vx", "vy", "vz"),
    ),
    MSG_SET_POSITION_TARGET_LOCAL_NED: _MsgSpec(
        msgid=MSG_SET_POSITION_TARGET_LOCAL_NED,
        name="SET_POSITION_TARGET_LOCAL_NED",
        crc_extra=143,
        base_len=53,
        packer=struct.Struct("<I11fHBBB"),
        fields=(
            "time_boot_ms",
            "x",
            "y",
            "z",
            "vx",
            "vy",
            "vz",
            "afx",
            "afy",
            "afz",
            "yaw",
            "yaw_rate",
            "type_mask",
            "target_system",
            "target_component",
            "coordinate_frame",
        ),
    ),
}

STATS = {
    "parsed": 0,
    "bad_crc": 0,
    "unknown_id": 0,
    "short": 0,
}


def reset_stats():
    """Reset module-level parser statistics."""
    for key in STATS:
        STATS[key] = 0


def crc16_mcrf4xx(data, crc_extra=None):
    """Compute MAVLink CRC-16/MCRF4XX (X.25) over ``data`` plus optional ``crc_extra``."""
    crc = 0xFFFF
    for b in data:
        tmp = b ^ (crc & 0xFF)
        tmp ^= (tmp << 4) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    if crc_extra is not None:
        tmp = (crc_extra & 0xFF) ^ (crc & 0xFF)
        tmp ^= (tmp << 4) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def parse_frames(datagram: bytes, stats=None):
    """Parse MAVLink v2 frames from ``datagram``.

    Returns a list of ``(msgid, sysid, compid, payload_dict)`` for known message
    IDs with a valid CRC. Unknown IDs and frames with a bad CRC are skipped and
    counted in ``STATS`` (and in ``stats`` if provided).
    """
    data = bytes(datagram)
    n = len(data)
    offset = 0
    out = []
    target_stats = STATS if stats is None else stats

    while offset < n:
        if data[offset] != MAVLINK_V2_STX:
            offset += 1
            continue

        if offset + 12 > n:
            target_stats["short"] += 1
            break

        payload_len = data[offset + 1]
        incompat_flags = data[offset + 2]
        sysid = data[offset + 5]
        compid = data[offset + 6]
        msgid = data[offset + 7] | (data[offset + 8] << 8) | (data[offset + 9] << 16)
        sig_len = 13 if (incompat_flags & MAVLINK_IFLAG_SIGNED) else 0
        frame_len = 10 + payload_len + 2 + sig_len

        if offset + frame_len > n:
            target_stats["short"] += 1
            break

        spec = MESSAGES.get(msgid)
        if spec is None:
            target_stats["unknown_id"] += 1
            offset += frame_len
            continue

        crc_end = offset + 10 + payload_len
        want_crc = struct.unpack_from("<H", data, crc_end)[0]
        got_crc = crc16_mcrf4xx(data[offset + 1 : crc_end], spec.crc_extra)
        if got_crc != want_crc:
            target_stats["bad_crc"] += 1
            offset += frame_len
            continue

        raw_payload = data[offset + 10 : crc_end]
        # MAVLink v2 trims trailing zero bytes; zero-pad to base length before unpacking.
        padded = raw_payload[: spec.base_len].ljust(spec.base_len, b"\x00")
        values = spec.packer.unpack(padded)
        out.append((msgid, sysid, compid, dict(zip(spec.fields, values))))
        target_stats["parsed"] += 1
        offset += frame_len

    return out


def encode_frame(msgid, seq, sysid, compid, payload: bytes, truncate=True) -> bytes:
    """Encode a known MAVLink v2 message frame."""
    spec = MESSAGES.get(msgid)
    if spec is None:
        raise ValueError(f"unsupported MAVLink msgid: {msgid}")

    body = bytes(payload)
    if truncate:
        body = body.rstrip(b"\x00")

    header_no_stx = bytes(
        (
            len(body) & 0xFF,
            0,
            0,
            seq & 0xFF,
            sysid & 0xFF,
            compid & 0xFF,
            msgid & 0xFF,
            (msgid >> 8) & 0xFF,
            (msgid >> 16) & 0xFF,
        )
    )
    crc = crc16_mcrf4xx(header_no_stx + body, spec.crc_extra)
    return bytes((MAVLINK_V2_STX,)) + header_no_stx + body + struct.pack("<H", crc)


def encode_message(msgid, seq, sysid, compid, truncate=True, **kwargs) -> bytes:
    """Pack fields for a known MAVLink v2 message and return the encoded frame."""
    spec = MESSAGES.get(msgid)
    if spec is None:
        raise ValueError(f"unsupported MAVLink msgid: {msgid}")
    values = [kwargs.get(field, 0) for field in spec.fields]
    payload = spec.packer.pack(*values)
    return encode_frame(msgid, seq, sysid, compid, payload, truncate=truncate)


def encode_velocity_setpoint(
    seq,
    sysid,
    compid,
    target_sys,
    target_comp,
    time_boot_ms,
    vx,
    vy,
    vz,
    yaw_rate,
) -> bytes:
    """Encode ``SET_POSITION_TARGET_LOCAL_NED`` using velocity + yaw_rate only."""
    spec = MESSAGES[MSG_SET_POSITION_TARGET_LOCAL_NED]
    payload = spec.packer.pack(
        int(time_boot_ms) & 0xFFFFFFFF,
        0.0,
        0.0,
        0.0,
        float(vx),
        float(vy),
        float(vz),
        0.0,
        0.0,
        0.0,
        0.0,
        float(yaw_rate),
        VELOCITY_YAW_RATE_MASK,
        int(target_sys) & 0xFF,
        int(target_comp) & 0xFF,
        MAV_FRAME_LOCAL_NED,
    )
    return encode_frame(
        MSG_SET_POSITION_TARGET_LOCAL_NED,
        seq,
        sysid,
        compid,
        payload,
        truncate=True,
    )
