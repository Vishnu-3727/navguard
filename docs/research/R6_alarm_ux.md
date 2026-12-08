# R6: Alarm Management & Operator UX Audit

Audit of `host/dashboard/` (`index.html`, `style.css`, `app.js`) against safety-critical display and alarm-management standards: **ANSI/ISA-18.2** (IEC 62682), **EEMUA 191**, **IEC 60601-1-8**, **Airbus "dark cockpit" philosophy**, **ASM Consortium High-Performance HMI**, **FAA HF-STD-001** / **NASA-STD-3001**, and **WCAG 2.1** (SC 1.4.1, 1.4.3, 1.4.11).

---

## Findings

### R6-1: Dashboard Violates "Dark Cockpit" & ASM Quiet-in-NORMAL Principles
- **Finding:** During `NORMAL` operation, the dashboard lights up `--state-normal` green across the hero state word, source chip, link dot, all four gauge bars, all four recovery rows, the 10 s timeline, `PASS` gate action, flight-path trail, and every `reached` fault pip. Under Airbus dark-cockpit and ASM Consortium High-Performance HMI guidelines, nominal states must remain visually quiet (monochromatic/neutral) so abnormal amber/red cues pop out immediately (ASM reports up to 5× faster abnormal situation detection).
- **Evidence:** `host/dashboard/index.html:20,30`, `host/dashboard/style.css:76,113-116,140-142,395`, `host/dashboard/app.js:127,339,370,374,454,462,473,479,561`; ASM Consortium High-Performance HMI & Airbus dark-cockpit guidance.
- **Concrete dashboard change:** Render `NORMAL`, `PASS`, `met` recovery rows, nominal gauges, `QNX 8.0` source chip, and `link` dot in neutral `--color-ink` / `--color-muted`. Reserve saturated semantic colours strictly for `DEGRADED` (amber), `FAILSAFE` (red), and `RECOVERY_LOCKOUT` (magenta).
- **Effort:** S | **Impact:** high

### R6-2: Flat State Presentation Lacks Rationalized Alarm Priority Levels
- **Finding:** Non-normal states (`DEGRADED`, `FAILSAFE`, `RECOVERY_LOCKOUT`) and `DEV STAND-IN` have no explicit priority tier or urgency label. ISA-18.2 and EEMUA 191 prescribe a skewed priority pyramid (~5% Critical, ~15% High, ~30% Medium, ~50% Low) to prevent priority fatigue, while IEC 60601-1-8 defines three clinical tiers (High = Red / immediate, Medium = Yellow-Amber / prompt, Low = Cyan / awareness).
- **Evidence:** `host/dashboard/style.css:9-14,76-80`, `host/dashboard/app.js:32-38,429-436`; ISA-18.2 / EEMUA 191 priority distribution; IEC 60601-1-8 alarm priorities.
- **Concrete dashboard change:** Add explicit priority badges next to `#state-word` and in the event log:
  - `P1 CRITICAL` (`RECOVERY_LOCKOUT` — operator reset required)
  - `P1 HIGH` (`FAILSAFE` — active fallback `HOLD`/`LAND`/`RTL`)
  - `P2 MEDIUM` (`DEGRADED` — `CLAMP` / degraded envelope)
  - `P3 LOW` (`DEV STAND-IN` / informational, styled in cyan rather than amber).
- **Effort:** S | **Impact:** high

### R6-3: Missing ISA-18.2 Alarm Acknowledge & RTN-Unacknowledged Flow
- **Finding:** The only operator intervention is `OPERATOR RESET` (`/reset`), which clears `RECOVERY_LOCKOUT`. There is no `ACK` (Acknowledge) action or ISA-18.2 lifecycle tracking (`NORM` → `UNACK` → `ACKED` → `RTNUN`). If a fault triggers `FAILSAFE` and auto-recovers (`RTN`) before the operator looks back, the transient alarm clears silently without an unacknowledged-RTN indicator.
- **Evidence:** `host/dashboard/index.html:23`, `host/dashboard/app.js:190-198,490`; ANSI/ISA-18.2 alarm state machine (`UNACK`, `ACKED`, `RTNUN`).
- **Concrete dashboard change:** Add an `ACK ALARM` button (plus `Space` or `A` shortcut) beside `OPERATOR RESET`. Track `unacked` and `rtn_unacked` state on the latest alarm; display an `UNACK` or `RTN UNACK` chip in `.panel-state` until acknowledged, silencing any attention-capture pulse on `ACK`.
- **Effort:** M | **Impact:** high

