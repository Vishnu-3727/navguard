"""Task 8: bridge, dev stand-in and fault runner on localhost UDP."""

import socket
import threading
import unittest
from unittest import mock

from host import ngproto
from host.ngproto import (
    ACT_HOLD,
    ACT_PASS,
    Proposal,
    R_NONFINITE,
    ST_DEGRADED,
    ST_FAILSAFE,
    ST_NORMAL,
    Telemetry,
)
from host.bridge.qnx_bridge import BoundedHistory, QnxBridge
from host.dev.fake_target import DEV_BANNER, FakeTarget
from host.tests import fault_runner
from host.tests.remote_target import RemoteTarget

HOST = "127.0.0.1"
TARGET_PORT = 47910
BRIDGE_PORT = 47911
TIMEOUT = 2.0


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.target = FakeTarget(bind_host=HOST, bind_port=TARGET_PORT)
        self.target.start()
        self.bridge = QnxBridge(
            target_host=HOST,
            target_port=TARGET_PORT,
            bind_host=HOST,
            listen_port=BRIDGE_PORT,
        )
        self.bridge.start()
        self.t_us = 0

    def tearDown(self):
        self.bridge.stop()
        self.target.stop()
        self.assertFalse(self.bridge.is_alive(), "bridge thread still running")
        self.assertFalse(self.target.is_alive(), "fake target thread still running")

    def warm(self, ticks=30, require_normal=True):
        # Like safety_rm, the stand-in starts in FAILSAFE (no heartbeat yet)
        # and needs about 2.1 s (FAILSAFE -> DEGRADED -> NORMAL) to reach NORMAL.
        start = len(self.bridge.decisions)
        for _ in range(ticks):
            self.t_us += 100_000
            self.bridge.send_telemetry(
                Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                          flight_mode=ngproto.MODE_MISSION),
                t_us=self.t_us,
            )
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        self.assertTrue(
            self.bridge.wait_decisions(start + 2 * ticks, timeout=TIMEOUT),
            "dev stand-in did not drain the warm-up",
        )
        if require_normal:
            self.assertIsNotNone(
                self.bridge.wait_decision(
                    lambda d: d.state == ST_NORMAL, timeout=TIMEOUT
                ),
                "warm-up did not reach NORMAL",
            )

    def test_target_hostname_resolves_to_ipv4_address(self):
        bridge = QnxBridge(target_host="localhost", target_port=TARGET_PORT)
        self.assertEqual(bridge.target_addr[0], "127.0.0.1")

    def test_normal_flight_gives_normal_decisions(self):
        self.warm()
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_NORMAL, timeout=TIMEOUT
        )
        self.assertIsNotNone(decision, "no NORMAL decision received")
        self.assertEqual(decision.action, ACT_PASS)

    def test_f05_nan_proposal_holds_nonfinite(self):
        self.warm()
        start = len(self.bridge.decisions)
        self.bridge.inject_nonfinite(t_us=self.t_us + 100_000)
        decision = self.bridge.wait_decision(
            lambda d: d.action == ACT_HOLD, timeout=TIMEOUT, start=start
        )
        self.assertIsNotNone(decision, "no HOLD decision for the NaN proposal")
        self.assertEqual(decision.state, ST_NORMAL)
        self.assertEqual(decision.reason, R_NONFINITE)

    def test_f08_duplicate_is_rejected(self):
        self.warm()
        before = self.target.stats["duplicate_rejected"]
        base = self.bridge.proposal_seq
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=self.t_us + 100_000, seq=base
        )
        self.bridge.send_frame(frame)
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["duplicate_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "duplicate was not counted as rejected",
        )

    def test_status_carries_dev_stand_in_banner(self):
        self.warm(1, require_normal=False)
        status = self.bridge.wait_status(
            lambda s: DEV_BANNER in s, timeout=TIMEOUT
        )
        self.assertIsNotNone(status, "no status with the dev banner")
        self.assertIn("DEV STAND-IN (not QNX)", status)

    def test_f01_stale_sender_timestamp_is_rejected(self):
        self.warm()
        newest = self.target.last_telem_us
        self.assertIsNotNone(newest, "no accepted telemetry during warm-up")
        before = self.target.stats["stale_rejected"]
        self.bridge.send_telemetry(
            Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      flight_mode=ngproto.MODE_MISSION),
            t_us=newest - 600_000,
        )
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["stale_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "600 ms old sender timestamp was not rejected as stale",
        )

    def test_f09_out_of_order_telemetry_is_rejected(self):
        self.warm()
        before = self.target.stats["old_rejected"]
        base = self.bridge.telemetry_seq
        telemetry = Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                              flight_mode=ngproto.MODE_MISSION)
        self.bridge.send_telemetry(telemetry, t_us=self.t_us + 100_000,
                                   seq=base + 2)
        self.bridge.send_telemetry(telemetry, t_us=self.t_us + 100_000,
                                   seq=base + 1)
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["old_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "n+1 arriving after n+2 was not rejected as old",
        )

    def test_fault_runner_labels_from_status(self):
        results = fault_runner.run_faults(self.bridge, self.target)
        self.assertEqual(len(results), 22)
        ids = [r["id"] for r in results]
        self.assertEqual(ids, [f"F{i:02d}" for i in range(1, 23)])
        counter_ids = {"F08", "F09", "F10", "F15", "F16", "F17", "F18"}
        for result in results:
            self.assertEqual(result["target"], "dev-stand-in")
            self.assertIn(result["outcome"], ("pass", "fail", "inconclusive"))
            self.assertIn("detect_ms", result)
            self.assertIn("recovery_ms", result)
            if result["id"] in counter_ids:
                self.assertEqual(result["detect_ms"], "n/a (counter)")
                self.assertIn("detect=n/a (counter)", result["observed"]["detail"])
            else:
                self.assertIsInstance(result["detect_ms"], float)
        by_id = {r["id"]: r for r in results}
        for fault_id in ("F05", "F08", "F09", "F10", "F18", "F19", "F20", "F21", "F22"):
            self.assertEqual(by_id[fault_id]["outcome"], "pass", fault_id)
        self.assertEqual(
            [r["id"] for r in results if r["outcome"] == "pass"], ids
        )

    def test_f19_safety_rm_restart_passes_on_stand_in(self):
        self.assertIn("safety_rm_crash", ngproto.FAULT_WORDS)
        f19 = [f for f in fault_runner.FAULTS if f.id == "F19"]
        self.assertEqual(len(f19), 1)
        results = fault_runner.run_faults(self.bridge, self.target, faults=f19)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F19")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertTrue(res["recovery"]["ok"])
        self.assertLessEqual(res["recovery_ms"], 6000.0)

    def test_f20_worker_hang_restart_passes_on_stand_in(self):
        self.assertIn("estimator_startup_hang", ngproto.FAULT_WORDS)
        f20 = [f for f in fault_runner.FAULTS if f.id == "F20"]
        self.assertEqual(len(f20), 1)
        results = fault_runner.run_faults(self.bridge, self.target, faults=f20)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F20")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertEqual(res["observed"]["state"], "FAILSAFE")
        self.assertEqual(res["observed"]["action"], "HOLD")
        self.assertEqual(res["observed"]["reason"], "HB_STALE")
        self.assertTrue(res["recovery"]["ok"])
        self.assertIn("restarts=0->1", res["observed"]["detail"])
        self.assertIsInstance(res.get("first_healthy_status_ms"), float)
        self.assertGreaterEqual(res["first_healthy_status_ms"], 600.0)
        self.assertLessEqual(res["recovery_ms"], 6000.0)

    def test_f21_safety_rm_stall_passes_on_stand_in(self):
        self.assertIn("safety_rm_stall", ngproto.FAULT_WORDS)
        f21 = [f for f in fault_runner.FAULTS if f.id == "F21"]
        self.assertEqual(len(f21), 1)
        results = fault_runner.run_faults(self.bridge, self.target, faults=f21)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F21")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertEqual(res["observed"]["state"], "NORMAL")
        self.assertEqual(res["observed"]["reason"], "NONE")
        self.assertTrue(res["recovery"]["ok"], res["recovery"])
        self.assertLessEqual(res["recovery_ms"], 6000.0)
        self.assertIsInstance(res.get("stall_to_new_instance_ms"), float)
        self.assertGreaterEqual(res["stall_to_new_instance_ms"], 250.0)

    def test_f22_geofence_breach_passes_on_stand_in(self):
        f22 = [f for f in fault_runner.FAULTS if f.id == "F22"]
        self.assertEqual(len(f22), 1)
        self.assertEqual(f22[0].name, "geofence_breach")
        self.assertEqual(f22[0].expected_reason, "GEOFENCE")
        results = fault_runner.run_faults(self.bridge, self.target, faults=f22)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F22")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertEqual(res["observed"]["state"], "FAILSAFE")
        self.assertEqual(res["observed"]["action"], "HOLD")
        self.assertEqual(res["observed"]["reason"], "GEOFENCE")
        self.assertTrue(res["recovery"]["ok"], res["recovery"])

    def test_geofence_reason_text_mapping(self):
        self.assertEqual(ngproto.R_GEOFENCE, 15)
        self.assertEqual(ngproto.reason_name(ngproto.R_GEOFENCE), "GEOFENCE")

    def test_safety_rm_stall_stand_in_silence_then_init_loop_seq_zero(self):
        import time

        self.warm()
        s_before = len(self.bridge.statuses)
        self.t_us += 100_000
        self.bridge.send_fault("safety_rm_stall", t_us=self.t_us)

        # STATUS must stay silent while safety_rm is stalled (300 ms).
        for _ in range(3):
            time.sleep(0.04)
            self.t_us += 100_000
            self.bridge.send_telemetry(
                Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                          flight_mode=ngproto.MODE_MISSION),
                t_us=self.t_us,
            )
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        self.assertEqual(len(self.bridge.statuses), s_before)

        # After 300 ms, a new instance resumes at INIT with loop_seq=0.
        time.sleep(0.25)
        self.t_us += 100_000
        self.bridge.send_telemetry(
            Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      flight_mode=ngproto.MODE_MISSION),
            t_us=self.t_us,
        )
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        # A new instance is recognised by loop_seq=0; like safety_rm it may
        # already have left INIT (no heartbeat yet) in its first tick.
        status = self.bridge.wait_status(
            lambda s: " loop_seq=0 " in s + " ",
            timeout=TIMEOUT,
            start=s_before,
        )
        self.assertIsNotNone(status, "expected restarted STATUS with loop_seq=0")

        # Healthy ticks bring the state back to NORMAL.
        self.warm(require_normal=True)
        self.assertEqual(self.target.state, ST_NORMAL)

    def test_estimator_startup_hang_stand_in_hb_stale_kill_and_respawn(self):
        self.warm()
        self.assertTrue(self.target.worker_alive)
        self.assertEqual(self.target.restarts_in_window, 0)

        t0 = self.t_us
        self.bridge.send_fault("estimator_startup_hang", t_us=t0)

        # Even when proposals arrive, heartbeat must stay frozen until respawn.
        for step_ms in (100, 200, 300):
            self.t_us = t0 + step_ms * 1000
            self.bridge.send_telemetry(
                Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                          flight_mode=ngproto.MODE_MISSION),
                t_us=self.t_us,
            )
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)

        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.state == ngproto.ST_FAILSAFE, timeout=TIMEOUT
            ),
            "hung worker did not trigger FAILSAFE/HB_STALE",
        )
        self.assertEqual(self.target.last_transition.reason, ngproto.R_HB_STALE)
        self.assertTrue(self.target.worker_alive)

        # The supervisor kills the worker once its last heartbeat (t0) is more
        # than 400 ms old, then respawns it 200 ms after the kill.
        self.t_us = t0 + 500_000
        self.bridge.send_telemetry(
            Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      flight_mode=ngproto.MODE_MISSION),
            t_us=self.t_us,
        )
        self.assertTrue(
            self.target.wait_until(lambda: not self.target.worker_alive, timeout=TIMEOUT),
            "supervisor did not kill hung worker after 400 ms",
        )

        self.t_us = t0 + 700_000
        self.bridge.send_telemetry(
            Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      flight_mode=ngproto.MODE_MISSION),
            t_us=self.t_us,
        )
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.worker_alive and self.target.restarts_in_window == 1,
                timeout=TIMEOUT,
            ),
            "supervisor did not respawn worker and increment restarts to 1",
        )

        # Healthy ticks bring the state back to NORMAL.
        self.warm(ticks=25, require_normal=True)
        self.assertEqual(self.target.state, ST_NORMAL)

    def test_remote_detect_ms_measured_from_host_monotonic_before_inject(self):
        class _RemoteStub:
            is_remote = True
            keepalive = None
            state = ST_NORMAL
            restarts_in_window = 0
            transition_count = 0
            transitions = []
            last_telem_us = None

            def refresh(self):
                pass

            def set_worker_alive(self, alive):
                pass

            def set_restarts(self, count, step_fn=None):
                pass

        stub = _RemoteStub()
        runner = fault_runner.FaultRunner(self.bridge, target=stub)
        f05 = next(f for f in fault_runner.FAULTS if f.id == "F05")
        fake_dec = ngproto.Decision(
            state=ST_NORMAL, action=ACT_HOLD, reason=R_NONFINITE, loop_seq=1
        )
        # Simulated host monotonic clock advances 17.5 ms between inject and detect,
        # while runner.t_us stays constant (the scenario that used to yield 0.0 ms).
        mono_ns_ticks = iter([
            1_000_000_000,  # tick()
            2_000_000_000,  # inject_mono_ns immediately before send_fault
            2_017_500_000,  # detect_mono_ns when decision arrives
            2_020_000_000,  # extra fallback calls if any
            2_025_000_000,
        ])
        with mock.patch.object(
            fault_runner.time, "monotonic_ns", side_effect=lambda: next(mono_ns_ticks, 2_030_000_000)
        ), mock.patch.object(
            runner, "_detect_decision",
            return_value={
                "transition": None,
                "decision": fake_dec,
                "detect_mono_ns": 2_017_500_000,
            },
        ), mock.patch.object(
            runner, "_recover",
            return_value={"required": "no state change", "ok": True, "recovery_ms": 0.0, "detail": "ok"},
        ):
            observed = runner.execute(f05)
            evaluated = runner.evaluate(f05, observed)

        self.assertAlmostEqual(evaluated["detect_ms"], 17.5, places=3)
        self.assertIn("detect=18 ms (host-observed)", evaluated["observed"]["detail"])

    def test_label_option_is_not_accepted(self):
        with self.assertRaises(SystemExit):
            fault_runner.main(["--dry-list", "--label", "lies"])

    def test_dry_list_prints_f01_to_f22(self):
        text = fault_runner.format_dry_list()
        for i in range(1, 23):
            self.assertIn(f"F{i:02d}", text)
        self.assertIn("NONFINITE", text)
        self.assertIn("SIGKILLs safety_rm", text)
        self.assertIn("hung worker fails heartbeat", text)
        self.assertIn("safety_rm SIGSTOPped", text)
        self.assertIn("GEOFENCE", text)

    def test_concurrent_send_proposal_unique_seqs(self):
        barrier = threading.Barrier(2)
        results = [[], []]

        def worker(idx):
            barrier.wait()
            for _ in range(200):
                frame = self.bridge.send_proposal(Proposal(vx=1.0), send=False)
                header, _ = ngproto.decode(frame)
                results[idx].append(header.seq)

        threads = [
            threading.Thread(target=worker, args=(0,)),
            threading.Thread(target=worker, args=(1,)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=TIMEOUT)
            self.assertFalse(t.is_alive(), "worker thread did not finish")

        all_seqs = results[0] + results[1]
        self.assertEqual(len(all_seqs), 400)
        self.assertEqual(len(set(all_seqs)), 400)

    def test_history_bounded_after_10000_decisions_and_saved_index_slices(self):
        bridge = QnxBridge(history_limit=2000)
        saved_idx = None
        for i in range(10_000):
            dec = ngproto.Decision(
                state=ST_NORMAL,
                action=ACT_PASS,
                reason=ngproto.R_NONE,
                loop_seq=i,
            )
            frame = ngproto.encode_decision(i + 1, (i + 1) * 1000, dec)
            bridge._dispatch(frame)
            if i == 9949:
                saved_idx = len(bridge.decisions)

        self.assertEqual(len(bridge.decisions), 10_000)
        self.assertEqual(bridge.decisions.buffered_count, 2000)
        tail = bridge.decisions[saved_idx:]
        self.assertEqual(len(tail), 50)
        self.assertEqual([d.loop_seq for d in tail], list(range(9950, 10_000)))

        # None guards when no proposal frame has been sent yet
        self.assertIsNone(bridge.inject_bad_version())
        self.assertIsNone(bridge.inject_bad_crc())

    def test_bounded_history_concurrent_append_and_iterate(self):
        hist = BoundedHistory(maxlen=50)
        errors = []
        done = threading.Event()

        def writer():
            try:
                for i in range(5000):
                    hist.append(i)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)
            finally:
                done.set()

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        try:
            while not done.is_set():
                for _ in hist:
                    pass
                for _ in reversed(hist):
                    pass
                _ = hist.slice_from(0)
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)
        t.join(timeout=TIMEOUT)
        self.assertEqual(errors, [])
        self.assertEqual(len(hist), 5000)


