# CAC 2027 Rover Dashboard

Native Windows desktop Mission Control application for the CAC 2027 lunar rover. Connects to the rover's Raspberry Pi over **SSH** (code deploy, ROS 2 build, STM32 flashing, bounded bench tests) and **UDP** (live telemetry, 2D/3D visualization, manual keyboard driving, and `.cacrec` run recording/replay).

## Development Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Running from Source

```powershell
python app.py
```

Settings are persisted to `%APPDATA%\CAC2027Dashboard\settings.json`. Run recordings are saved under `Documents\CAC2027 Dashboard\Runs\<stamp>.cacrec`.

## Building the Windows Executable

```powershell
.\build.ps1
```

`build.ps1` runs `assets\make_icon.py` to generate `assets\icon.ico` and `assets\icon.png`, then invokes PyInstaller from `.venv` to produce `dist\CAC2027 Rover Dashboard.exe` (one-file, windowed, bundling `pi\` and `dash\stm_protocol.py`).

## Default Key Bindings

Keys act only while the dashboard window has focus; releasing a key or losing window focus clears held keys and sends `STOP`.

| Key | Action | Notes |
|---|---|---|
| `W` / `S` | Forward / Backward | `v_slow` (0.15 m/s) |
| `A` / `D` | Spin Left / Right | `w_slow` (0.5 rad/s), `v = 0` |
| `Q` / `E` | Arc Left / Right | Forward + `±w/2` |
| `Shift` | Fast modifier | Uses `v_fast` (0.35 m/s), `w_fast` (1.0 rad/s) |
| `Space` | Stop | Immediate `STOP` |
| `X` | Kill | Two-step confirm |
| `H` | Hands-Free lock | Toggles hands-free lock |
| `C` | Conveyor | Toggle conveyor |
| `R` / `F` | Sand Up / Down | Sand mechanism lift/tilt |

## Bench Mode vs. Run Mode

- **Bench Mode (Components tab, rover stack stopped):** Runs bounded, two-step-confirmed hardware tests over SSH via `~/cac_tools/rover_tools.py` (Pi health, STM32 `PING`/`VER`/`STAT`, individual Motor 1–4, Conveyor, Sand mechanism). Refused if `rover_link` is running because the ROS 2 stack owns the serial port. Duty is clamped to `[-60, 60] %` and duration to `<= 5.0 s`.
- **Run Mode (Drive, 3D View, Autonomy tabs, rover stack running):** Receives live UDP telemetry on port `47900`, sends `DRIVE`/`ACT`/`MODE`/`STOP`/`KILL` commands to Pi port `47901` (drive at 20 Hz while keys are held), and records all incoming packets to `.cacrec` for replay in the Autonomy tab.

## Pi Side (`rover_link` & Bench Tools)

- **ROS 2 package (`pi/rover_link/`):** `ament_python` package placed in `~/cac_ws/src` (via the Code tab **Upload** action, which copies `dash/protocol.py` and `dash/telem_schema.py` into the package and writes `DASH_VERSION`, followed by **Build** running `colcon build --symlink-install`). `rover_link` subscribes to `/odom`, `/scan`, `/tilt_cloud`, `/map`, `/camera/image_raw/compressed`, `/rover/state`, `/battery`, and `/stm/stat`, and publishes `/cmd_vel_manual`, `/actuator_cmd`, and `/rover/mode`.
- **Bench tools (`pi/rover_tools.py`):** Installed to `~/cac_tools/` via **Install bench tools** on the Components tab (uploads `pi/rover_tools.py` and `dash/stm_protocol.py`).

### Keeping `rover_link` running (systemd)

`pi/rover_link/rover_link.service` is the unit that keeps the node alive on the Pi, so a Pi reboot or a node crash does not need a laptop-side CONNECT ALL. It runs the same start command as `Settings.start_cmd` (`cd ~/cac_ws && source install/setup.bash && if ros2 pkg prefix rover_bringup >/dev/null 2>&1 ; then exec ros2 launch rover_bringup rover.launch.py ; else exec ros2 run rover_link rover_link ; fi`), which launches `rover_bringup` when that package is installed and otherwise runs the `rover_link` node directly, with `ROS_DOMAIN_ID=27` and `rmw_cyclonedds_cpp`.

Install it once, on the Pi, yourself (the dashboard does not install or enable it):

```bash
scp pi/rover_link/rover_link.service pi@pi.local:~/rover_link.service
ssh pi@pi.local 'sudo mv ~/rover_link.service /etc/systemd/system/'
ssh pi@pi.local 'sudo systemctl daemon-reload && sudo systemctl enable --now rover_link'
```

Check it with `systemctl status rover_link` / `journalctl -u rover_link -f`. If `ros2` is not on the unit's `PATH`, source the ROS distro in `ExecStart` (for example `source /opt/ros/jazzy/setup.bash` before the workspace source). `Restart=always` + `RestartSec=2` mean the node returns within ~2 s after a crash, and the unit is enabled at boot, so the node is already running when the dashboard connects.

The node only starts sending telemetry after it hears a packet from the laptop (it learns the laptop's address from it; see R8 item 5), and the laptop sends a 1 Hz keepalive, so telemetry starts as soon as the dashboard is connected — the service alone does not make TELEM appear.

With the service enabled the dashboard does not start a second copy: CONNECT ALL and the Code tab **Start** action check `systemctl is-active --quiet rover_link` first, skip the launch when it is active, and go straight to waiting for telemetry, so the two cannot fight over UDP port 47901.


## STM32 Serial Protocol v1

ASCII lines, `\n`-terminated, `115200` baud default (`/dev/ttyAMA0`):

- `PING` → `PONG`
- `VER` → `VER <string>`
- `M <id 1-4> <duty -100..100>` — single motor duty
- `D <left -100..100> <right -100..100>` — differential drive duty
- `C <conveyor -100..100>` — conveyor duty
- `L <sand -100..100>` — sand mechanism duty
- `STOP` — stop all outputs
- `STAT` → `STAT <ms> <m1_rpm> <m2_rpm> <m3_rpm> <m4_rpm> <m1_mA> <m2_mA> <m3_mA> <m4_mA> <vbat_mV> <faults_hex>`

**Firmware watchdog:** STM32 firmware must stop all outputs if no command arrives for **300 ms**.

## TELEM Schema Summary

`TELEM` packets carry compact UTF-8 JSON built via `dash.telem_schema.build_telem` and parsed via `parse_telem`:

- `t` (float, s), `pose` (`x`, `y`, `yaw`), `vel` (`v`, `w`)
- `state` (e.g. `TO_EXCAVATION`, `TO_BERM`, `AUTONOMY`, `RELOCALISE`), `mode` (`manual`, `hands-free`, `autonomy`), `legs`, `round_trips`, `goal` (`x`, `y`)
- `battery` (`v`, `pct`), `motors` (`rpm[4]`, `ma[4]`), `stm` (`ok`, `faults`)
- `pi` (`cpu_pct`, `temp_c`, `mem_pct`, `disk_free_gb`, `uptime_s`)
- `rates` (per-topic Hz), `events` (`[{"t", "event"}]`), `marker_fix` (`n`, `last_m`)

`events` is bounded on the Pi: the newest 50 are kept, each carries an optional monotonic `event_id`, and the oldest are dropped until the serialized TELEM fits ~2,000 bytes. The parser accepts both old payloads (no `event_id`) and new ones.


## UDP Link & Bandwidth Budget

All UDP packets use the `CAC1` header (`<4sBIIH`, 15 bytes: magic, type, seq, t_ms, payload length). Default ports: laptop rx `47900`, Pi rx `47901`.

| Type | Content | Rate | Approx. kbps |
|---|---|---|---|
| `TELEM` (1) | JSON telemetry | 10 Hz | 15 |
| `SCAN` (2) | 2D LiDAR ranges (`float16`) | 5 Hz | 130 |
| `CLOUD` (3) | 3D points (`int16` mm, `<= 2000` pts) | 2 Hz | 100 |
| `MAP` (4) | Occupancy grid (`zlib` `int8`) | 1 Hz | 20 |
| `CAM` (5) | JPEG `320x240` (quality 60) | 5 Hz | 600 |
| **Total** | | | **~865 (~0.9 Mbps)** |

Total link usage stays well below the 4000 kbps competition limit.

## Testing with `tools\fake_rover.py`

`tools\fake_rover.py` is a laptop-only synthetic UDP sender/listener for exercising the dashboard UI without a physical Pi:

```powershell
python tools\fake_rover.py --to 127.0.0.1 --port 47900 --listen-port 47901 --rate 1.0
```

Set `Pi Host` to `127.0.0.1` in the dashboard Settings tab to connect. Use `--seconds N` for finite test runs.

## Safety Notes

- **Physical E-stop is primary:** Software `STOP`, `KILL`, and watchdogs are secondary conveniences, never replacements for the physical E-stop on the rover.
- **Hands-free lock:** While `hands_free` is active, the dashboard forces outgoing `DRIVE` commands to `(0, 0)` and `rover_link` on the Pi ignores manual drive packets.
- **Watchdogs:** `rover_link` zeroes velocity if no `DRIVE` packet arrives within **0.5 s**; STM32 firmware stops all outputs after **300 ms** without a serial command.
- **Code action refusals:** `upload`, `build`, `flash`, and `stop_stack` are refused while `hands_free` is active, `|v| > 0.02 m/s`, or `state` is in `{AUTONOMY, TO_EXCAVATION, TO_BERM, RELOCALISE}`.
