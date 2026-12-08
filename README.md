# NavGuard

NavGuard is an independent safety island for autonomous UAVs: a QNX 8.0 real-time safety subsystem that sits between an untrusted navigation/AI planner and the vehicle, validating every proposed movement command, checking telemetry freshness and worker health, enforcing state-dependent safety envelopes and falling back to a defined safe behaviour (HOLD, LAND, RTL) when the planner misbehaves — while a host simulator, UDP link, fault-injection suite and ground-control dashboard make the behaviour visible and repeatable.

**Status:** in development.
