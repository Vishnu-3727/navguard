# A3 — Host Python audit (read-only)

Scope: `host/ngproto.py`, `host/bridge/`, `host/dev/fake_target.py`,
`host/tests/fault_runner.py`, `host/tests/measure.py`,
`host/dashboard/server.py`, `host/dashboard/flight_loop.py`,
`host/dashboard/app.js`. Findings were cross-checked against the normative C
implementation (`qnx/common/`, `qnx/safety_rm/`, `qnx/telemetry/`) and the
protocol/message-schema docs. No files other than this report were changed;
no code was run, built, or served.

Findings are ordered by severity. Each has a concrete failing scenario.

---

## 1. Stand-in can enter NORMAL with no worker heartbeat — must-fix

**File:** `host/dev/fake_target.py:594-597` (`_health()`), combined with
`host/dev/fake_target.py:492-498`.
**Normative behaviour:** `qnx/safety_rm/safety_tick.c:39` maps `hb_ns == 0`
(no heartbeat ever) to `UINT64_MAX`, so `ng_sm_step()` takes `FAILSAFE /
HB_STALE`; `safety_tick.c:65-68` requires a proposal to emit `PASS`.

**Scenario:** Drive the stand-in with telemetry only (one frame per 20 ms,
`gps_quality=95`, `nav_confidence=95`, `alt_m=10`, valid seq/`t_us`, no
proposals). `_health()` returns `hb_age_ns = 0`, so after about 1 s the state
machine promotes `INIT -> NORMAL`; `_on_telemetry()` then emits a
`PASS/NONE` decision with zero velocities. The real target never leaves
`FAILSAFE/HB_STALE` and emits its fallback `HOLD`. A dev run or the dashboard
therefore reports "all checks met" for a condition the QNX island rejects.

**Smallest fix:** In `_health()`, return a stale sentinel (e.g. `10**12`) for
`hb_age_ns` when `last_proposal_us is None`. Keep the `hb_age_ms = 0`
presentation only in the STATUS string, as `safety_rm.c:261-263` does.

---

## 2. Telemetry-receipt decisions fake recovery from command faults — must-fix

**File:** `host/dev/fake_target.py:492-498`; consumed by
`host/dashboard/flight_loop.py:1164-1167` (`_has_recovered()`).
**Normative behaviour:** `qnx/safety_rm/safety_tick.c:65-68` emits
`HOLD/STALE_PROPOSAL` when no fresh proposal exists; a target never emits a
`PASS` merely because telemetry arrived.

**Scenario:** Run F05 (`invalid_command`, NaN proposal) against the stand-in.
Each tick sends a telemetry frame then a proposal frame. The telemetry frame
is answered with `PASS/NONE`; the NaN proposal with `HOLD/NONFINITE`. After
the HOLD response, `_has_recovered("invalid_command")` checks
`any(d.action == ACT_PASS ...)` over subsequent decisions and immediately sees
the next telemetry-triggered `PASS`, marking `invalid_command` recovered in
about 20 ms and passing the recovery assertion — even though every proposal
is still being rejected. No such false recovery is possible on QNX.

**Smallest fix:** Do not emit a `PASS` decision from `_on_telemetry()`. Either
emit nothing there, or emit `HOLD/STALE_PROPOSAL` when `last_proposal_us` is
`None` or older than the proposal freshness window (100 ms).

---

## 3. Sequence tracker advanced before telemetry range validation — should-fix

**File:** `host/dev/fake_target.py:457-473`.
**Normative behaviour:** `qnx/telemetry/telemetry_rx.c:495-520` commits
`telem_tracker = tmp` only *after* `ng_telemetry_ranges_ok()` succeeds. The
stand-in's own comment at line 447 claims rejected packets never advance the
tracker, but the range-reject path does.

**Scenario:** Let the last accepted telemetry have `seq = N`. Send
`seq = N+1` with `gps_quality = 200` (out of the documented 0..100 range).
`_seq_status()` sets `_telem_last_seq = N+1`, then the range check rejects the
frame. Re-send the same `seq = N+1` with valid fields: `_seq_status()` returns
`duplicate` and the frame is never accepted. On QNX the rejected frame never
advances the tracker, so the valid retransmission is accepted.

**Smallest fix:** Decode and run `_telemetry_ranges_ok()` first; call
`_seq_status("telemetry", ...)` only after both succeed.

---

## 4. Stand-in lacks the 1000 ms new-session reset — should-fix

**File:** `host/dev/fake_target.py:429-441` (no session-gap handling anywhere
in the file). **Normative behaviour:** `qnx/telemetry/telemetry_rx.c:332-350`,
`488-489`, `535-536` reset `have_last`/`last_t_us` when more than
`NG_SESSION_GAP_NS` (1 s) elapsed since the last accepted frame of that type.

