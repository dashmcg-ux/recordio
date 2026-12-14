"""The whole engine, with a pretend turntable and pretend speakers."""

import os
import tempfile
import threading
import time
import unittest

import numpy as np

from recordio import engine as eng
from recordio.backends import Device
from recordio.dsp import RATE
from recordio.engine import Engine
from recordio.system import Config

LINE_IN = Device("line", "Line In")
MIC = Device("mic", "Microphone")


class FakeStream:
    def __init__(self, work):
        self.active = True
        self._work = work
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while self.active:
            self._work()
            time.sleep(0.01)

    def close(self):
        self.active = False
        self._thread.join()


class FakeBackend:
    def __init__(self):
        self.plugged = [MIC, LINE_IN]
        self.inputs, self.outputs = [], []
        self.loudness = 0.0  # what the needle is picking up
        self.heard = 0.0
        self.capture = self.playback = None
        self.opened = []

    def rescan(self):
        self.inputs = list(self.plugged)

    def open_capture(self, device_id, on_audio):
        self.opened.append(device_id)
        random = np.random.default_rng(0)
        self.capture = FakeStream(lambda: on_audio(
            (self.loudness * random.standard_normal((RATE // 100, 2))).astype(np.float32)))
        return self.capture

    def open_playback(self, device_id, pull):
        def play():
            self.heard = float(np.abs(pull(RATE // 100)).max())
        self.playback = FakeStream(play)
        return self.playback


class FakeKeepAwake:
    on = False

    def set(self, on):
        self.on = on


class EngineTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.environ["RECORDIO_HOME"] = folder.name
        self.addCleanup(os.environ.pop, "RECORDIO_HOME")
        self.backend = FakeBackend()
        self.awake = FakeKeepAwake()
        self.engine = Engine(Config(hold_seconds=0.5), self.backend, keep_awake=self.awake)
        self.engine.RETRY_SECONDS = 0.1
        self.addCleanup(self.engine.stop)
        self.engine.start()

    def wait_for(self, condition, what):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline, f"timed out: {what}")
            time.sleep(0.01)

    def wait_for_state(self, state):
        self.wait_for(lambda: self.engine.state == state, state)

    def test_needle_drop_to_needle_lift(self):
        self.wait_for_state(eng.WAITING)
        self.assertIsNone(self.backend.playback)
        self.backend.loudness = 0.05
        self.wait_for_state(eng.PLAYING)
        self.wait_for(lambda: self.backend.heard > 0.05, "sound from the speakers")
        self.backend.loudness = 0.0
        self.wait_for_state(eng.WAITING)
        self.assertFalse(self.backend.playback.active)

    def test_blocks_sleep_only_while_a_record_plays(self):
        self.engine.set_mode(eng.ON)
        self.wait_for_state(eng.PLAYING)
        time.sleep(0.3)
        self.assertFalse(self.awake.on, "Always on, but nothing is playing")
        self.backend.loudness = 0.05
        self.wait_for(lambda: self.awake.on, "sleep blocked")
        self.backend.loudness = 0.0
        self.wait_for(lambda: not self.awake.on, "sleep allowed after the record")
        self.backend.loudness = 0.05
        self.wait_for(lambda: self.awake.on, "sleep blocked again")
        self.engine.set_mode(eng.OFF)
        self.wait_for(lambda: not self.awake.on, "sleep allowed when off")

    def test_off_releases_everything(self):
        self.wait_for_state(eng.WAITING)
        self.engine.set_mode(eng.OFF)
        self.wait_for_state(eng.STOPPED)
        self.assertFalse(self.backend.capture.active)

    def test_unplugging_never_switches_to_the_microphone(self):
        self.wait_for_state(eng.WAITING)
        self.backend.plugged = [MIC]
        self.backend.capture.active = False
        self.wait_for_state(eng.NO_INPUT)
        self.backend.plugged = [MIC, LINE_IN]
        self.wait_for_state(eng.WAITING)
        self.assertEqual(set(self.backend.opened), {"line"})

    def test_calibration(self):
        self.wait_for_state(eng.WAITING)
        results = []
        self.engine.calibrate(results.append)
        self.wait_for(lambda: results, "calibration")
        self.assertEqual(results, [eng.LOWEST_THRESHOLD])
        self.assertEqual(Config.load().threshold_db, eng.LOWEST_THRESHOLD)

        self.engine.set_mode(eng.ON)
        self.backend.loudness = 0.3
        time.sleep(0.2)
        self.engine.calibrate(results.append)
        self.wait_for(lambda: len(results) == 2, "second calibration")
        self.assertIsNone(results[1])


if __name__ == "__main__":
    unittest.main()
