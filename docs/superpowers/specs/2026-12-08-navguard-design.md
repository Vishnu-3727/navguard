# NavGuard — Design

Date: 2026-12-08. Deadline: QNX Global Hackathon, 2026-12-15 19:00 UTC (2026-12-16 00:30 IST). Aim to submit by the evening of 2026-12-15 IST.

## Intent

Win the QNX Global Hackathon (Robotics & Medical category, plus the Best use of QNX-specific Technologies and Best Codelab bonus prizes) with NavGuard, a QNX 8.0 real-time safety island for autonomous UAVs.

Core claim to prove on video: an untrusted navigation/AI worker can hang, crash, lose its link or emit invalid commands, and the independent QNX safety layer still rejects unsafe commands and drives the vehicle into a defined fallback.

## Goals

- The full scope of the NavGuard master prompt (user's pasted spec, kept verbatim in `docs/MASTER_PROMPT.md`). User decision 2026-12-08: nothing is cut.
  - QNX side: telemetry ingress, navigation worker, safety resource manager `/dev/navguard/control`, periodic SCHED_FIFO safety loop, supervisor with bounded restart and recovery lockout, slog2 logging.
  - Host side: deterministic Python drone simulator, UDP bridge, dark ground-control dashboard with real fault controls, automated fault runner.
  - All 15 faults F01–F15, JSON results, latency metrics (p50/p95/p99/max), RESULTS.md from real runs only.
  - Docs: README, ARCHITECTURE, SAFETY_MODEL, BUILD_AND_RUN, TEST_PLAN, RESULTS, QNX_EVIDENCE_MAP, CODELAB, DEVPOST_SUBMISSION, ENVIRONMENT_AUDIT.
  - Sub-3-minute YouTube demo on the real target.
- Additions proposed by the manager (differentiators, user may veto):
  - CPU-stress demo: a low-priority CPU hog on QNX while the safety loop keeps its measured jitter; shows why an RTOS matters.
  - PX4 SITL adapter (MAVLink, via the host bridge) as an optional real-autopilot mode on top of the Python simulator. User has PX4 experience (minidrone finals).

## Non-goals

- Certified flight control, real drone hardware, guaranteed WCET claims.
- Computer vision, ROS 2, neural networks in the MVP.
- APS (discontinued in QNX 8.0).

## Anti-goals (failure even if it "works")

- Any Linux simulation presented as QNX execution.
- Invented numbers, logs or test results.
- A dashboard that changes its own status without the QNX target being involved.

## Constraints

- Host: Windows 11 laptop (Ryzen AI 9 HX370, RTX 4060, 16 GB), WSL available. QNX SDP 8.0 supports a Windows host; the QEMU QSTI is Linux-first, so QEMU fallback runs under WSL/Ubuntu.
- Target: Raspberry Pi 5 Model B, 8 GB (meets the QSTI 8 GB+ requirement), with the QNX Raspberry Pi QSTI on a 32 GB+ microSD. This Pi is shared with the CAC 2027 rover (Ubuntu Server 24.04 on its current SDXC card), so QNX goes on a separate microSD card and the rover card stays untouched. Use the 27 W official supply (board showed under-voltage before).
- Nothing installed yet (2026-12-08): QNX Everywhere account/licence, QNX Software Center, SDP 8.0 and the Pi image are all pending. Account sign-in and SD-card flashing are done by the user.
- Submission rules: new public repo with OSI licence, build/run instructions naming QNX 8.0, target and toolchain, public YouTube video under 3 minutes.

## Approaches considered

| Option | Verdict |
|---|---|
| A. Safety cage (NavGuard) | Picked. Strong QNX-specific surface (resmgr, MsgSend/pulses, SCHED_FIFO, posix_spawn, slog2), clear story for the impact and innovation criteria. |
| B. Virtual CAN / sensor bus resource manager | Dropped. Without real hardware a Low-level Software entry looks hollow. |
| C. Open-source port | Dropped. Lowest risk but low innovation, crowded category. |
| D. QNX Hypervisor | Dropped. Needs Pi 4B hardware. |

## Decided how

- Architecture, state machine, thresholds, fault list, repo layout and stage order exactly as in `docs/MASTER_PROMPT.md`.
- C11 on QNX (qcc), Python 3 stdlib on host, vanilla HTML/CSS/JS dashboard.
- Pi 5 is the primary target; QEMU x86_64 under WSL is the fallback.
- Day 1 gate: a qcc-built program runs on QNX 8.0 before any NavGuard code is written.

## Left to the builder

- Exact binary packet layout (documented in `protocol/`).
- Build system choice (qcc Makefiles vs CMake) after inspecting the installed SDP.
- Dashboard visual design (hallmark + inspo workflow per global rules).