**Scenario:** F11 stops all traffic for 1000 ms; then the host simulator
restarts, so seq returns to 1 and `t_us` restarts near zero. In the stand-in,
`diff = (1 - last_seq) & 0xFFFFFFFF >= 0x80000000` yields `old`, and the
small `t_us` also fails the freshness check, so every resumed frame is
rejected and the stand-in never recovers. QNX resets both trackers after the
gap, accepts `seq = 1`, and follows the `FAILSAFE -> DEGRADED -> NORMAL` hold.

**Smallest fix:** Keep a monotonic receive timestamp per message type; if the
gap exceeds 1 s, clear `_telem_last_seq`/`_prop_last_seq` and
`last_telem_us`/`last_proposal_us` before the freshness/sequence checks.

---

## 5. One `worker_restart` fault is counted twice — should-fix

**File:** `host/dev/fake_target.py:550` and `host/dev/fake_target.py:487-490`.
**Normative behaviour:** the supervisor counts one restart per actual worker
restart; `MAX_RESTARTS` is 3 (`qnx/common/ng_config.h:37`).

**Scenario:** Send a single `worker_restart` fault. `_on_fault()` increments
`restarts_in_window` to 1 immediately and schedules a 250 ms crash window;
the next telemetry frame at/after that deadline increments it again to 2 and
sets `worker_alive = True`. Two injected restarts therefore reach 4 and put
the stand-in into `RECOVERY_LOCKOUT` after only two real restarts, where QNX
requires three. Dashboard readiness (`app.js:1070-1072`, `restarts === 0`)
also stays false. `flight_loop.py:763-769` already compensates for this
behaviour, which masks it in the suite.

**Smallest fix:** Increment in exactly one place — remove the increment at
line 550 and keep the one at line 490 (actual worker comeback), leaving only
the `worker_alive = False` / crash-window setup in `_on_fault()`.

---

## 6. Loop-timing window never exercises the command gate — should-fix

**File:** `host/tests/measure.py:158-162` (`send_keepalive()`) and
`host/tests/measure.py:321-334` (`measure_loop_timing()`), with
`host/tests/measure.py:172-184`.

**Scenario:** `measure_loop_timing(window_s)` calls `sleep_keepalive()`, which
sends telemetry only. On QNX, valid proposals double as the worker heartbeat
(`qnx/telemetry/telemetry_rx.c:569-576`), so no proposals means no heartbeats:
the target enters `FAILSAFE/HB_STALE` within 250 ms and
`ng_safety_tick()` (lines 55-68) never calls `ng_gate_check()`. The reported
`max_exec_us`/`p99_exec_us` are idle-loop figures, not NORMAL-operation gate
timing (consistent with the `0 us` values quoted in the README).

**Smallest fix:** In `measure_loop_timing()`, send a healthy `Proposal` on
each tick as well (e.g. add a proposal flag to `send_keepalive()` and set it
only for this window, or use the `healthy_step()` send pattern). Keep the
telemetry-only keepalive in fault-detection waits so heartbeat loss stays
observable.

---

## 7. Bridge accepts DECISION/STATUS frames from any UDP source — should-fix

**File:** `host/bridge/qnx_bridge.py:175-194` (`_dispatch()`), with the
wildcard bind at `host/bridge/qnx_bridge.py:96-101` and
`host/dashboard/server.py:406`.

**Scenario:** In remote mode the bridge receives on UDP port 47911 bound to
all interfaces, and `_run()` passes the source address to `_dispatch()` as
`_addr`, which is ignored. Any reachable sender can craft a datagram with
valid magic/version,
`msg_type = DECISION`, `state = NORMAL`, and a correct CRC. `_dispatch()`
appends it to `decisions` and sets `latest_decision`; the dashboard shows
`NORMAL`, and `FaultRunner._detect_transition()` can match the forged
decision and report a fault as detected/recovered.

**Smallest fix:** In `_dispatch()`, drop the frame when `_addr[0]` is not the
expected target host (`self.target_addr[0]`, or an explicitly established
peer) before decoding.

---

## 8. Unguarded `stat()` can kill the flight-loop thread — should-fix

**File:** `host/dashboard/flight_loop.py:696-712` (recording write path).

**Scenario:** While recording, the active `.jsonl` file is deleted or renamed
externally. On the next 10 Hz write, `self._rec_path.stat().st_size` raises
`FileNotFoundError`; nothing in `_step_once()` catches it, so the daemon
`flight-loop` thread exits. SSE then freezes, fault injection and the suite
stop advancing, and the recording file handle is never closed.

**Smallest fix:** Wrap the `stat()` in `try/except OSError` and, on failure,
call `stop_recording()` and add an operator event instead of propagating.

---

## 9. POST Host allowlist breaks wildcard-bound deployments — should-fix

**File:** `host/dashboard/server.py:239-255`.

