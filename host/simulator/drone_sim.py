"""Deterministic drone simulator for the host side.

Kinematics are exact and reproducible: the only use of the seed is a small
deterministic sensor noise on gps/confidence, so the same seed and the same
command sequence always produce the same telemetry sequence.

Command semantics (mirrors the safety actions):

* PASS / CLAMP: fly the accepted velocity (vx north, vy east, vz down).
* HOLD: zero velocity immediately.
* LAND: descend at 1 m/s to altitude 0, then GROUND.
* RTL: fly to (0, 0) at 3 m/s, then LAND.
* DISARM: only accepted on the ground (altitude <= 0.2 m); refused in the air.

``step(None)`` runs the fallback action set with :meth:`apply_fallback`
(HOLD by default). Positions are metres in NED; ``alt_m`` is positive up.
"""

import math
import random

from host.ngproto import (
    Decision,
    Telemetry,
    ACT_CLAMP,
    ACT_DISARM,
    ACT_HOLD,
    ACT_LAND,
    ACT_PASS,
    ACT_RTL,
    EST_OK,
    MODE_GROUND,
    MODE_HOLD,
    MODE_LAND,
    MODE_MISSION,
    MODE_RTL,
)

LAND_DESCENT_MPS = 1.0
RTL_SPEED_MPS = 3.0
DISARM_MAX_ALT_M = 0.2
RTL_ARRIVAL_M = 0.05


class DroneSim:
    def __init__(self, seed: int, dt: float = 0.02):
        self.seed = int(seed)
        self.dt = float(dt)
        self._rng = random.Random(self.seed)

        self.tick = 0
        self.pos_n = 0.0
        self.pos_e = 0.0
        self.alt_m = 0.0
        self.vel_n = 0.0
        self.vel_e = 0.0
        self.vel_d = 0.0
        self.flight_mode = MODE_GROUND
        self.armed = True
        self.fallback_action = ACT_HOLD
        self._rtl_landing = False

        # Sensor bases used to build telemetry; scenarios/UI may change them.
        self.gps_quality_base = 95
        self.nav_confidence_base = 95
        self.estimator_health = EST_OK
        self.status_flags = 0

    # ------------------------------------------------------------------
    # Setup helpers
    # ------------------------------------------------------------------

    def place(self, pos_n=0.0, pos_e=0.0, alt=0.0, vn=0.0, ve=0.0, vd=0.0):
        """Put the vehicle at a known state (used by tests and scenarios)."""
        self.pos_n = float(pos_n)
        self.pos_e = float(pos_e)
        self.alt_m = float(alt)
        self.vel_n = float(vn)
        self.vel_e = float(ve)
        self.vel_d = float(vd)
        self.flight_mode = MODE_GROUND if self.alt_m <= 0.0 else MODE_MISSION
        self._rtl_landing = False

    def apply_fallback(self, action: int):
        """Set the action executed by ``step(None)`` (state-machine fallback)."""
        self.fallback_action = int(action)

    def set_sensors(self, gps_quality=None, nav_confidence=None,
                    estimator_health=None):
        if gps_quality is not None:
            self.gps_quality_base = int(gps_quality)
        if nav_confidence is not None:
            self.nav_confidence_base = int(nav_confidence)
        if estimator_health is not None:
            self.estimator_health = int(estimator_health)

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def step(self, cmd: Decision = None) -> Telemetry:
        action = self.fallback_action if cmd is None else cmd.action

        if action in (ACT_PASS, ACT_CLAMP):
            vn = 0.0 if cmd is None else float(cmd.vx)
            ve = 0.0 if cmd is None else float(cmd.vy)
            vd = 0.0 if cmd is None else float(cmd.vz)
            self.vel_n, self.vel_e, self.vel_d = vn, ve, vd
            self.flight_mode = (
                MODE_MISSION if (self.alt_m > 0.0 or vd < 0.0) else MODE_GROUND
            )
            self._rtl_landing = False

        elif action == ACT_HOLD:
            self._stop()
            self.flight_mode = MODE_HOLD if self.alt_m > 0.0 else MODE_GROUND
            self._rtl_landing = False

        elif action == ACT_LAND:
            self.vel_n = 0.0
            self.vel_e = 0.0
            self.vel_d = LAND_DESCENT_MPS
            self.flight_mode = MODE_LAND
            self._rtl_landing = False

        elif action == ACT_RTL:
            self._hold_rtl()

        elif action == ACT_DISARM:
            if self.alt_m <= DISARM_MAX_ALT_M:
                self._stop()
                self.alt_m = 0.0
                self.armed = False
                self.flight_mode = MODE_GROUND
            else:
                # Refused in the air: behave as a hold, stay armed.
                self._stop()
                self.flight_mode = MODE_HOLD
            self._rtl_landing = False

        else:  # Unknown action: safe hold.
            self._stop()
            self.flight_mode = MODE_HOLD if self.alt_m > 0.0 else MODE_GROUND
            self._rtl_landing = False

        self._integrate()
        self.tick += 1
        return self._telemetry()

    def _stop(self):
        self.vel_n = 0.0
        self.vel_e = 0.0
        self.vel_d = 0.0

    def _hold_rtl(self):
        if self._rtl_landing:
            self.vel_n = 0.0
            self.vel_e = 0.0
            self.vel_d = LAND_DESCENT_MPS
            self.flight_mode = MODE_LAND
            return

        distance = math.hypot(self.pos_n, self.pos_e)
        if distance <= max(RTL_ARRIVAL_M, RTL_SPEED_MPS * self.dt):
            self.pos_n = 0.0
            self.pos_e = 0.0
            self._stop()
            self._rtl_landing = True
            self.vel_d = LAND_DESCENT_MPS
            self.flight_mode = MODE_LAND
            return

        self.vel_n = -self.pos_n / distance * RTL_SPEED_MPS
        self.vel_e = -self.pos_e / distance * RTL_SPEED_MPS
        self.vel_d = 0.0
        self.flight_mode = MODE_RTL

    def _integrate(self):
        self.pos_n += self.vel_n * self.dt
        self.pos_e += self.vel_e * self.dt
        self.alt_m -= self.vel_d * self.dt
        if self.alt_m <= 0.0:
            self.alt_m = 0.0
            if self.vel_d > 0.0:
                self.vel_d = 0.0
                self.flight_mode = MODE_GROUND

    def _sensor(self, base):
        noise = self._rng.randint(0, 5)
        return max(0, min(100, int(base) - noise))

    def _telemetry(self) -> Telemetry:
        return Telemetry(
            pos_n=self.pos_n,
            pos_e=self.pos_e,
            pos_d=-self.alt_m,
            vel_n=self.vel_n,
            vel_e=self.vel_e,
            vel_d=self.vel_d,
            alt_m=self.alt_m,
            gps_quality=self._sensor(self.gps_quality_base),
            nav_confidence=self._sensor(self.nav_confidence_base),
            estimator_health=self.estimator_health,
            flight_mode=self.flight_mode,
            status_flags=self.status_flags,
        )
