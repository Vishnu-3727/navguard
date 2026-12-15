# Build and Run Guide

Run all host commands from the repository root (`navguard/`).

## One-command demo

`scripts/demo.sh` builds (or reuses an existing build), deploys to the QNX target, starts NavGuard on the target, and launches the host dashboard.

```sh
./scripts/demo.sh <target-host>
```

Options:

- `--skip-build` deploys the existing `build/qnx/*_aarch64le` binaries without compiling (uses `qnx/build.sh --deploy-only`).
- `--host-planner` starts the target in host-planner mode (for PX4 SITL).
- `--no-dashboard` skips starting the host dashboard.
- `HTTP_PORT` (second positional argument, default `8080`) sets the local dashboard port.

The script asks for the `qnxuser` SSH password during deploy, then for the `qnxuser` and `root` passwords when it starts NavGuard on the target. Set `NG_TARGET_USER` to override the SSH user.

## Prerequisites

- **QNX SDP 8.0** (verified with QNX SDP 8.0.6, `qcc` wrapping GCC 12.2.0) with an active QNX developer licence, `aarch64le` (and optionally `x86_64`) target packages, and the Raspberry Pi 5 BSP (`com.qnx.qnx800.bsp.hw.raspberrypi_bcm2712_rpi5`, providing `images/ifs-rpi5.bin`).
- **Python 3.10 or newer** (stdlib only; verified on Windows Python 3.13.9 and WSL Python 3.10.12).
- **WSL / Linux with `gcc` and `make`** (verified with `gcc` 11.4.0 on Ubuntu 22.04) for host C unit tests and `qnx/build.sh`.
- **OpenSSH client (`ssh`)** on the host for deploying binaries to `/tmp` on the target via `ssh` + `cat`.

## 1. Host Setup & Unit Tests

Create the Python virtual environment (optional, stdlib only):

```sh
./scripts/setup_host.sh
```

Run the host C unit tests (in WSL / Linux with `gcc` and `make`):

```sh
make -C qnx/tests -f Makefile.host test
```

Run the host Python unit tests:

```sh
python -m unittest discover host/tests
```

## 2. Activate QNX SDP 8.0 & Build for QNX 8.0

Activate the QNX SDP 8.0 environment before building:

- **Linux or WSL:**
  ```sh
  source ~/qnx800/qnxsdp-env.sh
  ```
- **Windows (`cmd`):**
  ```bat
  %USERPROFILE%\qnx800\qnxsdp-env.bat
  ```

Verify the toolchain (requires an active QNX licence):

```sh
qcc -V
```

`qnx/build.sh` uses `QNX_HOST` / `QNX_TARGET` if already set, or falls back to sourcing `$QNX_SDP/qnxsdp-env.sh` (`QNX_SDP` defaults to `${HOME}/qnx800`). This invocation builds 15 binaries for each of `aarch64le` and `x86_64` (30 total) into `build/qnx/`:

```sh
./qnx/build.sh
```

To build and deploy all `aarch64le` binaries (`*_aarch64le`) plus `scripts/run_target.sh` and `scripts/target_authz_test.sh` to `/tmp` on the Raspberry Pi 5 in a single `ssh` call (the binaries are staged without the `_aarch64le` suffix, then sent as one `tar` stream):

```sh
./qnx/build.sh --deploy <target-host>
```

To deploy existing `build/qnx` binaries without recompiling:

```sh
./qnx/build.sh --deploy-only <target-host>
```

## 3. Deploy and Run on the QNX Target

Copy `scripts/run_target.sh` to `/tmp/run_target.sh` on the target (the prebuilt Pi 5 image has no `scp` and a read-only rootfs, so use `ssh` + `cat`):

```sh
ssh qnxuser@<target-host> "cat > /tmp/run_target.sh && chmod +x /tmp/run_target.sh" < scripts/run_target.sh
```

SSH into the target as `qnxuser`, escalate to `root` with `su` (required for `SCHED_FIFO`, `mlockall`, `resmgr_attach`, and `procmgr_ability`), and start NavGuard from `/tmp`:

```sh
ssh qnxuser@<target-host>
su
cd /tmp
./run_target.sh start
./run_target.sh status
```

`./run_target.sh start` prints `started: guardian=<pid> telemetry_rx=<pid>`; `guardian` spawns `supervisor`, which spawns `safety_rm` and `estimator` (`uid 1000`).

To run the on-target access-control check while the services are running (from `/tmp` as `root`, after copying `scripts/target_authz_test.sh`):

```sh
sh /tmp/target_authz_test.sh
```

