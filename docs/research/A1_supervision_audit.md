# A1 — Supervision & restart-path audit

Read-only audit of `qnx/supervisor/supervisor.c` (safety_rm spawn, respawn cap, `loop_seq`
stall detection, `NG_CMD_SUP_RM_CRASH`, reaper thread, estimator restart policy) and the
reconnect paths in `qnx/telemetry/telemetry_rx.c` and `qnx/estimator/estimator.c` after a
`safety_rm` restart. Every finding below is by inspection of the source and of the
documents that state the intended behaviour; nothing was rebuilt, run, or measured on a
target. Files read: the three files above, `qnx/safety_rm/safety_rm.c`,
`state_machine.c`, `safety_tick.c`, `ng_seqlock.h`, `ng_devctl.h`,
`qnx/supervisor/restart_policy.c`, `qnx/common/ng_config.h`, `ng_ipc.h`,
`ng_protocol.h`, `qnx/estimator/nav_estimator.c`, `scripts/run_target.sh`, `README.md`,
`docs/SAFETY_MODEL.md`, `docs/ARCHITECTURE.md`.

Findings are ordered by severity and, within a severity, by how easily the failure is
reached. "Smallest fix" means the least invasive change that closes the specific hole,
not a redesign.

---

## 1. must-fix — The supervisor can block forever on the process it exists to restart

**Location:** `qnx/supervisor/supervisor.c:861` (`devctl(rm_fd, NG_DCMD_GET_STATUS, ...)`),
same unbounded pattern at `:205` (`NG_DCMD_SET_WORKER`) and `:453`
(`NG_DCMD_OPERATOR_RESET`).

**Scenario:** `safety_rm` is alive but stops servicing its resource-manager dispatch
thread — it is `SIGSTOP`ped, it deadlocks inside any `resmgr` handler, or it is stopped in
a debugger. At the next 100 ms poll the supervisor's *only* dispatch thread enters a
blocking `devctl` with no reply timeout and never returns. From that instant the supervisor
consumes no `NG_PULSE_CHILD_EXIT`, no heartbeat, and no tick: it never evaluates the
`loop_seq` stall, never issues the `SIGKILL`, never respawns `safety_rm`, and never answers
a pending operator reset. The island is left with no `safety_rm` and no working supervisor,
and only killing the supervisor recovers it.

**Smallest fix:** put the poll `devctl` under
`TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, ...)` — the pattern
already used at `telemetry_rx.c:250` — and treat `ETIMEDOUT` as stall evidence that counts
toward the 200 ms budget. Alternatively move polling to a separate thread so the receive
loop stays live.

---

## 2. must-fix — The `safety_rm` restart cap is a one-way latch

**Location:** `qnx/supervisor/supervisor.c:948` sets `rm_restart_capped = 1`;
`:839-840` is the only reader. `rm_restart_prune_and_count()` (`:390`) is only ever called
from `rm_restart_record()` (`:406`), which only runs when a child exit is reported
(`:936`).

**Scenario:** the spawned `safety_rm` exits immediately five times inside 60 s — a wrong-
architecture or non-executable `/tmp/safety_rm`, a missing `/dev/navguard` mount point so
`resmgr_attach` fails, or an operator pressing the F19 control five times. After the fifth
exit `rm_restart_capped = 1` and `rm_pending_respawn = 0`. Because no child now exists,
no further exit event can ever arrive, so the 60 s window is never re-evaluated: the
supervisor never retries, even minutes later after the operator has fixed the cause, and
nothing re-arms it (`NG_CMD_SUP_RM_CRASH` at `:1108` and the operator-reset paths all
require a live `safety_rm` or only exist to talk to it). The safety island is permanently
absent; the only trace is the single `SLOG2_ERROR` at `:950`.

**Smallest fix:** in the tick, when the window has drained, re-arm and back off:

```c
if (rm_restart_capped && rm_restart_prune_and_count(&rm_restarts, now_ns) == 0u) {
    rm_restart_capped = 0;
    rm_pending_respawn = 1;
    rm_respawn_at_ns = now_ns + NG_MS_TO_NS(NG_RM_RESPAWN_DELAY_MS);
}
```

