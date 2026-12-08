# NIDAR AirMouse GCS

Operator ground station for the NIDAR AirMouse mission. It listens for the
drone's UDP telemetry, draws the live occupancy map of the 15 x 15 m arena,
shows the camera, mission state, survivors and mission progress, records every
flight, and replays recordings. Windows app; double-click
`dist/NIDAR AirMouse GCS.exe` (no Python needed on the target laptop).

## What the Live page shows

**Arena map (largest panel).** The occupancy grid from the drone's MAP
datagrams: unknown cells are dark, free cells light, occupied cells the wall
colour. The arena is drawn with a 1 m reference grid, column letters A..O along
x and row numbers 1..15 along y, and the arena boundary as the geofence. The
entry/exit point comes from `GET /api/arena`. The drone is a heading arrow with
its flown track; the active goal is a small ring; survivors are numbered 1..6
with their grid reference (for example C7) beside them. The map is fit to the
panel and supports mouse-wheel zoom and drag pan only. There is no way to tag
or edit a survivor from the ground station.

**Camera.** The live JPEG from CAM datagrams, with a No video state, the age
of the last frame, and the measured camera fps. An **Enlarge** button toggles
the video into a large overlay (closed with Esc or the close button), and a
**Snapshot** button downloads the current frame as a JPEG named with the mission
time (e.g. `airmouse_snap_02m15s.jpg`).

**Lidar on the map & Lidar panel.** Lidar points from SCAN datagrams are plotted
directly on the arena map in the map frame (point = pose + range along
pose_yaw + angle) in the `--lidar` token colour. A **Lidar** toggle chip in the
map header enables/disables the map overlay, and the legend includes a Lidar
entry. Directly below the camera in the right column, a compact square polar
view displays scan points in the body frame (nose up, range rings every 1 m to 6 m,
drone at the centre), accompanied by a readout:
`Nearest obstacle X.XX m at angle`. The readout changes to warning colour below
0.5 m, bad colour below 0.3 m, and displays `No lidar` if no scan has arrived for 2 s.

**Health strip.** Small status chips located directly under the map header show
incoming topic rates for `scan`, `map`, `odom`, `camera`, `flow`, and `range` (green
when fresh, warning colour when under half normal rate or zero, labelled with the
measured Hz), plus the companion Raspberry Pi CPU temperature.

**Mission status.** A large chip with the current state string as the drone
reports it (WAIT_SLAM, EXPLORE, NAVIGATE, RECOVER, COMPLETE, HOLD, or any other
string shown unchanged), and a stepper: Take-off / SLAM, Explore, Complete,
Return, Exited. Exited lights when `exit_reached` is true.

**Survivors.** `n of 6 found` and one row per survivor: number, grid reference,
x y, confidence and time found. Empty state: `No survivors detected yet`.

**Progress tiles.** Mission time against the 30:00 limit with a bar and a marker
at 15:00 for the fast-completion bonus; explored arena cells `n / 225` (a 1 m
arena cell counts when at least 30 percent of its map cells are known, the same
rule as `protocol.explored_cells`); altitude z; battery from `batt_v` /
`batt_pct`, falling back to the MAVLink battery when telemetry has none; link
rate in Hz.

**Safety strip.** Link state, battery, geofence (red when the drone pose is
outside the arena), and the only two mission controls on the page: Abort, which
sends the backend abort command (mode LAND) behind a two-step confirm, and
Kill, also two-step.

**Events.** State changes, each survivor found with its grid reference, exit
reached, and link lost / regained.

## Mapping to the NIDAR rulebook (8.27, Final Mission scoring)

- **Exploration coverage.** The map panel shows the occupancy grid and the
  `n / 225` tile counts explored arena cells with the 30 percent known rule, so
  the operator can see coverage progress against the whole arena.
- **Survivor detection.** The survivors table and numbered map markers show how
  many of the six survivors have been found, where, with what confidence, and
  when. Survivors come from the drone; the GCS never creates or edits them.
- **Mission completion and exit.** The mission chip, the stepper and the events
  list show exploration, completion, the return and the latched exit. The
  `Exited` step lights only when the drone reports `exit_reached`.
- **Fast completion.** Mission time is shown against the 30:00 limit with the
  15:00 bonus marker, so the operator can see the time position during the run.
- **Safety.** Link, battery, geofence and abort/kill are always visible on the
  Live page. Abort switches the autopilot to LAND; kill cuts the motors.

## Drone setup

Run the bridge on the drone next to the rest of the ROS 2 stack:

```
ros2 run nidar_explore gcs_bridge
```

It broadcasts to UDP 47800 (`broadcast` parameter, default
`255.255.255.255`) and never publishes a ROS topic. The laptop only receives.

Topics the bridge subscribes to:

