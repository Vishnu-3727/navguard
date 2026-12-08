# NavGuard Message Schema (protocol v1)

Field-level reference for every message type. Byte order is big-endian throughout;
floats are IEEE-754 binary32 (see `protocol.md`). Offsets for payload tables are relative
to the start of the payload; the absolute offset in the datagram is the payload offset
plus 20.

## Common header (20 bytes, all types)

| Offset | Size | Type | Field | Unit | Valid range / notes |
|---|---|---|---|---|---|
| 0 | 2 | u16 | `magic` | — | Must be `0x4E47` ("NG") |
| 2 | 1 | u8 | `version` | — | Must be `1` |
| 3 | 1 | u8 | `msg_type` | — | 1..5 (see §1) |
| 4 | 4 | u32 | `seq` | — | Any; serial-number arithmetic on receive |
| 8 | 8 | u64 | `t_us` | µs | Sender monotonic; must not go backwards |
| 16 | 2 | u16 | `payload_len` | bytes | Exact size for the type (36/24/24, or 0..1024 for STATUS/FAULT) |
| 18 | 2 | u16 | `reserved` | — | Sent as 0, ignored on receive |

Frame tail: u32 `crc32` at offset `20 + payload_len`, covering bytes `0..19+payload_len`.

## 1. Message type values

| Value | Name | Payload size |
|---|---|---|
| 1 | TELEMETRY | 36 |
| 2 | PROPOSAL | 24 |
| 3 | DECISION | 24 |
| 4 | STATUS | 0..1024 (reserved in v1) |
| 5 | FAULT | 0..1024 (reserved in v1) |

## 2. TELEMETRY payload (36 bytes; datagram offsets 20..55)

| Payload offset | Frame offset | Size | Type | Field | Unit | Valid range |
|---|---|---|---|---|---|---|
| 0 | 20 | 4 | f32 | `pos_n` | m (North) | finite, \|pos\| ≤ 10000 |
| 4 | 24 | 4 | f32 | `pos_e` | m (East) | finite, \|pos\| ≤ 10000 |
| 8 | 28 | 4 | f32 | `pos_d` | m (Down) | finite, \|pos\| ≤ 10000 |
| 12 | 32 | 4 | f32 | `vel_n` | m/s | finite, \|vel\| ≤ 100 |
| 16 | 36 | 4 | f32 | `vel_e` | m/s | finite, \|vel\| ≤ 100 |
| 20 | 40 | 4 | f32 | `vel_d` | m/s | finite, \|vel\| ≤ 100 |
| 24 | 44 | 4 | f32 | `alt_m` | m (up) | finite, −100 ≤ alt ≤ 5000 |
| 28 | 48 | 1 | u8 | `gps_quality` | 0..100 | ≤ 100; < 50 is DEGRADED |
| 29 | 49 | 1 | u8 | `nav_confidence` | 0..100 | ≤ 100; < 60 is DEGRADED |
| 30 | 50 | 1 | u8 | `estimator_health` | enum | 0 OK, 1 DEGRADED, 2 FAILED |
| 31 | 51 | 1 | u8 | `flight_mode` | enum | 0..5 (see §3) |
| 32 | 52 | 4 | u32 | `status_flags` | bitfield | No bit defined in v1; validators ignore it |

The position/velocity vectors are NED components: a range check applies to each
component. `alt_m` is height above origin, positive up (independent of `pos_d`).

## 3. Flight mode values

| Value | Name |
|---|---|
| 0 | GROUND |
| 1 | TAKEOFF |
| 2 | MISSION |
| 3 | HOLD |
| 4 | LAND |
| 5 | RTL |

## 4. PROPOSAL payload (24 bytes; datagram offsets 20..43)

The navigation worker proposes these values. They are untrusted: the gate clamps or
rejects them per the current state.