### R6-4: Colour-Only State Encoding Fails Redundancy & Colour-Blind Safety
- **Finding:** Several critical indicators encode state solely by hue: `#timeline-bar` segments, `.gauge-fill` bars, `#link-dot`, and `<canvas>` flight-path segments. Roughly 8% of males have red-green colour vision deficiency (protanopia/deuteranopia). Moreover, `--state-normal` (`oklch(74% 0.16 150)`) and `--state-degraded` (`oklch(80% 0.15 85)`) sit at similar high lightness, while `--state-failsafe` (`63% 0.21 28`) and `--state-lockout` (`62% 0.20 330`) have nearly identical lightness (63% vs 62%), failing a grayscale test.
- **Evidence:** `host/dashboard/style.css:9-13,309-312`, `host/dashboard/app.js:296-300,339-340,370,374,423`; WCAG 2.1 SC 1.4.1 (Use of Color); FAA HF-STD-001 & NASA-STD-3001 redundant coding.
- **Concrete dashboard change:** Pair colour with shape, pattern, and text across all state channels:
  1. Prefix `#state-word` with distinct geometric glyphs (`✓` Normal, `▲` Degraded, `◆` Failsafe, `✕` Lockout).
  2. Add CSS diagonal stripes/patterns to `.timeline-seg` for `DEGRADED`, `FAILSAFE`, and `RECOVERY_LOCKOUT`.
  3. Use `ctx.setLineDash` (dashed for `DEGRADED`, thick solid/double for `FAILSAFE`) on `#map-canvas` path segments.
  4. Append explicit `OK` / `WARN` / `FAULT` tags to gauges and `#top-link`.
- **Effort:** M | **Impact:** high

### R6-5: `OPERATOR RESET` Button Uses Warning Red Permanently in `NORMAL`
- **Finding:** `.btn-reset` is styled with a solid `--state-failsafe` (red) background at all times, including `NORMAL`. FAA HF-STD-001 and NASA display guidance strictly reserve red for active warnings requiring urgent action; a permanent red button creates false salience in `NORMAL`, desensitizes the operator, and invites accidental clicks.
- **Evidence:** `host/dashboard/index.html:23`, `host/dashboard/style.css:148-158`; FAA HF-STD-001 & NASA-STD-3001 color-coding rules.
- **Concrete dashboard change:** Style `.btn-reset` as neutral (`background: transparent`, `border: 1px solid var(--color-rule)`, `color: var(--color-muted)`) and `disabled` during `NORMAL`; elevate it to solid `--state-lockout` / `--state-failsafe` with high-contrast ink only when `RECOVERY_LOCKOUT` requires reset.
- **Effort:** S | **Impact:** high

### R6-6: No Controlled Attention-Capture Motion on Unacknowledged Alarms
- **Finding:** `style.css` only transitions `.hold-fill`, `.gauge-fill`, and `.fault-stage` (150 ms). When a fault transitions `NORMAL` → `FAILSAFE` during a 3-minute demo or live test, no peripheral attention-capture cue fires. Per IEC 60601-1-8 and FAA HF-STD-001, unacknowledged High/Medium alarms should use synchronized flashing/pulsing (3–5 Hz per HF-STD-001, 50% duty cycle) that stops and turns **steady** upon acknowledgment (never flashing readable text, and respecting `prefers-reduced-motion`).
- **Evidence:** `host/dashboard/style.css:544-550`; IEC 60601-1-8 flashing rules; FAA HF-STD-001 blinking/flashing constraints.
- **Concrete dashboard change:** Pulse the priority badge and `.panel-state` top border (not `#state-word` text) at 3 Hz while an alarm is `UNACK` (auto-settling to steady on `ACK` or after 10 s, and disabled under `@media (prefers-reduced-motion: reduce)`).
- **Effort:** S | **Impact:** med

### R6-7: Event Log Wording Lacks Priority, Cause, and Actionable Structure
- **Finding:** `#event-log` renders raw `ev.text` strings (stripping trailing `NONE` client-side) in uniform colour and truncates long lines with `text-overflow: ellipsis`. ISA-18.2 and EEMUA 191 require alarm messages to communicate priority, cause, and corrective/system action unambiguously.
- **Evidence:** `host/dashboard/index.html:160`, `host/dashboard/style.css:538-542`, `host/dashboard/app.js:599-607`; ISA-18.2 Master Alarm Database message clarity principles.
- **Concrete dashboard change:** Format each `.event-item` as `[MM:SS.s] [P1/P2/INFO] [EVENT] — [cause] → [system/operator action]` (e.g., `00:12.4 [P1 HIGH] NORMAL → FAILSAFE · Telemetry >500 ms · Fallback HOLD`), colour only the priority badge, and allow wrapping instead of `ellipsis` truncation.
- **Effort:** M | **Impact:** high

