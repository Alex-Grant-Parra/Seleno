"""Capture plans (utils/planRunner.py) with the fake camera. The motors are
never reached: the ESP32 connection is mocked away, and go-tos and park are
either mocked or refused by the real checks before anything moves."""
from __future__ import annotations

import json
import os
import time
from datetime import timedelta
from unittest import mock

from tests.helpers import ScratchConfig, wait_for

from core.camera import recorder as recorderModule
from core.camera.backends import FakeBackend
from core.camera.service import CameraService, set_camera_service
from core.hardware import tracking
from utils import clock, planRunner, uploads
from utils.config_state import save_section
from utils.esp32_state import esp32_state

FINAL = ("done", "stopped", "failed")


class PlanTestCase(ScratchConfig):
	def setUp(self) -> None:
		super().setUp()
		self.in_scratch_dir()
		self.backend = FakeBackend(width=320, height=200, fps=30)
		self.service = CameraService(backend=self.backend).start()
		set_camera_service(self.service)
		self.assertTrue(wait_for(lambda: self.service.connected))
		self.queue = uploads.UploadQueue(folder=self.dir, sender=lambda *a: None, online=lambda: False,
			autostart=False, link=lambda: "server")
		self.patch(uploads, "get_upload_queue", return_value=self.queue)
		self.patch(esp32_state, "ensure_connection", return_value=None)
		recorderModule._recorder = None
		self.runner = planRunner.PlanRunner()
		planRunner.setPlanRunner(self.runner)

	def tearDown(self) -> None:
		if self.runner.busy:
			self.runner.stop()
			wait_for(lambda: not self.runner.busy, 10)
		planRunner.setPlanRunner(None)
		recorderModule._recorder = None
		self.service.stop()
		set_camera_service(None)
		super().tearDown()

	def patch(self, target, name, **kwargs):
		patcher = mock.patch.object(target, name, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def plan(self, *steps, **fields):
		plan = {"id": "plan_test_1", "name": "Test", "owner": "42", "on_error": "skip_step", "upload": "jpeg_first",
			"park_at_end": False, "steps": list(steps),
			"end_by": (clock.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}
		plan.update(fields)
		return plan

	def run_(self, plan, timeout=20.0):
		reply = self.runner.start(plan)
		self.assertNotIn("error", reply)
		self.assertTrue(wait_for(lambda: not self.runner.busy, timeout), self.runner.statusPart())
		return self.runner.statusPart()

	def metas(self):
		return [e["meta"] for e in self.queue._load() if e["kind"] == "jpeg"]

	def fakeGoto(self):
		"""A go-to that arrives at once; returns the mock."""
		self.patch(tracking, "_tracking_active", new=False)
		self.patch(tracking, "_panel_state", new="idle")

		def arrive(*args, **kwargs):
			tracking._tracking_active, tracking._panel_state = True, "tracking"
			return {"status": "slewing"}

		return self.patch(tracking, "trackCoordinates", side_effect=arrive)


class StepTests(PlanTestCase):
	def testShootingStepsUploadWithTheirPlan(self) -> None:
		goto = self.fakeGoto()
		status = self.run_(self.plan(
			{"type": "goto", "name": "M42", "ra": 83.82, "dec": -5.39},
			{"type": "light", "count": 2, "iso": 1600, "label": "Lum"},
			{"type": "bracket", "exposures_s": [0.004, 1], "repeat": 2},
			{"type": "timelapse", "every_s": 1, "count": 2},
			{"type": "flat", "count": 1}))
		self.assertEqual((status["state"], status["frames_done"], status["id"]), ("done", 9, "plan_test_1"))
		self.assertNotIn("error", status)
		goto.assert_called_once_with("M42", 83.82, -5.39, None)
		metas = self.metas()
		self.assertEqual([(m["step"], m["frame"], m["frame_type"]) for m in metas],
			[(1, 0, "light"), (1, 1, "light"), (2, 0, "bracket"), (2, 1, "bracket"), (2, 2, "bracket"),
			 (2, 3, "bracket"), (3, 0, "timelapse"), (3, 1, "timelapse"), (4, 0, "flat")])
		self.assertEqual((metas[0]["plan"], metas[0]["iso"], metas[0]["label"]), ("plan_test_1", 1600, "Lum"))
		self.assertEqual([m["exposure_s"] for m in metas[2:4]], [1 / 250, 1.0])
		self.assertEqual(self.backend.config["shutterspeed"]["value"], "1/30")  # put back

	def testDarkAndBiasWaitOnceForTheCover(self) -> None:
		self.runner.start(self.plan({"type": "dark", "count": 1, "exposure_s": 30}, {"type": "bias", "count": 1}))
		self.assertTrue(wait_for(lambda: self.runner.state == "waiting"))
		self.assertEqual(self.runner.statusPart()["waiting"], "cover")
		self.assertEqual(self.backend.captures, 0)
		self.runner.resume()
		self.assertTrue(wait_for(lambda: not self.runner.busy, 10))
		self.assertEqual((self.runner.state, self.backend.captures), ("done", 2))
		self.assertEqual([m["frame_type"] for m in self.metas()], ["dark", "bias"])
		self.assertEqual(self.metas()[1]["exposure_s"], 1 / 250)

	def testAutomaticFlats(self) -> None:
		from utils import flats

		self.patch(flats, "peak_level", return_value=0.5)
		status = self.run_(self.plan({"type": "flat", "count": 2, "exposure_s": "auto"}))
		self.assertEqual((status["state"], status["frames_done"]), ("done", 2))

	def testSnapshotsAndVideo(self) -> None:
		status = self.run_(self.plan({"type": "snapshot", "count": 2}, {"type": "video", "duration_s": 1}))
		self.assertEqual((status["state"], status["frames_done"]), ("done", 3), status)
		self.assertEqual([m["frame_type"] for m in self.metas()], ["snapshot", "snapshot"])
		video = [e for e in self.queue._load() if e["kind"] == "video"]
		self.assertEqual((video[0]["meta"]["step"], video[0]["meta"]["plan"], video[0]["owner"]),
			(1, "plan_test_1", "42"))
		self.assertEqual(self.service.preview_holders(), [])

	def testLightsDitherAndCentre(self) -> None:
		from utils import plate_solve

		self.fakeGoto()
		centre = self.patch(plate_solve, "centre_target", return_value={"centred": True})
		dither = self.patch(tracking, "dither", return_value=True)
		self.patch(tracking, "is_sidereal_tracking", return_value=True)
		self.run_(self.plan({"type": "goto", "ra": 10, "dec": 10, "centre": True},
			{"type": "light", "count": 4, "dither_every": 2, "dither_arcmin": 3, "dither_settle_s": 0}))
		centre.assert_called_once()
		dither.assert_called_once_with(3.0)  # not after the last frame

	def testUploadChoices(self) -> None:
		save_section("upload", {"raw": "on_request"})
		for choice, states in (("none", []), ("jpeg_first", ["waiting", "held"]), ("all", ["waiting", "waiting"])):
			self.queue._entries = []
			self.run_(self.plan({"type": "light", "count": 1}, upload=choice))
			self.assertEqual([e["state"] for e in self.queue._load()], states, choice)

	def testWaits(self) -> None:
		until = (clock.now() + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
		status = self.run_(self.plan({"type": "wait", "seconds": 0.3}, {"type": "wait", "until": until},
			{"type": "wait", "until_alt_deg": 10}, {"type": "goto", "ra": 0, "dec": 89}, on_error="stop",
			end_by=(clock.now() + timedelta(seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ")))
		# The pole is always above 10 degrees from Bristol, so every wait ends
		self.assertEqual(status["step"], 3, status)


class SafetyTests(PlanTestCase):
	def testTheRealChecksRefuseAGoto(self) -> None:
		"""Below the horizon and in a dead zone: trackCoordinates' own checks."""
		below = {"type": "goto", "ra": 0, "dec": -80}
		status = self.run_(self.plan(below, {"type": "light", "count": 1}))
		self.assertEqual((status["state"], status["frames_done"]), ("failed", 0))
		self.assertIn("horizon", " ".join(status["messages"]))
		from utils import dead_zones

		dead_zones.save(dead_zones.parse_zones([{"name": "all", "az": [0, 359.9], "alt": [0, 90]}]))
		status = self.run_(self.plan({"type": "goto", "ra": 0, "dec": 89}, on_error="stop"))
		self.assertEqual(status["state"], "failed")
		self.assertIn("can't point there", status["reason"])

	def testTheSunIsRefused(self) -> None:
		from utils.sky_view import sun_radec

		ra, dec = sun_radec(clock.now())
		status = self.run_(self.plan({"type": "goto", "ra": ra, "dec": dec}, on_error="stop"))
		self.assertEqual(status["state"], "failed")
		self.assertIn("Sun", status["reason"])

	def testLightsStopWhenTrackingHas(self) -> None:
		self.fakeGoto()

		def halt(*args, **kwargs):
			tracking._tracking_active = False
			return {"centred": True}

		from utils import plate_solve

		self.patch(plate_solve, "centre_target", side_effect=halt)
		status = self.run_(self.plan({"type": "goto", "ra": 1, "dec": 1, "centre": True},
			{"type": "light", "count": 3}))
		self.assertEqual(status["frames_done"], 0)

	def testEmergencyStopEndsThePlanWithoutParking(self) -> None:
		from utils import esp32_events

		park = self.patch(tracking, "park", return_value={})
		self.runner.start(self.plan({"type": "wait", "seconds": 30}, park_at_end=True))
		self.patch(esp32_events, "_estop_active", new=True)
		self.assertTrue(wait_for(lambda: not self.runner.busy))
		self.assertEqual((self.runner.state, self.runner.reason), ("failed", "Emergency stop"))
		park.assert_not_called()


class ControlTests(PlanTestCase):
	def testStartRepliesAtOnceAndOnlyOnePlanRuns(self) -> None:
		reply = self.runner.start(self.plan({"type": "wait", "seconds": 30}))
		self.assertEqual((reply["state"] in ("running", "waiting"), reply["frames_done"]), (True, 0))
		self.assertIn("error", self.runner.start(self.plan({"type": "wait", "seconds": 1})))

	def testBadPlansAreRefused(self) -> None:
		for plan in (None, self.plan(), self.plan({"type": "dance"}), self.plan({"type": "bias", "count": 1}, owner=""),
				self.plan({"type": "bias", "count": 1}, end_by="2000-01-01T00:00:00Z")):
			self.assertIn("error", self.runner.start(plan), plan)
		self.assertIn("error", self.runner.getStatus())
		self.assertIn("error", self.runner.stop())

	def testPauseResumeSkipStop(self) -> None:
		self.runner.start(self.plan({"type": "light", "count": 50, "interval_s": 0.2}, {"type": "wait", "seconds": 30},
			{"type": "light", "count": 1}, park_at_end=True))
		park = self.patch(tracking, "park", return_value={})
		self.assertTrue(wait_for(lambda: self.runner.framesDone >= 1))
		self.assertEqual(self.runner.pause()["state"], "paused")
		time.sleep(0.5)
		held = self.runner.framesDone
		time.sleep(0.6)
		self.assertEqual(self.runner.framesDone, held)
		self.assertEqual(self.runner.resume()["state"], "running")
		self.assertTrue(wait_for(lambda: self.runner.framesDone > held))
		self.runner.skip()
		self.assertTrue(wait_for(lambda: self.runner.stepIndex == 1))
		self.assertEqual(self.runner.stop()["state"], "stopped")
		self.assertTrue(wait_for(lambda: not self.runner.busy))
		self.assertEqual(self.runner.state, "stopped")
		self.assertEqual(self.runner.stop()["state"], "stopped")  # again: its status, no error
		park.assert_not_called()

	def testStopAndSkipHaltASlew(self) -> None:
		self.patch(tracking, "_tracking_active", new=False)
		self.patch(tracking, "_panel_state", new="idle")

		def slew(*args, **kwargs):
			tracking._tracking_active, tracking._panel_state = True, "slewing"
			return {"status": "slewing"}

		def halt(*args, **kwargs):
			tracking._tracking_active = False

		self.patch(tracking, "trackCoordinates", side_effect=slew)
		stopTracking = self.patch(tracking, "stop_tracking", side_effect=halt)
		self.runner.start(self.plan({"type": "goto", "ra": 1, "dec": 1}, {"type": "wait", "seconds": 30}))
		self.assertTrue(wait_for(lambda: tracking._tracking_active))
		self.runner.skip()
		self.assertTrue(wait_for(lambda: self.runner.stepIndex == 1))
		stopTracking.assert_called()

	def testOnError(self) -> None:
		self.patch(tracking, "track_object", return_value={"error": "Don't know Vulcan"})
		bad, good = {"type": "goto", "target": "Vulcan"}, {"type": "flat", "count": 1}
		status = self.run_(self.plan(bad, good))
		self.assertEqual((status["state"], status["frames_done"]), ("done", 1))
		status = self.run_(self.plan(bad, good, on_error="stop"))
		self.assertEqual((status["state"], status["frames_done"]), ("failed", 0))
		self.assertEqual(self.run_(self.plan(bad))["state"], "failed")  # nothing worked

	def testARefusedGotoSkipsItsFrames(self) -> None:
		goto = self.fakeGoto()
		arrive = goto.side_effect
		goto.side_effect = lambda name, *args: {"error": "Below the horizon"} if name == "Low" else arrive()
		low, high = ({"type": "goto", "name": name, "ra": 1, "dec": 1} for name in ("Low", "High"))
		frames = [{"type": "light", "count": 1}, {"type": "bracket", "exposures_s": [1]},
			{"type": "timelapse", "every_s": 1, "count": 1}, {"type": "snapshot", "count": 1},
			{"type": "video", "duration_s": 1}]
		status = self.run_(self.plan(low, *frames, {"type": "flat", "count": 1}, high, {"type": "light", "count": 1}))
		self.assertEqual((status["state"], status["frames_done"]), ("done", 2), status)
		self.assertEqual([(m["step"], m["frame_type"]) for m in self.metas()], [(6, "flat"), (8, "light")])
		self.assertIn("Step 6 (video) skipped", " ".join(status["messages"]))

	def testParkAtEndAndEndBy(self) -> None:
		park = self.patch(tracking, "park", return_value={"status": "Parked"})
		self.run_(self.plan({"type": "light", "count": 1}, park_at_end=True))
		park.assert_called_once()
		soon = (clock.now() + timedelta(seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
		status = self.run_(self.plan({"type": "light", "count": 1, "exposure_s": 600}, end_by=soon, park_at_end=True))
		self.assertEqual((status["state"], status["frames_done"], status["reason"]), ("stopped", 0, "Reached end_by"))
		self.assertEqual(park.call_count, 2)
		status = self.run_(self.plan({"type": "wait", "seconds": 60},
			end_by=(clock.now() + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")))
		self.assertEqual(status["state"], "stopped")

	def testCommandsAreRegistered(self) -> None:
		from core.networking.websocket import lane_for
		from utils import client_status, handlers

		for name in ("startCapturePlan", "getCapturePlanStatus", "pauseCapturePlan", "resumeCapturePlan",
				"skipCaptureStep", "stopCapturePlan"):
			self.assertIn(name, handlers.function_map)
		self.assertEqual(lane_for("stopCapturePlan"), "priority")
		self.assertEqual(lane_for("getCapturePlanStatus"), "query")
		self.assertIsNone(client_status.collect()["plan"])
		self.run_(self.plan({"type": "light", "count": 1}))
		self.assertEqual(client_status.collect()["plan"]["frames_done"], 1)


class RestartTests(PlanTestCase):
	def testARestartReportsTheInterruptedPlan(self) -> None:
		self.runner.start(self.plan({"type": "light", "count": 1}, {"type": "wait", "seconds": 30}))
		self.assertTrue(wait_for(lambda: self.runner.state == "waiting"))
		self.runner.close()  # as shutdown does
		self.assertTrue(wait_for(lambda: not self.runner.busy))
		with open(self.runner.path) as f:
			self.assertEqual(json.load(f)["state"], "waiting")
		again = planRunner.PlanRunner()
		status = again.getStatus("plan_test_1")
		self.assertEqual((status["state"], status["interrupted"], status["frames_done"], status["step"]),
			("failed", True, 1, 1))
		self.assertNotIn("error", status)
		self.assertFalse(again.busy)
		self.assertEqual(planRunner.PlanRunner().getStatus()["reason"], status["reason"])  # and stays so
		self.assertTrue(os.path.exists(again.path))
