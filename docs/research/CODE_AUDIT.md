# NavGuard Read-Only Code Audit

Audit of `qnx/` (all `.c` and `.h`), `host/tests/fault_runner.py`, `host/tests/measure.py`, `host/dashboard/server.py`, and `README.md`, `docs/MASTER_PROMPT.md`, `docs/SAFETY_MODEL.md`, `docs/ACCEPTANCE.md`, and `docs/QNX_EVIDENCE_MAP.md`, against `artifacts/target_tests/`.

Findings are ranked **high** to **low** across the three requested categories:
1. **Bugs**
2. **Safety-logic holes**
3. **Doc claims not backed by code or `artifacts/`**

---

## High Severity

### 1. [Safety-Logic Hole] `supervisor` clears restart lockout policy before `safety_rm` validates operator reset
- **Location:** `qnx/supervisor/supervisor.c:772-780` (also `qnx/supervisor/supervisor.c:566-573` and `qnx/supervisor/supervisor.c:626-633`)
- **What is wrong:** In all three `NG_CMD_SUP_OPERATOR_RESET` handling paths, `supervisor` calls `ng_restart_operator_reset(&policy)` and `report_worker_to_rm(&rm_fd, worker_alive, 0u)` *before* `devctl(rm_fd, NG_DCMD_OPERATOR_RESET, NULL, 0, NULL)` succeeds.
- **Trigger scenario:** While `safety_rm` is in `RECOVERY_LOCKOUT` and telemetry is stale (`telem_age_ns > 500 ms`), an operator sends `NG_CMD_SUP_OPERATOR_RESET`; `safety_rm` rejects the reset with `EAGAIN` and stays in `RECOVERY_LOCKOUT`, but `supervisor` has already cleared `policy.locked`, `policy.count`, and `restarts_in_window`, allowing 3 more restarts if the worker crashes again or if `safety_rm` is later reset.
- **Suggested fix:** Call `ng_restart_operator_reset(&policy)` and `report_worker_to_rm(&rm_fd, worker_alive, 0u)` only after `devctl(rm_fd, NG_DCMD_OPERATOR_RESET, NULL, 0, NULL)` returns `EOK`.

### 2. [Bug — Thread Race / Memory Ordering] `ng_seq_write_begin` places `release` fence after the sequence store
- **Location:** `qnx/safety_rm/ng_seqlock.h:28-34`
- **What is wrong:** `ng_seq_write_begin()` stores `s + 1u` with `memory_order_relaxed` and then executes `atomic_thread_fence(memory_order_release)`, which in C11 only orders *preceding* writes against *subsequent* atomic stores and does not prevent subsequent payload stores from being reordered before the odd sequence store on weakly ordered architectures (`aarch64le`).
- **Trigger scenario:** On the Raspberry Pi 5 (`aarch64le`), `safety_loop_thread` updates `g_out_slot` (`qnx/safety_rm/safety_rm.c:776-794`) and the CPU/compiler reorders a payload store before `g_out_slot.lock.seq` becomes odd, allowing `ng_seq_read()` in `sender_thread`, `io_read`, or `io_devctl` to observe `s1 == s2` (even) with torn struct contents.
- **Suggested fix:** Replace `atomic_thread_fence(memory_order_release)` in `ng_seq_write_begin()` with `atomic_thread_fence(memory_order_seq_cst)` so the odd sequence store is ordered before all subsequent payload writes on ARM64.

### 3. [Safety-Logic Hole] `safety_rm` treats `hb_ns == 0` as fresh (`hb_age_ns = 0`) and initialises `worker_alive = 1`
- **Location:** `qnx/safety_rm/safety_tick.c:39` and `qnx/safety_rm/safety_rm.c:647,708-710,1072`
- **What is wrong:** `g_worker_slot.alive` is initialised to `1u` at `safety_rm` startup before `supervisor` connects, and `ng_safety_tick()` / `safety_loop_thread()` set `h.hb_age_ns = 0u` whenever `hb_ns == 0u`.
- **Trigger scenario:** If `safety_rm` and `telemetry_rx -K` run without `supervisor` and `estimator` (or `estimator` hangs on startup before its first heartbeat and `supervisor` has not yet killed it), `safety_rm` sees `worker_alive == 1` and `hb_age_ns == 0`, transitions `INIT -> NORMAL` after 1000 ms of healthy telemetry, and accepts proposals without ever receiving a worker heartbeat.
- **Suggested fix:** Initialise `g_worker_slot.alive` to `0u` until `supervisor` reports a live worker and require `hb_ns != 0u` before `INIT -> NORMAL` or `ng_sm_operator_reset()` can succeed.

---

## Medium Severity

