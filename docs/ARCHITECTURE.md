# NavGuard Architecture

NavGuard separates untrusted navigation planning from the authoritative safety-control layer using four QNX 8.0 processes (`safety_rm`, `telemetry_rx`, `supervisor`, `estimator`) and a Python 3 stdlib host suite (simulator, UDP bridge, dashboard, fault runner).

## 1. Processes, Threads, and Priorities

| Process | Thread | Scheduling Policy & Priority | Privilege | Responsibility |
|---|---|---|---|---|
| `safety_rm` | `safety_loop_thread` | `SCHED_FIFO`, priority `50` (default `-p 50`) | `root` (with `mlockall`) | 10 ms periodic safety tick, state machine, command gate, timing ring |
| `safety_rm` | `sender_thread` | Normal (default) | `root` | Drains SPSC decision ring & fault transitions every 20 ms; sends UDP `DECISION`/`STATUS` and `slog2f` |
| `safety_rm` | main (`dispatch_block`) | Normal (default) | `root` | Serves `/dev/navguard/control` `read`, `write`, `devctl` |
| `telemetry_rx` | `rx_thread` | `SCHED_FIFO`, priority `30` (default `-p 30`) | `root` | Owns UDP `47910`, validates frames, pushes telemetry/proposals/stats to `safety_rm`, relays fault IPC |
| `telemetry_rx` | main | Normal (default) | `root` | Signal handling and thread join |
| `supervisor` | main (`MsgReceive`) | `SCHED_FIFO`, starts at `20` (`NG_SUPERVISOR_PRIO`), floats via QNX priority inheritance (observed at `10f` in `RECEIVE`) | `root` (`procmgr_ability` keeps `SPAWN`, `PUBLIC_CHANNEL`, `SETUID`, `SETGID`, and root `MEM_LOCK`/`PRIORITY` for spawned `safety_rm`; denies & locks `FORK`, `IO`, `CHROOT`, `REBOOT`, `POWER`, plus non-root `MEM_LOCK`/`PRIORITY`) | Spawns `safety_rm` (if `/dev/navguard/control` does not already exist), `estimator` (at `SCHED_RR` 10), & `cpu_hog`; 50 ms `NG_PULSE_TICK`, 100 ms `NG_DCMD_GET_STATUS` poll (200 ms `loop_seq` stall -> `SIGKILL`), 100 ms `safety_rm` respawn (capped at 5 per 60 s), heartbeat deadline (default 400 ms) / startup grace (`NG_WORKER_STARTUP_GRACE_MS` 1000 ms), bounded estimator restart & lockout |
| `supervisor` | `reaper_thread` | `SCHED_FIFO`, priority `20` (`NG_SUPERVISOR_PRIO`) | `root` | Calls `waitpid(-1, &status, 0)`, records exit status, sends `NG_PULSE_CHILD_EXIT` pulse |
| `estimator` | main (`MsgReceive`) | `SCHED_RR`, priority `10` (explicit via `posix_spawnattr`) | Drops to `uid 1000` / `gid 1000` via `procmgr_ability` (keeps `PUBLIC_CHANNEL` and locked `CONNECTION`) + `setgid`/`setuid` | 20 ms `NG_PULSE_TICK` computes `ng_nav_step`, writes proposal & `NG_DCMD_HEARTBEAT` to `safety_rm`, sends `NG_PULSE_HEARTBEAT` to `supervisor` |

In QNX, `MsgReceive()` threads inherit the priority of each received message or pulse: `supervisor` main starts at `SCHED_FIFO` `20` (`NG_SUPERVISOR_PRIO`), floats to the priority of each heartbeat or tick pulse (observed at `10f` while blocked in `RECEIVE` in [pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt)), and runs at `20` when `reaper_thread` (`20f`) sends `NG_PULSE_CHILD_EXIT`.

Optional stress tool: `cpu_hog` spawns 4 threads at `SCHED_RR` priority `10` (below `telemetry_rx` at 30 and `safety_loop_thread` at 50).

## 2. Data Paths and IPC Mechanisms

### Resource Manager (`/dev/navguard/control`)

`safety_rm` registers `/dev/navguard/control` (`S_IFNAM | 0660`) using `dispatch_create()`, `iofunc_func_init()`, `iofunc_attr_init()`, `resmgr_attach()`, `dispatch_context_alloc()`, `dispatch_block()`, and `dispatch_handler()`.

- **`write()`:** `estimator` and `telemetry_rx` write a 24-byte `ng_proposal_t` (`io_write` -> `resmgr_msgread` -> `g_prop_slot`).
- **`read()`:** Returns a single-line UTF-8 `key=value` status snapshot (`io_read`).
- **`devctl()` (`qnx/safety_rm/ng_devctl.h`):**
  - `NG_DCMD_GET_STATUS` (`__DIOF`): returns `ng_rm_status_t`
  - `NG_DCMD_GET_DECISION` (`__DIOF`): returns `ng_decision_t`
  - `NG_DCMD_GET_FAULTS` (`__DIOF`): returns `ng_rm_faults_t` (up to 16 recent transitions)
  - `NG_DCMD_GET_TIMING` (`__DIOF`): returns `ng_rm_timing_t` (ticks, misses, exec/period/lateness, p50/p99)
  - `NG_DCMD_GET_TELEMETRY` (`__DIOF`): returns `ng_rm_telem_age_t` (latest telemetry + age + valid flag)
  - `NG_DCMD_SET_TELEMETRY` (`__DIOT`): `telemetry_rx` pushes validated `ng_rm_telem_t`
  - `NG_DCMD_HEARTBEAT` (`__DION`): `estimator` updates `g_hb_slot`
  - `NG_DCMD_SET_WORKER` (`__DIOT`): `supervisor` updates `worker_alive` and `restarts_in_window`
  - `NG_DCMD_SET_PEER` (`__DIOT`): `telemetry_rx` updates host return IPv4/port
  - `NG_DCMD_SET_RX_STATS` (`__DIOT`): `telemetry_rx` pushes rx/reject counters and last fault id/timestamp
  - `NG_DCMD_OPERATOR_RESET` (`__DION`): triggers operator reset in `safety_loop_thread`
  - `NG_DCMD_RESET_TIMING` (`__DION`): resets timing counters/ring in `safety_loop_thread`

