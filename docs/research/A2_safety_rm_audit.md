# A2 Safety RM Audit

Scope: `qnx/safety_rm/*.c`, `qnx/safety_rm/*.h`, `qnx/common/*` (resource manager handlers, devctl authorization, seqlock, 10 ms loop timing, state machine, command gate, protocol parsing/bounds). Read-only static audit; no build, no runtime tests, no network.

## Findings (ranked)

### 1. Operator reset is accepted then immediately re-locks out in the same tick
- **Severity:** must-fix
- **Location:** `qnx/safety_rm/safety_rm.c:775-831`, `qnx/safety_rm/state_machine.c:80-82`, `qnx/safety_rm/state_machine.c:135-158`
- **Concrete scenario:** `worker_slot.restarts_in_window == 3`, state is `RECOVERY_LOCKOUT`, and telemetry/heartbeat/worker health are fresh. A root client issues `NG_DCMD_OPERATOR_RESET`. The reset branch builds `h` with `restarts_in_window = cur_worker.restarts_in_window` and calls `ng_sm_operator_reset()`, which does not check restart count; it transitions to `FAILSAFE` and the devctl returns `EOK`. In the same 10 ms tick, `ng_safety_tick()` builds `in.restarts_in_window` from the same `cur_worker` snapshot and calls `ng_sm_step()`. `ng_sm_step()` checks `restarts_in_window >= NG_MAX_RESTARTS` before other logic and transitions `FAILSAFE -> RECOVERY_LOCKOUT` again. The caller observes a successful reset, but the state machine ends the tick in lockout and proposals are still rejected.
- **Smallest fix:** When an operator reset is accepted, clear the local restart count used by the rest of the tick and publish the cleared value to the worker slot (for example, set `cur_worker.restarts_in_window = 0` and seqlock-write `g_worker_slot` before building `in`), so the same tick cannot immediately re-trigger lockout. Keep supervisor restart-budget clearing as the authority for subsequent ticks.

### 2. Unknown estimator-health values are treated as "not failed"
- **Severity:** must-fix
- **Location:** `qnx/safety_rm/state_machine.c:103-116`, `qnx/safety_rm/safety_rm.c:591-609`
- **Concrete scenario:** A telemetry source writes `estimator_health = 7` (outside the defined 0=OK, 1=DEGRADED, 2=FAILED set) via `NG_DCMD_SET_TELEMETRY`. The handler stores the payload as-is. `ng_sm_step()` computes `est_ok = (h->estimator_health != NG_ESTIMATOR_FAILED)`; value 7 is treated as not failed. With fresh telemetry/heartbeat, `worker_alive == 1`, and good GPS/confidence, the state machine does not enter `FAILSAFE` for estimator failure and can promote through `INIT/DEGRADED -> NORMAL`. An invalid/unknown estimator-health value bypasses the intended estimator-failed failsafe trigger.
- **Smallest fix:** Treat only explicitly safe values as not failed (e.g. `estimator_health == 0 || estimator_health == 1`; treat 2 and any unknown value as failed), and/or validate `estimator_health` in `NG_DCMD_SET_TELEMETRY` and reject out-of-range values with `EINVAL`.

### 3. Heartbeat devctl is callable by any client that can open the control node
- **Severity:** should-fix
- **Location:** `qnx/safety_rm/safety_rm.c:601-609`, `qnx/safety_rm/safety_rm.c:1170-1199`
- **Concrete scenario:** `/dev/navguard/control` is created mode `0660` with the worker group. A non-root process in that group (not the estimator) opens the node and issues `NG_DCMD_HEARTBEAT` every 100 ms while the estimator is stalled. The handler updates `g_hb_slot.hb_ns` with no caller identity check. If supervisor still reports `worker_alive == 1` and estimator health is not `FAILED`, `hb_age_ns` stays fresh and `ng_sm_step()` will not take the `NG_R_HB_STALE` failsafe path. A stalled worker can be masked by another group-member process.
- **Smallest fix:** Bind heartbeat acceptance to an expected identity (check caller PID/UID against the registered worker) or require a supervisor-mediated heartbeat path. If non-root estimator heartbeats must remain, record and verify the authorized heartbeat client at connect/registration time.

### 4. SET_TELEMETRY accepts out-of-range health/range fields without validation
- **Severity:** should-fix
- **Location:** `qnx/safety_rm/safety_rm.c:581-599`, `qnx/safety_rm/state_machine.c:91-132`
- **Concrete scenario:** A root caller writes telemetry with `gps_quality = 255`, `nav_confidence = 255`, `estimator_health = 0`, and `flight_mode = 255`. The handler stores the payload as-is. The state machine treats `gps_quality >= 50` and `nav_confidence >= 60` as fully healthy, so invalid high values can satisfy promotion/recovery conditions. Invalid fields also propagate into status/telemetry snapshots, making diagnostics misleading.
- **Smallest fix:** Validate `gps_quality <= 100`, `nav_confidence <= 100`, `estimator_health` in {0,1,2}, and `flight_mode` in range before storing. Reject invalid payloads with `EINVAL` (or clamp with a logged warning if compatibility requires).