### 4. [Safety-Logic Hole] `NG_MSG_PROPOSAL` in `telemetry_rx` skips sender-timestamp freshness validation
- **Location:** `qnx/telemetry/telemetry_rx.c:477-516`
- **What is wrong:** Unlike `NG_MSG_TELEMETRY` (`qnx/telemetry/telemetry_rx.c:434`), the `NG_MSG_PROPOSAL` handler checks `ng_seq_check()` and `ng_decode_proposal()` but never calls `ng_freshness_check()` on `hdr.t_us`.
- **Trigger scenario:** A delayed or spoofed UDP `NG_MSG_PROPOSAL` frame arrives with the next `seq` and a `t_us` hours behind `prop_tracker.last_t_us`; `telemetry_rx` accepts it and writes it to `/dev/navguard/control`, where `safety_rm` stamps `rx_ns = monotonic_ns()` and treats it as fresh.
- **Suggested fix:** Call `ng_freshness_check(&prop_tracker, hdr.t_us)` in the `NG_MSG_PROPOSAL` handler of `qnx/telemetry/telemetry_rx.c` and reject frames that return `NG_SEQ_STALE`.

### 5. [Safety-Logic Hole] `supervisor` reset-timeout path triggers `NG_DCMD_OPERATOR_RESET` with `last_hb_ns == 0`
- **Location:** `qnx/supervisor/supervisor.c:626-647`
- **What is wrong:** When `NG_CMD_SUP_OPERATOR_RESET` spawns `estimator` from `worker_alive == 0`, `supervisor` waits up to `reset_deadline_ns` (1000 ms) for `last_hb_ns != 0u`, but if the deadline expires with `last_hb_ns == 0u`, it still clears `policy` and calls `NG_DCMD_OPERATOR_RESET`.
- **Trigger scenario:** After `RECOVERY_LOCKOUT`, a newly spawned `estimator` hangs on startup and sends no heartbeat within 1000 ms of an operator reset; `supervisor` hits `now_ns >= reset_deadline_ns`, resets its restart policy, and calls `NG_DCMD_OPERATOR_RESET` (which would also succeed in `safety_rm` if `g_hb_slot.hb_ns == 0u`).
- **Suggested fix:** When `now_ns >= reset_deadline_ns` and `last_hb_ns == 0u`, reply `EAGAIN` to `reset_rcvid` and clear `reset_pending` without calling `ng_restart_operator_reset(&policy)` or `NG_DCMD_OPERATOR_RESET`.

### 6. [Bug — Unchecked Return Value] `telemetry_rx` counts `rx_ok` and advances trackers when `safety_rm` IPC fails
- **Location:** `qnx/telemetry/telemetry_rx.c:464-473,501-506`
- **What is wrong:** `telemetry_rx` commits `telem_tracker`/`prop_tracker` and increments `stats.rx_ok` without checking the return value of `rm_devctl(..., NG_DCMD_SET_TELEMETRY, ...)` or `rm_write_proposal(...)`.
- **Trigger scenario:** When `safety_rm` is unavailable or returns an error on `devctl`/`write`, `telemetry_rx` drops the telemetry or proposal while incrementing `rx_ok` and rejecting any retry of that `seq` as `DUPLICATE`.
- **Suggested fix:** Only commit `telem_tracker`/`prop_tracker` and increment `stats.rx_ok` when `rm_devctl()` or `rm_write_proposal()` returns `0`.

### 7. [Bug — Signed/Unsigned Mixup] `io_devctl` compares signed `int32_t msg->i.nbytes` against `size_t`
- **Location:** `qnx/safety_rm/safety_rm.c:460,475,488,501,516`
- **What is wrong:** `msg->i.nbytes` is a signed `int32_t` in QNX `io_devctl_t`, so comparing `msg->i.nbytes < sizeof(...)` promotes a negative `nbytes` to a huge `size_t` and bypasses the buffer-size check.
- **Trigger scenario:** A client sends `NG_DCMD_GET_STATUS` (or `GET_DECISION`, `GET_FAULTS`, `GET_TIMING`, `GET_TELEMETRY`) with `msg->i.nbytes < 0`, passing the size check and causing `io_devctl` to copy the response struct into the reply buffer.
- **Suggested fix:** Reject negative sizes explicitly with `if (msg->i.nbytes < 0 || (size_t)msg->i.nbytes < sizeof(...)) return EINVAL;` in each `GET_*` devctl handler.

### 8. [Bug — Input Validation / Socket Desync] `DashboardHandler.do_POST` crashes on invalid `Content-Length` and leaves excess bytes on keep-alive sockets
- **Location:** `host/dashboard/server.py:240-242`
- **What is wrong:** `int(self.headers.get("Content-Length", "0") or "0")` raises `ValueError` on non-integer headers, and `self.rfile.read(min(content_len, 4096))` leaves `content_len - 4096` unread bytes on an `HTTP/1.1` persistent connection.
- **Trigger scenario:** A client sends `POST /reset` with `Content-Length: invalid` (causing an unhandled `ValueError`) or `Content-Length: 8192` on a keep-alive socket (corrupting the next HTTP request on that connection).
- **Suggested fix:** Parse `Content-Length` inside a `try/except ValueError` block returning `400 Bad Request` on invalid or oversized values, and close or drain the stream when `content_len > 4096`.

