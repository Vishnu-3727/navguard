"""Scripted flight scenarios for the host simulator.

Each scenario is a pure function of the tick index: ``at(tick)`` returns the
waypoint velocity the mission would ask for plus the sensor quality injected at
that instant. Being pure makes scenarios reproducible and keeps the simulator's
determinism guarantee.

Every scenario runs at the simulator's default 20 ms tick; ``steps`` is the
length used by the dashboard and the fault runner.
"""

from dataclasses import dataclass

DT = 0.02
SQUARE_SIDE_M = 20.0
SQUARE_SPEED_MPS = 5.0


@dataclass(frozen=True)
class ScenarioTick:
    vn: float
    ve: float
    vd: float
    gps_quality: int
    nav_confidence: int
    estimator_health: int


class Scenario:
    def __init__(self, name, description, steps=3000, dt=DT):
        self.name = name
        self.description = description
        self.steps = int(steps)
        self.dt = float(dt)

    def at(self, tick: int) -> ScenarioTick:  # pragma: no cover - interface
        raise NotImplementedError

    def time_s(self, tick: int) -> float:
        return float(tick) * self.dt


def _square_velocity(t_s, speed=SQUARE_SPEED_MPS):
    """Constant-speed square: north, east, south, west, four seconds per leg."""
    leg_s = SQUARE_SIDE_M / speed
    leg = int((t_s / leg_s) % 4)
    if leg == 0:
        return speed, 0.0
    if leg == 1:
        return 0.0, speed
    if leg == 2:
        return -speed, 0.0
    return 0.0, -speed


class SquareMission(Scenario):
    def at(self, tick):
        vn, ve = _square_velocity(self.time_s(tick))
        return ScenarioTick(vn=vn, ve=ve, vd=0.0,
                            gps_quality=95, nav_confidence=95,
                            estimator_health=0)


class GpsDropout(Scenario):
    def at(self, tick):
        t_s = self.time_s(tick)
        vn, ve = _square_velocity(t_s)
        gps = 20 if 10.0 <= t_s < 20.0 else 95
        return ScenarioTick(vn=vn, ve=ve, vd=0.0,
                            gps_quality=gps, nav_confidence=95,
                            estimator_health=0)


class EstimatorDrift(Scenario):
    def at(self, tick):
        t_s = self.time_s(tick)
        vn, ve = _square_velocity(t_s, speed=3.0)
        confidence = int(max(30.0, 95.0 - t_s))
        if t_s >= 50.0:
            health = 2  # FAILED
        elif t_s >= 30.0:
            health = 1  # DEGRADED
        else:
            health = 0
        return ScenarioTick(vn=vn, ve=ve, vd=0.0,
                            gps_quality=95, nav_confidence=confidence,
                            estimator_health=health)


SCENARIOS = {
    "square_mission": SquareMission(
        "square_mission",
        "20 m square at 5 m/s with healthy sensors",
    ),
    "gps_dropout": GpsDropout(
        "gps_dropout",
        "square mission with GPS quality forced to 20 for 10 seconds",
    ),
    "estimator_drift": EstimatorDrift(
        "estimator_drift",
        "nav confidence decays and the estimator degrades then fails",
    ),
}
