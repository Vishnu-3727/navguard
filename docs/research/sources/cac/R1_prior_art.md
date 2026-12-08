# R1 — Prior art: how mature ground stations do it, and what we should copy

Date: 2026-12-03. Read-only research pass over `README.md`, the design spec, `dash/`, `dash/ui/`.
Report file only; no existing file was edited.

Scope: QGroundControl (QGC), ArduPilot Mission Planner, Foxglove Studio, RViz2, rqt,
and a competition-rover ground station (University of Michigan MRover, URC).

Method note: `websearch` returned HTTP 402 for this session, so the prior art below comes from
directly fetched primary documentation (QGC docs source, Foxglove docs, ArduPilot wiki, GitHub
repository metadata) rather than search results. Anything I could not open is marked UNVERIFIED
at the point of use, and again in the last section.

---

## 1. What the mature tools actually do (short landscape)

| Concern | QGroundControl | Mission Planner | Foxglove | RViz2 / rqt |
|---|---|---|---|---|
| Overall status | One "Flight Status" indicator (Ready / Not Ready / Armed / Communication Lost) that aggregates health + arming checks into a worst-severity label | Status/telemetry tabs plus HUD | Panel grid, per-topic diagnostics panel | rqt_robot_monitor shows OK/WARN/ERROR/STALE tree |
| Alarms | Severity-tagged vehicle messages (red critical / orange warning), unread bold, critical ones pop up as "Vehicle Alert", warnings can be acknowledged without being lost | Message list (severity per UNVERIFIED) | Log panel with severity levels | rqt_console with severity filter |
| Pre-run | Enforced **Pre-Flight Checklist**: sections unlock in order, items auto-fail (e.g. muted audio, too few satellites), green only when every check passes | — | — | — |
| Link health | Telemetry RSSI indicator; "Communication Lost" state | Link/telemetry status | Per-topic message age | — |
| Video | "VIDEO LOST — RECONNECTING" over the dimmed last frame, plus packet loss / jitter / latency / dropped-frame statistics | Video with HUD overlay (UNVERIFIED detail) | Image panel | — |
| Teleop | Joystick/gamepad via SDL2, calibration, expo curve, deadbands, circle correction, 5 Hz idle / 25 Hz active axis rate; virtual thumbsticks | Joystick support (UNVERIFIED detail) | Teleop panel (on-screen sticks publishing to topics) | — |
| Logging/replay | On-vehicle logs + downloaded telemetry logs, log viewer, replay | Telemetry logs (.tlog), "record telemetry logs… view and analyze" | MCAP/rosbag playback: log-time ordering, lookback on seek, latched topics, speed control, loop, trim, bookmarks | rosbag2 + rviz replay |
| Spatial views | Map with click-to-act (Go To / Orbit), attitude+compass HUD | Map mission planning, right-click actions | 3D, Map, Plot panels | RViz 3D + **2D Pose Estimate / 2D Goal Pose** publishing tools |

The pattern across all five: **one aggregated status object, severity-graded alarms, an explicit
"ready" gate, per-stream freshness, and a teleop path that is not a keyboard.**

---

## 2. Ranked improvements (most valuable first)

Effort: S = under half a day, M = one to two days, L = more than two days.

### 1. Actually record runs — the recorder is written but never connected
- **What:** Instantiate `Recorder` in `MainWindow`, call `link.set_recorder(rec)` on Run-mode
  start, close it on stop/close, and show a recording chip with elapsed time and byte count.
  Add a small header (settings snapshot, git commit, firmware `VER`, app version) to `.cacrec`.
- **Why:** The README (`README.md:19`, `:48`) and design (`spec:24`, `:113-115`) promise
  every run is recorded and replayable. In the code, `Recorder` has **no construction site
  anywhere** — `grep` finds `set_recorder` only as a definition (`dash/link.py:104-107`) and
  `tests/test_link.py:267` exercises the class directly. So today nothing is recorded, the
  Autonomy tab's replay has no file to open, and every drive is unanalysable. For a team whose
  main post-run question is "why did autonomy fail on leg 3", this is the single largest gap,
  and it is mostly wiring that already exists.