---

## Low Severity

### 9. [Bug — Double-Count / Post-Publish Mutation] `safety_rm` updates `timing.misses` after publishing `g_out_slot`
- **Location:** `qnx/safety_rm/safety_rm.c:774-802`
- **What is wrong:** `ng_timing_record()` increments `timing.misses` when `lateness_ns + exec_ns > NG_LOOP_PERIOD_NS`, and then after `g_out_slot` is published, lines `797-801` add `skips` (`>= 1`) to `timing.misses` again whenever `end_ns > next_ns`.
- **Trigger scenario:** A tick that finishes past `next_ns` records one miss in `ng_timing_record()` (published immediately) and a second miss via `timing.misses += skips` (visible on the following tick).
- **Suggested fix:** Compute `skips` and update `timing.misses` once before writing `g_out_slot`.

### 10. [Bug — Error Reporting] `procmgr_ability()` return value `-1` passed to `strerror()` instead of `errno`
- **Location:** `qnx/estimator/estimator.c:154-158` and `qnx/supervisor/supervisor.c:165-168`
- **What is wrong:** `procmgr_ability()` returns `-1` on failure and sets `errno`, but both `drop_privileges()` functions pass the `-1` return value to `strerror()`.
- **Trigger scenario:** If `procmgr_ability()` fails on a restricted QNX image, `slog2f()` logs `"Unknown error -1"` instead of the actual `errno` description.
- **Suggested fix:** Save `errno` when `procmgr_ability()` returns `-1` and pass `strerror(saved_errno)` to `slog2f()`.

### 11. [Bug — Unchecked `None` / Negative Pack] `fault_runner.py` assumes `restarts_in_window` is non-`None` and `last_telem_us >= 600_000`
- **Location:** `host/tests/fault_runner.py:662-663,1307-1311`
- **What is wrong:** Line `1308` evaluates `runner.target.restarts_in_window > 0` without guarding against `None` (unlike `host/tests/measure.py:367`), and `_run_f10` computes `last_telem_us - 600_000` without clamping at `0` before packing as `uint64_t`.
- **Trigger scenario:** Calling `_run_f10` when `last_telem_us < 600_000` produces a negative `stale_us` that raises `struct.error` during frame packing, and a `None` `restarts_in_window` in `run_faults()` raises `TypeError`.
- **Suggested fix:** Use `(runner.target.restarts_in_window or 0) > 0` in `run_faults()` and `max(0, base_us - 600_000)` in `_run_f10()`.

### 12. [Doc Claim Not Backed by Code] `README.md` lists `DISARM` as a configurable `safety_rm` fallback
- **Location:** `README.md:72`
- **What is wrong:** `README.md:72` states that `FAILSAFE` "emits configured fallback (`HOLD`, `LAND`, `RTL`, `DISARM`)", whereas `qnx/safety_rm/safety_rm.c:962-977` (`parse_fallback`) only accepts `hold`, `land`, and `rtl`, and no code path in `safety_rm` ever emits `NG_ACT_DISARM`.
- **Trigger scenario:** Running `safety_rm -f disarm` exits with `invalid fallback: disarm` (`qnx/safety_rm/safety_rm.c:1026-1028`).
- **Suggested fix:** Remove `DISARM` from the configurable `safety_rm` fallback list in `README.md:72` or clarify that `DISARM` is only a protocol/simulator action and not selectable via `safety_rm -f`.

### 13. [Doc Claim Not Backed by Artifacts] `docs/QNX_EVIDENCE_MAP.md` cites `F03` for `NG_WORKER_STARTUP_GRACE_MS` and `estimator.c` for `slog2_navguard.txt`
- **Location:** `docs/QNX_EVIDENCE_MAP.md:12,14`
- **What is wrong:** Row `Process Management` (`docs/QNX_EVIDENCE_MAP.md:12`) cites `F03` as verifying `startup grace NG_WORKER_STARTUP_GRACE_MS 1000 ms`, but `F03` only tests a running worker's heartbeat freeze (`hb expired`) and no artifact in `artifacts/target_tests/` records a `startup grace expired` event; row `slog2 Structured Logging` (`docs/QNX_EVIDENCE_MAP.md:14`) lists `estimator.c` in the source column, but `artifacts/target_tests/slog2_navguard.txt` contains only `navguard_safety_rm`, `navguard_telemetry_rx`, and `navguard_supervisor` entries.
- **Trigger scenario:** Inspecting `artifacts/target_tests/fault_run_qnx_pi5_run4.json` and `artifacts/target_tests/slog2_navguard.txt` shows no `startup grace` trigger and no `navguard_estimator` log buffer output.
- **Suggested fix:** Remove the `startup grace NG_WORKER_STARTUP_GRACE_MS 1000 ms` verification claim from the `F03` cell in `docs/QNX_EVIDENCE_MAP.md:12` and note in row 14 that `estimator.c` `slog2` output is not captured in `slog2_navguard.txt`.