To stop all NavGuard processes on the target:

```sh
./run_target.sh stop
```

## 4. Host Dashboard and Desktop App

### Browser dashboard (Python stdlib)

Start the dashboard pointing at the QNX target (UDP `47910` -> target, UDP `47911` <- target, HTTP `8080`):

```sh
./scripts/run_demo.sh <target-host>
```

Or run directly:

```sh
python -m host.dashboard.server --target <target-host>:47910 --port 8080
```

The HTTP server binds `127.0.0.1` by default; pass `--http-host` (for example `--http-host 0.0.0.0`) to bind a different interface.

For UI development without a QNX target (displays `DEV STAND-IN · not QNX`):

```sh
python -m host.dashboard.server --stand-in --port 8080
```

Open `http://127.0.0.1:8080/` in a browser.

### Windows Desktop App

Build the standalone executable with `.venv\Scripts\python.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

Or run from source with `python app.py` (or `python app.py --headless`).

## 5. Fault Runner and Measurements

> **Important:** Both the dashboard (`host.dashboard.server`) and `host/tests/fault_runner.py` bind local UDP port `47911` to receive `DECISION` and `STATUS` frames from the target. Stop the dashboard before running `fault_runner.py`.

Run the 22-scenario fault suite (`F01`-`F22`) against the local dev stand-in:

```sh
python -m host.tests.fault_runner
```

Run against the QNX target:

```sh
python -m host.tests.fault_runner --target <target-host>:47910
```

This writes a timestamped JSON report into `artifacts/results/`.

Run the target-clock measurement driver (collects `baseline` and `cpu_stress` metrics into `artifacts/measurements/`):

```sh
python -m host.tests.measure --target <target-host>:47910 --reps 20 --window-s 60
```

Generate [docs/RESULTS.md](RESULTS.md) from the measurement JSON and the newest fault report in `artifacts/results/` (pass `--out <path>` to write to a different output file; defaults to `docs/RESULTS.md`):

```sh
python tools/make_results.py artifacts/measurements/<measurement>.json --faults artifacts/results/<newest-fault-report>.json
```

## 6. PX4 SITL Closed-Loop Run (WSL / Linux)

Runs PX4 SITL (`sihsim_quadx`, verified with PX4 Release `1.16.1` in WSL Ubuntu 22.04) coupled to the QNX 8.0 safety island via `host/sitl/px4_adapter.py` and `host/sitl/px4_demo.py`.

**Prerequisites:**
- PX4 SITL already built in `~/PX4-Autopilot` (`make px4_sitl_default`; override location with `PX4_DIR`).
- Stop any running Ground Control dashboard or `fault_runner.py` on the host so UDP port `47911` is free.

1. On the QNX target as `root` in `/tmp`, switch to `host-planner` mode (stop first if already running, so `estimator` keeps heartbeats while omitting local proposals):

   ```sh
   sh run_target.sh stop
   sh run_target.sh start-host-planner
   ```

2. In WSL / Linux from the repository root, launch PX4 SITL and the closed-loop demo (`OUT` defaults to `artifacts/target_tests/px4_sitl_run`; pass `START_MC=1` for PX4 checkouts that do not auto-start the multicopter control modules):

   ```sh
   TARGET=<target-host>:47910 scripts/px4_sitl_run.sh
   ```

3. On the QNX target as `root` in `/tmp`, switch back to standard on-target planner mode:

   ```sh
   sh run_target.sh stop
   sh run_target.sh start
   ```

**Scope & limits:** This is a SITL closed-loop run (not real flight hardware) using PX4 SIH quadx physics, and the host planner in `host/sitl/px4_demo.py` is a deterministic scripted velocity sequence rather than an ML model. In the recorded run ([px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt), `8/8` phases `PASS`), `HOLD` was executed by the PX4 flight stack in SITL; `LAND` and `RTL` are mapped to `MAV_CMD_NAV_LAND` and `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `host/sitl/px4_adapter.py` but were not exercised as failsafe fallbacks.

## 7. Running `x86_64` under QEMU (WSL / Linux)

`scripts/qemu_x86_64_run.sh` boots a QNX 8.0 `x86_64` QEMU image under QEMU 6.2 TCG (`-accel tcg,thread=multi -smp 2 -m 1G -cpu max`), deploys the `*_x86_64` binaries from `build/qnx/` plus `scripts/run_target.sh` to `/tmp` over `scp -P 2222`, runs the 7 target unit tests, starts NavGuard, runs `python3 host/tests/fault_runner.py --target 127.0.0.1:47910` over the QEMU UDP port forward, and shuts down QEMU.

