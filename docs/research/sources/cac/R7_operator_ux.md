# R7: Operator UX Audit (1280×800 Logical at 200% Scaling)

Audit of `dash/ui/` (`main_window.py`, `drive_tab.py`, `autonomy_tab.py`, `components_tab.py`, `connect_panel.py`, `settings_tab.py`, `theme.py`) for competition driving and bench operations on a 1280×800 logical Windows display (200% DPI scaling). Ideas already built or planned in `docs/research/00_improvement_plan.md` and `docs/research/01_improvement_plan_round2.md` are excluded.

---

## 1. Collapse the 3-row Drive header and stabilize shifting status chips
- **What:** Consolidate `DriveTab`'s three stacked top bars (`status_drive_panel`, `health_panel`, `drive_health_panel`) into a single primary status bar (`CONNECT ALL`, `LINK`, `STATE`, `BAT`, `REC`, `ZONE`, plus a single `STREAMS 5/5` summary chip and `BW`/`PI`/`WIFI`/`SOUND`) and a collapsible/auto-expanding diagnostics strip for per-stream Hz and `M1..M4` + `STM` readouts. Reserve space for `stall_chip` instead of calling `show()`/`hide()`.
- **Why it matters for this rover:** On a 1280×800 logical screen, `MainWindow`'s top banner (`main_window.py:196-214`), `QTabBar`, and `DriveTab`'s three header panels (`drive_tab.py:315-469`) consume roughly a quarter of the vertical viewport before the 2D map and camera begin. `health_panel` alone packs 11 chips (`drive_tab.py:374-425`), and `set_stall_alarms` (`drive_tab.py:1578-1580`) calls `show()`/`hide()` on `stall_chip`, which shifts `PI`, `WIFI`, and `SOUND` horizontally during a fault. QGroundControl avoids this by keeping one slim top bar for flight-critical state and moving per-stream/motor diagnostics into an expandable drawer/popover.
- **How:**
  - *Laptop:* Merge `status_drive_panel` and `health_panel` essentials into one compact bar; replace the 5 individual stream chips with a `STREAMS 5/5` chip (red/amber listing only stale/missing streams when `< 5/5`) and a toggleable `Details` drawer for `M1..M4`, `STM`, and per-stream Hz that auto-expands on `STALL` or `STM FLT`. Keep `stall_chip` permanently laid out (muted `"STALL --"` or fixed-width placeholder) so adjacent chips never jump.
  - *Pi:* No changes.
- **Effort:** M
- **How to test:** Launch with `tools\fake_rover.py` at 1280×800; verify `PI` and `WIFI` chips do not shift horizontally when a motor stall is triggered, and verify camera/map height increases with diagnostics collapsed.

## 2. Fix `DISARMED`/`ARMED` semantics, missing `arm_btn` QSS state, and silent drive-key refusal
- **What:** Fix four coupled arming UX faults: (a) `arm_chip` uses red (`chip="bad"`) for `DISARMED` and green (`chip="ok"`) for `ARMED`; (b) `arm_btn` sets `property("armed", "true"|"false")` with no matching QSS rule in `theme.py`; (c) pressing `W/A/S/D` while `DISARMED` lights up keycaps in cyan even though `gate_drive` zeros commands; (d) `hands_free_banner` reads `MANUAL CONTROL` even when `DISARMED`.
- **Why it matters for this rover:** At startup `SafetyState.armed` is `False` (`dash/safety.py:24`). `main_window.py:374-378` paints `DISARMED` red (`bad`) and `ARMED` green (`ok`), inverting safety intuition (QGroundControl/Mission Planner treat `DISARMED` as muted/safe and `ARMED` as live/caution). Meanwhile, `drive_tab.py:1059` toggles `arm_btn`'s `"armed"` property, but `theme.py` only styles `[armed="true"]` for `role="danger"` (`theme.py:323`) and `role="confirm"` (`theme.py:344`), leaving `ARM` and `DISARM` visually identical. Worse, `drive_tab.py:867-878` only dims keycaps for `hands_free`, so holding `W` while `DISARMED` lights `W` cyan while `v: +0.00 m/s` stays zero with no explanation.
- **How:**
  - *Laptop:* Style `arm_chip` as `muted` when `DISARMED` and `warn`/`accent` when `ARMED`; add `QPushButton[role="arm"][armed="true"]` in `theme.py`; update `_apply_normal_banner` (`main_window.py:432`) to show `"MANUAL CONTROL - DISARMED"` vs `"MANUAL CONTROL - ARMED"`; in `drive_tab.py:867`, dim or outline drive keycaps when `!armed` and show `"DISARMED - press T to ARM"` in `link_hint` on drive key press.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Start dashboard disarmed, press `W` -> verify keycap does not light cyan and `link_hint` prompts `T to ARM`; press `T` -> verify `arm_btn` and `arm_chip` change color and `W` drives normally.