- **Effort:** S–M (wiring is S; header/summary is the rest).
- **Evidence:** `dash/link.py:104-107`, `dash/recorder.py:17-54`, `README.md:48`,
  `docs/superpowers/specs/2026-12-02-rover-dashboard-design.md:113-115`.
  Prior art: Mission Planner "Record telemetry logs… View and analyze the telemetry logs"
  (https://ardupilot.org/planner/docs/mission-planner-overview.html); QGC Analyze → Log Viewer
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/analyze_view/log_viewer.html).

### 2. Surface the telemetry we already receive but never render (motors, faults, measured velocity, battery %)
- **What:** Add a "DRIVE HEALTH" strip on the Drive tab: per-motor RPM and current as 4 small bars
  (colour by over-current), `stm.ok` + decoded `stm.faults`, measured `vel.v`/`vel.w` next to the
  commanded values, and battery voltage **and** percent.
- **Why:** Half the TELEM payload is dropped on the floor. `Motors` (`rpm[4]`, `ma[4]`) and `Stm`
  (`ok`, `faults`) are parsed (`dash/telem_schema.py:44-57`) and then never read by any tab;
  `_update_telem` handles only state, battery volts and pose (`dash/ui/drive_tab.py:460-482`), and
  the battery chip ignores `pct` even though it is transmitted (`telem_schema.py:240`). A jammed
  wheel, a stalled conveyor or an STM fault is therefore invisible at the moment it matters. This
  is also the cheapest win in the whole list: no protocol change, no Pi change.
- **Effort:** S.
- **Evidence:** `dash/ui/drive_tab.py:460-482`, `dash/telem_schema.py:44-57,240`,
  `dash/ui/components_tab.py:352-365` (Pi health only).
  Prior art: QGC ESC indicator "overall ESC health and online motor count"
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view_toolbar.html);
  Foxglove Gauge/Indicator panels
  (https://docs.foxglove.dev/docs/visualization/panels/introduction).

### 3. A pre-run checklist that gates teleop
- **What:** A "PRE-RUN" panel (own tab or top of Drive): ordered items — physical E-stop tested,
  battery above threshold, `LINK OK` for 10 s, all four stream rates nominal, STM `PING`/`VER`
  returned, camera visible, hands-free state correct, arena/marker setup confirmed, operator
  calls "clear". Items auto-evaluate where possible; the rest are operator-confirmed. Drive keys
  stay inert until it passes.
- **Why:** Competition failures here are overwhelmingly procedural, not algorithmic: wrong Pi IP,
  dead STM bridge, stale firmware, forgetting to clear hands-free. QGC makes this an enforced,
  auto-failing, in-order checklist and states that an incomplete checklist alone blocks arming.
  Nothing in our app currently represents "we are ready to run"; the operator infers it from
  scattered chips.
- **Effort:** M.
- **Evidence:** no equivalent exists; readiness is implied only by `LINK OK` and
  `STATE:` chips (`dash/ui/drive_tab.py:104-121`).
  Prior art: QGC Pre-Flight Checklist
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_tools.md),
  and the red "Not Ready" state it feeds
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_view_toolbar.md).

### 4. Explicit arm/disarm before any drive key is live
- **What:** Default state ARMED=false. Drive, conveyor and sand actions require an explicit arm
  (hold-to-confirm or double-key), auto-disarm on link loss, hands-free entry, focus loss and
  `KILL`, and show a large ARMED/DISARMED indicator next to the hands-free banner.
- **Why:** Today the event filter is global: with the window focused, `W` drives immediately
  (`dash/ui/main_window.py:268-285`), gated only by the hands-free lock
  (`dash/safety.py:28-32`). Anyone carrying the rover, or a stray keypress while tabbing back to
  the window, commands motion. QGC's arm state plus "Arm/Takeoff disabled when not ready" is the
  standard fix, and it pairs naturally with item 3.
- **Effort:** S.
- **Evidence:** `dash/ui/main_window.py:268-285`, `dash/safety.py:21-32`.
  Prior art: QGC Flight Status Arm/Disarm and disabled-when-not-ready actions
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_view_toolbar.md).

