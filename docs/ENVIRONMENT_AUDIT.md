# Environment Audit

Recorded 2026-12-08 on the development laptop; updated 2026-12-09 after QNX SDP 8.0.6 installation and Raspberry Pi 5 target bring-up. Every value below comes from a command actually run on this machine or target. Nothing here is assumed or copied from the spec.

## Summary

| Item | Detected value |
|---|---|
| OS | Microsoft Windows 11 Home Single Language, version 10.0.26200, 64-bit |
| Windows Python | Python 3.13.9 |
| WSL distributions | `Ubuntu-22.04` (default, version 2), `docker-desktop` (version 2) |
| WSL distro state at audit | both `Stopped` (the audit commands started Ubuntu-22.04) |
| WSL host compiler | `gcc (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0` |
| WSL Python | Python 3.10.12 |
| WSL machine type | `x86_64` |
| WSL kernel | `6.6.114.1-microsoft-standard-WSL2` |
| C: free space | 321,240,608,768 bytes (~321.2 GB) free; 487,220,920,320 bytes used of 808,461,529,088 total |
| WSL root filesystem | `/dev/sdd` 1007 G total, 29 G used, 927 G available |
| QNX Software Center shortcut | present: `C:\Users\Public\Desktop\QNX Software Center.lnk` |
| QNX Software Center client | installed at `C:\QNX\QNX Software Center\qnxsoftwarecenter.exe` |
| QNX SDP 8.0 | **installed** (`QNX SDP 8.0.6`) at `<home>\qnx800` under a non-commercial developer licence; env scripts `qnxsdp-env.bat` and `qnxsdp-env.sh` |
| `QNX_HOST` / `QNX_TARGET` | set by sourcing `qnxsdp-env.bat` or `qnxsdp-env.sh` |
| `qcc` | wraps GCC 12.2.0; targets used: `gcc_ntoaarch64le` and `gcc_ntox86_64`; linking needs `-lm` (`sqrt`, `__isfinite`, `__signbitf`) |
| QNX BSP (Pi 5) | QNX SDP 8.0 BSP for Raspberry Pi 5 (`com.qnx.qnx800.bsp.hw.raspberrypi_bcm2712_rpi5` 0.5.0 build 738), unzipped at `<home>\qnx_bsp\rpi5`; prebuilt image `images/ifs-rpi5.bin` (43,853,252 bytes), build file `images/rpi5.build` |
| QEMU (Windows) | no `qemu-system-x86_64`, `qemu-system-aarch64` or `qemu-img` on `PATH` |
| QEMU (WSL) | *(2026-12-08 audit)* no `qemu-system-x86_64` found; *(update 2026-12-10)* QEMU 6.2 installed in WSL2 (TCG, no KVM) for `x86_64` verification |
| Raspberry Pi 5 (8 GB) | **booting QNX 8.0** (`aarch64le`) from reused Ubuntu Server microSD card (not reformatted); `uname -a`: `QNX localhost 8.0.0 2026/10/30-09:09:47EDT RaspberryPi5 aarch64le` |
| Build | `qnx/build.sh` (Task 11) |

## Commands run and results

```
> cmd /c ver
Microsoft Windows [Version 10.0.26200.9974]

> Get-CimInstance Win32_OperatingSystem | Select Caption,Version,OSArchitecture
Microsoft Windows 11 Home Single Language / 10.0.26200 / 64-bit

> python --version
Python 3.13.9

> wsl -l -v
  NAME              STATE     VERSION
* Ubuntu-22.04      Stopped   2
  docker-desktop    Stopped   2

> wsl gcc --version
gcc (Ubuntu 11.4.0-1ubuntu1~22.04.3) 11.4.0

> wsl python3 --version
Python 3.10.12

> wsl uname -m
x86_64
> wsl uname -r
6.6.114.1-microsoft-standard-WSL2

> Get-PSDrive C
Used 487220920320 / Free 321240608768

> wsl df -h /
/dev/sdd  1007G  29G  927G  4%  /

> Test-Path 'C:\Users\Public\Desktop\QNX Software Center.lnk'
True
> Test-Path 'C:\qnx800'
False
> Get-ChildItem C:\ -Directory -Filter qnx*
FullName: C:\QNX

> Write-Output "QNX_HOST=$env:QNX_HOST" ; Write-Output "QNX_TARGET=$env:QNX_TARGET"
QNX_HOST=
QNX_TARGET=

> Get-Command qcc ; wsl qcc --version
(not found) ; /bin/bash: qcc: command not found

> Get-Command qemu-system-x86_64,qemu-system-aarch64,qemu-img
(none found)
> wsl bash -lc 'command -v qemu-system-x86_64'
(no output)
```

