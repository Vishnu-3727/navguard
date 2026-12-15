# Demo video shot list (under 3 minutes)

Everything on screen is live: the QNX 8.0 target is the Raspberry Pi 5, and the
laptop runs only the simulator and the dashboard. No edited or staged output.
No music with a copyright, no IP addresses on screen (use `--target-label`), no
licence keys or serial numbers.

## Before recording

1. Boot the Pi, find its address, copy the binaries (see `docs/BUILD_AND_RUN.md`).
2. Laptop terminal A (SSH to the Pi), become root:

   ```sh
   su
   sh /tmp/run_target.sh start
   ```

3. Laptop terminal B (repository root):

   ```sh
   sh scripts/run_demo.sh <pi-address> 47910 8080 "Raspberry Pi 5"
   ```

   Open `http://127.0.0.1:8080/` full screen. Wait until the state is `NORMAL`.
4. Check that no window shows the address: close terminal history that printed it,
   or clear the screen (`clear`) after starting.

## Shots

| Time | Shot | What to do | What the viewer must see |
|---|---|---|---|
| 0:00-0:20 | Problem | Title card or voice over the dashboard | An untrusted navigation stack can command a UAV into unsafe states; NavGuard is a QNX safety island that bounds every command. |
| 0:20-0:40 | QNX target | Terminal A: `uname -a`, then `pidin -F "%a %b %N %p %J %U" \| grep -E "safety\|telemetry\|supervisor\|estimator\|guardian"` | `QNX ... 8.0.0 ... RaspberryPi5 aarch64le`; safety loop `50f` (pinned `cpu=3`), sender `25f`, `telemetry_rx` `30f`, `guardian` `22f`, `supervisor` `20f`, `estimator` `10r` as `uid 1000`. Say: resource manager, message passing, `SCHED_FIFO`, CPU affinity, unprivileged worker. |
| 0:40-1:05 | Normal operation | Dashboard OVERVIEW, then REAL-TIME tab | Top bar: `QNX 8.0 target`, `Raspberry Pi 5`, `NORMAL`. Estimator's `3 m/s` proposal passes in `NORMAL` (below the `10 m/s` limit); loop timing: `10 ms` period, `0` misses. |
| 1:05-1:35 | Estimator freeze | FAULTS tab, press est freeze | `FAILSAFE / HB_STALE` in about 250 ms, the supervisor kills and respawns the worker, then `DEGRADED` after 1 s and `NORMAL` after a further 1 s. |
| 1:35-2:00 | Supervisor kill (`guardian`) | Terminal A: `slay -s KILL supervisor`, while dashboard stays visible | `guardian` respawns `supervisor` in ~200 ms, new `supervisor` adopts the surviving `safety_rm` without dropping `/dev/navguard/control`, and replaces the orphaned `estimator` with `restarts=0`. |
| 2:00-2:25 | Invalid commands and link loss | FAULTS tab: invalid cmd (`NaN`), then comm drop | `NaN` proposal rejected (`HOLD / NONFINITE`) with the state still `NORMAL`; link loss goes to `FAILSAFE / TELEM_STALE` after 500 ms and recovers when the link returns. |
| 2:25-2:40 | Recovery and logs | Terminal A: `slog2info \| grep navguard_ \| tail -15` | The same transitions, kills and respawns, logged on the target by slog2 with target-clock timestamps. |
| 2:40-2:55 | Architecture and repo | Show the diagram in `README.md` and `docs/RESULTS.md` | Measured on the Pi: 22/22 fault suite (`F01`-`F22`, including `F21` `safety_rm_stall` and `F22` `geofence_breach`), `6/6` authz check, detection latencies, and 0 deadline misses under CPU stress (quote only numbers that are in `docs/RESULTS.md`). |

## After recording

- Terminal A: `sh /tmp/run_target.sh stop`.
- Watch the video once for IP addresses, keys or personal data before you upload it.