## 3. Scope driving keys to Drive/3D tabs and stop button-focus key stealing
- **What:** Restrict `_DRIVE_ACTIONS`, `arm`, `conveyor`, `sand_up`, and `sand_down` hotkeys to `Drive` and `3D View` tabs, and remove keyboard focus retention from `DriveTab` action buttons.
- **Why it matters for this rover:** `MainWindow.eventFilter` (`main_window.py:299`, `773-799`) intercepts keys application-wide whenever `_text_input_focused()` is false (`main_window.py:711-713`). Pressing `W`, `T`, or `C` while on `Components` (bench mode), `Autonomy`, or `Settings` (e.g., after clicking a checkbox) arms/drives the rover while the driver cannot see the map or camera. Conversely, clicking `Start Run`, `End Run`, `ARM`, or `SOUND` on `DriveTab` leaves Qt `StrongFocus` on that button: the cyan `:focus` border (`theme.py:282-284`) competes with active keycaps, and pressing `Enter` can re-trigger `End Run` or `Start Anyway`. Foxglove and Mission Planner scope teleop hotkeys to the active viewport.
- **How:**
  - *Laptop:* In `main_window.py:773-799`, gate `_DRIVE_ACTIONS`, `arm`, `conveyor`, `sand_up`, and `sand_down` on `self.tabs.currentWidget() in (self.drive_tab, self.view3d_tab)` (keep `stop`, `kill`, `hands_free`, and `?`/`F1` global). Set `Qt.FocusPolicy.NoFocus` (or clear focus after click) on `DriveTab` buttons (`arm_btn`, `stop_btn`, `kill_btn`, `mute_btn`, `connect_all_btn`, `start_run_btn`, `end_run_btn`).
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Click `Settings` checkbox, press `T` and `W` -> verify rover stays disarmed and no `DRIVE` packet is sent; on `Drive`, click `ARM` then press `Enter` -> verify `ARM` does not toggle again.

## 4. Rebalance `DriveTab` right column so Camera stays readable at 1280×800
- **What:** Compact `key_panel` and `run_scroll` minimum heights so `camera_label` retains a larger 4:3 viewport on 800 px-tall screens.
- **Why it matters for this rover:** `DriveTab`'s right column (`drive_tab.py:527-787`, 40% width ≈ 500 px) stacks `cam_panel` (`stretch=2`, `minimumSize(80, 60)` at `drive_tab.py:543`), `run_scroll` (`min_scroll_h >= 140` at `drive_tab.py:678-679`), and `key_panel` (`stretch=0`, containing a title, 3×3 key grid, 5-key aux row, `actuator_label`, `v/w/meas` row, and `ARM/STOP/KILL` buttons). At 800 px total height minus the top bars, `key_panel` + `run_scroll` squeeze `camera_label` into a short strip, hurting obstacle/crater visibility in the 320×240 feed.
- **How:**
  - *Laptop:* Arrange the 3×3 drive keys and 5 aux keys side-by-side in `key_panel`, merge `actuator_label` and `v/w/meas` into a tighter two-column block, and lower `run_scroll` minimum height when `checklist_body` is collapsed.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Measure `camera_label.height()` at 1280×800 before and after; confirm `ARM`/`STOP`/`KILL` remain unclipped and visible without scrolling.