> **Update (2026-12-10):** QEMU 6.2 was installed in WSL2 (TCG, no KVM) on 2026-12-10 to run QNX 8.0 `x86_64` verification (`artifacts/target_tests/x86_64_qemu/`); the 2026-12-08 audit lines above are retained as history.

## Target status

**QNX target: ACTIVE** — Raspberry Pi 5 (8 GB, `aarch64le`) boots QNX 8.0.

- `uname -a`: `QNX localhost 8.0.0 2026/10/30-09:09:47EDT RaspberryPi5 aarch64le`
- Network: DHCP on the LAN, `sshd` running, login `qnxuser` by password.
- SD card: existing Ubuntu Server card reused, not reformatted. Boot partition got `ifs-rpi5.bin` and a `config.txt` with four lines: `[rpi5]`, `enable_uart=1`, `force_turbo=1`, `kernel=ifs-rpi5.bin`. Original Ubuntu config kept as `config.txt.ubuntu` on the card (rename back to boot Ubuntu).
- Limits of the prebuilt image: root filesystem is a read-only IFS, so home directories are read-only and SSH keys cannot be installed; `/tmp` is `/dev/shmem` (RAM, cleared on reboot); no `scp`, copy files with `ssh` and `cat`. A custom image built with `mkifs` from `rpi5.build` will lift these.
- Build: `qnx/build.sh` (Task 11).
- hello on target (2026-12-09, deployed with `qnx/build.sh --deploy`): `NavGuard hello from QNX QNX 8.0.0 RaspberryPi5`, exit 0. Raw output in `artifacts/target_tests/hello.txt`.
- Task 12 result on target (historical 2026-12-09): `test_protocol` 49 checks / 0 failures, `test_validation` 38 / 0, `test_gate` 50 / 0, `test_state_machine` 1091 / 0, all exit 0. Current recorded target artifacts in `artifacts/target_tests/` (`2026-12-10`): `test_protocol.txt` `58 checks, 0 failures`; `test_validation.txt` `38`; `test_gate.txt` `53`; `test_state_machine.txt` `1140`; `test_safety_tick.txt` `331`; `test_estimator.txt` `46`; `test_restart_policy.txt` `38`.

## Official installation path for QNX SDP 8.0 (Done)

> **Status: DONE** — QNX SDP 8.0.6 is installed at `<home>\qnx800` and the Raspberry Pi 5 target is booted and reachable. Kept below for reference.

These are the vendor-documented steps to follow when installing; the concrete install path
and package names will be recorded from the installer itself at that time, not guessed here.

1. Sign in to QNX Software Center with a myQNX account (QNX licence required for the
   commercial SDP). The client is already installed at `C:\QNX\QNX Software Center`.
2. From QNX Software Center, install **QNX Software Development Platform 8.0** for the
   Windows host, together with the target packages for `aarch64le` (Raspberry Pi 5) and,
   if the QEMU fallback is used, `x86_64`.
3. Accept/activate the QNX licence when prompted.
4. Activate the environment in a shell with the SDP's `qnxsdp-env` script (the bat/cmd
   variant on Windows, the shell variant inside WSL or a QNX host shell); this sets
   `QNX_HOST`, `QNX_TARGET` and puts `qcc` on the `PATH`.
5. Record the detected install root, `qcc` version and target list back into this file, and
   run the Task 11 toolchain gate.

For the Pi 5: write the QNX 8.0 Raspberry Pi 5 image to the reserved 8 GB microSD card
(only with explicit user approval), boot it, then confirm network reachability from the
laptop before any target-side work.

## What can proceed now

Both Phase A and Phase B are unblocked:

- Portable C11 safety core (protocol codec, packet validation, command gate, state machine)
  built and unit-tested on host (`gcc` 11.4.0) and on the QNX 8.0 Raspberry Pi 5 target
  (`qcc` / GCC 12.2.0).
- Python host tooling (simulator, bridge, fault runner, dashboard server) on the stdlib of
  Windows Python 3.13.9 / WSL Python 3.10.12.
- Target cross-compilation via `qnx/build.sh` for `aarch64le` and `x86_64`, and deployment to
  `/tmp` on the Pi 5 via `ssh` + `cat`.
- Phase B QNX-native services (`safety_rm`, `telemetry`, `estimator`, `supervisor`) and
  target fault/latency measurements.
- Custom IFS builds with `mkifs` from `<home>\qnx_bsp\rpi5\images\rpi5.build`
  when writable rootfs, persistent storage, `scp`, or SSH key installation is needed.
