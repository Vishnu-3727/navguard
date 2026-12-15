# NavGuard Codelab: QNX 8.0 Real-Time Safety Island (~90 minutes)

In this codelab you will run NavGuard first in **no-hardware dev stand-in mode** on your laptop, then cross-compile and deploy the five-process **QNX Neutrino 8.0** safety island (`guardian`, `supervisor`, `safety_rm`, `telemetry_rx`, `estimator`) to a Raspberry Pi 5, inspect QNX kernel scheduling, resource managers, message passing, pulses, and `procmgr_ability` confinement, and run live fault-injection and CPU-stress experiments.

Run all host commands from the repository root (`navguard/`).

---

## Part 0: No-Hardware Quickstart (~10 minutes)

Before touching QNX hardware, verify the host Python toolchain (`Python 3.10+`, stdlib only) and run NavGuard against the in-process dev stand-in.

1. Launch the Ground Control dashboard in stand-in mode:

   ```sh
   python -m host.dashboard.server --stand-in --port 8080
   ```

   **What you should see:**

   ```
   NavGuard dashboard listening on http://127.0.0.1:8080/
   ```

   Open `http://127.0.0.1:8080/` in your browser. The top bar displays `DEV STAND-IN · not QNX` and the 2D canvas animates the square mission in `NORMAL` state.

2. Stop the dashboard (`Ctrl+C`)—both the dashboard and `fault_runner.py` bind local UDP port `47911`, so they cannot run at the same time—and run the 21-scenario fault suite against the stand-in:

   ```sh
   python -m host.tests.fault_runner
   ```

   **What you should see:** All 22 scenarios (`F01`-`F22`) report `pass`, and a JSON report is written to `artifacts/results/`.

> **Concept — Decoupled Safety Architecture:**
> Even in stand-in mode, the host simulator and dashboard never clamp or gate commands themselves. All validation happens inside the safety state machine ([qnx/safety_rm/state_machine.c](../qnx/safety_rm/state_machine.c)) and command gate ([qnx/safety_rm/command_gate.c](../qnx/safety_rm/command_gate.c)), which compile identically on host (`gcc`) and target (`qcc`).

---

## Step 1: Install QNX SDP 8.0 and Activate the Environment (~10 minutes)

1. Install **QNX Software Center** and sign in with your myQNX account (an active QNX developer licence is required for SDP 8.0).
2. Install **QNX Software Development Platform 8.0** (verified with `QNX SDP 8.0.6`) with `aarch64le` (and optionally `x86_64`) target packages.
3. Install the **QNX SDP 8.0 BSP for Raspberry Pi 5** (`com.qnx.qnx800.bsp.hw.raspberrypi_bcm2712_rpi5`), which provides the prebuilt boot image `images/ifs-rpi5.bin`.
4. Activate the SDP environment in your shell:
   - **Linux or WSL:**
     ```sh
     source ~/qnx800/qnxsdp-env.sh
     ```
   - **Windows (`cmd`):**
     ```bat
     %USERPROFILE%\qnx800\qnxsdp-env.bat
     ```
5. Verify `qcc` and your QNX licence:
   ```sh
   qcc -V
   ```