class FaultRunnerMainCase(unittest.TestCase):
    def test_main_runs_on_dev_stand_in(self):
        # Covers the CLI path (banner, target setup, report) that
        # run_faults() tests skip; a lost import once broke it.
        self.assertEqual(fault_runner.main(["--only", "F16"]), 0)


class RemoteF20Case(unittest.TestCase):
    def test_f20_remote_detects_hb_stale_respawn_and_recovery_after_rm_restart(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((HOST, 0))
        sock.settimeout(0.05)
        target_port = sock.getsockname()[1]

        bridge = QnxBridge(
            target_host=HOST,
            target_port=target_port,
            bind_host=HOST,
            listen_port=0,
        )
        bridge.start()
        target = RemoteTarget(bridge)
        stop = threading.Event()
        responder_errors = []

        # Seed transitions n=1..4 from before an F19 safety_rm restart, then
        # n=1 from the restarted safety_rm (INIT -> NORMAL) at a higher t_us.
        pre_statuses = [
            "event=transition n=1 from=INIT to=NORMAL reason=NONE t_us=1000000",
            "event=transition n=2 from=NORMAL to=FAILSAFE reason=HB_STALE t_us=2000000",
            "event=transition n=3 from=FAILSAFE to=DEGRADED reason=NONE t_us=3500000",
            "event=transition n=4 from=DEGRADED to=NORMAL reason=NONE t_us=4600000",
            "event=transition n=1 from=INIT to=NORMAL reason=NONE t_us=10000000",
            "target=qnx state=NORMAL gps=95 conf=95 est=0 worker_alive=1 "
            "restarts=0 hb_age_ms=10 t_us=10100000",
        ]
        for idx, text in enumerate(pre_statuses, start=1):
            bridge._dispatch(
                ngproto.encode_variable(
                    ngproto.MSG_STATUS, idx, 10_100_000, text.encode("utf-8")
                )
            )
        bridge._dispatch(
            ngproto.encode_decision(
                1,
                10_100_000,
                ngproto.Decision(
                    state=ST_NORMAL,
                    action=ACT_PASS,
                    reason=ngproto.R_NONE,
                    loop_seq=1,
                ),
            )
        )
        target.refresh()
        self.assertEqual(target.transition_count, 5)
        self.assertEqual(target.state, ST_NORMAL)

        def responder():
            status_seq = 100
            dec_seq = 100
            loop_seq = 100
            phase = "warmup"
            cur_state = ST_NORMAL
            respawn_sent = False
            degraded_sent = False
            normal_sent = False

            def send_status(text, t_us):
                nonlocal status_seq
                status_seq += 1
                frame = ngproto.encode_variable(
                    ngproto.MSG_STATUS, status_seq, t_us, text.encode("utf-8")
                )
                sock.sendto(frame, bridge.bind_addr)

            def send_decision(state, action, reason, t_us):
                nonlocal dec_seq, loop_seq
                dec_seq += 1
                loop_seq += 1
                frame = ngproto.encode_decision(
                    dec_seq,
                    t_us,
                    ngproto.Decision(
                        state=state,
                        action=action,
                        reason=reason,
                        loop_seq=loop_seq,
                    ),
                )
                sock.sendto(frame, bridge.bind_addr)

            try:
                while not stop.is_set():
                    try:
                        data, _ = sock.recvfrom(65535)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    hdr, payload = ngproto.decode(data)
                    if hdr.msg_type == ngproto.MSG_FAULT:
                        cmd = payload.decode("utf-8", "replace").strip()
                        if cmd == "estimator_startup_hang":
                            phase = "hang"
                            cur_state = ST_FAILSAFE
                            send_status(
                                "event=transition n=2 from=NORMAL to=FAILSAFE "
                                "reason=HB_STALE t_us=20262000",
                                20_262_000,
                            )
                            send_decision(
                                ST_FAILSAFE, ACT_HOLD, ngproto.R_STATE, 20_262_000
                            )
                        elif cmd == "operator_reset":
                            cur_state = ST_NORMAL
                            send_status(
                                "target=qnx state=NORMAL gps=95 conf=95 est=0 "
                                "worker_alive=1 restarts=0 hb_age_ms=10 t_us=23000000",
                                23_000_000,
                            )
                    elif hdr.msg_type == ngproto.MSG_TELEMETRY:
                        if phase == "hang" and not respawn_sent:
                            respawn_sent = True
                            send_status(
                                "target=qnx state=FAILSAFE gps=95 conf=95 est=0 "
                                "worker_alive=1 restarts=1 hb_age_ms=20 "
                                "fault_t_us=20000000 fault_id=12 t_us=20807700",
                                20_807_700,
                            )
                    elif hdr.msg_type == ngproto.MSG_PROPOSAL:
                        if phase == "hang" and respawn_sent and not degraded_sent:
                            degraded_sent = True
                            cur_state = ST_DEGRADED
                            send_status(
                                "event=transition n=3 from=FAILSAFE to=DEGRADED "
                                "reason=NONE t_us=21732000",
                                21_732_000,
                            )
                            send_decision(
                                ST_DEGRADED,
                                ngproto.ACT_CLAMP,
                                ngproto.R_NONE,
                                21_732_000,
                            )
                        elif phase == "hang" and degraded_sent and not normal_sent:
                            normal_sent = True
                            cur_state = ST_NORMAL
                            send_status(
                                "event=transition n=4 from=DEGRADED to=NORMAL "
                                "reason=NONE t_us=22740000",
                                22_740_000,
                            )
                            send_decision(
                                ST_NORMAL, ACT_PASS, ngproto.R_NONE, 22_740_000
                            )
                        else:
                            act = (
                                ACT_PASS
                                if cur_state == ST_NORMAL
                                else (
                                    ngproto.ACT_CLAMP
                                    if cur_state == ST_DEGRADED
                                    else ACT_HOLD
                                )
                            )
                            rsn = (
                                ngproto.R_STATE
                                if cur_state == ST_FAILSAFE
                                else ngproto.R_NONE
                            )
                            send_decision(cur_state, act, rsn, 20_000_000)
            except Exception as exc:  # pragma: no cover - failure path
                responder_errors.append(exc)

        thread = threading.Thread(target=responder, daemon=True)
        thread.start()
        try:
            f20 = next(f for f in fault_runner.FAULTS if f.id == "F20")
            results = fault_runner.run_faults(bridge, target=target, faults=[f20])
        finally:
            stop.set()
            thread.join(timeout=TIMEOUT)
            bridge.stop()
            sock.close()

        self.assertEqual(responder_errors, [])
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F20")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertEqual(res["observed"]["state"], "FAILSAFE")
        self.assertEqual(res["observed"]["action"], "HOLD")
        self.assertEqual(res["observed"]["reason"], "HB_STALE")
        self.assertIn("restarts=0->1", res["observed"]["detail"])
        self.assertIn("(target-clock)", res["observed"]["detail"])
        self.assertAlmostEqual(res["first_healthy_status_ms"], 807.7, places=1)
        self.assertTrue(res["recovery"]["ok"], res["recovery"])
        self.assertEqual(res["recovery"]["path"], ["DEGRADED", "NORMAL"])


if __name__ == "__main__":
    unittest.main()