### 5. Per-stream link health, not one global "LINK OK"
- **What:** A five-cell strip — TELEM / SCAN / CLOUD / MAP / CAM — each showing rate vs expected
  (10/5/2/1/5 Hz), age since last packet, and a colour. Add total dropped-datagram count, an
  estimated sequence-gap loss %, and current bandwidth in kbps against the 4000 kbps limit.
- **Why:** Also fix the working-but-silent cases: when SCAN stops but TELEM keeps flowing, the
  map simply stops updating and nothing says so; when the camera stops, the last frame stays on
  screen forever (see item 6). The plumbing exists and is unused: `Link.rx_rate_hz`
  (`dash/link.py:77-88`), `Link.dropped` (`:90-94`) and `protocol.estimate_kbps`
  (`dash/protocol.py:186-196`) have no caller in `dash/ui/`. Bandwidth is a rulebook number
  (4000 kbps) and we currently never measure it in the app.
- **Effort:** S–M.
- **Evidence:** `dash/link.py:68-94`, `dash/protocol.py:186-196`, `dash/ui/drive_tab.py:393-413`
  (single flag + age only).
  Prior art: QGC Telemetry RSSI indicator and "Communication Lost"
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view_toolbar.html);
  Foxglove Diagnostics panel; rqt_robot_monitor STALE state (rqt, product feature).

### 6. Video loss state, video statistics, snapshot and stream record
- **What:** On CAM timeout (>1 s) overlay "VIDEO LOST — RECONNECTING" over a dimmed last frame,
  then "WAITING FOR VIDEO"; show measured fps / kbps / dropped frames; a snapshot button and a
  local video (or frame-sequence) record toggle.
- **Why:** The camera panel is set once to "NO SIGNAL" and thereafter only ever replaced by an
  incoming frame (`dash/ui/drive_tab.py:188`, `:426-435`); a frozen picture is indistinguishable
  from a live one. Under NLOS teleop the camera is the primary sensor, so "the image is 40
  seconds old" must be obvious, not inferred. QGC keeps the last picture dimmed under an explicit
  banner and exposes packet loss, jitter and latency in a stats dropdown — exactly the numbers
  that tell you the 2.4 GHz link is degrading before you lose the rover.
- **Effort:** M.
- **Evidence:** `dash/ui/drive_tab.py:184-195,426-435`; no CAM-age tracking anywhere in
  `dash/ui/`.
  Prior art: QGC video loss / statistics
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/video.md).

### 7. Gamepad teleop with expo, deadband and rate control
- **What:** Read a USB gamepad (e.g. `pygame`/SDL), map left-Y to v and right-X to w, with
  configurable expo, deadband, inversion, and a slow/fast selector; keep keyboard as fallback;
  show a stick-position widget. Send at the existing 20 Hz, and zero on release, disconnect or
  window blur (already the behaviour for keys).
- **Why:** Skid-steer alignment on a berm edge is a continuous, small-amplitude task; eight
  discrete keys over a lossy Wi-Fi link cannot do it, and key-based teleop is the main reason
  operators over-correct and clip obstacles. QGC treats joystick support as first-class and even
  documents the axis-rate split (5 Hz when idle, 25 Hz when moving) that keeps bandwidth sane —
  directly applicable to our 4000 kbps budget.