and treat a `NG_CMD_SUP_RM_CRASH` that arrives while capped as an explicit re-arm.

---

## 3. must-fix — A lost `CHILD_EXIT` pulse leaves a reaped child permanently unaccounted

**Location:** `qnx/supervisor/supervisor.c:281` (`waitpid` reaps), `:283`
(`record_exit`), `:286-295` (six `MsgSendPulse` attempts), `:296-300` (gives up, logs only),
`:913` (`take_exit_status` is called *only* from the pulse handler).

**Scenario:** the supervisor's main thread is busy — inside one of finding 1's `devctl`
calls, or draining a burst of ticks — and its channel queue is full, so all six
`MsgSendPulse` attempts in the reaper return `EAGAIN`. The child has already been reaped,
so no second pulse can ever arrive and `take_exit_status()`'s ring entry is never read.
For the estimator, `worker_pid` stays `> 0` and `worker_alive` stays `1`, so
`report_worker_to_rm()` keeps advertising a live worker and `pending_respawn` is never set
(`:826` requires `!worker_alive`): the estimator is dead and never respawned, and the
island sits in `FAILSAFE` (`HB_STALE`) with no recovery path. For `safety_rm`, `rm_pid`
stays `> 0`, so `:921` never matches and no respawn is scheduled: the island loses its
`DECISION`/`STATUS` outputs permanently.

**Smallest fix:** stop making the pulse the only exit path. The reaper already stores the
record in `reaper.ring`; add an `_Atomic uint32_t` "exits pending" counter that the reaper
increments, and at the top of each tick call `take_exit_status()` for `worker_pid`,
`rm_pid` and `hog_pid`, then run the existing exit handling through one shared function.
Keep the pulse only as a wake-up.

---

## 4. should-fix — An untrusted telemetry field decides whether the operator may leave `RECOVERY_LOCKOUT`

**Location:** `qnx/safety_rm/safety_rm.c:808`
(`in.estimator_health = cur_telem.telem.estimator_health`), `qnx/safety_rm/safety_tick.c:42`,
`qnx/safety_rm/state_machine.c:147` (`ng_sm_operator_reset` refuses when
`estimator_health == 2`), reached from `qnx/supervisor/supervisor.c:1085`.

**Scenario:** the host keeps sending `estimator_health = 2`. That can be a host-side latch
left over from a past estimator fault, a simulator bug, or a planner that is simply wrong —
`estimator_health` is a field of the untrusted UDP telemetry payload
(`qnx/common/ng_protocol.h:59`). The QNX estimator has been restarted and is healthy,
telemetry and heartbeat are fresh, `worker_alive = 1`: every locally verifiable reset
precondition holds, but `ng_sm_operator_reset()` returns 0 for the wire field alone. Every
`NG_DCMD_OPERATOR_RESET` returns `EAGAIN`, the supervisor keeps its restart budget locked
as designed (`:1090`, `try_operator_reset` restore path), and the vehicle is pinned in
`RECOVERY_LOCKOUT`/`HOLD` until an external party changes what it transmits.

**Smallest fix:** compute `estimator_health` from facts the island already owns
(supervisor-reported `worker_alive` plus heartbeat age) and use the wire field only as an
additional *entry* condition into `FAILSAFE`; do not let it veto
`ng_sm_operator_reset()`.

---

## 5. should-fix — Restarting the supervisor orphans the estimator, then charges its own children for the collision

**Location:** `qnx/estimator/estimator.c:359-367` (`name_attach` failure → exit 1),
`qnx/supervisor/supervisor.c:342` (spawn), `:976` (`ng_restart_request` charge),
`:795-806` (heartbeat pulse handler, which never checks who sent the pulse).