> **Concept — `qcc` Cross-Compilation Targets:**
> `qcc` wraps GCC 12.2.0 and selects the target architecture via `-Vgcc_nto<arch>` (`aarch64le` for Raspberry Pi 5, `x86_64` for QEMU/x86). In [qnx/build.sh](../qnx/build.sh#L41-L79), every binary is built with `-std=c11 -Wall -Wextra -Werror -O2` and linked against QNX system libraries such as `-lslog2` and `-lsocket`.

---

## Step 2: Prepare the Raspberry Pi 5 SD Card and Boot QNX 8.0 (~15 minutes)

1. Locate `ifs-rpi5.bin` in your unzipped Pi 5 BSP directory (for example `~/qnx_bsp/rpi5/images/ifs-rpi5.bin`).
2. On a microSD card whose **FAT boot partition** already contains the Raspberry Pi 5 firmware files, copy `ifs-rpi5.bin` to the boot partition root and create (or update) `config.txt` with these four lines:

   ```ini
   [rpi5]
   enable_uart=1
   force_turbo=1
   kernel=ifs-rpi5.bin
   ```

3. Insert the microSD card into the Raspberry Pi 5, connect Ethernet to the same LAN as your laptop, and optionally attach a 3.3 V USB-to-UART adapter (`115200 8N1`) to watch the serial console.
4. Power on the Pi 5. A successful boot prints the QNX Neutrino startup banner on the serial console, starts `sshd`, and acquires a DHCP address on the LAN.
5. Find the Pi's DHCP IP address from your router lease table or serial console, and verify SSH access using the documented QNX image `qnxuser` account:

   ```sh
   ssh qnxuser@<target-host> "uname -a"
   ```

   **What you should see:**

   ```
   QNX localhost 8.0.0 ... RaspberryPi5 aarch64le
   ```

   The prebuilt image provides `qnxuser` and `root` accounts; use `su` after logging in as `qnxuser` whenever root privileges are needed. Because the root filesystem is a read-only IFS and `/tmp` is RAM-backed (`/dev/shmem`), binaries deployed to `/tmp` are cleared on reboot.

> **Concept — Prebuilt IFS & Ephemeral `/tmp`:**
> The prebuilt `ifs-rpi5.bin` mounts a read-only Image Filesystem (IFS) at `/` and RAM-backed shared memory at `/tmp` (`/dev/shmem`). There is no `scp` binary in the prebuilt image, so deployment streams executables over `ssh` + `cat`.

---

## Step 3: Cross-Compile and Deploy NavGuard (~10 minutes)

1. From the repository root in Linux/WSL (with `qnxsdp-env.sh` sourced, or `QNX_SDP` pointing to your SDP root), build all 30 binaries (15 per architecture) and deploy every `*_aarch64le` binary to `/tmp` on the Pi 5:

   ```sh
   ./qnx/build.sh --deploy <target-host>
   ```

   **What you should see:**

   ```
   build/qnx/hello_aarch64le
   ...
   build/qnx/cpu_hog_x86_64
   build OK, 30 binaries.
   deployed /tmp/cpu_hog to qnxuser@<target-host>
   deployed /tmp/estimator to qnxuser@<target-host>
   deployed /tmp/guardian to qnxuser@<target-host>
   deployed /tmp/hello to qnxuser@<target-host>
   deployed /tmp/ngctl to qnxuser@<target-host>
   deployed /tmp/safety_rm to qnxuser@<target-host>
   deployed /tmp/supervisor to qnxuser@<target-host>
   deployed /tmp/telemetry_rx to qnxuser@<target-host>
   deployed /tmp/test_estimator to qnxuser@<target-host>
   deployed /tmp/test_gate to qnxuser@<target-host>
   deployed /tmp/test_protocol to qnxuser@<target-host>
   deployed /tmp/test_restart_policy to qnxuser@<target-host>
   deployed /tmp/test_safety_tick to qnxuser@<target-host>
   deployed /tmp/test_state_machine to qnxuser@<target-host>
   deployed /tmp/test_validation to qnxuser@<target-host>
   ```

2. Copy `scripts/run_target.sh` and `scripts/target_authz_test.sh` to `/tmp` on the target:

   ```sh
   ssh qnxuser@<target-host> "cat > /tmp/run_target.sh && chmod +x /tmp/run_target.sh" < scripts/run_target.sh
   ssh qnxuser@<target-host> "cat > /tmp/target_authz_test.sh && chmod +x /tmp/target_authz_test.sh" < scripts/target_authz_test.sh
   ```

> **Concept — Caller Credential Checks in QNX IPC & `devctl`:**
> Both `safety_rm` (`io_devctl`) and `estimator` / `supervisor` (`MsgReceive`) inspect the caller's effective UID with `ConnectClientInfo()` before accepting privileged commands, rejecting non-root callers with `EPERM`.
> ```c
> // qnx/estimator/estimator.c:89-104
> if (ConnectClientInfo(msg_info->scoid, &info, 0) != 0) {
>     ...
>     return EPERM;
> }
> if (info.cred.euid != 0) {
>     ...
>     return EPERM;
> }
> ```
> See [qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L83-L106).

---

## Step 4: Run the On-Target Unit Tests (~5 minutes)

Before starting the live services, run `hello` and all seven unit-test binaries directly on the QNX 8.0 Pi 5 target:

```sh
ssh qnxuser@<target-host> "/tmp/hello && /tmp/test_protocol && /tmp/test_validation && /tmp/test_gate && /tmp/test_state_machine && /tmp/test_safety_tick && /tmp/test_estimator && /tmp/test_restart_policy"
```

**Expected check counts (all 0 failures, exit code `0`):**

| Binary | Expected Outcome |
|---|---|
| `/tmp/hello` | `NavGuard hello from QNX QNX 8.0.0 RaspberryPi5` (`EXIT=0`) |
| `/tmp/test_protocol` | 58 checks, 0 failures |
| `/tmp/test_validation` | 38 checks, 0 failures |
| `/tmp/test_gate` | 53 checks, 0 failures (`artifacts/target_tests/test_gate.txt`) |
| `/tmp/test_state_machine` | 1140 checks, 0 failures (`artifacts/target_tests/test_state_machine.txt`) |
| `/tmp/test_safety_tick` | 331 checks, 0 failures (`artifacts/target_tests/test_safety_tick.txt`) |
| `/tmp/test_estimator` | 46 checks, 0 failures |
| `/tmp/test_restart_policy` | 38 checks, 0 failures |

> **Concept — Portable C11 Safety Core:**
> The seven unit-test binaries link the exact same C11 safety core (`ng_protocol.c`, `packet_validation.c`, `command_gate.c`, `state_machine.c`, `safety_tick.c`, `nav_estimator.c`, `restart_policy.c`) that runs inside `safety_rm`, `telemetry_rx`, `estimator`, and `supervisor`.

---

## Step 5: Start NavGuard on QNX and Inspect Target State (~15 minutes)

1. SSH into the Pi 5 as `qnxuser`, escalate to `root` with `su`, and start the services from `/tmp`:

   ```sh
   ssh qnxuser@<target-host>
   su
   cd /tmp
   ./run_target.sh start
   ./run_target.sh status
   ```

   **What you should see from `./run_target.sh start`:**

   ```
   started: guardian=<pid> telemetry_rx=<pid>
   ```

   `run_target.sh start` launches `telemetry_rx -K` and `guardian` (which spawns `supervisor`, which in turn spawns `safety_rm` and `estimator`), then waits up to 5 s for `/dev/navguard/control`. `telemetry_rx` no longer sends an interim heartbeat (`-K` is kept as a compatibility no-op in [qnx/telemetry/telemetry_rx.c](../qnx/telemetry/telemetry_rx.c#L796-L798)): `estimator` is the sole `NG_DCMD_HEARTBEAT` writer ([qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L567-L574)), `safety_rm` accepts `NG_DCMD_HEARTBEAT` only from the registered `worker_pid` (or `euid == 0` when `worker_pid == 0`), and `supervisor` monitors worker `NG_PULSE_HEARTBEAT` pulses.

2. Verify QNX resource manager, scheduling priorities, privilege drop, and structured logging on the target (as `root`):

   ```sh
   pidin -p safety_rm -F '%a %b %N %p %J %U'
   pidin -p estimator -F '%a %b %N %p %J %U'
   ./ngctl status
   ./ngctl -U 1000 telem 3 90 0
   slog2info -b navguard_safety_rm | tail -n 10
   ```

   **What you should see:**
   - `safety_rm` thread 2 running `SCHED_FIFO` priority `50` (`50f`, pinned to `cpu=3` of `4`) and thread 3 (`sender_thread`) running `SCHED_FIFO` `25` (`25f`) at `uid 0`.
   - `estimator` running `SCHED_RR` priority `10` (`10r`) after dropping to `uid 1000`.
   - `./ngctl status` printing `state=FAILSAFE ...` (until host telemetry starts arriving).
   - `./ngctl -U 1000 telem 3 90 0` failing with `Operation not permitted` (`EPERM`), proving an unprivileged caller cannot forge telemetry `devctl`s.

3. Run the automated on-target access-control script as `root` from `/tmp` (while services are running):

   ```sh
   sh /tmp/target_authz_test.sh
   ```

   **What you should see (`6/6 PASS`, recorded in [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt)):**

   ```
   PASS uid1000_reset_eperm
   PASS uid1000_timing_reset_eperm
   PASS uid1000_telem_eperm
   PASS uid1000_worker_eperm
   PASS uid1000_hb_eperm
   PASS root_reset_accepted
   ```

> **Concept — QNX Resource Manager (`/dev/navguard/control`):**
> `safety_rm` registers `/dev/navguard/control` with mode `0660` owned by `root:<worker-gid>` (default `gid 1000`). Root and worker-group members can `open()` it: the unprivileged `estimator` (`uid 1000`) can `read()` state, send `NG_DCMD_HEARTBEAT` (verified against the registered `worker_pid`), and `write()` 24-byte proposals, while privileged `devctl()` commands (`NG_DCMD_SET_*`, `NG_DCMD_OPERATOR_RESET`, `NG_DCMD_RESET_TIMING`) require `euid == 0`.
> ```c
> // qnx/safety_rm/safety_rm.c:1241-1256
> iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cfuncs,
>                  _RESMGR_IO_NFUNCS, &ifuncs);
> ifuncs.read = io_read;
> ifuncs.write = io_write;
> ifuncs.devctl = io_devctl;
> iofunc_attr_init(&attr, S_IFNAM | 0660, NULL, NULL);
> attr.gid = g_gid;
>
> int rm_id = resmgr_attach(dpp, &rattr, NG_RM_PATH, _FTYPE_ANY, 0,
>                           &cfuncs, &ifuncs, &attr);
> ```
> See [qnx/safety_rm/safety_rm.c](../qnx/safety_rm/safety_rm.c#L1241-L1256).

> **Concept — Native Message Passing (`name_attach`, `MsgSend`, `MsgReceive`, `MsgReply`):**
> `estimator`, `supervisor`, and `guardian` attach named channels (`NG_EST_NAME`, `NG_SUP_NAME`, `NG_GUARDIAN_NAME`) and receive messages/pulses in a `MsgReceive()` loop, while `telemetry_rx` sends fault commands with `TimerTimeout()` + `MsgSend()`.
> ```c
> // qnx/telemetry/telemetry_rx.c:280-283
> uint64_t timeout_ns = timeout_ms * 1000000ull;
> TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
>              &ev, &timeout_ns, NULL);
> long rc = MsgSend(*coid, &cmd, sizeof cmd, NULL, 0);
> ```
> See [qnx/telemetry/telemetry_rx.c](../qnx/telemetry/telemetry_rx.c#L278-L283) and [qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L508-L645).

> **Concept — Pulses & Periodic Timers (`SIGEV_PULSE_INIT`, `MsgSendPulse`):**
> Non-blocking periodic ticks and cross-process heartbeats use fixed-size QNX pulses. `estimator` arms a `CLOCK_MONOTONIC` timer to deliver `NG_PULSE_TICK` to itself and sends `NG_PULSE_HEARTBEAT` to `supervisor` via `MsgSendPulse()`.
> ```c
> // qnx/estimator/estimator.c:460-462
> SIGEV_PULSE_INIT(&ev, self_coid, NG_HB_PULSE_PRIO, NG_PULSE_TICK, 0);
> timer_t timer_id;
> if (timer_create(CLOCK_MONOTONIC, &ev, &timer_id) != 0) {
> ```
> See [qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L460-L462) and [qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L591-L592).

> **Concept — `SCHED_FIFO` Priorities, Preemption & CPU Pinning:**
> NavGuard orders real-time priorities so the safety loop always preempts telemetry ingress, supervision, and the estimator: `safety_loop_thread` at `SCHED_FIFO 50` (pinned to `cpu 3` of `4` via `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET, &runmask)`, configurable with `-c`), `telemetry_rx` at `SCHED_FIFO 30`, `safety_rm` `sender_thread` at `SCHED_FIFO 25`, `guardian` at `SCHED_FIFO 22`, `supervisor` at `SCHED_FIFO 20`, and `estimator` / `cpu_hog` at `SCHED_RR 10`.
> ```c
> // qnx/safety_rm/safety_rm.c:1274-1278
> pthread_attr_setinheritsched(&lattr, PTHREAD_EXPLICIT_SCHED);
> pthread_attr_setschedpolicy(&lattr, SCHED_FIFO);
> memset(&sp, 0, sizeof sp);
> sp.sched_priority = g_prio; /* 50 */
> pthread_attr_setschedparam(&lattr, &sp);
> ```
> See [qnx/safety_rm/safety_rm.c](../qnx/safety_rm/safety_rm.c#L1273-L1281).

> **Concept — Least Privilege (`procmgr_ability` + `uid 1000` Drop):**
> Before entering its event loop, `estimator` locks down its QNX process abilities—keeping `PROCMGR_AID_PUBLIC_CHANNEL` and `PROCMGR_AID_CONNECTION` (required for cross-UID `MsgSendPulse` to `uid 0` `supervisor`) while denying and locking `SPAWN`, `FORK`, `IO`, `MEM_LOCK`, `PRIORITY`, `CHROOT`, `REBOOT`, `POWER`, `SETUID`, and `SETGID`—and drops to `uid 1000` / `gid 1000`.
> ```c
> // qnx/estimator/estimator.c:245-249
> if (procmgr_ability(0,
>     PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AID_PUBLIC_CHANNEL,
>     PROCMGR_ADN_NONROOT | PROCMGR_AOP_ALLOW | PROCMGR_AOP_LOCK | PROCMGR_AID_CONNECTION,
>     PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_SPAWN,
>     PROCMGR_ADN_NONROOT | PROCMGR_AOP_DENY  | PROCMGR_AOP_LOCK | PROCMGR_AID_FORK,
> ```
> See [qnx/estimator/estimator.c](../qnx/estimator/estimator.c#L245-L258).

> **Concept — Structured Logging (`slog2`):**
> Every QNX service registers a `slog2` buffer (`navguard_safety_rm`, `navguard_telemetry_rx`, `navguard_supervisor`, `navguard_guardian`, `navguard_estimator`) and logs state transitions, rejections, and restarts with `slog2f()` outside the critical safety loop.
> ```c
> // qnx/safety_rm/safety_rm.c:1010-1015
> slog2f(g_slog, 0, SLOG2_NOTICE,
>        "transition %s -> %s reason=%s t_ns=%llu",
>        state_name((uint8_t)tr->from),
>        state_name((uint8_t)tr->to),
>        reason_name((uint16_t)tr->reason),
>        (unsigned long long)tr->t_ns);
> ```
> See [qnx/safety_rm/safety_rm.c](../qnx/safety_rm/safety_rm.c#L1010-L1015).

---

## Step 6: Open the Ground Control Dashboard & Run Guided Experiments (~15 minutes)

1. On your host laptop, start the dashboard pointing at the QNX target:

   ```sh
   ./scripts/run_demo.sh <target-host>
   ```

   Open `http://127.0.0.1:8080/` in a browser. Confirm the top bar shows the QNX target (not `DEV STAND-IN`) and the drone flies the square mission in `NORMAL`.

2. **Guided Experiment A — Worker Crash & Automatic Respawn:**
   In your `root` SSH session on the Pi 5, kill `estimator`:
   ```sh
   slay estimator
   ```
   Watch the dashboard **Events** and **State** panels: `safety_rm` transitions immediately to `FAILSAFE` with reason `WORKER_CRASH`, `supervisor` reaps the exit and respawns `estimator` after 200 ms, and `safety_rm` steps through `FAILSAFE -> DEGRADED -> NORMAL` (1000 ms hold per step). Check `slog2info -b navguard_supervisor | tail -n 10` to see the reap and respawn entries.

3. **Guided Experiment B — CPU Stress & Release Lateness Histogram:**
   Click **CPU Stress** in the dashboard (or run `/tmp/cpu_hog -t 4` on the target). Open the dashboard **Real-time** view and watch the **Release Lateness** histogram and **Deadline Misses** counter: `safety_loop_thread` runs at `SCHED_FIFO 50` above `cpu_hog` (`SCHED_RR 10`); in the recorded run, deadline misses were `0` and maximum release lateness was `873 us` (`872 us` baseline), caused by timer wakeups aligned to the 1 ms system tick. The loop now uses a high-resolution POSIX timer (sub-tick `TIMER_TOLERANCE`), so releases are not tick-aligned. Measured on the Pi 5 across five restarts and stress runs: worst-case release lateness `2-19 us` (latest 30 s runs on 2026-12-12: `6 us` baseline, `2 us` under CPU stress, `0` deadline misses); all observed wakeups were under `100 us`. Before (tick-aligned timer): a constant lateness between `141 us` and `895 us` depending on start phase. With the loop pinned to its own core, execution-time p99 fell from about 550 ns to about 260 ns and the max under `cpu_stress` from 2926 ns to 870 ns (previous measurement `20261210T144032Z`, unpinned). Stop CPU stress before moving on.

4. **Guided Experiment C — Crash the Safety Monitor (`safety_rm`):**
   Trigger a `safety_rm` crash via the dashboard **`F19 safety_rm crash`** button (on `#faults`), or run `slay -s KILL safety_rm` as `root` on the target. Watch `slog2info` (`slog2info -b navguard_supervisor` and `slog2info -b navguard_estimator`) for `spawned safety_rm` and `reconnected`. Expected: `safety_rm` respawns, `estimator` reconnects, and the system returns to `NORMAL` within a few seconds with healthy telemetry.

5. **Guided Experiment D — Kill the Supervisor and Watch the Guardian:**
   In your `root` SSH session on the Pi 5 while telemetry is flowing (or checking `./ngctl status`), kill `supervisor`:
   ```sh
   slay -s KILL supervisor
   ```
   Inspect `guardian` and `supervisor` logs:
   ```sh
   slog2info -b navguard_guardian | tail -n 10
   slog2info -b navguard_supervisor | tail -n 10
   ```
   **What you should see:** `guardian` detects the exit and respawns `supervisor` ~200 ms after the kill (`249 ms` in [guardian_supervisor_kill.txt](../artifacts/target_tests/guardian_supervisor_kill.txt)); the new `supervisor` adopts the surviving `safety_rm` (`/dev/navguard/control already exists; adopting safety_rm ...`), kills and replaces the orphaned `estimator` without charging the worker restart budget (`restarts=0`), and reconnects `NG_PULSE_GUARDIAN_HB`. Note that `safety_rm` keeps serving `/dev/navguard/control` throughout.

6. **Guided Experiment E — Stall the Safety Monitor (`F21` `safety_rm_stall`):**
   Click **`F21 safety_rm stall`** in the dashboard **`#faults`** view. Behind the scenes, `telemetry_rx` relays `safety_rm_stall` (`NG_CMD_SUP_RM_STALL`) to `supervisor`, which sends `SIGSTOP` to `safety_rm`.
   Inspect `supervisor` and `safety_rm` logs on the target:
   ```sh
   slog2info -b navguard_supervisor | tail -n 10
   ```
   **What you should see:** `STATUS` frames stop briefly (`378 ms` gap in [fault_run_qnx_pi5_run8.json](../artifacts/target_tests/fault_run_qnx_pi5_run8.json)) while `safety_rm` is stopped; `supervisor`'s 100 ms `NG_DCMD_GET_STATUS` poll detects the stall within `200 ms`, logs `stalled safety_rm ... sending SIGKILL`, kills and respawns `safety_rm` (`496 ms` target clock from stall to new instance), `estimator` reconnects, and the state machine recovers through `INIT` back to `NORMAL` within `2.5 s` (`2531 ms`).

---

## Step 7: Run the Remote Fault-Injection Suite & Generate Results (~10 minutes)

1. **Stop the dashboard first (`Ctrl+C`)**—both `host.dashboard.server` and `host/tests/fault_runner.py` bind local UDP port `47911`.

2. Run the 21-scenario fault suite against the QNX target:

   ```sh
   python -m host.tests.fault_runner --target <target-host>:47910
   ```

   **What you should see:** All 22 scenarios (`F01`-`F22`) report `pass`, writing a timestamped JSON file into `artifacts/results/`.

3. Optionally collect fresh `baseline` and `cpu_stress` target-clock timing measurements (~2–3 minutes):

   ```sh
   python -m host.tests.measure --target <target-host>:47910 --reps 20 --window-s 60
   ```

4. Generate [docs/RESULTS.md](RESULTS.md) using your measurement JSON and the **newest** fault report in `artifacts/results/` (pass `--out <path>` to write elsewhere; default is `docs/RESULTS.md`):

   ```sh
   python tools/make_results.py artifacts/measurements/<measurement>.json --faults artifacts/results/<newest-fault-report>.json --out docs/RESULTS.md
   ```

5. **Optional — Trace the safety loop with `tracelogger`:**
   - On the QNX target as `root` (running an instrumented kernel such as `procnto-smp-instr`), capture a 2 s kernel event trace and find the `safety_rm` loop thread (the `FIFO 50` thread):
     ```sh
     tracelogger -s 2 -f /tmp/ng.kev
     pidin -p safety_rm -F '%a %b %N %p %J'
     ```
   - From your host, copy the trace file with `ssh` redirection (`scp` of root-owned files may hang):
     ```sh
     ssh qnxuser@<target-host> cat /tmp/ng.kev > ng.kev
     ```
   - Decode with `traceprinter` from the QNX SDP host tools and summarise with `tools/trace_summary.py`:
     ```sh
     traceprinter -f ng.kev > ng_decoded.txt
     python tools/trace_summary.py ng_decoded.txt <pid> <tid>
     ```

---

## Step 8: Run Closed-Loop with PX4 SITL (Optional, ~15 minutes)

Instead of the Python simulator (`host/simulator/drone_sim.py`), you can couple the QNX 8.0 safety island to a real PX4 flight stack in SITL (`sihsim_quadx`, verified with PX4 Release `1.16.1` in WSL Ubuntu 22.04) using `host/sitl/px4_adapter.py` and `host/sitl/px4_demo.py`.

**Prerequisites:**
- PX4 SITL already built in `~/PX4-Autopilot` (`make px4_sitl_default`; override path with `PX4_DIR`).
- Stop the dashboard or `fault_runner.py` first so local UDP port `47911` is free.

1. On the QNX target as `root` in `/tmp`, restart NavGuard in `host-planner` mode (`NG_HOST_PLANNER=1`: `estimator` keeps sending heartbeats to `safety_rm` and `supervisor` while skipping local `/dev/navguard/control` proposal `write()` calls so the host planner is the sole proposal source):

   ```sh
   sh run_target.sh stop
   sh run_target.sh start-host-planner
   ```

2. In WSL / Linux from the repository root, run `scripts/px4_sitl_run.sh` (pass `START_MC=1` if your PX4 checkout does not auto-start `mc_rate_control`, `mc_att_control`, `mc_hover_thrust_estimator`, and `mc_pos_control`; `OUT` defaults to `artifacts/target_tests/px4_sitl_run`):

   ```sh
   TARGET=<target-host>:47910 scripts/px4_sitl_run.sh
   ```

   **What you should see (recorded in [px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt)):**
   - `overall=PASS (8/8 phases passed)`: arm + offboard, climb to `5.07 m`, `3 m/s` square (`751` `PASS`), `15 m/s` proposal clamped to `10.00 m/s` (`CLAMP(SPEED)`), `estimator_crash` -> `FAILSAFE` (`1.26 s` with `HOLD` decelerating PX4 `3.09 -> 1.00 m/s`, first `0.5 m/s` drop after `0.401 s`), `DEGRADED` (`0.94 s`, decisions capped at `2.00 m/s`), automatic recovery to `NORMAL`, and land + auto-disarm.

3. On the QNX target as `root` in `/tmp`, return to standard on-target estimator mode:

   ```sh
   sh run_target.sh stop
   sh run_target.sh start
   ```

> **Scope & Limits:**
> This run uses PX4 SITL (not real flight hardware) with SIH quadx physics, and `host/sitl/px4_demo.py` sends a deterministic scripted velocity sequence rather than an ML model. `HOLD` was executed by the PX4 flight stack in SITL; `LAND` and `RTL` are mapped to `MAV_CMD_NAV_LAND` and `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `host/sitl/px4_adapter.py` but were not exercised as failsafe fallbacks in this run.

---

## Success Checklist

- [ ] Dev stand-in dashboard and `fault_runner.py` pass (`22/22`) with no QNX hardware.
- [ ] `qcc -V` succeeds and `./qnx/build.sh --deploy <target-host>` builds 30 binaries (15 per architecture) and deploys 15 `aarch64le` binaries to `/tmp`.
- [ ] All 7 on-target unit-test binaries pass (`0` failures) on the Pi 5.
- [ ] `./run_target.sh start` starts `guardian`, `supervisor`, `safety_rm`, `telemetry_rx`, and `estimator` (`uid 1000`).
- [ ] `sh /tmp/target_authz_test.sh` passes `6/6` (`uid 1000` `EPERM` on `reset`, `timing-reset`, `telem`, `worker`, `hb`; `root` reset accepted).
- [ ] `slay estimator` triggers `FAILSAFE` (`WORKER_CRASH`) and automatic recovery; `slay -s KILL supervisor` triggers `guardian` respawn (~200 ms) and `safety_rm` adoption; `F21` (`safety_rm_stall`) recovers from `SIGSTOP` via stall detection; CPU stress records `0` deadline misses.
- [ ] Remote `fault_runner.py` passes `22/22` and `make_results.py` generates `docs/RESULTS.md`.
- [ ] *(Optional, with PX4 SITL built)* `sh run_target.sh start-host-planner` + `TARGET=<target-host>:47910 scripts/px4_sitl_run.sh` passes `8/8` phases (`artifacts/target_tests/px4_sitl_run.txt`).

## Common Mistakes

- **Running `fault_runner.py` while the dashboard is open:** Both bind UDP `47911`. Stop the dashboard first.
- **Starting `./run_target.sh start` as `qnxuser` instead of `root`:** `SCHED_FIFO`, `mlockall`, `resmgr_attach`, and `procmgr_ability` require `root` (`su`).
- **Rebooting the Pi 5 and wondering why `/tmp` is empty:** `/tmp` is RAM (`/dev/shmem`). Re-run `./qnx/build.sh --deploy <target-host>` and copy `scripts/run_target.sh` after every reboot.
- **Running `make_results.py` with an old fault JSON:** Always pick the newest file in `artifacts/results/`.
- **Forgetting to source `qnxsdp-env.sh` / `qnxsdp-env.bat`:** `qnx/build.sh` fails if `QNX_HOST`, `QNX_TARGET`, or `qcc` cannot be found.