### R6-8: Fault Bench Pips Mix Stage Symbols Without Legend & Overuse Green
- **Finding:** Fault rows display `■ <ms>` in `--state-normal` green, `□ hold <ms>` in amber, `×` in red, and `—` in muted, with no on-screen legend. During an active `FAILSAFE` demo, green `■` cells accumulate across `request`/`inject`/`detect`/`respond`, visually competing with the `FAILSAFE` state and confusing viewers.
- **Evidence:** `host/dashboard/index.html:117-133`, `host/dashboard/app.js:555-578`, `docs/DASHBOARD_DESIGN.md:58`.
- **Concrete dashboard change:** Add a concise legend in `.panel-faults` header (`■ reached · □ holding · × failed`) and render `reached` fault stages in neutral `--color-ink` (`✓ 12 ms`), reserving red `×` for failed stages and amber `□` for active hold.
- **Effort:** S | **Impact:** med

### R6-9: `DEV STAND-IN` Chip Collides with `DEGRADED` Amber & Design Spec
- **Finding:** `DEV STAND-IN · not QNX` uses `--color-dev` (`oklch(80% 0.15 85)`), the exact same value as `--state-degraded`. Operators and judges can mistake the stand-in indicator for a `DEGRADED` fault state, and the compact chip is less salient than the full-width banner specified in `docs/DASHBOARD_DESIGN.md`.
- **Evidence:** `host/dashboard/index.html:16`, `host/dashboard/style.css:10,14,108-111`, `host/dashboard/app.js:409-412`, `docs/DASHBOARD_DESIGN.md:59`.
- **Concrete dashboard change:** Reassign `--color-dev` to a non-safety cyan/blue hue (e.g., `oklch(75% 0.12 220)` per IEC 60601-1-8 low-priority/advisory cyan) with a `SIMULATED` prefix, keeping `DEGRADED` amber unambiguous.
- **Effort:** S | **Impact:** med

### R6-10: Gauge Cards & Recovery Rows Maintain High Visual Weight in `NORMAL`
- **Finding:** All four `.gauge-card` elements carry a heavy `2px solid var(--color-ink)` top border regardless of health, and `RECOVERY CONDITIONS` rows colour every `met` condition green. Under ASM High-Performance HMI rules, nominal readouts should recede while breached thresholds gain visual weight.
- **Evidence:** `host/dashboard/index.html:49-56,93-114`, `host/dashboard/style.css:362-366`, `host/dashboard/app.js:448-494`; ASM Consortium High-Performance HMI guidelines.
- **Concrete dashboard change:** Use a `1px solid var(--color-rule)` top border and `--color-muted` status text on nominal gauges and `met` recovery rows; switch to `2px solid` `--state-degraded`/`--state-failsafe` with `▲`/`✕` prefix only when a threshold is breached.
- **Effort:** S | **Impact:** med

---

## Top-10 Ranked Recommendations

| Rank | ID | Summary of Change | Effort | Impact |
|---|---|---|---|---|
| 1 | **R6-1** | Make `NORMAL` / `PASS` / nominal gauges neutral ("dark cockpit") | S | high |
| 2 | **R6-5** | Neutralize `OPERATOR RESET` in `NORMAL`; light up only in `RECOVERY_LOCKOUT` | S | high |
| 3 | **R6-2** | Add explicit priority badges (`P1 CRITICAL`, `P1 HIGH`, `P2 MEDIUM`, `P3 LOW`) | S | high |
| 4 | **R6-4** | Add shape/dash/text redundancy to state word, timeline, gauges, and map trail | M | high |
| 5 | **R6-3** | Implement ISA-18.2 `ACK ALARM` flow with `UNACK` and `RTN UNACK` states | M | high |
| 6 | **R6-7** | Structure event log with priority badge, cause, action, and no ellipsis clipping | M | high |
| 7 | **R6-6** | Add 3 Hz badge/border pulse on `UNACK` alarms (steady on `ACK`, reduced-motion safe) | S | med |
| 8 | **R6-9** | Move `DEV STAND-IN` from `DEGRADED` amber to distinct advisory cyan | S | med |
| 9 | **R6-8** | Add fault-bench pip legend and switch `reached` pips from green to neutral ink | S | med |
| 10 | **R6-10** | Recede nominal gauge borders and `met` recovery rows; highlight only breaches | S | med |