- **Effort:** L (SDL dependency, calibration UI, settings plumbing).
- **Evidence:** teleop is key-only (`dash/keymap.py`, `dash/ui/main_window.py:239-266`); no
  joystick code anywhere; settings has no gamepad fields (`dash/settings.py:25-45`).
  Prior art: QGC Joystick Setup
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/setup_view/joystick.md);
  Foxglove Teleop panel (product feature, panel list at
  https://docs.foxglove.dev/docs/visualization/panels/introduction).

### 8. Command acknowledgement and a latched, confirmed stop
- **What:** Add an `ACK` field to TELEM (`last_cmd_seq`, `applied`) or a dedicated ACK packet.
  Show "STOP confirmed / KILL confirmed" only when the Pi echoes it, plus a latched STOP state
  that requires an explicit re-arm (item 4) to clear. Show round-trip latency.
- **Why:** The design says "each acknowledged in TELEM"
  (`spec:111`) but the schema has no ack field and the protocol has no ACK type
  (`dash/protocol.py:25-38`). So the operator presses KILL, the button animates, and there is no
  evidence the rover received it. On a 2.4 GHz link at range this is the difference between
  "stopped" and "probably stopped". QGC's confirmation/acknowledgement flow and Mission
  Planner's command-ack logging are the reference behaviour.
- **Effort:** M (needs a matching Pi-side change).
- **Evidence:** `dash/protocol.py:25-38,176-183`, `dash/link.py:168-182`,
  `docs/superpowers/specs/2026-12-02-rover-dashboard-design.md:110-111`.

### 9. Replay that respects time: speed control, seek with lookback, single-step
- **What:** Drive playback from recorded `t_rx` deltas (with 0.25x–4x speed and pause/step), and
  on seek re-emit the most recent MAP, SCAN, CLOUD and CAM packets before the target time so the
  views are populated instead of blank.
- **Why:** Playback currently emits exactly one packet every 25 ms regardless of the original
  spacing (`dash/ui/autonomy_tab.py:314-326`), so a 10-minute run plays in whatever wall-clock
  the packet count implies, and scrubbing to an arbitrary index usually shows an empty map
  because that packet was a TELEM. Foxglove solves exactly this with log-time ordering,
  per-topic lookback on seek, and latched topics; that is the behaviour operators expect when
  they scrub to "the moment it got stuck".
- **Effort:** M.
- **Evidence:** `dash/ui/autonomy_tab.py:256-267,314-332`; recorder stores `t_rx`
  (`dash/recorder.py:28-34`) but replay ignores it.
  Prior art: Foxglove Playback
  (https://docs.foxglove.dev/docs/visualization/playback).

### 10. Time-series plots for the slow variables
- **What:** A strip-chart panel plotting battery V, four motor currents, Pi SoC temperature, CPU
  %, and link kbps over the last N minutes, with the recording as the data source when offline.
- **Why:** Our only trend view is a text line of Hz values (`dash/ui/autonomy_tab.py:230-232`).
  Battery sag under conveyor load, a motor current creeping up on one side (binding wheel), and
  a thermal ramp on the Pi are all slow signals that a chip cannot show and that a plot makes
  obvious. QGC has a dedicated Analyze/plot path; Foxglove's Plot panel with range loading is the
  modern version. Since item 1 will start producing `.cacrec` files, this is nearly free at that
  point.
- **Effort:** M.
- **Evidence:** no plotting outside the map (`dash/ui/drive_tab.py:138-169`).
  Prior art: Foxglove Plot panel and "range loading"
  (https://docs.foxglove.dev/docs/visualization/playback);
  QGC Analyze view (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/analyze_view/log_viewer.html).

### 11. Live bandwidth meter against the 4000 kbps rulebook cap
- **What:** A small gauge on the Drive tab: current kbps (from real packet sizes and measured
  rates), 60 s peak, and a hard "over budget" colour change at a configurable fraction of 4000.
- **Why:** The link budget is a competition constraint, not a curiosity
  (`README.md:80-93`, `spec:42`). Today `estimate_kbps` exists and is called by nobody, so the
  only place the number appears is a design table. If a Pi-side change doubles the CAM rate, the
  team finds out from a judge, not from the app.
- **Effort:** S.
- **Evidence:** `dash/protocol.py:186-196`, `dash/link.py:77-88` (rates available, unused).

### 12. Map tools: measure, set initial pose, scale bar, zoom-to-fit
- **What:** Right-click on the 2D map for: measure distance/bearing between two points, "set rover
  pose here" (send an initial-pose command to the Pi), "set goal here", and zoom-to-fit. Add a
  scale bar and a north/axis legend.
- **Why:** Two operator jobs have no UI at all today: (a) judging whether the rover will clear a
  gap, which needs a distance read-out in metres, not eyeballing a 9 x 5 m grid; (b) correcting
  localisation after a `RELOCALISE` event, which in ROS terms is the RViz "2D Pose Estimate"
  publish tool. Right now the map is display-only (`dash/ui/drive_tab.py:138-169`), and there is
  no packet type for a pose init at all (`dash/protocol.py:25-38`).
- **Effort:** M (map tools S; pose-init needs a protocol + Pi change).
- **Evidence:** `dash/ui/drive_tab.py:138-169`, `dash/protocol.py:25-38`.
  Prior art: QGC click-on-map actions
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view.html);
  RViz2 2D Pose Estimate / 2D Goal Pose tools (product feature;
  https://github.com/ros2/rviz).

### 13. Attitude telemetry and a tip-over alarm
- **What:** Add `att` (roll, pitch) to TELEM, show a compact artificial-horizon plus numeric
  roll/pitch, and alarm above a configurable threshold (e.g. 25 deg) with the same severity
  styling as other alarms.
- **Why:** The rover crosses an obstacle field and then climbs a berm; tipping is the failure mode
  that ends a run and can damage hardware. We currently transmit no attitude at all — the 3D
  cloud has a z axis and the map has a yaw, but nothing knows which way is up. QGC's
  attitude/compass widget is the canonical 100-pixel solution: horizon line, pitch ladder, roll
  pointer, heading.
- **Effort:** M (Pi-side IMU message + small widget).
- **Evidence:** `dash/telem_schema.py:86-104` (no roll/pitch), `dash/ui/view3d_tab.py:48-56`.
  Prior art: QGC Attitude/Compass
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/hud.md).

### 14. Severity-graded event log that is also written to disk
- **What:** Give events a level (INFO/WARN/ERROR) and a source, colour the rows, add an
  all/warn/error filter, keep a "worst unacknowledged" count in the header, and append the same
  stream to a sidecar text file next to the `.cacrec`.
- **Why:** The events table is a flat two-column append with no severity and a dedupe key of
  `(rounded time string, text)` (`dash/ui/autonomy_tab.py:242-254`), so a repeated state change
  inside the same 10 ms tick can be swallowed, and nothing survives the session — the table is
  never cleared between runs either. QGC's message model (bold unread, red critical, popup for
  critical, acknowledge-without-delete) is exactly the discipline a two-person team needs when
  one person is driving and the other is reading.
- **Effort:** S.
- **Evidence:** `dash/ui/autonomy_tab.py:134-148,230-254`.
  Prior art: QGC Vehicle Messages / Vehicle Alert
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_view_toolbar.md).

