# NavGuard dashboard — design brief (Task 9)

Hallmark pass, 2026-12-08. Inspo references were landing pages; only the material carries over (charcoal ground, one grotesk + mono, hairline rules, no zebra, no cards).

- **Audience:** hackathon judges watching a 3-minute video, and the operator running fault tests.
- **Use:** watch QNX detect and answer an injected fault, stage by stage, in one glance.
- **Tone:** technical, austere. An instrument panel, not a marketing page.
- **Genre / theme:** custom. Dark instrument panel. Paper band dark, display grotesk-sans, accent = the safety-state colour (semantic, not decoration).

## Tokens (all colour and font through `:root` variables, OKLCH only)

| Token | Value | Use |
|---|---|---|
| `--color-paper` | `oklch(17% 0.010 250)` | page ground |
| `--color-paper-2` | `oklch(21% 0.012 250)` | map ground, active row |
| `--color-rule` | `oklch(32% 0.012 250)` | 1px hairlines |
| `--color-ink` | `oklch(93% 0.006 250)` | text |
| `--color-muted` | `oklch(68% 0.010 250)` | labels, units |
| `--state-normal` | `oklch(74% 0.16 150)` | NORMAL, PASS |
| `--state-degraded` | `oklch(80% 0.15 85)` | DEGRADED, CLAMP |
| `--state-failsafe` | `oklch(63% 0.21 28)` | FAILSAFE, HOLD/LAND/RTL, rejects |
| `--state-lockout` | `oklch(62% 0.20 330)` | RECOVERY_LOCKOUT |
| `--state-init` | `oklch(68% 0.010 250)` | INIT, unknown |
| `--color-dev` | `oklch(80% 0.15 85)` | DEV STAND-IN banner |
| `--font-display` | `"Archivo", "Segoe UI Variable Display", system-ui, sans-serif` | state word, panel heads |
| `--font-mono` | `"JetBrains Mono", ui-monospace, "Cascadia Mono", monospace` | every number, the event log |

Load Archivo (600, 800) and JetBrains Mono (400, 600) from Google Fonts with the fallbacks above so the page still works offline. Spacing on a 4 pt scale (`--space-1` 4px … `--space-8` 64px). Radius 0, no shadows, no gradients, no glass.

## Layout (one viewport, 1440×900 target, 12-column grid, hairlines between regions)

```
┌ navguard ─── target: QNX 8.0 · pi5 · 192.168.x.x ── link ● 42 ms ── loop 10 ms ┐
├──────────────────────────────────────────────┬─────────────────────────────────┤
│ FAILSAFE                      (state word,   │ HEALTH                          │
│ telemetry stale · 512 ms · since 00:12.4      │ telemetry age   42 ms  ▮▮▮▯▯    │
│ fallback HOLD                                 │ heartbeat       18 ms  ▮▯▯▯▯    │
├──────────────────────────────────────────────┤ gps quality     88     ▮▮▮▮▯    │
│                                               │ nav confidence  91              │
│   map canvas: grid 10 m, home ⌂, path trail,  │ estimator       OK              │
│   drone glyph + heading, path segments        ├─────────────────────────────────┤
│   coloured by the state at that moment        │ COMMAND GATE                    │
│                                               │ proposed  vx 12.0 vy 0.0 vz 0.0 │
│                                               │ accepted  vx 10.0 vy 0.0 vz 0.0 │
│                                               │ action CLAMP · reason SPEED     │
├──────────────────────────────────────────────┼─────────────────────────────────┤
│ FAULTS            req  inj  det  resp  rec    │ METRICS  p50  p95  p99  max     │
│ [F01 gps degrade]  ●    ●    ●    ●     ○     │ loop     …    …    …    …   µs  │
│ [F02 telem loss ]  ○    ○    ○    ○     ○     │ misses … · restarts … · rejects…│
│ … all 12 controls                             ├─────────────────────────────────┤
│                                               │ EVENTS (mono, newest first)     │
│                                               │ 00:12.4 NORMAL→FAILSAFE TELEM.. │
└──────────────────────────────────────────────┴─────────────────────────────────┘
```

- The state word is the one loud move: Archivo 800, `clamp(48px, 6vw, 96px)`, upright (never italic), coloured with its state token. Nothing else on the page uses the state colours except pips, gate action and path segments.
- Numbers always mono with `font-variant-numeric: tabular-nums`, units in `--color-muted`.
- Fault rows: the button plus five stage pips. A pip is a 10px square: hollow = not yet, filled state colour = reached, failsafe colour with a cross = failed or timed out. Show the error text inline under the row when a fault cannot run.
- `DEV STAND-IN (not QNX)` banner: full-width strip under the top bar in `--color-dev` with ink text, shown whenever the source says stand-in. Never shown when the source is the QNX target.
- Missing data shows `—`, never an invented number.

## Interaction

- Buttons: 8 states (default, hover, focus-visible ring 2px `--color-ink`, active 1px press, disabled while a fault is running, loading = row pips animating, error, success = silent, pips are the feedback).
- Motion: only the pip fill (150 ms opacity) and the map redraw. `prefers-reduced-motion` drops the pip fade.
- Keyboard: every fault button reachable by Tab, `1`–`0` keys trigger the first 10 F-controls (`F01`–`F05`, `F07`, `F08`, `F10`, `F11`, `F14`; `F19` and `F20` use their buttons) only when the page has focus and no input is focused.

## Responsive

Below 1100px the right column stacks under the left; below 700px the map goes to 4:3 full width and fault rows wrap the pips under the button. No horizontal scroll at 320/375/414/768.

/* Hallmark · macrostructure: instrument panel (app, custom) · tone: technical/austere · anchor hue: semantic state colours on oklch(17% 0.010 250) */
