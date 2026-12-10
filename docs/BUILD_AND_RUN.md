# Build and Run Guide

## Prerequisites

- **QNX SDP 8.0** (verified with QNX SDP 8.0.6, `qcc` wrapping GCC 12.2.0) with `aarch64le` (and optionally `x86_64`) target packages and the Raspberry Pi 5 BSP (`ifs-rpi5.bin`).
- **Python 3** (3.10+ stdlib only; verified on Windows Python 3.13.9 and WSL Python 3.10.12).
- **WSL / GCC** (verified with `gcc` 11.4.0 on Ubuntu 22.04) for host C unit tests.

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

## 2. Build for QNX 8.0

`qnx/build.sh` sources `$QNX_SDP/qnxsdp-env.sh` (or your configured QNX SDP 8.0 installation if `QNX_HOST`/`QNX_TARGET` are unset) and builds all `aarch64le` and `x86_64` binaries into `build/qnx/`:

```sh
./qnx/build.sh
```

To build and deploy all `aarch64le` binaries to `/tmp` on the Raspberry Pi 5 via `ssh` + `cat`:

```sh
./qnx/build.sh --deploy <target-host>
```

## 3. Deploy and Run on the QNX Target

Copy `scripts/run_target.sh` to `/tmp/run_target.sh` on the target (the prebuilt Pi 5 image has no `scp` and a read-only rootfs, so use `ssh` + `cat`):

```sh
ssh qnxuser@<target-host> "cat > /tmp/run_target.sh && chmod +x /tmp/run_target.sh" < scripts/run_target.sh
```

SSH into the target, escalate to `root` with `su` (required for `SCHED_FIFO`, `mlockall`, `resmgr_attach`, and `procmgr_ability`), and start NavGuard from `/tmp`:

```sh
ssh qnxuser@<target-host>
su
cd /tmp
./run_target.sh start
./run_target.sh status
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

Run the 18-scenario fault suite (`F01`–`F18`) against the local dev stand-in:

```sh
python -m host.tests.fault_runner
```

Run against the QNX target:

```sh
python -m host.tests.fault_runner --target <target-host>:47910
```

Run the target-clock measurement driver (collects `baseline` and `cpu_stress` metrics into `artifacts/measurements/`):

```sh
python -m host.tests.measure --target <target-host>:47910 --reps 20 --window-s 60
```

Generate [docs/RESULTS.md](RESULTS.md) from the measurement and fault JSON files:

```sh
python tools/make_results.py artifacts/measurements/<measurement>.json --faults artifacts/target_tests/fault_run_qnx_pi5_run4.json
```

## Troubleshooting

- **Pi IP changes with DHCP:** The Pi 5 obtains an address via DHCP on boot. Check your router/DHCP lease table or serial UART console after each reboot to find `<target-host>`.
- **SSH host keys change every boot:** Because the prebuilt IFS boots from RAM with a read-only rootfs, `sshd` regenerates host keys on every boot. Use `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null` or remove the old entry from `~/.ssh/known_hosts`.
- **QNX `shutdown` reboots because of the watchdog:** On the Pi 5 prebuilt image, running `shutdown` triggers a watchdog reset rather than staying powered off. Wait for the board to reach a safe idle state and unplug power.
- **`/tmp` is RAM (`/dev/shmem`):** Anything deployed to `/tmp` is lost on reboot. Re-run `./qnx/build.sh --deploy <target-host>` and copy `scripts/run_target.sh` after every power cycle.
