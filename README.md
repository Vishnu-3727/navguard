# NavGuard

NavGuard is an independent safety island for autonomous UAVs: a QNX 8.0 real-time safety subsystem that sits between an untrusted navigation/AI planner and the vehicle, validating every proposed movement command, checking telemetry freshness and worker health, enforcing state-dependent safety envelopes and falling back to a defined safe behaviour (HOLD, LAND, RTL) when the planner misbehaves — while a host simulator, UDP link, fault-injection suite and ground-control dashboard make the behaviour visible and repeatable.

**Status:** in development.

## Desktop app

Build the standalone Windows executable using `.venv\Scripts\python.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

The single-file executable lands at `dist\NavGuard Ground Control.exe` (and can also be launched directly from source with `python app.py`, or `python app.py --headless` without a window).

On first launch, settings are written to `%APPDATA%\NavGuard\settings.json` with defaults:

- `target_host` (`"127.0.0.1"`): QNX target IP/hostname.
- `target_port` (`47910`): QNX target UDP port.
- `stand_in` (`true`): starts the in-process Python dev stand-in target; when `true`, the top bar displays the `DEV STAND-IN` chip (`DEV STAND-IN · not QNX`). Set to `false` when connecting to a real QNX target.
- `ui_port` (`8080`): local HTTP port for the dashboard UI.

When running as a frozen executable, recorded runs are saved under `Documents\NavGuard\runs`.
