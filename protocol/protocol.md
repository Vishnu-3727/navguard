# NavGuard Wire Protocol

Version **1**. This document describes the binary protocol spoken between the host
(simulator / bridge / dashboard tooling) and the QNX safety island. The normative code is
`qnx/common/ng_protocol.{h,c}` and `qnx/common/ng_crc32.c`; the Python mirror lands in
`host/ngproto.py` and must encode identically.

The sender is never trusted. Every frame is length-checked, magic-checked,
version-checked, type-checked and CRC-checked before any payload field is read.

## 1. Framing

One frame per UDP datagram. No stream framing, no fragmentation handling, no padding.

```
 offset 0                     offset 20            offset 20+payload_len
 +--------------------------+ +------------------+ +------------------+
 | header, 20 bytes         | | payload, N bytes | | crc32, 4 bytes   |
 +--------------------------+ +------------------+ +------------------+
                                                        ^
                                          CRC covers header + payload
                                          (20 + payload_len bytes)
```

| Segment | Size | Contents |
|---|---|---|
| Header | 20 bytes, fixed | magic, version, msg_type, seq, t_us, payload_len, reserved |
| Payload | 0..1024 bytes | Message body, fixed size per type except STATUS/FAULT (see §6) |
| CRC32 | 4 bytes | `crc32(header \|\| payload)` as a big-endian u32 |

A frame is valid only when the datagram length is **exactly**
`20 + payload_len + 4`. A datagram that is shorter, longer, or whose `payload_len`
disagrees with the message type's fixed size is rejected with `NG_E_LEN`. The decoder
never reads beyond `len`.

## 2. Byte order and number encoding

- All integers are **big-endian** (network byte order), packed byte by byte.
- All floats are **IEEE-754 binary32**, transmitted as their 32-bit pattern in
  big-endian order. The codec `memcpy`s between `float` and `uint32_t` — it never
  type-puns through pointers and never casts a wire buffer to a struct, so host
  padding and host endianness cannot leak onto the wire.
- `reserved` must be sent as 0 and is ignored on receipt.

## 3. CRC32

CRC-32/IEEE 802.3: reflected polynomial `0xEDB88320`, initial value `0xFFFFFFFF`,
final XOR `0xFFFFFFFF`. This is bit-identical to Python's `zlib.crc32`.

Known vector: `crc32("123456789") == 0xCBF43926` (covered by the host unit test and by
the Python cross-check in Task 6).

## 4. Message types

| Value | Name | Direction | Payload |
|---|---|---|---|
| 1 | `NG_MSG_TELEMETRY` | host -> QNX | 36 bytes, `ng_telemetry_t` |
| 2 | `NG_MSG_PROPOSAL` | host/estimator -> QNX | 24 bytes, `ng_proposal_t` |
| 3 | `NG_MSG_DECISION` | QNX -> host | 24 bytes, `ng_decision_t` |
| 4 | `NG_MSG_STATUS` | QNX -> host | 0..1024 bytes (UTF-8 key=value pairs) |
| 5 | `NG_MSG_FAULT` | QNX -> host | 0..1024 bytes (reserved, see §6) |

Any other type value is rejected with `NG_E_TYPE`.

## 5. Transport and ports

| Channel | Transport | Port | Direction |
|---|---|---|---|
| Telemetry + proposals | UDP | 47910 | host -> QNX |
| Decisions + status | UDP | 47911 | QNX -> host |
| Dashboard | TCP/HTTP (SSE) | 8080 | browser -> host |

- Maximum datagram accepted by UDP is 65507 bytes. The decoder rejects an oversized
  datagram through the exact-length rule; the largest legal frame is
  `20 + 1024 + 4 = 1048` bytes.
- Loss, duplication, reordering and delay are expected on the link. Duplicate and
  out-of-order detection is sequence-number based (Task 3); freshness is timestamp
  based (see §7).
- Telemetry/proposals share port 47910 and are distinguished by `msg_type`; the header
  must therefore be validated before the payload is dispatched.
- On the target, `telemetry_rx` owns UDP 47910 and forwards to `safety_rm` over
  `/dev/navguard/control`; `safety_rm` sends `DECISION` and `STATUS` to the
  source address of the latest valid frame unless started with `-H`.

## 6. Payload sizes