**Scenario:** Start the dashboard with `--http-host` set to the wildcard
address. `configured_host` becomes that literal wildcard string, so the
allowed Host set is `{localhost, the loopback address, the wildcard string}`.
A remote browser opening
`http://<machine>:8080` sends `Host: <machine>:8080`, which is rejected with
403 for every POST — `/fault/...`, `/reset`, `/suite`, `/record/...` — while
GET and SSE still work. The UI appears connected but no control works.

**Smallest fix:** When the server is bound to a wildcard address, skip the
Host-name allowlist (retain the Origin check), or validate against the
request's local socket address / an explicitly configured public host.

---

## 10. POST body read can block a handler thread indefinitely — should-fix

**File:** `host/dashboard/server.py:257-268`.

**Scenario:** Send `POST /reset` with `Content-Length: 4096` but only one body
byte, keeping the connection open. `self.rfile.read(4096)` blocks forever;
`ThreadingHTTPServer` has no per-request timeout or thread cap, so each such
request permanently consumes a handler thread. Repeated requests exhaust
thread resources and make the dashboard unresponsive.

**Smallest fix:** Set a short socket timeout in the handler's `setup()` (or
use `select` with a deadline) around `rfile.read()`, and reject non-empty
bodies for endpoints that ignore them.

---

## 11. Remote command-fault detection uses a shorter timeout than transitions — should-fix

**File:** `host/tests/fault_runner.py:397-411` (`_detect_decision()`), compared
with `host/tests/fault_runner.py:377` (`_detect_transition()`).

**Scenario:** Run F05/F06/F07 against a remote target. Transitions get
`max(fault.timeout_s, 4.0)` = 4 s under load, but `_detect_decision()` waits
only `fault.timeout_s` = 2 s. A target under CPU stress that emits the correct
`HOLD/NONFINITE` at 3 s is recorded as `detected=False` and the fault fails
even though the command gate behaved correctly.

**Smallest fix:** Use the same remote extension in `_detect_decision()`:
`self._wait(predicate, max(fault.timeout_s, 4.0) if self.is_remote else
fault.timeout_s)`.

---

## 12. F19 shows a keyboard shortcut that does not exist — nit

**File:** `host/dashboard/app.js:371-372` and `host/dashboard/app.js:680-686`.

**Scenario:** `FAULT_ORDER[10]` is `safety_rm_crash` (F19) and is rendered with
badge `[11]`, but the keydown handler only maps `1`..`9` and `0` (to
`FAULT_ORDER[9]`). Pressing `1` twice triggers `gps_degrade` twice; there is
no keyboard path to F19.

**Smallest fix:** Remove the `[11]` badge for index 10, or add an explicit
chord (e.g. `Shift+1`) mapped to `FAULT_ORDER[10]`.

---

## 13. `encode()` leaks `NgError` instead of returning `b""` — nit

**File:** `host/ngproto.py:265-267`, `host/ngproto.py:275-280`,
`host/ngproto.py:337-342`.

**Scenario:** A test builds `Telemetry(gps_quality=300)` to provoke telemetry
range rejection and calls `bridge.send_telemetry()`. `_pack_telemetry()`
raises `NgError(E_RANGE)` from `_check_range()`, which `encode()` does not
catch (`except TypeError` only). The exception propagates into the fault
runner/flight loop instead of producing a frame; C `ng_encode()` instead
packs the low byte and the target rejects the frame normally with
`NG_E_RANGE`. The target-side rejection path is never exercised.

**Smallest fix:** Catch `NgError` alongside `TypeError` in `encode()` and
return `b""` as documented, or drop the producer-side range checks and leave
validation to the receiver.

---

## What I did not check

- Dynamic behaviour: no server, bridge, simulator, or target was started; no
  network access, build, or test execution was performed — this is a static
  read-only audit.
- QNX C implementation beyond the reference files used for comparison
  (`ng_protocol.c`, `packet_validation.c`, `command_gate.c`, `state_machine.c`,
  `safety_tick.c`, `telemetry_rx.c`, `safety_rm.c`, `ng_config.h`); target
  binaries, on-target timing, and the recorded artifacts were not validated.
- `host/simulator/` (`drone_sim.py`, `scenarios.py`), `host/sitl/`
  (`px4_adapter.py`, `mavlink_min.py`), `app.py`, `tools/`, and
  `host/tests/remote_target.py` (all outside the stated file scope).
- `host/tests/test_*.py` unit tests and whether they cover the findings above.
- HTML/CSS styling, the frozen-binary packaging scripts (`build.ps1`, the
  PyInstaller spec), and non-scoped documentation.
- Browser runtime behaviour, WebView integration, and accessibility of the
  dashboard (only static JS was read).
- Any aspect of cryptography, TLS, or authentication beyond the Host/Origin
  checks in `server.py`.
