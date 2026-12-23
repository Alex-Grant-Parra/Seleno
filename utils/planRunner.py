"""Capture plans from the server: a list of steps run in order, in the
background (startCapturePlan and friends in utils/handlers.py). The plan's
shape is the server's (app/capture_plans.py, PLAN_SCHEMA).

The steps use what's already there: go-tos, centring and park
(core/hardware/tracking.py, utils/plate_solve.py, so the Sun guard, horizon
and dead zones apply as for any go-to), photos (utils/photos.py), flats
(utils/flats.py), recordings (core/camera/recorder.py) and the upload queue.

* States: running, paused, waiting (for a time, an altitude or the scope
  cover), then done, stopped or failed. A status never has an "error" key:
  the server reads that as a refused command.
* A go-to that doesn't get there (refused, skipped, halted): the light,
  bracket, timelapse, snapshot and video steps after it are skipped, up to
  the next go-to that arrives. Darks, bias, flats and waits still run.
* end_by: no frame is started that would run past it.
* Progress is saved to photos/capture_plan.json. A client that restarts
  during a plan reports it as failed with interrupted: true, and doesn't
  carry on by itself.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from utils import clock, photos
from utils.log import get_logger

log = get_logger("plan")

STATE_NAME = "capture_plan.json"
HOLDER = "capturePlan"
STEP_TYPES = ("light", "bracket", "timelapse", "snapshot", "video", "dark", "flat", "bias", "goto", "wait")
# Steps that are only worth taking when the go-to before them arrived
TARGET_STEPS = ("light", "bracket", "timelapse", "snapshot", "video")
# Step field -> camera setting (core/camera/backends.SETTING_ALIASES)
CAMERA_FIELDS = (("image_format", "imageformat"), ("iso", "iso"), ("aperture", "aperture"),
	("white_balance", "whitebalance"), ("exposure_compensation", "exposurecompensation"))
MAX_FRAMES = 2000
MAX_MESSAGES = 5
SLEW_TIMEOUT_S = 600.0
FRAME_WAIT_S = 10.0
PUSH_EVERY_S = 5.0
TICK_S = 0.2


class StepFailed(RuntimeError):
	pass


class StepSkipped(Exception):
	pass


class PlanEnded(Exception):
	def __init__(self, state: str, reason: str = "", park: bool = True) -> None:
		super().__init__(reason)
		self.state, self.reason, self.park = state, reason, park


class ClientClosing(Exception):
	pass


def parseUtc(text: Any) -> Optional[datetime]:
	try:
		value = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
	except ValueError:
		return None
	return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def estopActive() -> bool:
	from utils.esp32_events import estop_active

	return estop_active()


def pushStatus() -> None:
	from core.networking.websocket import pushStatus as push

	push()


def stepSeconds(step: Dict[str, Any]) -> float:
	"""A rough time for a step, for time_left_s."""
	from core.camera.backends import parse_shutter

	kind = step.get("type")
	exposure = float(step.get("exposure_s") if isinstance(step.get("exposure_s"), (int, float))
		else parse_shutter(step.get("shutter")) or 1.0)
	count = int(step.get("count") or 0)
	if kind in ("light", "dark", "flat"):
		return count * (exposure + float(step.get("interval_s") or 0) + 3.0)
	if kind == "bias":
		return count * 3.0
	if kind == "bracket":
		return int(step.get("repeat") or 1) * sum(float(e) + 3.0 for e in step.get("exposures_s") or [])
	if kind == "timelapse":
		return float(step.get("duration_s") or count * float(step.get("every_s") or 1))
	if kind == "snapshot":
		return count * (float(step.get("interval_s") or 0) + 0.5)
	if kind == "video":
		return float(step.get("duration_s") or 0) + 3.0
	if kind == "goto":
		return 105.0 if step.get("centre") else 45.0
	return float(step.get("seconds") or 0)


def frameCount(step: Dict[str, Any]) -> Optional[int]:
	kind = step.get("type")
	if kind == "bracket":
		return int(step.get("repeat") or 1) * len(step.get("exposures_s") or [])
	if kind == "video":
		return 1
	return int(step["count"]) if step.get("count") else None


class PlanRunner:
	def __init__(self) -> None:
		self._lock = threading.RLock()
		self._wake = threading.Event()
		self._thread: Optional[threading.Thread] = None
		self._closing = False
		self._pushedAt = 0.0
		self.plan: Optional[Dict[str, Any]] = None
		self._reset()
		self._load()

	def _reset(self) -> None:
		self.finalState: Optional[str] = None
		self.stepIndex = 0
		self.frame: Optional[int] = None
		self.framesDone = 0
		self.waiting: Optional[str] = None
		self.reason = ""
		self.interrupted = False
		self.messages: List[str] = []
		self._paused = False
		self._stopRequested = False
		self._skipRequested = False
		self._coverFitted = False
		self._covered = False
		self._phase = ""  # "slewing", "centring" or "parking"
		self._wantsTracking = False
		self._targetMissed = False
		self._endBy: Optional[datetime] = None

	# --- saved progress ----------------------------------------------------------------

	@property
	def path(self) -> str:
		return os.path.join(photos.base_dir(), STATE_NAME)

	def _save(self) -> None:
		from utils.config_state import _save_json

		with self._lock:
			if self.plan is None or self._closing:
				return
			saved = {"plan": self.plan, "state": self.state, "step": self.stepIndex, "frame": self.frame,
				"framesDone": self.framesDone, "reason": self.reason, "interrupted": self.interrupted,
				"messages": self.messages}
			try:
				_save_json(os.path.abspath(self.path), saved)
			except OSError as exc:
				log.warning("Couldn't save the plan's progress: %s", exc)

	def _load(self) -> None:
		try:
			with open(self.path) as f:
				saved = json.load(f)
			plan = saved["plan"]
			if not isinstance(plan, dict) or not plan.get("id"):
				return
		except (OSError, ValueError, KeyError, TypeError):
			return
		self.plan = plan
		self.stepIndex = int(saved.get("step") or 0)
		self.frame = saved.get("frame")
		self.framesDone = int(saved.get("framesDone") or 0)
		self.reason = str(saved.get("reason") or "")
		self.interrupted = bool(saved.get("interrupted"))
		self.messages = list(saved.get("messages") or [])
		self.finalState = saved.get("state")
		if self.finalState not in ("done", "stopped", "failed"):
			self.finalState, self.interrupted = "failed", True
			self.reason = (f"Interrupted: the client restarted during step {self.stepIndex + 1}, "
				f"after {self.framesDone} frames")
			log.warning("Capture plan %s: %s", plan["id"], self.reason)
			self._note(self.reason)
			self._save()

	# --- status ------------------------------------------------------------------------

	@property
	def state(self) -> str:
		if self.finalState:
			return self.finalState
		if self._paused:
			return "paused"
		return "waiting" if self.waiting else "running"

	@property
	def busy(self) -> bool:
		return self._thread is not None and self._thread.is_alive()

	@property
	def active(self) -> bool:
		return self.busy and self.finalState is None

	def statusPart(self) -> Optional[Dict[str, Any]]:
		"""The plan part of the status message; None before any plan."""
		with self._lock:
			if self.plan is None:
				return None
			steps = self.plan["steps"]
			out: Dict[str, Any] = {"id": self.plan["id"], "name": self.plan.get("name"), "state": self.state,
				"step": self.stepIndex, "steps": len(steps), "frames_done": self.framesDone,
				"end_by": self.plan.get("end_by"), "messages": list(self.messages)}
			if self.frame is not None:
				out["frame"] = self.frame
			if self.waiting and not self.finalState:
				out["waiting"] = self.waiting
			if self.reason:
				out["reason"] = self.reason
			if self.interrupted:
				out["interrupted"] = True
			if not self.finalState and self.stepIndex < len(steps):
				current = steps[self.stepIndex]
				total, done = frameCount(current), self.frame or 0
				share = max(0.0, 1.0 - done / total) if total else 1.0
				out["time_left_s"] = round(stepSeconds(current) * share
					+ sum(stepSeconds(s) for s in steps[self.stepIndex + 1:]))
			return out

	def _note(self, text: str) -> None:
		with self._lock:
			self.messages = (self.messages + [str(text)[:160]])[-MAX_MESSAGES:]

	def _changed(self, force: bool = True) -> None:
		self._save()
		if force or time.monotonic() - self._pushedAt >= PUSH_EVERY_S:
			self._pushedAt = time.monotonic()
			try:
				pushStatus()
			except Exception as exc:
				log.debug("Status push: %s", exc)

	# --- commands (all reply at once) --------------------------------------------------

	def getStatus(self, planId: Optional[str] = None) -> Dict[str, Any]:
		part = self.statusPart()
		if part is None or (planId and planId != part["id"]):
			return {"error": "No such capture plan on the telescope"}
		return part

	def _check(self, plan: Any) -> Optional[str]:
		if not isinstance(plan, dict) or not isinstance(plan.get("id"), str) or not plan["id"]:
			return "The plan has no id"
		steps = plan.get("steps")
		if not isinstance(steps, list) or not steps:
			return "The plan has no steps"
		for n, step in enumerate(steps, 1):
			if not isinstance(step, dict) or step.get("type") not in STEP_TYPES:
				return f"Step {n} has an unknown type"
		if plan.get("upload", "jpeg_first") != "none" and not str(plan.get("owner") or "").isdigit():
			return "The plan has no account to upload under"
		endBy = parseUtc(plan.get("end_by"))
		if plan.get("end_by") and endBy is None:
			return "Bad end_by"
		if endBy and endBy <= clock.now():
			return "The plan's end_by has passed (check the telescope's clock)"
		if estopActive():
			return "Emergency stop active"
		from core.camera.recorder import get_recorder
		from utils.panel_ui import get_panel_ui

		if get_panel_ui().photo_run.running:
			return "A photo sequence is running"
		if get_recorder().running:
			return "The camera is recording"
		return None

	def start(self, plan: Any) -> Dict[str, Any]:
		with self._lock:
			if self.busy:
				return {"error": "A plan is already running" if self.finalState is None
					else "The last plan is still finishing"}
			problem = self._check(plan)
			if problem:
				return {"error": problem}
			self._reset()
			self._closing = False
			self.plan = plan
			self._endBy = parseUtc(plan.get("end_by")) or clock.now() + timedelta(hours=12)
			self._thread = threading.Thread(target=self._run, name="capturePlan", daemon=True)
			self._save()
			self._thread.start()
		log.info("Capture plan %s started: %d step(s)", plan["id"], len(plan["steps"]))
		return self.statusPart()

	def pause(self) -> Dict[str, Any]:
		if not self.active:
			return {"error": "No plan is running"}
		self._paused = True
		self._wake.set()
		self._changed()
		return self.statusPart()

	def resume(self) -> Dict[str, Any]:
		if not self.active:
			return {"error": "No plan is running"}
		with self._lock:
			if self._paused:
				self._paused = False
			elif self.waiting == "cover":
				self._coverFitted = True
				self.waiting = None
		self._wake.set()
		self._changed()
		return self.statusPart()

	def skip(self) -> Dict[str, Any]:
		if not self.active:
			return {"error": "No plan is running"}
		self._skipRequested = True
		self._haltSlew()
		self._wake.set()
		return self.statusPart()

	def stop(self) -> Dict[str, Any]:
		"""A finished plan replies with its status, so the server can catch up."""
		with self._lock:
			if self.plan is None:
				return {"error": "No plan is running"}
			if not self.active:
				return self.statusPart()
			# Past end_by this is the server's backup stop: park_at_end still applies
			if clock.now() < self._endBy:
				self._stopRequested = True
				self.finalState = "stopped"
				self.reason = "Stopped"
		self._haltSlew()
		self._wake.set()
		self._changed()
		return self.statusPart()

	def close(self) -> None:
		"""The client is shutting down: leave the saved progress as it is, so
		the next start reports the plan as interrupted."""
		with self._lock:
			self._closing = True
		self._wake.set()

	def _haltSlew(self) -> None:
		# Not while parking: a park whose motors are stopped would count as parked
		if self._phase in ("slewing", "centring"):
			from core.hardware import tracking

			threading.Thread(target=tracking.stop_tracking, name="planHalt", daemon=True).start()

	# --- waiting -------------------------------------------------------------------------

	def _checkStop(self) -> None:
		if self._closing:
			raise ClientClosing()
		if self._stopRequested:
			raise PlanEnded("stopped", "Stopped", park=False)
		if estopActive():
			raise PlanEnded("failed", "Emergency stop", park=False)
		if clock.now() >= self._endBy:
			raise PlanEnded("stopped", "Reached end_by")

	def _checkPoint(self, pausable: bool = True) -> None:
		"""Act on stop, skip and end_by; hold here while paused."""
		while True:
			self._checkStop()
			if self._skipRequested:
				raise StepSkipped()
			if not (pausable and self._paused):
				return
			self._wake.wait(TICK_S)
			self._wake.clear()

	def _sleep(self, seconds: float, pausable: bool = True) -> None:
		"""Time spent paused doesn't count."""
		remaining = float(seconds)
		while True:
			self._checkPoint(pausable)
			if remaining <= 0:
				return
			before = time.monotonic()
			self._wake.wait(min(TICK_S, remaining))
			self._wake.clear()
			remaining -= time.monotonic() - before

	# --- the thread ----------------------------------------------------------------------

	def _run(self) -> None:
		plan = self.plan
		outcome, reason, park = "failed", "", True
		done = failed = 0
		try:
			for index, step in enumerate(plan["steps"]):
				with self._lock:
					self.stepIndex, self.frame, self.waiting = index, None, None
				if step["type"] not in ("dark", "bias", "wait"):
					self._covered = False
				self._changed()
				label = f"Step {index + 1} ({step['type']})"
				try:
					self._checkPoint()
					if self._targetMissed and step["type"] in TARGET_STEPS:
						self._note(f"{label} skipped: the go-to before it didn't get there")
						continue
					getattr(self, f"_{step['type']}Step")(step)
					done += 1
				except StepSkipped:
					done += 1
					self._note(f"{label} skipped")
				except (PlanEnded, ClientClosing):
					raise
				except Exception as exc:
					self._checkStop()  # a failure caused by stopping isn't the step's
					failed += 1
					log.warning("Capture plan %s: %s failed: %s", plan["id"], label, exc)
					self._note(f"{label} failed: {exc}")
					if plan.get("on_error") == "stop":
						raise PlanEnded("failed", f"{label} failed: {exc}")
				finally:
					self._skipRequested = False
					self.waiting = None
			outcome = "failed" if failed and not done else "done"
			reason = f"{failed} step(s) failed" if failed else ""
		except PlanEnded as end:
			outcome, reason, park = end.state, end.reason, end.park
		except ClientClosing:
			return
		except Exception as exc:
			log.exception("Capture plan %s failed: %s", plan["id"], exc)
			reason = str(exc)[:160]
		if park and plan.get("park_at_end") and not self._stopRequested and not self._closing:
			self._park()
		with self._lock:
			self.waiting = None
			if self.finalState is None:
				self.finalState, self.reason = outcome, reason[:160]
				if reason:
					self._note(reason)
		log.info("Capture plan %s: %s, %d frames", plan["id"], self.state, self.framesDone)
		self._changed()

	def _park(self) -> None:
		from core.hardware import tracking

		self._phase = "parking"
		try:
			if estopActive():
				return
			result = tracking.park()
			if result.get("error"):
				self._note(f"Park failed: {result['error']}")
		except Exception as exc:
			log.warning("Park failed: %s", exc)
			self._note(f"Park failed: {exc}")
		finally:
			self._phase = ""

	# --- go to and wait --------------------------------------------------------------------

	def _gotoStep(self, step: Dict[str, Any]) -> None:
		from core.hardware import tracking

		name = str(step.get("name") or step.get("target") or "Target")
		self._phase = "slewing"
		self._targetMissed = True  # until it arrives
		try:
			if "ra" in step:
				result = tracking.trackCoordinates(name, step["ra"], step["dec"], None)
			else:
				result = tracking.track_object(str(step.get("target")))
			if result.get("error"):
				raise StepFailed(result["error"])
			self._waitForSlew()
			# Arrived: from here the frames that follow need tracking
			self._targetMissed, self._wantsTracking = False, True
			if step.get("centre"):
				from utils import plate_solve

				self._phase = "centring"
				outcome = plate_solve.centre_target()
				self._checkPoint(pausable=False)
				if not outcome.get("centred"):
					self._note(f"{name} is {outcome.get('error_arcmin')} arcmin off centre")
				self._waitForSlew()
		except (StepSkipped, PlanEnded):
			# The command that asked has halted the slew; this covers end_by,
			# e-stop and a stop that came before the motors started
			if self._phase == "slewing" or self._phase == "centring":
				tracking.stop_tracking()
			raise
		finally:
			self._phase = ""

	def _waitForSlew(self) -> None:
		from core.hardware import tracking

		deadline = time.monotonic() + SLEW_TIMEOUT_S
		while True:
			self._checkPoint(pausable=False)
			if not tracking._tracking_active:
				raise StepFailed("Tracking stopped during the slew")
			if tracking._panel_state == "tracking":
				return
			if time.monotonic() > deadline:
				tracking.stop_tracking()
				raise StepFailed("The slew didn't finish")
			self._wake.wait(TICK_S)
			self._wake.clear()

	def _checkTracking(self) -> None:
		# After a go-to, frames are only worth taking while it's still tracked
		if not self._wantsTracking:
			return
		from core.hardware import tracking

		deadline = time.monotonic() + SLEW_TIMEOUT_S
		while tracking._tracking_active and tracking._panel_state != "tracking" and time.monotonic() < deadline:
			self._sleep(TICK_S, pausable=False)  # a correction is under way
		if not tracking._tracking_active:
			raise StepFailed("Tracking has stopped")

	def _targetAltitude(self) -> Callable[[], float]:
		"""For a wait on altitude: the next go-to's target, else the one
		before, else what's being tracked."""
		from core.hardware import tracking
		from utils import ephemeris, horizon
		from utils.sky_view import lst_degrees

		steps = self.plan["steps"]
		gotos = [s for s in steps[self.stepIndex + 1:] if s["type"] == "goto"]
		gotos = gotos or [s for s in reversed(steps[:self.stepIndex]) if s["type"] == "goto"]
		site = tracking._site()
		if site is None:
			raise StepFailed("No site set")
		goto = gotos[0] if gotos else (tracking._target_object if tracking._tracking_active else None)
		if not goto:
			raise StepFailed("There's no target to wait for")
		body = ephemeris.find(str(goto.get("target") or goto.get("body") or goto.get("name") or ""))
		fixed = (goto["ra"], goto["dec"]) if "ra" in goto else None
		if fixed is None and not body:
			star = tracking.find_star(str(goto.get("target")))
			if star is None:
				raise StepFailed(f"Don't know {goto.get('target')}")
			fixed = (star[1], star[2])

		def altitude() -> float:
			now = clock.now()
			ra, dec = ephemeris.position(body, now, site if body == "Moon" else None) if body else fixed
			return horizon.check(float(ra), float(dec), site[0], lst_degrees(now, site[1]))[0]

		return altitude

	def _waitStep(self, step: Dict[str, Any]) -> None:
		if "seconds" in step:
			self.waiting = "time"
			self._changed()
			self._sleep(float(step["seconds"]))
			return
		if "until" in step:
			until = parseUtc(step["until"])
			if until is None:
				raise StepFailed("Bad until time")
			self.waiting = "time"
			ready = lambda: clock.now() >= until
		else:
			altitude, wanted = self._targetAltitude(), float(step["until_alt_deg"])
			self.waiting = "altitude"
			ready = lambda: altitude() >= wanted
		self._changed()
		while not ready():
			self._sleep(1.0)

	def _waitForCover(self) -> None:
		if self._covered:
			return
		self._coverFitted = False
		self.waiting = "cover"
		self._note("Fit the scope cover, then press Cover fitted")
		self._changed()
		while not self._coverFitted:
			self._checkPoint()
			self._wake.wait(TICK_S)
			self._wake.clear()
		self.waiting = None
		self._covered = True
		self._changed()

	# --- the camera ------------------------------------------------------------------------

	def _camera(self):
		from core.camera.service import get_camera_service

		service = get_camera_service()
		if not service.is_available():
			raise StepFailed("Camera not connected")
		return service

	def _applySettings(self, step: Dict[str, Any]) -> None:
		service = self._camera()
		for field, setting in CAMERA_FIELDS:
			if field in step:
				service.set_setting(setting, str(step[field]))
		if "shutter" in step and "exposure_s" not in step:
			service.set_setting("shutterspeed", str(step["shutter"]))

	def _shutter(self):
		from utils.flats import FlatsError, Shutter

		try:
			return Shutter(self._camera())
		except FlatsError:
			return None

	def _setExposure(self, shutter, seconds: float) -> Optional[float]:
		"""Set the camera for an exposure: its own shutter speed when one is
		close, else bulb. Returns the bulb seconds, or None."""
		if shutter is None:
			return seconds
		nearest, choice = min(shutter.speeds, key=lambda sc: abs(math.log(sc[0] / seconds)))
		if seconds >= 1.0 and abs(math.log(nearest / seconds)) > math.log(1.2):
			return seconds
		self._camera().set_setting("shutterspeed", choice)
		return None

	def _exposureNow(self, bulb: Optional[float]) -> float:
		from core.camera.backends import parse_shutter

		if bulb:
			return bulb
		return parse_shutter(self._camera().get_setting("shutterspeed", max_age_s=60).get("value")) or 0.0

	def _checkTime(self, seconds: float) -> None:
		if clock.now() + timedelta(seconds=seconds) > self._endBy:
			raise PlanEnded("stopped", "Reached end_by")

	def _meta(self, step: Dict[str, Any], frameType: str) -> Dict[str, Any]:
		extra = {"frame_type": frameType, "plan": self.plan["id"], "step": self.stepIndex, "frame": self.frame}
		if step.get("label"):
			extra["label"] = step["label"]
		return extra

	def _upload(self, paths: List[str], meta: Dict[str, Any]) -> None:
		upload = self.plan.get("upload", "jpeg_first")
		if upload == "none":
			return
		from utils.uploads import get_upload_queue

		problems = get_upload_queue().add_many(paths, str(self.plan["owner"]), meta, sendHeld=upload == "all")
		for problem in sorted({p for p in problems if p}):
			if problem not in " ".join(self.messages):
				self._note(problem)

	def _folder(self) -> str:
		safe = "".join(c for c in self.plan["id"] if c.isalnum() or c in "-_")[:64] or "plan"
		return os.path.join(photos.base_dir(), "plans", safe)

	def _baseName(self) -> str:
		return (f"{self.plan.get('owner') or 'plan'}_s{self.stepIndex + 1}_f{self.frame + 1}_"
			f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}")

	def _saved(self, folder: str, paths: List[str], info: Dict[str, Any]) -> None:
		"""Record, queue and count one frame."""
		info["pair"] = photos.pair_id(paths)
		photos.record(folder, [os.path.basename(p) for p in paths], info)
		self._upload(paths, info)
		with self._lock:
			self.framesDone += 1
		self._changed(force=False)

	def _shoot(self, step: Dict[str, Any], frameType: str, bulb: Optional[float]) -> List[str]:
		self._checkTime(self._exposureNow(bulb))
		info = photos.frame_meta(frameType, bulb)
		info.update(self._meta(step, frameType))
		folder = self._folder()
		paths = photos.capture_to(folder, self._baseName(), bulb)
		self._saved(folder, paths, info)
		return paths

	def _series(self, step: Dict[str, Any], frameType: str, exposures: List[Optional[float]],
			interval: float = 0.0, ditherEvery: int = 0) -> None:
		"""One frame per exposure (None: the camera's own setting)."""
		self._applySettings(step)
		shutter = self._shutter()
		try:
			if frameType == "bias" and "shutter" not in step and "exposure_s" not in step and shutter:
				self._camera().set_setting("shutterspeed", shutter.speeds[0][1])  # the fastest
			for n, seconds in enumerate(exposures):
				self._checkPoint()
				if frameType in ("light", "bracket"):
					self._checkTracking()
				self.frame = n
				bulb = self._setExposure(shutter, float(seconds)) if seconds else None
				self._shoot(step, frameType, bulb)
				if n + 1 < len(exposures):
					if ditherEvery and (n + 1) % ditherEvery == 0:
						self._dither(step)
					self._sleep(interval)
		finally:
			if shutter:
				shutter.restore()

	def _dither(self, step: Dict[str, Any]) -> None:
		from core.hardware import tracking

		arcmin = float(step.get("dither_arcmin", 2.0))
		if arcmin <= 0 or not tracking.is_sidereal_tracking():
			return
		try:
			tracking.dither(arcmin)
		except Exception as exc:
			log.warning("Dither failed: %s", exc)
			return
		self._sleep(float(step.get("dither_settle_s", 5.0)))

	def _lightStep(self, step: Dict[str, Any]) -> None:
		self._series(step, "light", [step.get("exposure_s")] * int(step["count"]),
			float(step.get("interval_s") or 0), int(step.get("dither_every") or 0))

	def _bracketStep(self, step: Dict[str, Any]) -> None:
		self._series(step, "bracket", list(step["exposures_s"]) * int(step.get("repeat") or 1))

	def _darkStep(self, step: Dict[str, Any]) -> None:
		self._waitForCover()
		self._series(step, "dark", [step.get("exposure_s")] * int(step["count"]))

	def _biasStep(self, step: Dict[str, Any]) -> None:
		self._waitForCover()
		self._series(step, "bias", [step.get("exposure_s")] * int(step["count"]))

	def _flatStep(self, step: Dict[str, Any]) -> None:
		if str(step.get("exposure_s")).lower() != "auto":
			self._series(step, "flat", [step.get("exposure_s")] * int(step["count"]))
			return
		from utils.flats import AutoFlats

		self._applySettings(step)
		flats = AutoFlats(lambda bulb: self._shoot(step, "flat", bulb), service=self._camera())
		try:
			for n in range(int(step["count"])):
				self._checkPoint()
				self.frame = n
				flats.next_frame()
		finally:
			flats.finish()

	def _timelapseStep(self, step: Dict[str, Any]) -> None:
		every = float(step["every_s"])
		duration, count = step.get("duration_s"), step.get("count")
		if not duration and not count:
			raise StepFailed("A timelapse needs duration_s or count")
		self._applySettings(step)
		shutter = self._shutter()
		try:
			seconds = step.get("exposure_s")
			bulb = self._setExposure(shutter, float(seconds)) if seconds else None
			elapsed, n = 0.0, 0  # elapsed leaves pauses out
			while n < MAX_FRAMES and (elapsed < float(duration) if duration else n < int(count)):
				self._checkPoint()
				self.frame = n
				started = time.monotonic()
				self._shoot(step, "timelapse", bulb)
				n += 1
				spent = time.monotonic() - started
				rest = max(0.0, every - spent)
				elapsed += spent + rest
				if (elapsed < float(duration) if duration else n < int(count)):
					self._sleep(rest)
		finally:
			if shutter:
				shutter.restore()

	def _snapshotStep(self, step: Dict[str, Any]) -> None:
		from core.camera.recorder import snapshot

		self._applySettings(step)
		service = self._camera()
		shutter = self._shutter()
		service.acquire_preview(HOLDER)
		try:
			if shutter and step.get("exposure_s"):
				self._setExposure(shutter, float(step["exposure_s"]))
			count, interval = int(step["count"]), float(step.get("interval_s") or 0)
			for n in range(count):
				self._checkPoint()
				self._checkTime(0)
				self.frame = n
				seq = service.frames.latest()[0]
				if service.frames.wait_newer(seq, FRAME_WAIT_S)[0] == seq:
					raise StepFailed("No live view frame")
				info = dict(photos.pointing(), captured=photos.utc_stamp(), source="liveview",
					**self._meta(step, "snapshot"))
				path = snapshot(service, self._baseName())
				self._saved(os.path.dirname(path), [path], info)
				if n + 1 < count:
					self._sleep(interval)
		finally:
			service.release_preview(HOLDER)
			if shutter:
				shutter.restore()

	def _videoStep(self, step: Dict[str, Any]) -> None:
		from core.camera.recorder import get_recorder

		self._applySettings(step)
		self._checkTracking()
		recorder = get_recorder()
		if recorder.running:
			raise StepFailed("The camera is already recording")
		duration = float(step["duration_s"])
		self._checkTime(duration)
		shutter = self._shutter()
		try:
			if shutter and step.get("exposure_s"):
				self._setExposure(shutter, float(step["exposure_s"]))
			self.frame = 0
			quality = "lossless" if str(step.get("quality")).lower() == "lossless" else "standard"
			# No owner: queued here instead, with the plan in its meta
			recorder.start("video", quality=quality, name=self._baseName())
			try:
				deadline = time.monotonic() + duration
				while recorder.running and time.monotonic() < deadline:
					self._sleep(min(TICK_S, deadline - time.monotonic()), pausable=False)
			finally:
				recorder.stop()
				# What was recorded is kept, even when skipped or stopped
				paths = [p for p in recorder.paths if os.path.exists(p) and os.path.getsize(p) > 0]
				if recorder.frames and paths and not self._closing:
					info = dict(recorder.meta(), **self._meta(step, "video"))
					info["pair"] = photos.pair_id(paths)
					self._upload(paths, info)
					self.framesDone += 1
		finally:
			if shutter:
				shutter.restore()
		if recorder.error:
			raise StepFailed(recorder.error)
		if not recorder.frames:
			raise StepFailed("Nothing was recorded")


_runner: Optional[PlanRunner] = None
_runnerLock = threading.Lock()


def getPlanRunner() -> PlanRunner:
	global _runner
	with _runnerLock:
		if _runner is None:
			_runner = PlanRunner()
		return _runner


def setPlanRunner(runner: Optional[PlanRunner]) -> None:
	"""Swap the runner (tests)."""
	global _runner
	with _runnerLock:
		_runner = runner