## 5. Fix dark-mode occupancy grid contrast (`MAP_FREE`) and zone label placement
- **What:** Darken `MAP_FREE` in `occupancy_grid_to_rgba` and move arena zone labels from rectangle centers to corners.
- **Why it matters for this rover:** `theme.py:47` defines `MAP_FREE = "#9AA4B2"` at full opacity (`alpha_free=255` at `theme.py:60`, `77`). Against `MAP_BG = "#0E1116"`, explored free cells render as a bright light-grey block that washes out the off-white `MAP_ROVER` arrow (`#E6EAF0`), cyan `MAP_SCAN` points (`#4FC3F7`), and green `MAP_PATH` (`#3FB950`). Additionally, `_draw_zones` (`drive_tab.py:836-838`) places `TextItem` labels at `(x_min + x_max)/2, (y_min + y_max)/2`, overlapping the rover arrow and path in the middle of the arena. RViz2 and Foxglove use dark charcoal for free space so obstacles and robot pose stand out.
- **How:**
  - *Laptop:* Change `MAP_FREE` in `theme.py:47` to a low-luminance slate (e.g., `#1E2632`) or pass `alpha_free=90`; in `drive_tab.py:836-837`, anchor zone labels (`anchor=(0.0, 1.0)`) at `(x_min + 0.1, y_max - 0.1)` with a smaller muted font.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Replay or send a `MAP` + `SCAN` + `TELEM` pose via `tools\fake_rover.py`; visually verify `rover_arrow`, `scan_item`, and `path_item` remain high-contrast over explored free cells.

## 6. Replace `Start Run` / `Start Anyway` pair with inline blocker feedback
- **What:** Merge `Start Run` and `Start Anyway` into a single run-start flow that shows failing checklist items inline and prompts for bypass only when checks are incomplete.
- **Why it matters for this rover:** `drive_tab.py:604-609` places `Start Run` (disabled until 10/10 pass) directly beside `Start Anyway` (always enabled), while `checklist_body` starts collapsed (`drive_tab.py:634`). A driver under competition time pressure sees a greyed-out `Start Run` without knowing which check failed, or can misclick `Start Anyway` by accident. QGroundControl surfaces pre-flight blockers inline on a single arm/start control.
- **How:**
  - *Laptop:* Update `checklist_toggle_btn` text to include the first 1–2 failing check names when collapsed (e.g., `"CHECKLIST 7/10 (missing: Link 10s, E-stop)"`); either remove `Start Anyway` and have `Start Run` open the bypass confirmation (`_on_start_anyway_clicked`) when checks fail, or style `Start Anyway` as a muted secondary button separated from `Start Run`.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** With checklist at `< 10/10`, verify failing items are visible without expanding the checklist, and clicking start requires explicit confirmation to bypass.

## 7. Escalate critical hardware faults (`STM FLT`, `PI >= 82C`) and reduce false-alarm fatigue
- **What:** Add audio/banner escalation for `STM FLT` and `PI >= 82C`, suppress `link_lost` audio during intentional `_restart_link`, and preserve laptop lock state in `MODE MISMATCH` banners.
- **Why it matters for this rover:** Currently, `link_lost` plays an audio cue (`main_window.py:530`) even when the operator clicks `Reconnect` or `Save Settings` (`_restart_link`, `main_window.py:670`), and startup shows 8 red chips (`LINK LOST`, `DISARMED`, 6 `[FAIL]` checklist items). Conversely, a live `STM FLT 0xXX` (`drive_tab.py:1313`) or critical Pi temperature `>= 82C` (`drive_tab.py:1594`) only changes a small label in Row 2/3 with no audio cue (`alerts.py:26-43` has no STM/Pi cue) and no banner warning. Furthermore, `_update_mode_mismatch` (`main_window.py:471`) overwrites `handsFreeBanner` with `"MODE MISMATCH laptop manual rover ..."`, hiding the high-visibility `HANDS-FREE` vs `MANUAL` state.
- **How:**
  - *Laptop:* Suppress `link_lost` cue for ~2 s across `_restart_link`; use `muted` instead of `bad` on `link_chip` before the first packet arrives (`_last_rx_mono is None`); add an `AlertManager` cue (and optional compact alert line) on `stm.faults != 0` or `pi.temp_c >= 82`; prefix mismatch text with the laptop state (`"HANDS-FREE LOCKED | MODE MISMATCH (rover: manual)"`).
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Trigger `Reconnect` in Settings -> no `link_lost` chime; inject `stm.faults = 0x04` -> verify audible alert and prominent fault indicator.