| Payload offset | Frame offset | Size | Type | Field | Unit | Valid range |
|---|---|---|---|---|---|---|
| 0 | 20 | 4 | f32 | `vx` | m/s (forward) | finite; scaled with `vy` to the state's horizontal limit |
| 4 | 24 | 4 | f32 | `vy` | m/s (right) | finite; scaled with `vx` |
| 8 | 28 | 4 | f32 | `vz` | m/s (down +) | finite; clamped to the state's vertical limit |
| 12 | 32 | 4 | f32 | `yaw_rate` | rad/s | finite; clamped to the state's yaw limit |
| 16 | 36 | 4 | f32 | `roll` | rad | finite; clamped; > 2× limit is a hard reject |
| 20 | 40 | 4 | f32 | `pitch` | rad | finite; clamped; > 2× limit is a hard reject |

| State | Horizontal | Vertical | Yaw rate | Roll/pitch |
|---|---|---|---|---|
| NORMAL | 10 m/s | 3 m/s | 1.5708 rad/s | 0.5236 rad |
| DEGRADED | 2 m/s | 1 m/s | 0.7854 rad/s | 0.2618 rad |

Any NaN or infinity in any component rejects the whole proposal (`NG_E_NONFINITE`).

## 5. DECISION payload (24 bytes; datagram offsets 20..43)

Sent by the safety island. `vx..yaw_rate` carry the command actually accepted (after
clamping), or the fallback command when the action is HOLD/LAND/RTL/DISARM.

| Payload offset | Frame offset | Size | Type | Field | Unit | Valid range |
|---|---|---|---|---|---|---|
| 0 | 20 | 1 | u8 | `state` | enum | 0..4 (see §6) |
| 1 | 21 | 1 | u8 | `action` | enum | 0..5 (see §7) |
| 2 | 22 | 2 | u16 | `reason` | enum | 0..14 defined (see §8) |
| 4 | 24 | 4 | f32 | `vx` | m/s | finite |
| 8 | 28 | 4 | f32 | `vy` | m/s | finite |
| 12 | 32 | 4 | f32 | `vz` | m/s | finite |
| 16 | 36 | 4 | f32 | `yaw_rate` | rad/s | finite |
| 20 | 40 | 4 | u32 | `loop_seq` | — | Safety-loop iteration counter |

## 6. Safety state values

| Value | Name |
|---|---|
| 0 | INIT |
| 1 | NORMAL |
| 2 | DEGRADED |
| 3 | FAILSAFE |
| 4 | RECOVERY_LOCKOUT |

## 7. Action values

| Value | Name |
|---|---|
| 0 | PASS |
| 1 | CLAMP |
| 2 | HOLD |
| 3 | LAND |
| 4 | RTL |
| 5 | DISARM |

## 8. Reason values

| Value | Name | Typical cause |
|---|---|---|
| 0 | NONE | Accepted without change |
| 1 | NONFINITE | NaN/Inf in a proposal field |
| 2 | STATE | State (INIT/FAILSAFE/LOCKOUT) forbids proposals |
| 3 | STALE_PROPOSAL | Proposal older than the freshness window |
| 4 | SPEED | Velocity clamped |
| 5 | ATTITUDE | Roll/pitch beyond 2× limit, rejected |
| 6 | YAW | Yaw rate clamped |
| 7 | TELEM_STALE | Telemetry older than 500 ms |
| 8 | HB_STALE | Worker heartbeat older than 250 ms |
| 9 | GPS | GPS quality < 50 |
| 10 | CONF | Navigation confidence < 60 |
| 11 | EST_FAILED | Estimator reported FAILED |
| 12 | WORKER_CRASH | Supervisor detected worker exit |
| 13 | LOCKOUT | Restart budget exhausted (3 within 60 s) |
| 14 | OPERATOR | Operator reset |

## 9. Timing constants referenced by this schema

| Constant | Value |
|---|---|
| Telemetry stale | 500 ms |
| Worker heartbeat stale | 250 ms |
| GPS degraded | < 50 |
| Nav confidence degraded | < 60 |
| Max worker restarts | 3 in 60 s |
| Recovery hold | 1000 ms |
| Safety loop period | 10 ms |