| Topic | Type | Used for |
|---|---|---|
| `/map` | `nav_msgs/OccupancyGrid` | occupancy grid, latched (`TRANSIENT_LOCAL`) |
| `/nidar/mission_state` | `std_msgs/String` (JSON) | `{"state", "goals_sent", "reached", "maps"}` |
| `/nidar/exploration_goal` | `geometry_msgs/PointStamped` | active goal ring |
| `/nidar/survivors` | `std_msgs/String` (JSON) | `[{"id","x","y","conf"}, ...]` |
| `/camera/image_raw/compressed` | `sensor_msgs/CompressedImage` | camera panel |
| `/mavros/battery` | `sensor_msgs/BatteryState` | battery fallback |

It also reads TF `map` to `base_link` for the pose (`map_frame`, `base_frame`
parameters). The survivor contract is a JSON list in the map frame. The bridge
adds the grid reference (`cell`) and `t_found`, keeps at most the six highest
confidence survivors, and forwards them; the GCS displays them as received.
`exit_reached` latches once the mission state is COMPLETE or HOLD and the pose
is within `exit_radius_m` of (`exit_x`, `exit_y`).

Wire traffic is TELEM at 5 Hz, MAP at 1 Hz and CAM at up to `cam_hz` (5 Hz).
The arena origin and exit point are bridge parameters (`arena_origin_x`,
`arena_origin_y`, `exit_x`, `exit_y`); set the same values in the GCS
`settings.json`, which is what `GET /api/arena` serves and what the map uses
for the entry/exit marker and the explored-cell count.

The bridge depends on `rclpy`, `nav_msgs`, `geometry_msgs`, `std_msgs`,
`sensor_msgs` and `tf2_ros`; `sensor_msgs` is declared in
`ros2/nidar_explore/package.xml`.

## Reference arena

Annexure 5 of the NIDAR rulebook defines an indicative reference arena used
for simulation and ground station testing:
- **Grid and envelope**: 15 x 15 m arena with a 1 m reference grid (columns A..O along +x, rows 1..15 along +y), enclosed by an outer wall.
- **Entry and exit**: Single 1 m gap in the bottom outer wall at cell A1 (exit point x=0.5, y=0.0) with the 0.61 m x 0.61 m (2 ft) launch area immediately outside.
- **Six 2 m x 2 m rooms** (open interior with one doorway each):
  - Room 1: columns C-D, rows 3-4 (survivor S1 at C4 / 2.5, 3.5)
  - Room 2: columns G-H, rows 2-3 (survivor S2 at H2 / 7.5, 1.5)
  - Room 3: columns L-M, rows 3-4 (survivor S3 at L3 / 11.5, 2.5)
  - Room 4: columns B-C, rows 9-10 (survivor S4 at C10 / 2.5, 9.5)
  - Room 5: columns H-I, rows 8-9 (survivor S5 at H9 / 7.5, 8.5)
  - Room 6: columns M-N, rows 10-11 (survivor S6 at N10 / 13.5, 9.5)

This reference arena layout is indicative only. The actual competition layout is
not disclosed before the mission, and nothing onboard the drone may assume it.

## Testing without the drone

`tools/fake_drone.py` is a synthetic AirMouse that sends real AMGS datagrams:
a 15 m maze modelled on the Annexure 5 reference arena with 1 m corridors, six
2x2 m rooms, six survivors, map revealing by ray casting, mission states
WAIT_SLAM -> EXPLORE -> NAVIGATE -> COMPLETE, and an exit at A1. Pillow is
optional; without it the drone simply sends no camera frames.

```
python tools/fake_drone.py                      # broadcast, real time
python tools/fake_drone.py --to 127.0.0.1 --speed 4
python tools/fake_drone.py --check             # reference arena self-check
```

The Live page's **Play demo flight** button runs the same fake drone in-process.
**Check connection** opens the setup sheet: receiver, Windows Firewall, laptop
addresses, the drone SSH probe, packet rate and loss.

## Flights and replay

Every drone flight is recorded automatically as a raw `.amgs` file in
`Documents\NIDAR AirMouse GCS\Flights`. The Flights tab lists recordings; click
one to replay it with the existing player: Space play/pause, left/right arrows
step (Shift for ten frames), speed buttons and the scrub bar. Replay is
client-side over the recorded telemetry, so the camera panel reports that the
recording has no video.

## Drone tab

The **Drone** tab (located between Live and Autopilot) provides companion computer
telemetry, ROS 2 node and topic monitoring, and remote code deployment.

### Health section
- **Companion Computer (Pi)**: Reports real-time CPU utilisation (`cpu_pct`),
  operating temperature (`temp_c`), memory usage (`mem_pct`), free disk space
  (`disk_free_gb`), and system uptime (`uptime_s`).
- **Vehicle state**: Displays downward rangefinder altitude (`range_m`), roll and
  pitch attitude angles, and horizontal velocities ($v_x, v_y$).
- **ROS topic rates table**: Shows measured telemetry rates alongside expected
  frequencies (`scan`, `map`, `odom`, `camera`, `flow`, `range`, `mission`, `battery`, `imu`),
  flagging topics with a warning badge when below half normal frequency or zero.