**Scenario:** the supervisor exits or is restarted (documented as the remaining single
point of failure, to be covered by HAM) while the estimator is running. The estimator is
not killed with its parent, survives, notices its `sup_coid` is dead, reconnects to the new
supervisor's name and keeps pulsing it. The new supervisor then spawns a second estimator,
whose `name_attach(NG_EST_NAME)` fails with `EEXIST`; it exits before dropping privileges,
the reaper reports it, and `ng_restart_request()` charges a crash. Three such spawns inside
60 s lock the restart budget (`qnx/supervisor/restart_policy.c:34`) and drive `safety_rm`
into `RECOVERY_LOCKOUT` — while a perfectly healthy estimator is heartbeating. The
orphan's pulses satisfy `last_hb_ns` at `:797`, so the supervisor cannot distinguish its
own dead children from the live orphan and keeps re-spawning into the same collision.

**Smallest fix:** before spawning, find and kill any existing holder of `NG_EST_NAME`
(`name_open(NG_EST_NAME, 0)` → `ConnectClientInfo` → pid → `SIGKILL`), and reject a
heartbeat pulse whose sender pid is not the tracked `worker_pid` (or require
`msg_info.scoid == worker`'s coid).

---

## 6. should-fix — Ingress and the worker block forever on a wedged `safety_rm`

**Location:** `qnx/telemetry/telemetry_rx.c:198` (`write`), `:180` (`devctl`), `:145-169`
(blocking open/retry loop inside the rx thread); `qnx/estimator/estimator.c:501`, `:520`,
`:532`.

**Scenario:** `safety_rm` stops dispatching (finding 1's event). `telemetry_rx`'s
`SCHED_FIFO` 30 `rx_thread` is inside `write(conn->fd, &prop, sizeof prop)` or a `devctl`
with no timeout and never returns: UDP is no longer read, no telemetry reaches the island,
no session reset or stats push happens. The estimator blocks in `NG_DCMD_GET_TELEMETRY` at
`:501` and therefore also stops sending its *supervisor* heartbeat, which is later in the
same 20 ms tick (`:553`). Both directions fail safe (the island ages out telemetry), but
neither can recover on its own, and the supervisor's 400 ms heartbeat watchdog then
`SIGKILL`s a worker whose only fault was waiting on someone else's hang — charging a crash
to the estimator's restart budget for a safety_rm-side fault.

**Smallest fix:** bound each `/dev/navguard/control` call with `TimerTimeout` (send +
reply), as already done for native IPC at `telemetry_rx.c:250`; on `ETIMEDOUT` treat it as
a disconnect (close, reopen on the next iteration) instead of blocking.

---

## 7. should-fix — The ingest counters report success for frames that never reached `safety_rm`

**Location:** `qnx/telemetry/telemetry_rx.c:527-529` (telemetry), `:566-567` (proposal),
`:569-576` (interim heartbeat).

**Scenario:** `safety_rm` has just restarted. `rm_write_proposal()` fails both attempts
(`ESRCH`) and returns −1, but `stats.rx_ok++` still runs, `stats.last_err` is left
untouched, and the interim heartbeat is still pushed to the new instance. The STATUS line
(`safety_rm.c:296-331`) and the dashboard show proposals accepted and a fresh worker
heartbeat while the gate is emitting `STALE_PROPOSAL`/`HOLD`. The same happens for
`NG_DCMD_SET_TELEMETRY` at `:527`, whose return value is discarded entirely.

**Smallest fix:**

```c
if (rm_write_proposal(&conn, &stats, &prop) == 0) {
    stats.rx_ok++;
    /* interim HB only on success */
} else {
    stats.bad_rej++;
    stats.last_err = -1;
}
```

and apply the same on the telemetry branch.

---

## 8. should-fix — By default a ground-station proposal refreshes the *worker* heartbeat

**Location:** `qnx/telemetry/telemetry_rx.c:569-576` (`NG_DCMD_HEARTBEAT` on every accepted
proposal unless started with `-K`), consumed at `qnx/safety_rm/safety_rm.c:601-607` and
`safety_tick.c:39`.

**Scenario:** `telemetry_rx` without `-K` (the binary default; `scripts/run_target.sh:24`
does pass `-K`, manual starts do not). The supervisor dies — the documented single point of
failure — after having reported `worker_alive = 1`. The estimator then hangs or is killed.
Every accepted proposal keeps `g_hb_slot` fresh, so `hb_age_ns` stays below 250 ms and the
island stays in `NORMAL`, gating planner proposals, with no worker behind it. This
contradicts the model's own claim that only the worker heartbeat authorises `NORMAL`
(`docs/SAFETY_MODEL.md:82-84`).

**Smallest fix:** delete the interim heartbeat, or invert the switch (an explicit debug
flag, default off) and document that the estimator is the only writer of the heartbeat
slot.

---

## 9. should-fix — The operator reset is issued from the ingress thread, and the supervisor may hold it open for a second

**Location:** `qnx/telemetry/telemetry_rx.c:630-634` (1500 ms blocking send from
`rx_thread`), `qnx/supervisor/supervisor.c:1090-1101` (spawn, then defer the reply until
the first heartbeat or 1000 ms), `qnx/safety_rm/state_machine.c:143-146`.

**Scenario:** `operator_reset` arrives while `worker_alive == 0` (for example after
finding 5). The supervisor spawns the estimator and defers the reply until its first
heartbeat. If that worker cannot start — a name collision from finding 5, a slow exec
under CPU load, a missing binary — the reply is held for the full 1000 ms, and
`rx_thread` is blocked for that whole second, so no telemetry is ingested. The deferred
`ng_sm_operator_reset()` is then evaluated against telemetry that is ~1 s old and fails the
`telem_age_ns <= 500 ms` check, returning `EAGAIN`; ingress was dead for a second and the
reset still failed.

**Smallest fix:** hand the reset request off from `rx_thread` (fire-and-forget pulse to the
supervisor, or a one-shot helper thread) so ingress keeps running, and shorten the
deferral to a few heartbeats before returning `EAGAIN`.

---

## 10. should-fix — `GET_STATUS` errors other than "disconnect" are treated as "no evidence", so stall detection goes blind

**Location:** `qnx/supervisor/supervisor.c:863-867` (non-EOK that is not a disconnect error
does nothing), `:868-874` (staleness only accumulates on a *successful* read with an
unchanged seq); `qnx/safety_rm/safety_rm.c:411-414` returns `EAGAIN` when
`read_output_snapshot()` fails.

**Scenario:** the safety loop thread stops inside its publish window (between
`ng_seq_write_begin` and `ng_seq_write_end` of `g_out_slot`, `safety_rm.c:854-872`) — a
debugger or signal stop, or a fault while the thread is descheduled there. The seqlock
stays odd, so every subsequent `NG_DCMD_GET_STATUS` returns `EAGAIN`. `EAGAIN` is not in
`is_rm_disconnect_err()`, so the supervisor neither closes the fd nor advances
`rm_seq_stale_since_ns`; the 200 ms comparison is never reached and the `SIGKILL` never
happens, although the loop has genuinely stopped and outputs have frozen.

**Smallest fix:** treat any persistent non-EOK poll result as stall evidence — update
`rm_seq_stale_since_ns` on the first failure and kill when either "seq unchanged for
200 ms" or "N consecutive poll failures" holds.

---

## 11. should-fix — A failing spawn is retried forever at up to 10/s with one error line per attempt

**Location:** `qnx/supervisor/supervisor.c:842-851` and `:346-352` (safety_rm, retried every
tick when `rm_pending_respawn` is set), `:826-837` (estimator, retried every
`restart_delay_ms`).

**Scenario:** `/tmp/safety_rm` is absent, is the x86_64 build, or lacks the executable bit;
or the estimator path is wrong. `posix_spawn` fails on every retry and each failure writes
a `slog2f(SLOG2_ERROR)` plus a stdio line. The supervisor's slog2 buffer set is four pages
(`:100`), so within a minute the ring is overwritten by identical "posix_spawn failed"
lines and the one-off exit/transition records an operator actually needs are gone. Nothing
bounds the retries, and the `safety_rm` restart cap does not cover spawn failures.

**Smallest fix:** exponential backoff (100 ms → 1 s → 5 s, capped) and log only on state
change (first failure, give-up, recovery) instead of per attempt.

---

## 12. nit — The two restart windows disagree at the 60 s boundary

**Location:** `qnx/supervisor/restart_policy.c:9` (`(now_ns - ts_ns) <= NG_RESTART_WINDOW_NS`)
vs `qnx/supervisor/supervisor.c:397` (`(now_ns - ts) < NG_RM_RESTART_WINDOW_NS`).

**Scenario:** a worker restart and a `safety_rm` exit recorded on the same boundary value
are counted by one policy and pruned by the other. The value the supervisor publishes as
`restarts_in_window` can therefore disagree by one with its own decision to lock, so the
"3rd crash / 5th exit" behaviour is not exactly reproducible for an event landing on the
boundary tick.

**Smallest fix:** pick one comparison and share a single helper between
`restart_policy.c` and the `rm_restart_*` functions.

---

## 13. nit — "Stall kill after 200 ms" is not what the code can deliver, and no artifact covers the stall path

**Location:** `docs/SAFETY_MODEL.md:74` and `README.md:18` ("`loop_seq` does not advance for
200 ms -> `SIGKILL`") vs `qnx/supervisor/supervisor.c:47` (`NG_SUP_TICK_MS 50`), `:51`
(`NG_RM_STALL_POLL_MS 100`), `:52` (`NG_RM_STALL_TIMEOUT_MS 200`).

**Scenario:** the loop stops at t=0 with `rm_seq_stale_since_ns` already set from the
previous observed change. The next poll can be up to 100 ms later, a further 100 ms must
elapse before "unchanged for 200 ms" is true, and the poll runs inside the 50 ms tick, so
the `SIGKILL` lands at roughly 200-350 ms plus reap and respawn — not "after 200 ms". The
recorded F19 evidence is the crash/reaper path (`STATUS` at 252 ms), not a *stalled but
alive* `safety_rm`, so the advertised stall bound has no supporting measurement.

**Smallest fix:** state the achievable bound (~350 ms plus respawn) in both documents, or
move the poll to its own 50 ms timer if the tighter number is meant to be a contract.

---

## Checked and found clean (for the record)

- No fd leak in the three audited files: every `open`/`name_open`/`ConnectAttach` on the
  error and shutdown paths is closed or detached, and the supervisor's `rm_fd` is
  re-opened at most once per path.
- `_PULSE_CODE_DISCONNECT` is detached correctly in both the supervisor (`:1007-1008`) and
  the estimator (`:587-588`).
- The seqlock slots still have exactly one writer each after the `safety_rm` restart
  change: the resource-manager dispatch thread writes telemetry, heartbeat, worker, peer
  and stats; the safety loop writes the output slot; the sender thread only reads.
- `waitpid(-1)` pid handling is correct for the normal pulse path (no pid reuse while the
  pid is still in `worker_pid`/`rm_pid`, because the fields are cleared in the same
  single-threaded dispatch loop that issues `kill`).

## What I did not check

- Anything requiring execution: no build with `qcc`, no run on the target, no CPU-stress
  or fault-injection repetition. The timing consequences of findings 1, 6, 9 and 13 are
  derived from the code paths, not measured.
- QNX kernel/runtime semantics that the findings depend on and that I could not test
  here: that `devctl` to a live but non-dispatching server blocks without an implicit
  bound; that `name_attach` fails with `EEXIST` on a duplicate name (finding 5); that a
  `posix_spawn`ed child survives the supervisor's death and is reparented; the real depth
  of the supervisor channel queue and the `EAGAIN` trigger for finding 3; the log-ring
  overwrite rate for finding 11; and how the target image enforces the `procmgr_ability`
  set.
- The host side (`host/`: simulator, bridge, dashboard, fault runner) beyond confirming
  what the `estimator_health` field and the fault words carry; the fault-run artifacts
  were not re-derived, and no artifact was re-run.
- `qnx/tests/` unit tests, `qnx/tools/`, `qnx/hello/`, and the deploy half of
  `qnx/build.sh`.
- The protocol codec, CRC, packet-validation and command-gate internals (outside the given
  scope), and all memory/priority analysis under `cpu_hog` beyond what the documents
  report.
- Priority inversion under load was reasoned about only through the call graph; no
  priority trace (e.g. `tracelogger`) was collected or reviewed for the new spawn/poll
  paths.
