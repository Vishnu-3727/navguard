# NavGuard Codelab: QNX 8.0 Reproduction Guide

Step-by-step instructions to reproduce NavGuard on a Raspberry Pi 5 (8 GB) running QNX 8.0 from a Windows/WSL development laptop.

## Step 1: Install QNX SDP 8.0 and Pi 5 BSP

1. Install **QNX Software Center** and sign in with your myQNX account.
2. Install **QNX Software Development Platform 8.0** (verified with `QNX SDP 8.0.6`) with `aarch64le` (and optionally `x86_64`) target packages.
3. Install the **QNX SDP 8.0 BSP for Raspberry Pi 5** (`com.qnx.qnx800.bsp.hw.raspberrypi_bcm2712_rpi5`), which provides the prebuilt boot image `images/ifs-rpi5.bin`.

## Step 2: Prepare the SD Card

From [docs/ENVIRONMENT_AUDIT.md](ENVIRONMENT_AUDIT.md), copy `ifs-rpi5.bin` onto the boot partition of a microSD card and create `config.txt` with these four lines:

```ini
[rpi5]
enable_uart=1
force_turbo=1
kernel=ifs-rpi5.bin
```

## Step 3: Boot and Find the Pi 5

Insert the microSD card into the Raspberry Pi 5, connect Ethernet to the same LAN as your laptop, and power on. Find the DHCP IP address from your router lease table or UART console, then verify SSH access:

```sh
ssh qnxuser@<target-host> "uname -a"
```

**What you should see:**

```
QNX localhost 8.0.0 ... RaspberryPi5 aarch64le
```

## Step 4: Build and Deploy NavGuard

On the development host (Git Bash or WSL with `QNX_SDP` pointing to your SDP root):

```sh
./qnx/build.sh --deploy <target-host>
```

**What you should see:**

```
build OK, 28 binaries.
deployed /tmp/cpu_hog to qnxuser@<target-host>
...
deployed /tmp/telemetry_rx to qnxuser@<target-host>
```

Copy `scripts/run_target.sh` to `/tmp` on the target:

```sh
ssh qnxuser@<target-host> "cat > /tmp/run_target.sh && chmod +x /tmp/run_target.sh" < scripts/run_target.sh
```

## Step 5: Run NavGuard on QNX

SSH into the Pi 5, switch to `root` (`su`), and start the services from `/tmp`:

```sh
ssh qnxuser@<target-host>
su
cd /tmp
./run_target.sh start
./run_target.sh status
```

**What you should see:** `safety_rm`, `telemetry_rx`, `supervisor`, and `estimator` listed in `pidin` output, and `ngctl status` printing `target=qnx state=INIT ...`.

## Step 6: Open the Ground-Control Dashboard

On the host laptop:

```sh
./scripts/run_demo.sh <target-host>
```

**What you should see:**

```
NavGuard dashboard listening on http://127.0.0.1:8080/
```

Open `http://127.0.0.1:8080/` in your browser. Verify the top bar shows the QNX target (not `DEV STAND-IN`) and the drone path animates in `NORMAL` state.

## Step 7: Run the Fault-Injection Suite

On the host laptop:

```sh
python -m host.tests.fault_runner --target <target-host>:47910
```

**What you should see:** All 18 scenarios (`F01`–`F18`) execute and report `pass`, writing a JSON report to `artifacts/results/`.

## Step 8: Read the Results

Generate and open [docs/RESULTS.md](RESULTS.md) from a measurement run:

```sh
python -m host.tests.measure --target <target-host>:47910 --reps 20 --window-s 60
python tools/make_results.py artifacts/measurements/<measurement>.json --faults artifacts/target_tests/fault_run_qnx_pi5_run4.json
```