- **Active ROS nodes**: Lists currently running ROS 2 nodes reported by the bridge.
- **Code version comparison**: Compares the deployed version reported by the drone
  against the local ground station repository version (`local_version` from
  `GET /api/deploy`), displaying a distinct **Matches** (green) or **Differs** (warning)
  badge.

### Code deployment & stack control
- **Settings**: Editable `Target SSH` (e.g. `user@target-pi.local`) and
  `Remote workspace` (e.g. `~/nidar_ws`) fields loaded via `GET /api/deploy` and
  saved with the **Save settings** button through `POST /api/deploy/settings`.
- **Action controls**:
  - **Test connection**: Runs a fast SSH connection probe (`true`) to verify reachability.
  - **Upload code**: Compresses repository packages into a tar stream, extracts them
    to `${remote_ws}/src` via SSH, and writes `GCS_VERSION`. Requires two-step confirmation.
  - **Build**: Executes `colcon build --packages-select nidar_explore nidar_sensors` inside
    the Jazzy environment on the Pi. Requires two-step confirmation.
  - **Start stack**: Launches the background GCS bridge stack fully detached
    under `setsid nohup` with stdout/stderr piped to `~/nidar_ws/gcs_stack.log`.
  - **Stop stack**: Safely kills running stack processes using non-self-matching
    bracket patterns (`[g]cs_bridge` and `[r]os2.launch`). Requires two-step confirmation.
  - **Show log**: Retrieves the trailing 200 lines of `~/nidar_ws/gcs_stack.log`.
- All action buttons automatically disable while an operation is running (`busy`).
- **Safety lock**: To prevent accidental in-flight disruption, critical deploy
  actions (`upload`, `build`, `stop`) are strictly refused by the backend whenever
  the vehicle is armed or when the autonomous flight stack is actively in flight
  (`EXPLORE`, `NAVIGATE`, `RECOVER`, or `RETURN`). The refusal reason is displayed
  directly as explanatory warning text on the UI.
- **Deploy console**: Command output streams live over Server-Sent Events
  (`event: deploy`) into a monospace auto-scrolling log panel, complete with a
  **Clear** button and a final status line showing `[OK]` or `[FAILED]` with the exit code.

### Deploy settings keys

The deploy manager configuration (`settings.json` under `"deploy"` or defaults):

| Key | Default | Purpose |
|---|---|---|
| `target` | `user@target-pi.local` | SSH target user and hostname or IP |
| `remote_ws` | `~/nidar_ws` | Target workspace directory path on the companion computer |
| `upload_paths` | `["ros2/nidar_explore", "ros2/nidar_sensors", "ros2/config"]` | Relative directory paths packed and uploaded during deploy |
| `build_cmd` | `cd ~/nidar_ws && export MAMBA_ROOT_PREFIX=~/ros2_jazzy/root && ~/ros2_jazzy/bin/micromamba run -n jazzy colcon build --packages-select nidar_explore nidar_sensors` | Colcon build command executed on the drone |
| `start_cmd` | `setsid nohup bash -c 'export MAMBA_ROOT_PREFIX=~/ros2_jazzy/root && ~/ros2_jazzy/bin/micromamba run -n jazzy bash -c "source ~/nidar_ws/install/setup.bash && ros2 run nidar_explore gcs_bridge"' > ~/nidar_ws/gcs_stack.log 2>&1 < /dev/null &` | Fully detached stack launch command |
| `stop_cmd` | `pkill -f '[g]cs_bridge' || true; pkill -f '[r]os2.launch' || true` | Process termination command with bracket patterns |
| `log_cmd` | `tail -n 200 ~/nidar_ws/gcs_stack.log` | Log inspection command |
| `repo_root` | `auto` | Local Git repository root finder setting |

## Autopilot tab

MAVLink telemetry and control over a SiK radio (USB COM port, 57600 or 115200
baud) or UDP (`udpin:0.0.0.0:14550`). It shows armed state, flight mode,
battery, heartbeat and message rate, heading, RC channel 7, EKF flags and
unhealthy sensors, plus STATUSTEXT messages and a searchable parameter table.
Arm, Disarm and Kill require confirmation; parameters are locked while armed.
`tools/fake_px4.py` simulates autopilot telemetry (connect with
`tcp:127.0.0.1:5760`).

## Developing

```
pip install -r requirements.txt
python app.py               # window
python app.py --headless    # server only, open http://127.0.0.1:47801
powershell -ExecutionPolicy Bypass -File build.ps1   # rebuild the exe
```

| Path | |
|---|---|
| `app.py` | entry point, opens the window (WebView2, falls back to an Edge app window) |
| `gs/protocol.py` | AMGS packet format, map decoding and grid references |
| `gs/link.py` | UDP receiver, sessions, demo feed, firewall / drone checks |
| `gs/store.py` | `.amgs` recordings and flight summaries |
| `gs/server.py` | local HTTP API and live event stream |
| `gs/mav.py` | MAVLink communication thread and state |
| `ui/` | the interface (no internet needed) |