### 5. Operator-reset devctl blocks the single dispatch thread
- **Severity:** should-fix
- **Location:** `qnx/safety_rm/safety_rm.c:653-688`, `qnx/safety_rm/safety_rm.c:1245-1277`
- **Concrete scenario:** A root client issues `NG_DCMD_OPERATOR_RESET`. The handler sets a request flag, then sleeps in 1 ms steps for up to 50 ms waiting for `g_reset_result`. Because the resource manager is served by a single dispatch loop in the same thread, heartbeat, telemetry, worker-state, peer, rx-stats, and proposal devctls/writes are not serviced during this wait. If heartbeat age is already near 250 ms, a 50 ms dispatch stall can delay the next heartbeat update enough that the next safety tick observes `hb_age_ns > NG_HB_STALE_NS` and enters `FAILSAFE` with `NG_R_HB_STALE`.
- **Smallest fix:** Make operator reset non-blocking (return pending/accepted state and let clients poll status) or handle the request asynchronously without sleeping in the dispatch thread.

### 6. Seqlock readers give up and keep stale snapshots under write contention
- **Severity:** should-fix
- **Location:** `qnx/safety_rm/ng_seqlock.h:49-72`, `qnx/safety_rm/safety_rm.c:496-509`, `qnx/safety_rm/safety_rm.c:728-748`
- **Concrete scenario:** A non-root process in the worker group floods `write()` proposals. Each write performs a seqlock write begin/end on `g_prop_slot`. The safety loop reads with `ng_seq_read()`, which retries only 8 times and returns failure when the writer is active. On failure the loop keeps `cur_prop` (old snapshot). After 100 ms, `proposal_age_ns` computed from the stale snapshot exceeds `NG_PROPOSAL_STALE_NS`; `ng_safety_tick()` emits `HOLD`/`STALE_PROPOSAL` even though newer proposals are being written. The result is a fail-safe denial of service from a non-root peer.
- **Smallest fix:** Use a latest-snapshot scheme that cannot starve readers under one writer (e.g. double buffer / atomic index) or make read retry policy bounded by time with yield rather than a fixed small attempt count.

### 7. `clock_gettime()` failure is ignored and can produce garbage ages
- **Severity:** should-fix
- **Location:** `qnx/safety_rm/safety_rm.c:146-152`
- **Concrete scenario:** `clock_gettime(CLOCK_MONOTONIC, &ts)` fails and leaves `ts` uninitialized/unchanged; `monotonic_ns()` still converts it to a `uint64_t`. A bogus `now_ns` can make telemetry/heartbeat/proposal ages compute as extremely large (forcing `FAILSAFE`/stale decisions) or, if smaller than stored rx timestamps, `age_ns()` clamps to 0 and makes stale inputs look fresh. Either outcome breaks the timing safety contract.
- **Smallest fix:** Check `clock_gettime()` return; on failure log and fail closed for that tick (treat ages as stale / emit `HOLD`) or abort the process so supervisor restarts it.

### 8. Proposal/telemetry counters wrap without saturating
- **Severity:** nit
- **Location:** `qnx/safety_rm/safety_rm.c:837-848`, `qnx/safety_rm/safety_rm.c:866-884`, `qnx/safety_rm/safety_rm.c:1098-1106`
- **Concrete scenario:** Over a long uptime, `loop_seq`, `proposals_accepted`, `proposals_rejected`, and `g_telem_slot.count` (reported as `telem_accepted`) increment past `UINT32_MAX` and wrap to zero. Status/UDP text then reports smaller counters than before, and operators or log consumers can misread system activity as reset or stalled. The signed wraparound comparison used for decision-seq freshness mitigates one case, but the reported counters themselves still wrap.
- **Smallest fix:** Use 64-bit counters for monotonic reporting fields, or saturate at `UINT32_MAX` and expose a wrap flag.

### 9. `ng_crc32()` returns 0 for a NULL buffer
- **Severity:** nit
- **Location:** `qnx/common/ng_crc32.c:17-31`, `qnx/common/ng_protocol.c:221-227`
- **Concrete scenario:** A future caller passes `(NULL, n>0)` to `ng_crc32()` and compares the result to an expected checksum of zero; the function returns 0 and the caller cannot distinguish "NULL input" from a real checksum. Current `ng_decode()` checks for `buf == NULL` before calling CRC, so this is not reachable in the audited path today.
- **Smallest fix:** Make the NULL case explicit (`return 0` only for `n==0`; assert/fail closed for `p==NULL && n>0`) or document the precondition in the API.

### 10. Dispatch failure exits with status 0
- **Severity:** nit
- **Location:** `qnx/safety_rm/safety_rm.c:1261-1277`
- **Concrete scenario:** `dispatch_block()` returns `NULL` with `errno != EINTR` (for example, resource-manager channel failure). The main loop breaks, the code sets `g_stop`, joins threads, cleans up, and returns 0. A supervising process that treats exit code 0 as a clean stop may log or handle it as intentional shutdown rather than a safety-component failure.
- **Smallest fix:** Return a non-zero exit code on unexpected dispatch failures.

## What I did not check
- `qnx/telemetry_rx`, `qnx/estimator`, `qnx/supervisor`, and `qnx/tests` behavior at runtime (out of scope except for context); I did not verify the full end-to-end reset choreography across processes.
- Actual QNX build/runtime behavior, scheduler timing on target hardware, or that reported target measurements still match this source revision.
- Host-side Python/bridge code, UDP packet sender behavior, simulator, and dashboard.
- `slog2`/QNX API failure semantics beyond visible return checks in this code.
- Concurrency/race behavior under real multi-threaded dispatch configurations; this audit assumes the current single dispatch thread shown in `safety_rm.c`.
- Cryptographic/authenticity properties of the protocol (CRC32 is integrity-only, not authentication); not treated as a bug because the design states that trust boundary.
