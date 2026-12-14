"""Listens to the turntable and opens the speakers only while a record plays."""

import logging
import threading
import time

import numpy as np

from .awake import KeepAwake
from .backends import AudioError, guess_turntable
from .dsp import ANALYSIS_FRAMES, CHANNELS, Gate, JitterBuffer, level_db

log = logging.getLogger(__name__)

AUTO, ON, OFF = "auto", "on", "off"

# States reported to the UI
WAITING, PLAYING, STOPPED, NO_INPUT, ERROR = "waiting", "playing", "stopped", "no_input", "error"

CALIBRATION_BLOCKS = 60  # 3 seconds
CALIBRATION_MARGIN_DB = 12
LOWEST_THRESHOLD, HIGHEST_THRESHOLD = -75.0, -35.0


class Engine:
    STALL_SECONDS = 3
    RETRY_SECONDS = 3

    def __init__(self, config, backend, on_change=lambda: None, keep_awake=None):
        self.config = config
        self.backend = backend
        self.on_change = on_change
        self.keep_awake = keep_awake or KeepAwake()
        self.gate = Gate(config.threshold_db, config.hold_seconds)
        self.buffer = JitterBuffer()
        self.state = STOPPED
        self.detail = ""
        self.input_name = None
        self.level = None
        self._capture = self._playback = None
        self._forward = False
        self._pending = np.zeros((0, CHANNELS), np.float32)
        self._last_audio = self._last_check = 0.0
        self._calibration = None
        self._calibration_done = None
        self._rescan = True
        self._quit = False
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)

    # --- called from the UI ---

    def start(self):
        self._thread.start()

    def stop(self):
        self._quit = True
        self._wake.set()
        self._thread.join(8)

    def set_mode(self, mode):
        self.config.mode = mode
        self.config.save()
        self.gate.reset()
        self._wake.set()

    def set_input(self, device_id):
        self.config.input = device_id
        self.config.save()
        self.rescan()

    def set_output(self, device_id):
        self.config.output = device_id
        self.config.save()
        self.rescan()

    def rescan(self):
        self._rescan = True
        self._wake.set()

    def calibrate(self, done):
        """Measure the silence for 3 s, then call done(threshold or None)."""
        self._calibration_done = done
        self._calibration = []

    # --- audio callback ---

    def _on_audio(self, frames):
        self._last_audio = time.monotonic()
        if self._forward:
            self.buffer.write(frames)
        self._pending = np.concatenate([self._pending, frames])
        while len(self._pending) >= ANALYSIS_FRAMES:
            block, self._pending = (self._pending[:ANALYSIS_FRAMES],
                                    self._pending[ANALYSIS_FRAMES:])
            self.level = level_db(block)
            was_open = self.gate.open
            if self.gate.update(self.level) != was_open:
                self._wake.set()
            if self._calibration is not None:
                self._calibration.append(self.level)
                if len(self._calibration) >= CALIBRATION_BLOCKS:
                    self._wake.set()

    # --- engine thread ---

    def _run(self):
        while not self._quit:
            pause = 0.25
            try:
                self._step()
            except Exception as e:
                if not isinstance(e, AudioError):
                    log.exception("Unexpected audio problem")
                self._close()
                self._rescan = True
                self._set_state(ERROR, str(e))
                pause = self.RETRY_SECONDS
            else:
                if self.state == NO_INPUT:
                    self._rescan = True
                    pause = self.RETRY_SECONDS
            self._wake.wait(pause)
            self._wake.clear()
        self._close()

    def _step(self):
        if self._rescan:
            self._rescan = False
            self._close()
            self.backend.rescan()

        if self.config.mode == OFF:
            self._close()
            return self._set_state(STOPPED)

        if not self._capture:
            device = self._find_input()
            if not device:
                return self._set_state(NO_INPUT)
            self.input_name = device.name
            self.gate.reset()
            self._last_audio = self._last_check = time.monotonic()
            self._capture = self.backend.open_capture(device.id, self._on_audio)

        self._check_health()
        self._finish_calibration()

        wanted = self.config.mode == ON or self.gate.open
        if wanted and not self._playback:
            self.buffer.reset()
            self._forward = True
            self._playback = self.backend.open_playback(self.config.output, self.buffer.read)
        elif not wanted and self._playback:
            self._close_playback()
        # The gate, not "wanted": Always on shouldn't keep the computer up all night.
        self.keep_awake.set(self.gate.open)
        self._set_state(PLAYING if wanted else WAITING)

    def _find_input(self):
        if self.config.input is None:
            return guess_turntable(self.backend.inputs)
        return next((d for d in self.backend.inputs if d.id == self.config.input), None)

    def _check_health(self):
        now = time.monotonic()
        if now - self._last_audio > self.STALL_SECONDS or not self._capture.active:
            raise AudioError("the turntable input stopped")
        if self._playback and not self._playback.active:
            raise AudioError("the speakers stopped")
        if now - self._last_check > 2:
            self._last_check = now
            still_connected = getattr(self._capture, "still_connected", None)
            if still_connected and not still_connected():
                raise AudioError("the turntable input was unplugged")

    def _finish_calibration(self):
        levels = self._calibration
        if levels is None or len(levels) < CALIBRATION_BLOCKS:
            return
        self._calibration = None
        threshold = float(np.percentile(levels, 90)) + CALIBRATION_MARGIN_DB
        if threshold > HIGHEST_THRESHOLD:
            threshold = None  # that wasn't silence
        else:
            threshold = round(max(threshold, LOWEST_THRESHOLD), 1)
            self.config.threshold_db = self.gate.threshold_db = threshold
            self.config.save()
            self.gate.reset()
        log.info("Calibration result: %s", threshold)
        self._calibration_done(threshold)

    def _close_playback(self):
        self._forward = False
        stream, self._playback = self._playback, None
        if stream:
            self._quiet_close(stream)

    def _close(self):
        self._close_playback()
        stream, self._capture = self._capture, None
        if stream:
            self._quiet_close(stream)
        self.keep_awake.set(False)
        self._pending = self._pending[:0]
        self._calibration = None
        self.level = None

    @staticmethod
    def _quiet_close(stream):
        try:
            stream.close()
        except Exception as e:
            log.debug("Closing a stream failed: %s", e)

    def _set_state(self, state, detail=""):
        if (state, detail) == (self.state, self.detail):
            return
        self.state, self.detail = state, detail
        log.info("%s%s", state, f": {detail}" if detail else "")
        self.on_change()