### 15. Parse the bench `STAT` reply instead of dumping raw text
- **What:** Feed `stm_protocol`'s parsed STAT (rpm, mA, vbat, faults) into the per-motor bench
  rows and a small table; keep a per-session list of bench runs with duty/duration/result.
- **Why:** Bench mode already talks the protocol and there is a parser in
  `dash/stm_protocol.py` (faults decoded at `:84`), but the UI throws the whole response into one
  label (`dash/ui/components_tab.py:459-465`). Comparing Motor 1..4 at 30 % duty is the standard
  way to spot a dragging wheel or a reversed lead, and that comparison is impossible from a raw
  string.
- **Effort:** S.
- **Evidence:** `dash/ui/components_tab.py:299-341,458-465`, `dash/stm_protocol.py:60-95`.

### 16. End-of-run summary report
- **What:** When a recording closes, write a one-page summary (duration, distance travelled, max
  and mean current per motor, min battery, fault count, states visited with timings, event list)
  as Markdown/CSV beside the `.cacrec`, and show it in the Autonomy tab.
- **Why:** The team needs to explain runs — to itself the next morning, and to judges in the
  design report. All the inputs are in the recording, so this is cheap once item 1 exists. It is
  also the fastest way to catch "the same thing failed on every attempt".
- **Effort:** S–M.
- **Evidence:** nothing summarises a run; `autonomy_tab` shows live state only
  (`dash/ui/autonomy_tab.py:100-148`).

### 17. 3D: distinguish planned path from breadcrumbs, decay stale cloud, add view presets
- **What:** Draw the planner's path as its own layer (distinct colour/dash), keep the travelled
  trail separate, fade CLOUD points older than N seconds, and add Top-down / Chase / Reset
  camera presets with a simple orthographic top view.
- **Why:** The spec promises "planned path" in the 3D view (`spec:63`), but both the 2D map and
  the 3D view draw the *history* of poses (`dash/ui/drive_tab.py:475-480`,
  `dash/ui/view3d_tab.py:292-299`) — so the operator cannot see where autonomy intends to go,
  only where it has been. Stale cloud points also accumulate visually as the rover moves, which
  quietly hides new obstacles. RViz separates path/trail/marker layers for exactly this reason.