| Type | Payload size | Rationale |
|---|---|---|
| TELEMETRY | exactly 36 | Fixed field set, one snapshot per packet |
| PROPOSAL | exactly 24 | Six floats |
| DECISION | exactly 24 | State/action/reason plus clamped command |
| STATUS | 0..1024 | UTF-8 text of space-separated `key=value` pairs, at most 1024 bytes, emitted by `safety_rm` every 100 ms. |
| FAULT | 0..1024 | UTF-8 command word (trimmed, lowercased on target) used for fault injection and operator reset. |

A TELEMETRY frame whose `payload_len` says 36 while the datagram carries fewer bytes is
rejected as `NG_E_LEN`, not as a truncated payload.

A STATUS payload is a single line of space-separated `key=value` pairs (under 640 bytes, within the 1024-byte UDP payload limit) in the following order:

| Key | Meaning |
|---|---|
| `target` | Target identifier (`qnx` on the real target) |
| `state` | Current safety state (`INIT`, `NORMAL`, `DEGRADED`, `FAILSAFE`, `RECOVERY_LOCKOUT`) |
| `gps` | Latest GPS quality (`0..100`) |
| `conf` | Latest navigation confidence (`0..100`) |
| `est` | Estimator health (`0` OK, `1` DEGRADED, `2` FAILED) |
| `worker_alive` | Worker liveness (`0` or `1`) |
| `restarts` | Worker restarts in the supervisor window |
| `telem_age_ms` | Milliseconds since last telemetry (`1000000` if never received) |
| `hb_age_ms` | Milliseconds since last worker heartbeat (`0` during startup grace) |
| `hold_ms` | Recovery hold progress in ms (`1000` in `NORMAL`, `0..1000` while healthy, `0` otherwise) |
| `prop_age_ms` | Milliseconds since last proposal (`1000000` if never received) |
| `loop_seq` | Safety loop sequence number |
| `prop_ok` | Accepted proposals (`PASS` or `CLAMP`) |
| `prop_rej` | Rejected/held proposals |
| `telem_rx` | Accepted telemetry packets |
| `rx_ok` | Accepted frames at telemetry ingress |
| `dup_rej` | Duplicate-sequence frames rejected |
| `old_rej` | Out-of-order (old-sequence) frames rejected |
| `stale_rej` | Stale-timestamp telemetry frames rejected |
| `crc_rej` | Frames rejected for CRC32 mismatch |
| `range_rej` | Telemetry frames rejected for out-of-range or non-finite fields |
| `bad_rej` | Frames rejected for structural/decode errors (length, magic, version, type) |
| `rej_last` | Last negative `ng_err` code that caused a decode/CRC reject (`0` if none) |
| `fault_rx` | Received `NG_MSG_FAULT` frames |
| `transitions` | Total state transitions |
| `misses` | Safety loop deadline misses |
| `window_ticks` | Number of safety loop ticks since the last `NG_DCMD_RESET_TIMING` (reset to `0` there) |
| `ring_drops` | Decision event ring drops (non-blocking SPSC overflow count) |
| `max_exec_us` | Maximum safety loop execution time in microseconds |
| `max_exec_ns` | Maximum safety loop execution time in nanoseconds |
| `t_us` | Sender `CLOCK_MONOTONIC` timestamp in microseconds |
| `min_per_us` | Minimum safety loop period in microseconds (`0` until 2nd tick) |
| `max_per_us` | Maximum safety loop period in microseconds (`0` until 2nd tick) |
| `max_late_us` | Maximum safety loop release lateness in microseconds |
| `p99_exec_us` | 99th-percentile safety loop execution time over the 256-sample exec ring in microseconds |
| `p99_exec_ns` | 99th-percentile safety loop execution time over the 256-sample exec ring in nanoseconds |
| `fault_t_us` | Target `CLOCK_MONOTONIC` timestamp (microseconds) when `telemetry_rx` received the most recent `NG_MSG_FAULT` frame (`0` if none) |
| `fault_id` | Numeric fault word ID (`NG_FAULT_ID_*` in `ng_devctl.h`) of the most recent `NG_MSG_FAULT` frame (`0` if none/unknown) |
| `late_hist` | Six comma-separated release lateness bucket counts in microseconds (`<100`, `100-249`, `250-499`, `500-749`, `750-999`, `>=1000`) |
| `loop_prio` | Safety loop thread real scheduling priority (`pthread_getschedparam`) |
| `loop_policy` | Safety loop thread scheduling policy (`FIFO`) |
| `cpu` | Safety loop CPU affinity (`0`-based CPU index pinned via `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET, ...)`, or `-1` if unpinned) |