1. **Build the QNX 8.0 `x86_64` QEMU image on Windows (`cmd.exe`):** `mkqnximage` does not work from Git Bash. From a Windows `cmd.exe` prompt, activate QNX SDP 8.0, change into an empty directory, and redirect stdin from `nul` so `mkqnximage.bat` does not prompt:

   ```bat
   %USERPROFILE%\qnx800\qnxsdp-env.bat
   mkdir qnx_qemu_img && cd qnx_qemu_img
   mkqnximage.bat --type=qemu --arch=x86_64 --ssh-ident=<pubkey path> < nul
   ```

   This generates `ifs.bin` and `disk-qemu.vmdk` in `qnx_qemu_img`.

2. **Run from WSL / Linux** (requires `qemu-system-x86_64`, `ssh`, `scp`, `python3`, and `./qnx/build.sh` already built):

   ```sh
   scripts/qemu_x86_64_run.sh <IMAGE_DIR> <KEY> [BUILD_DIR]
   ```

   - `IMAGE_DIR`: `mkqnximage` output folder holding `ifs.bin` and `disk-qemu.vmdk` (the script works on a temporary copy so the original image directory stays clean).
   - `KEY`: SSH private key whose public half was passed to `mkqnximage --ssh-ident`.
   - `BUILD_DIR`: directory containing `*_x86_64` binaries (defaults to `build/qnx`).

**Recorded QEMU 6.2 TCG results ([artifacts/target_tests/x86_64_qemu/](../artifacts/target_tests/x86_64_qemu/)):** Under WSL2 QEMU 6.2 TCG (no KVM; 2 vCPU, 1 GB), all 7 unit tests pass (`1704` checks, `0` failures in [unit_tests.txt](../artifacts/target_tests/x86_64_qemu/unit_tests.txt)), the full 5-process tree runs with matching priorities ([target_info.txt](../artifacts/target_tests/x86_64_qemu/target_info.txt)), and the fault suite scores `19/21` ([fault_run_qnx_x86_64_qemu.json](../artifacts/target_tests/x86_64_qemu/fault_run_qnx_x86_64_qemu.json), [fault_run.txt](../artifacts/target_tests/x86_64_qemu/fault_run.txt)). `F04` (`estimator_crash`) and `F14` (`worker_restart`) fail because the injected `estimator` `abort()` is delayed by `dumper` writing a core file under TCG emulation, so the 250 ms heartbeat check fires first and the island goes `FAILSAFE` with `HOLD` via `HB_STALE` rather than `WORKER_CRASH` (which `F04` and `F14` require). Timing numbers under TCG emulation are not representative of real hardware.

## Troubleshooting

- **No ping to `<target-host>`:** Confirm the Raspberry Pi 5 and host laptop are on the same LAN/subnet, Ethernet is connected, and the Pi 5 booted `ifs-rpi5.bin`. Check your router DHCP lease table or attach a 3.3 V USB-to-UART adapter (`115200 8N1`) to see the boot console and IP address.
- **Connection refused or no telemetry response on UDP `47910`:** Verify `telemetry_rx` and `safety_rm` are running on the target (`./run_target.sh status` in `/tmp`), confirm `<target-host>` is the current DHCP IP, and ensure no host firewall is blocking UDP `47910`/`47911`.
- **`su` not permitted / authentication failed:** Use the documented QNX Pi 5 image `qnxuser` and `root` accounts; if `su` is rejected, verify you are entering the image's `root` password.
- **UDP `47911` bind error (`Address already in use`):** Stop the Ground Control dashboard (or any previous `fault_runner.py` / `measure.py` process) before starting another tool that listens on UDP `47911`.
- **Pi IP changes with DHCP:** The Pi 5 obtains an address via DHCP on boot. Check your router/DHCP lease table or serial UART console after each reboot to find `<target-host>`.
- **SSH host keys change every boot:** Because the prebuilt IFS boots from RAM with a read-only rootfs, `sshd` regenerates host keys on every boot. Use `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null` or remove the old entry from `~/.ssh/known_hosts`.
- **QNX `shutdown` reboots because of the watchdog:** On the Pi 5 prebuilt image, running `shutdown` triggers a watchdog reset rather than staying powered off. Wait for the board to reach a safe idle state and unplug power.
- **`/tmp` is RAM (`/dev/shmem`):** Anything deployed to `/tmp` is lost on reboot. Re-run `./qnx/build.sh --deploy <target-host>` and copy `scripts/run_target.sh` after every power cycle.