- **Effort:** S–M (path layer needs a Pi-side topic; decay and presets are local).
- **Evidence:** `dash/ui/view3d_tab.py:138-144,292-312`, `dash/ui/drive_tab.py:152`.
  Prior art: RViz2 Path/PointCloud displays and per-display decay time (product feature;
  https://github.com/ros2/rviz).

### 18. One aggregated "rover ready" health object
- **What:** A single header element that reduces {link, streams, STM, battery, Pi temp/disk,
  localisation fix age, autonomy state} to OK / WARN / ERROR / STALE plus a one-line reason, and
  opens a detail list on click.
- **Why:** This is the structural idea behind all five reference tools, and it is the piece our
  UI lacks: information exists in five tabs and the operator has to synthesise it while driving.
  QGC's single Flight Status indicator with a worst-severity label, and rqt_robot_monitor's
  OK/WARN/ERROR/STALE tree, are the two cleanest implementations to copy.
- **Effort:** M.
- **Evidence:** status today is three chips on one tab (`dash/ui/drive_tab.py:104-121`) plus a
  separate stack chip on Components (`dash/ui/components_tab.py:166-182`).
  Prior art: QGC Flight Status
  (https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_view_toolbar.md).

### 19. Decode the STM32 fault word into named bits
- **What:** A small table mapping each faults bit to a name (over-current, over-temp, encoder
  error, UART timeout, …) with the bits present highlighted, shown in both Run and Bench modes.
- **Why:** `stm.faults` travels as an integer (`dash/telem_schema.py:51-57`,
  `dash/stm_protocol.py:84,93`) and is displayed nowhere. "faults=0x04" costs the team a firmware
  lookup during a run; a named bit is instantly actionable. Needs the firmware's bit assignment
  to be written down once.
- **Effort:** S.
- **Evidence:** `dash/telem_schema.py:51-57`, `dash/stm_protocol.py:84-93`,
  `dash/ui/components_tab.py:458-465`.

### 20. Reconnect and retarget the link without restarting the app
- **What:** Pick the local interface/NIC from a dropdown, edit the Pi address and apply live,
  restart the rx socket on demand, and show which local IP/port is bound plus the source IP the
  packets are coming from.
- **Why:** `Link` resolves the host once at `start()` (`dash/link.py:114`) and silently drops any
  datagram whose source IP differs from that resolved address, counting it in a counter nobody
  reads (`:225-235`). At a competition the Pi's address changes with the network, or Windows picks
  the wrong NIC, and the failure mode is "LINK LOST" with no explanation and no fix short of
  editing settings.json and relaunching. QGC's Comm Links configuration exists precisely to make
  the link a first-class, editable object.
- **Effort:** M.
- **Evidence:** `dash/link.py:60-66,104-129,225-235`, `dash/ui/settings_tab.py:98-111`.
  Prior art: QGC Comm Links settings
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/settings_view/comm_links.html).

### 21. Autonomy run clock and a judge-visible hands-free proof
- **What:** A large elapsed timer for the current autonomy attempt (with the configured limit and
  a warn colour near it) and a hands-free banner that also states since when and by whom, with the
  time and state mirrored into the recording.
- **Why:** Hands-free must be "obvious to judges" (`spec:41`) and attempts are time-bounded. The
  banner exists (`dash/ui/main_window.py:166-180`) but carries no time, so proving "controls were
  locked for the whole attempt" is a matter of memory. This is cheap and directly protects a
  scored item.
- **Effort:** S.
- **Evidence:** `dash/ui/main_window.py:106-110,166-180`.
  Prior art: QGC's persistent mode/status banner and armed-state labelling
  (https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view.html).

### 22. A keyboard/help overlay and live speed-limit control
- **What:** `?` opens a one-page overlay of every binding and its safety interactions; a pair of
  sliders (v, w) on the Drive tab changes the active limits immediately without going to Settings
  and saving.
