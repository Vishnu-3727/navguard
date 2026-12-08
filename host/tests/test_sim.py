"""Task 7: deterministic drone simulator."""

import unittest

from host.ngproto import (
    Decision,
    ACT_CLAMP,
    ACT_DISARM,
    ACT_HOLD,
    ACT_LAND,
    ACT_PASS,
    ACT_RTL,
    MODE_GROUND,
    MODE_LAND,
    MODE_RTL,
    ST_NORMAL,
)
from host.simulator.drone_sim import DroneSim
from host.simulator import scenarios


def cmd(action, vx=0.0, vy=0.0, vz=0.0, yaw=0.0, roll=0.0, pitch=0.0):
    return Decision(
        state=ST_NORMAL,
        action=action,
        reason=0,
        vx=vx,
        vy=vy,
        vz=vz,
        yaw_rate=yaw,
        loop_seq=0,
    )


class DeterminismTest(unittest.TestCase):
    def test_same_seed_same_sequence(self):
        sequence = [
            cmd(ACT_PASS, vx=2.0, vy=1.0, vz=-0.5),
            cmd(ACT_CLAMP, vx=1.5, vy=0.0, vz=0.0),
            cmd(ACT_HOLD),
        ]
        runs = []
        for _ in range(2):
            sim = DroneSim(seed=1234)
            run = []
            while len(run) < 60:
                for c in sequence:
                    run.append(sim.step(c))
            runs.append(run[:60])
        self.assertEqual(runs[0], runs[1])

    def test_different_seed_changes_sensor_noise(self):
        a = DroneSim(seed=1)
        b = DroneSim(seed=2)
        ta = [a.step(cmd(ACT_HOLD)) for _ in range(30)]
        tb = [b.step(cmd(ACT_HOLD)) for _ in range(30)]
        self.assertNotEqual(
            [(t.gps_quality, t.nav_confidence) for t in ta],
            [(t.gps_quality, t.nav_confidence) for t in tb],
        )


class HoldTest(unittest.TestCase):
    def test_hold_stops_within_one_tick(self):
        sim = DroneSim(seed=7)
        sim.place(pos_n=0.0, pos_e=0.0, alt=10.0, vn=4.0, ve=-2.0, vd=0.0)
        sim.step(cmd(ACT_PASS, vx=4.0, vy=-2.0))
        stopped = sim.step(cmd(ACT_HOLD))
        self.assertEqual(stopped.vel_n, 0.0)
        self.assertEqual(stopped.vel_e, 0.0)
        self.assertEqual(stopped.vel_d, 0.0)
        self.assertEqual(stopped.pos_n, sim.pos_n)
        self.assertEqual(stopped.pos_e, sim.pos_e)


class LandTest(unittest.TestCase):
    def test_land_reaches_ground(self):
        sim = DroneSim(seed=7)
        sim.place(alt=5.0)
        for _ in range(400):
            telemetry = sim.step(cmd(ACT_LAND))
            if telemetry.flight_mode == MODE_GROUND:
                break
        self.assertEqual(telemetry.alt_m, 0.0)
        self.assertEqual(telemetry.flight_mode, MODE_GROUND)
        self.assertGreaterEqual(sim.armed, True)


class RtlTest(unittest.TestCase):
    def test_rtl_ends_near_origin(self):
        sim = DroneSim(seed=7)
        sim.place(pos_n=30.0, pos_e=40.0, alt=10.0)
        for _ in range(3000):
            telemetry = sim.step(cmd(ACT_RTL))
            if telemetry.flight_mode == MODE_GROUND:
                break
        self.assertLess((telemetry.pos_n ** 2 + telemetry.pos_e ** 2) ** 0.5, 0.5)
        self.assertEqual(telemetry.alt_m, 0.0)
        self.assertEqual(telemetry.flight_mode, MODE_GROUND)


class DisarmTest(unittest.TestCase):
    def test_disarm_refused_in_air(self):
        sim = DroneSim(seed=7)
        sim.place(alt=10.0)
        telemetry = sim.step(cmd(ACT_DISARM))
        self.assertTrue(sim.armed)
        self.assertGreater(telemetry.alt_m, 0.2)
        self.assertNotEqual(telemetry.flight_mode, MODE_GROUND)

    def test_disarm_allowed_on_ground(self):
        sim = DroneSim(seed=7)
        telemetry = sim.step(cmd(ACT_DISARM))
        self.assertFalse(sim.armed)
        self.assertEqual(telemetry.flight_mode, MODE_GROUND)


class FallbackTest(unittest.TestCase):
    def test_apply_fallback_runs_when_no_command(self):
        sim = DroneSim(seed=7)
        sim.place(alt=4.0)
        sim.apply_fallback(ACT_LAND)
        for _ in range(400):
            telemetry = sim.step(None)
            if telemetry.flight_mode == MODE_GROUND:
                break
        self.assertEqual(telemetry.alt_m, 0.0)
        self.assertEqual(telemetry.flight_mode, MODE_GROUND)

    def test_default_fallback_is_hold(self):
        sim = DroneSim(seed=7)
        sim.place(alt=3.0, vn=2.0)
        telemetry = sim.step(None)
        self.assertEqual(telemetry.vel_n, 0.0)


class ScenarioTest(unittest.TestCase):
    def test_scenarios_present(self):
        self.assertEqual(
            set(scenarios.SCENARIOS), {"square_mission", "gps_dropout", "estimator_drift"}
        )

    def test_scenario_ticks_are_deterministic(self):
        for name, scenario in scenarios.SCENARIOS.items():
            a = [scenario.at(i) for i in range(20)]
            b = [scenarios.SCENARIOS[name].at(i) for i in range(20)]
            self.assertEqual(a, b, name)

    def test_gps_dropout_injects_low_quality(self):
        scenario = scenarios.SCENARIOS["gps_dropout"]
        qualities = [scenario.at(i).gps_quality for i in range(scenario.steps)]
        self.assertTrue(any(q < 50 for q in qualities))
        self.assertTrue(any(q >= 50 for q in qualities))

    def test_estimator_drift_injects_failed_health(self):
        scenario = scenarios.SCENARIOS["estimator_drift"]
        health = [scenario.at(i).estimator_health for i in range(scenario.steps)]
        self.assertIn(2, health)


if __name__ == "__main__":
    unittest.main()