### Lock-Free Seqlock Slots (`qnx/safety_rm/ng_seqlock.h`)

To keep `safety_loop_thread` free of mutexes and unbounded blocking, `safety_rm` uses single-writer seqlock slots (`g_telem_slot`, `g_hb_slot`, `g_worker_slot`, `g_prop_slot`, `g_out_slot`, `g_peer_slot`, `g_rxstats_slot`). Writers increment an atomic sequence counter to odd before writing and even after; readers (`ng_seq_read`) retry at most `NG_SEQLOCK_MAX_RETRIES` (8) times and keep their previous snapshot if the writer remains active.

### SPSC Decision Ring

`safety_loop_thread` pushes state/action/reason changes into `g_dec_ring` (16-entry power-of-two ring buffer with `_Atomic uint32_t head` and `tail`). `sender_thread` drains the ring in order and transmits `NG_MSG_DECISION` frames over UDP `47911`.

### Native QNX Channels, Pulses, and `MsgSend`

- `estimator` attaches `NG_EST_NAME` (`"navguard_estimator"`) and `supervisor` attaches `NG_SUP_NAME` (`"navguard_supervisor"`) via `name_attach()`.
- Both use `ConnectAttach(ND_LOCAL_NODE, 0, attach->chid, _NTO_SIDE_CHANNEL, 0)` with `timer_create(CLOCK_MONOTONIC, &ev, ...)` and `SIGEV_PULSE_INIT` to deliver `NG_PULSE_TICK` pulses on their own channels.
- `estimator` opens `NG_SUP_NAME` via `name_open()` **before** `drop_privileges()`, and keeps `PROCMGR_AID_CONNECTION` (allowed and locked for `NONROOT`) across `setuid(1000)` because QNX 8.0 requires `PROCMGR_AID_CONNECTION` at `MsgSendPulse()` time to send a pulse to a channel owned by another uid (`supervisor` runs as `uid 0`).
- `supervisor`'s `reaper_thread` sends `NG_PULSE_CHILD_EXIT` with the exited `pid` via `MsgSendPulse()`.
- `telemetry_rx` relays `NG_MSG_FAULT` commands to `estimator` or `supervisor` using `name_open()` and `MsgSend()` bounded by `TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, ...)` with a 100 ms timeout (`1000 ms` for `NG_CMD_SUP_OPERATOR_RESET`).

## 3. Message Formats

All UDP wire framing, byte order, CRC32, message types, field offsets, and valid ranges are specified in [protocol/protocol.md](../protocol/protocol.md) and [protocol/message_schema.md](../protocol/message_schema.md).

## 4. Startup Order and Process Tree

`scripts/run_target.sh start` brings up the target processes in order:

1. Start `telemetry_rx -K` in the background (`-K` allows `supervisor` to remain the sole heartbeat authority or disables `telemetry_rx` synthetic heartbeat if configured).
2. Start `supervisor` in the background; `supervisor` becomes the parent of both `safety_rm` (via `posix_spawn()` when `/dev/navguard/control` does not already exist) and `estimator` (via `posix_spawn()`).
3. Poll up to 4 seconds for `/dev/navguard/control` to appear.

## 5. Failure Handling

- **Planner hang or crash:** `safety_loop_thread` never waits on `estimator`. Stale heartbeat (> 250 ms) or `worker_alive == 0` transitions `safety_rm` to `FAILSAFE` (`HOLD`, `LAND`, `RTL`, or `DISARM`). `supervisor` kills hung workers (`SIGKILL` after 400 ms heartbeat deadline, or after `NG_WORKER_STARTUP_GRACE_MS` 1000 ms if a newly spawned worker never sends an initial heartbeat) and respawns up to 3 times in 60 s before entering `RECOVERY_LOCKOUT`.
- **Telemetry loss or corruption:** Malformed, bad-CRC, duplicate, out-of-order, or stale frames are rejected in `telemetry_rx` without touching `g_telem_slot`. Link silence > 500 ms transitions `safety_rm` to `FAILSAFE`. After `1000 ms` (`NG_SESSION_GAP_NS`) without accepted telemetry or proposals, `telemetry_rx` resets its sequence tracker for a new session while `safety_rm` remains in `FAILSAFE` until the full recovery hold completes.
- **Resource manager disconnect:** `telemetry_rx`, `estimator`, and `supervisor` detect disconnect `errno` values (`EBADF`, `ENOENT`, `ENXIO`, `ESRCH`, `ECONNRESET`, `EPIPE`), close the fd, and retry opening `/dev/navguard/control`.