- **Why:** The key map is documented only in the README and can be rebound per action
  (`dash/ui/settings_tab.py:144-150`), so after a rebind the operator's muscle memory is wrong and
  there is no in-app reference. Trimming speed mid-run is a normal teleop action (QGC exposes
  speed/mode changes without leaving the Fly view); ours requires a settings round-trip.
- **Effort:** S.
- **Evidence:** `dash/ui/drive_tab.py:206-251`, `dash/ui/settings_tab.py:113-128,156-173`,
  `dash/settings.py:29-33`.

---

## 3. Deliberately not recommended

- **A full MAVLink/MAVSDK stack or DDS bridge.** The design already rejected Foxglove-over-DDS
  for bandwidth and fragility (`spec:50`), and the custom `CAC1` protocol is a strength: 0.9 Mbps
  total, no daemon on the Pi. Copy the *ideas* above, not the transport.
- **A mission/waypoint planner (Plan view).** CAC is not a waypoint mission; the equivalent need
  is "set goal / set initial pose" (item 12), not a full Plan view.
- **Multi-vehicle support, geofences, rally points.** No analogue in this competition.
- **A web dashboard on the Pi.** Explicit non-goal (`spec:30-36`).

## 4. Sources

Fetched and read directly:
- QGC Fly View overview — https://docs.qgroundcontrol.com/master/en/qgc-user-guide/fly_view/fly_view.html
- QGC Toolbar & Indicators (health, battery, video, RSSI, joystick, messages) —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_view_toolbar.md
- QGC Fly Tools (Pre-Flight Checklist, action confirmation) —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/fly_tools.md
- QGC Instrument Panel —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/instrument_panel.md
- QGC Attitude/Compass —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/hud.md
- QGC Video (loss states, statistics, recording) —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/fly_view/video.md
- QGC Joystick Setup (expo, deadband, axis frequency) —
  https://raw.githubusercontent.com/mavlink/qgroundcontrol/master/docs/en/qgc-user-guide/setup_view/joystick.md
- Foxglove Panels (Diagnostics, Gauge, Indicator, Log, Plot, Teleop, Topic Graph) —
  https://docs.foxglove.dev/docs/visualization/panels/introduction
- Foxglove Playback (log time, lookback, latching, speed, loop) —
  https://docs.foxglove.dev/docs/visualization/playback
- Mission Planner Overview (telemetry log recording/analysis) —
  https://ardupilot.org/planner/docs/mission-planner-overview.html
- UMich MRover ROS 2 repository (URC team; contains `teleoperation/`, `rviz/`, `state_machine/`) —
  https://github.com/umrover/mrover-ros2

Referenced as product features, page not successfully fetched in this session:
- QGC Comm Links — https://docs.qgroundcontrol.com/master/en/qgc-user-guide/settings_view/comm_links.html (URL 404'd as `settings_view/joystick.html` did; feature is standard, page path UNVERIFIED)
- QGC Analyze / Log Viewer — https://docs.qgroundcontrol.com/master/en/qgc-user-guide/analyze_view/log_viewer.html
- RViz2 2D Pose Estimate / 2D Goal Pose tools — https://github.com/ros2/rviz (docs.ros.org is behind an
  anti-scraping challenge; tool names are well-established product features, page content UNVERIFIED)
- rqt_robot_monitor OK/WARN/ERROR/STALE tree and rqt_console severity filtering — rqt product
  features, not fetched (UNVERIFIED as documentation, high confidence as behaviour)

## 5. Unverified claims in this report

- Mission Planner's message-severity colouring and joystick details: only the overview page was
  fetched; specifics are UNVERIFIED.
- QGC Comm Links retargeting behaviour: feature name verified by navigation, page not fetched.
- RViz2 layer names/decay semantics: product knowledge, documentation page not fetchable
  (Anubis challenge on docs.ros.org) — UNVERIFIED as citation.
- UMich MRover basestation feature list: only the repository tree was inspected (`teleoperation/`,
  `rviz/`, `state_machine/` exist); the UI-level workflow is UNVERIFIED.
- NASA Lunabotics / CAC-style mining-rover ground stations: **not verified in this session** — no
  primary source was fetched, so no claim from that family is used above. If the team wants that
  comparison, it needs a second research pass with working web search.
- All effort estimates are my judgement from reading the code, not measured.