## 8. Declutter `ComponentsTab` top bar and color-code bench/selftest results
- **What:** Split `ComponentsTab`'s 7-widget `top_row` into two compact groups so `refusal_label` is never squeezed, color-code `output_label` and `stm_reply_label`, and show a live countdown on `ConfirmButton`.
- **Why it matters for this rover:** `components_tab.py:280-286` puts `stack_chip`, `refusal_label`, `MOTOR TEST`, `COMPONENTS TEST`, `ABORT`, `Check Stack`, and `Install bench tools` on one horizontal row. At 1280 px, `refusal_label` (`"Refused: rover stack is running"`) gets crushed between the chip and 5 buttons. Below, `stm_reply_label` (`components_tab.py:324`) and `output_label` (`components_tab.py:399, 616`) render `OK` and `FAILED (code)` in plain neutral text. Finally, `ConfirmButton` (`components_tab.py:117`) arms for 3 s (`_CONFIRM_TIMEOUT_MS = 3000`) with no remaining-time feedback.
- **How:**
  - *Laptop:* Place `stack_chip`, `refusal_label`, `Check Stack`, and `Install bench tools` on Row 1, and `MOTOR TEST` / `COMPONENTS TEST` / `ABORT` inside the `SELF-TEST RESULTS` header or Row 2; style `output_label` and `stm_reply_label` with `STATUS_OK` / `STATUS_BAD` on job completion; tick `ConfirmButton` text `"Confirm Run (2s)"` while armed.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Open `Components` at 1280×800 with `stack_running="running"`; verify `refusal_label` reads without truncation and failed bench commands turn `output_label` red.

## 9. Unify `SettingsTab` Save/Reconnect behavior and highlight validation errors
- **What:** Clarify `Save Settings` vs `Reconnect`, add an unsaved-changes indicator, and color `status_label` on error/success.
- **Why it matters for this rover:** Saving settings already calls `_restart_link(settings)` (`main_window.py:624`), yet `settings_tab.py:189-200` places `Reconnect` next to `Save Settings`. An operator who edits `Pi Host` and clicks `Reconnect` silently reconnects to the *previous* host without saving. Meanwhile, `status_label` (`settings_tab.py:201-202`) uses `role="label"` (muted grey `#8B96A5`) even for `"Refused: invalid zones..."` and `"Refused: duplicate key bindings..."` (`settings_tab.py:313, 322`), making errors easy to miss.
- **How:**
  - *Laptop:* Rename `Save Settings` to `Save & Reconnect` (or prompt/auto-save before `Reconnect` when dirty), track dirty state across inputs (`* Unsaved changes` in `status_label`), and style `status_label` with `STATUS_BAD` on `Refused:` and `STATUS_OK` on `Saved`.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Edit `Pi Host`, verify dirty indicator appears; enter a duplicate key binding and click Save -> verify `status_label` turns red (`STATUS_BAD`) and settings are not overwritten.

