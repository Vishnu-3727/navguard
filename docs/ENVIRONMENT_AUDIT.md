# Environment Audit

Recorded 2026-12-08 on the development laptop. Every value below comes from a command
actually run in this session on this machine. Nothing here is assumed or copied from the
spec.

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
| QNX SDP 8.0 | **not installed** — no `C:\qnx800` directory; the only top-level `C:\qnx*` entry is `C:\QNX` (the Software Center client) |
| `QNX_HOST` / `QNX_TARGET` | both unset (empty) |
| `qcc` | not found on the Windows `PATH`, not found in WSL |
| QEMU (Windows) | no `qemu-system-x86_64`, `qemu-system-aarch64` or `qemu-img` on `PATH` |
| QEMU (WSL) | no `qemu-system-x86_64` found |
| Raspberry Pi 5 (8 GB) | dedicated microSD card reserved for it; **not yet flashed**; no storage device has been written, repartitioned or flashed |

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

## Target status

**QNX target: BLOCKED** until the QNX SDP 8.0 is installed.

- Preferences: Raspberry Pi 5 (8 GB), aarch64le, booting a genuine QNX 8.0 image from its
  own microSD card. The card is not flashed yet and no storage device has been touched.
- Fallback: QEMU x86_64 running a QNX 8.0 image. QEMU is not installed on either the
  Windows host or in WSL, so the fallback also needs installation work.
- No QNX 8.0 toolchain (`qcc`) exists yet, so no target binary can be built or claimed.

## Official installation path for QNX SDP 8.0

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

## What can proceed now (no QNX SDK)

Per the plan, Phase A needs no QNX SDK:

- Portable C11 safety core (protocol codec, packet validation, command gate, state machine)
  built and unit-tested with the WSL `gcc` 11.4.0 already present.
- Python host tooling (simulator, bridge, fault runner, dashboard server) on the stdlib of
  Windows Python 3.13.9 / WSL Python 3.10.12.
- Protocol and design documentation.

Everything that requires `qcc` or a booted QNX 8.0 target stays BLOCKED until the SDP is
installed and the target is running.