In addition to the periodic 100 ms status line, `safety_rm` emits one `NG_MSG_STATUS` frame per state transition (in order, before the periodic status of that cycle, capped at the newest 16 transitions if more than 16 occur between sender cycles):

```
event=transition n=TOTAL from=STATE to=STATE reason=REASON t_us=T telem_age_us=A hb_age_us=B prop_age_us=C
```

Where `TOTAL` is the 1-based total transition count, `STATE` uses the same names as the periodic `state` key, `REASON` is the reason name (`NONE`, `NONFINITE`, `STATE`, `STALE_PROPOSAL`, `SPEED`, `ATTITUDE`, `YAW`, `TELEM_STALE`, `HB_STALE`, `GPS`, `CONF`, `EST_FAILED`, `WORKER_CRASH`, `LOCKOUT`, `OPERATOR`), `T` is the transition timestamp in microseconds, and `A`, `B`, `C` are the telemetry, heartbeat, and proposal ages in microseconds as seen by the safety loop on the tick that triggered the transition (`-1` when never received).

A FAULT payload is a UTF-8 command word (leading/trailing whitespace trimmed and lowercased by `telemetry_rx` on the target). `telemetry_rx` routes each recognized command over bounded QNX IPC (`TimerTimeout` 100 ms + `MsgSend`, or 1500 ms for `operator_reset`) or `devctl` and ignores unknown words:

| Payload word | Target service | Transport / Command |
|---|---|---|
| `estimator_freeze` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_FREEZE` |
| `estimator_crash` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_CRASH` |
| `estimator_startup_hang` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_STARTUP_HANG` |
| `estimator_nan` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_NAN` |
| `estimator_inf` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_INF` |
| `estimator_extreme` | `navguard_estimator` (`estimator`) | `ng_ipc_cmd_t` `NG_CMD_EST_EXTREME` |
| `worker_restart` | `navguard_supervisor` (`supervisor`) | `ng_ipc_cmd_t` `NG_CMD_SUP_RESTART_WORKER` |
| `safety_rm_crash` | `navguard_supervisor` (`supervisor`) | `ng_ipc_cmd_t` `NG_CMD_SUP_RM_CRASH` |
| `safety_rm_stall` | `navguard_supervisor` (`supervisor`) | `ng_ipc_cmd_t` `NG_CMD_SUP_RM_STALL` |
| `cpu_stress_on` | `navguard_supervisor` (`supervisor`) | `ng_ipc_cmd_t` `NG_CMD_SUP_STRESS_ON` |
| `cpu_stress_off` | `navguard_supervisor` (`supervisor`) | `ng_ipc_cmd_t` `NG_CMD_SUP_STRESS_OFF` |
| `operator_reset` | `navguard_supervisor` (`supervisor`), fallback `safety_rm` | `ng_ipc_cmd_t` `NG_CMD_SUP_OPERATOR_RESET` (1500 ms), fallback `devctl(NG_DCMD_OPERATOR_RESET)` |
| `timing_reset` | `safety_rm` | `devctl(NG_DCMD_RESET_TIMING)` |

## 7. Time and freshness semantics

`t_us` is the sender's monotonic clock in microseconds, used only for ordering and
skew estimation — it must never be compared across machines as a shared clock.

- Sender timestamps may not go backwards; a packet older than 500 ms by the receiver's
  offset estimate is stale.
- Telemetry older than 500 ms -> FAILSAFE.
- Worker heartbeat older than 250 ms -> FAILSAFE.

Those thresholds are enforced by the validation and state-machine layers, not by the
codec. The codec only carries `t_us` faithfully.

### Sequence validation and new-session rule

`telemetry_rx` maintains independent sequence and freshness trackers (`last_seq`,
`have_last`, `last_t_us`) for `NG_MSG_TELEMETRY` and `NG_MSG_PROPOSAL`:

- Within an active session, duplicate (`seq == last_seq`) and out-of-order (`OLD`,
  RFC 1982 serial-number arithmetic) frames are rejected, and frames with `t_us`
  more than `500 ms` behind `last_t_us` are rejected as `STALE`.
- **New-session rule:** If more than `1000 ms` (`NG_SESSION_GAP_NS`, measured on the
  receive side with `CLOCK_MONOTONIC`) has elapsed since the last accepted frame of
  that message type, the next frame of that type that passes `ng_decode()` starts a
  new session: its tracker is reset (`have_last = 0`, `last_t_us = 0`) before the
  sequence and freshness checks, and `session_resets` is incremented and logged. On
  any gap `<= 1000 ms`, the tracker is not reset, so duplicate, `OLD`, and `STALE`
  protection is unchanged inside a session.
- **Safety rationale:** After `1000 ms` without telemetry, `safety_rm` is already in
  `FAILSAFE` (`500 ms` rule), and recovery still requires the full
  `FAILSAFE -> DEGRADED -> NORMAL` hold, so accepting a new session cannot skip any
  safety step.

### Measurement definitions

All latency and timing metrics are computed on the target using `CLOCK_MONOTONIC` only; host and target clocks are never compared against each other:

- **Loop period:** difference of consecutive tick start times (`start_ns[k] - start_ns[k - 1]`).
- **Lateness:** tick start time minus its scheduled release time (`start_ns - next_ns`, clamped at `0` if early).
- **Deadline miss:** `lateness + exec > 10 ms` (`NG_LOOP_PERIOD_NS`).
- **Telemetry-loss detection latency:** `telem_age_us` recorded at the `FAILSAFE` / `TELEM_STALE` transition (time since the last accepted telemetry, target clock).
- **Heartbeat-loss detection latency:** `hb_age_us` recorded at the `FAILSAFE` / `HB_STALE` transition (time since the last accepted heartbeat, target clock).
- **Fault-to-transition latency:** transition `t_us - fault_t_us` (target clock; includes the UDP receive in `telemetry_rx` through IPC/`devctl` to `safety_rm` transition, and excludes the network).

## 8. Validation order and error codes

`ng_decode()` checks in this order and returns the first failure:

1. `len < 20` -> `NG_E_SHORT`
2. magic != `0x4E47` -> `NG_E_MAGIC`
3. version != 1 -> `NG_E_VERSION`
4. unknown `msg_type` -> `NG_E_TYPE`
5. `payload_len` inconsistent with the type, `payload_len` > 1024 for STATUS/FAULT,
   or datagram length != `20 + payload_len + 4` -> `NG_E_LEN`
6. CRC mismatch -> `NG_E_CRC`

| Code | Value | Meaning |
|---|---|---|
| `NG_OK` | 0 | Frame accepted |
| `NG_E_SHORT` | -1 | Shorter than a header |
| `NG_E_MAGIC` | -2 | Bad magic |
| `NG_E_VERSION` | -3 | Unsupported protocol version |
| `NG_E_TYPE` | -4 | Unknown message type |
| `NG_E_LEN` | -5 | Length/payload_len inconsistency (truncated or oversized) |
| `NG_E_CRC` | -6 | CRC32 mismatch |
| `NG_E_RANGE` | -7 | Field outside its documented range (payload-level validation, Task 3) |
| `NG_E_NONFINITE` | -8 | NaN or infinity in a float field (payload-level validation) |

`NG_E_RANGE` and `NG_E_NONFINITE` are produced by the payload validators and the command
gate, not by `ng_decode()`.

## 9. Worked example (real output)

Telemetry with `seq = 1`, `t_us = 1700000000000000`, position `(12.5, -34.25, -8.0)`,
velocity `(3.75, -2.5, 0.5)`, `alt_m = 120.25`, `gps_quality = 87`,
`nav_confidence = 93`, `estimator_health = 0`, `flight_mode = 2`,
`status_flags = 0xA5A5`. Encoded by the codec under test:

```
4E 47 01 01 00 00 00 01 00 06 0A 24 18 1E 40 00
00 24 00 00 41 48 00 00 C2 09 00 00 C1 00 00 00
40 70 00 00 C0 20 00 00 3F 00 00 00 42 F0 80 00
57 5D 00 02 00 00 A5 A5 5D E5 3B 32
```

60 bytes total. Header: magic `4E 47`, version `01`, type `01`, seq `00 00 00 01`,
`t_us` `00 06 0A 24 18 1E 40 00`, `payload_len` `00 24` (36), reserved `00 00`.
The final four bytes `5D E5 3B 32` are the CRC32 over the first 56 bytes.

## 10. Versioning

- A breaking change to framing, field order, field size or units increments the version
  byte and this document.
- Adding a message type, or defining a STATUS/FAULT payload, does not change the
  framing; receivers already reject unknown types and unknown types are additive.
- Receivers must reject an unknown version rather than attempt a best-effort parse.