## 10. Separate/badge `AutonomyTab` event sources and fix replay layout/errors
- **What:** Add a source badge (`ROVER` vs `OP`) and filter to `events_table`, fix clipped `replay_status_label` error text, add packet step buttons, and wrap `AutonomyTab` panels so `events_table` and `recordings_table` have breathing room at 1280×800.
- **Why it matters for this rover:** `autonomy_tab.py:424-452` and `475-496` write both rover `TELEM` events (time format `12.34 s`) and operator `RUN LOG` clicks (time format `14:05:12 (08:45)`) into the same 2-column `events_table` with no source tag or filter. At 800 px height, `MISSION STATE`, `RUN LOG`, `EVENTS`, and `RECORDING REPLAY` compete vertically, forcing `recordings_table.setMaximumHeight(110)` (`autonomy_tab.py:319`). When replay is blocked by a live link (`autonomy_tab.py:678-682`), a long refusal string is crammed into `replay_status_label` at the right end of `rep_row` (`autonomy_tab.py:364`).
- **How:**
  - *Laptop:* Add a `Source` column (or `[ROVER]` / `[OP]` prefix + filter toggle) to `events_table`; disable `play_pause_btn` with a clear tooltip/banner when `connected_provider()` is True instead of printing a long refusal into `replay_status_label`; add `<` / `>` single-packet step buttons; put `MISSION STATE` + `RUN LOG` in a top splitter or compact grid so `EVENTS` and `RECORDINGS` have comfortable height.
  - *Pi:* No changes.
- **Effort:** M
- **How to test:** Log an operator declaration while receiving `TELEM` events -> verify source badges and filter work; connect live link -> verify `Play` explains why replay is disabled without truncating status text.

## 11. Raise disabled-button text contrast (`BTN_DISABLED_TEXT`) in `theme.py`
- **What:** Lighten `BTN_DISABLED_TEXT` from `#5A6573` to `#7D8896` (or similar >= 4.5:1 against `#12161C`).
- **Why it matters for this rover:** `theme.py:36-37` pairs `BTN_DISABLED_TEXT = "#5A6573"` with `BTN_DISABLED_BG = "#12161C"` (contrast ratio ~2.9:1 — UNVERIFIED exact WCAG computation, estimated from sRGB luminance). In bright indoor/arena lighting at 200% scaling, disabled buttons (`Start Run`, `End Run`, `Play`, `ABORT`, and `ConfirmButton` while stack is running) become nearly illegible, making it hard to tell what action a disabled button represents.
- **How:**
  - *Laptop:* Update `BTN_DISABLED_TEXT` in `theme.py:37` to `#7D8896` (retaining clear visual separation from active `TEXT = "#E6EAF0"`).
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Inspect `Drive`, `Components`, and `Autonomy` tabs with disabled buttons at 1280×800 and verify labels are legible while clearly distinct from enabled buttons.

## 12. Anchor `ConnectAllPanel` to `MainWindow` and add failure quick-actions
- **What:** Clamp/center `ConnectAllPanel` inside `MainWindow` bounds and add contextual `Open Settings` / `Open Code Tab` buttons when a bring-up step fails.
- **Why it matters for this rover:** `main_window.py:331-334` positions the 520 px-wide `ConnectAllPanel` (`connect_panel.py:77`) at `btn.mapToGlobal(QPoint(0, btn.height() + 4))`. When `auto_connect_on_start` triggers at launch (`main_window.py:822-824`), the dialog floats unanchored over the map and does not follow window moves; if a step fails due to wrong `pi_host` or an unbuilt workspace, `summary_label` (`connect_panel.py:185-189`) shows text only, requiring manual tab hunting.
- **How:**
  - *Laptop:* Center `ConnectAllPanel` over `MainWindow` (clamped to screen geometry) and emit a `navigate_tab(str)` signal on `Open Settings` / `Open Code` buttons shown only when `ok=False`.
  - *Pi:* No changes.
- **Effort:** S
- **How to test:** Trigger `ConnectAll` with an unreachable host -> verify dialog stays inside `MainWindow` bounds and `Open Settings` switches directly to `SettingsTab`.

---

Report written: `docs/research/R7_operator_ux.md`
