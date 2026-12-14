"""Signal logic with no audio hardware in it: level meter, gate, jitter buffer."""

import threading
from collections import deque

import numpy as np

RATE = 48000
CHANNELS = 2
ANALYSIS_FRAMES = 2400  # 50 ms
HUM_CUTOFF_HZ = 200  # ignore mains hum and rumble when judging "is it playing?"

_window = np.hanning(ANALYSIS_FRAMES)[:, None]
_window_power = float(np.sum(_window**2))
_first_bin = int(np.ceil(HUM_CUTOFF_HZ * ANALYSIS_FRAMES / RATE))


def level_db(block):
    """Loudness (dBFS RMS) of one ANALYSIS_FRAMES block, ignoring low hum."""
    spectrum = np.abs(np.fft.rfft(block * _window, axis=0)[_first_bin:]) ** 2
    power = 2 * spectrum.sum(axis=0).mean() / (ANALYSIS_FRAMES * _window_power)
    return 10 * np.log10(power + 1e-12)


class Gate:
    """Opens on sustained sound; closes after a long stretch of silence."""

    BLOCK_SECONDS = ANALYSIS_FRAMES / RATE
    HYSTERESIS_DB = 6

    def __init__(self, threshold_db, hold_seconds):
        self.threshold_db = threshold_db
        self.hold_seconds = hold_seconds
        self.reset()

    def reset(self):
        self.open = False
        self._recent = deque(maxlen=5)
        self._quiet = 0.0

    def update(self, db):
        if not self.open:
            # 3 of the last 5 blocks, so that one click or pop doesn't open it.
            self._recent.append(db > self.threshold_db)
            if sum(self._recent) >= 3:
                self.open = True
                self._quiet = 0.0
        elif db > self.threshold_db - self.HYSTERESIS_DB:
            self._quiet = 0.0
        else:
            self._quiet += self.BLOCK_SECONDS
            if self._quiet >= self.hold_seconds:
                self.reset()
        return self.open


class JitterBuffer:
    """Joins the capture and playback clocks.

    Two sound devices never run at exactly the same speed, so the buffer slowly
    fills or drains. When it gets too full we skip ahead with a short crossfade;
    when it runs dry we fade out and refill.
    """

    FADE = 480  # 10 ms

    def __init__(self, target_frames=int(0.12 * RATE)):
        self.target = target_frames
        self.limit = target_frames * 3
        self._lock = threading.Lock()
        self._ramp = np.linspace(0, 1, self.FADE, dtype=np.float32)[:, None]
        self.reset()

    def reset(self):
        with self._lock:
            self._data = np.zeros((0, CHANNELS), np.float32)
            self._primed = False

    def __len__(self):
        return len(self._data)

    def write(self, frames):
        with self._lock:
            data = np.concatenate([self._data, frames])
            if len(data) > self.limit:
                kept = data[-self.target:].copy()
                if self._primed:
                    kept[:self.FADE] = (kept[:self.FADE] * self._ramp
                                        + data[:self.FADE] * (1 - self._ramp))
                data = kept
            self._data = data

    def read(self, count):
        out = np.zeros((count, CHANNELS), np.float32)
        with self._lock:
            starting = not self._primed
            if starting:
                if len(self._data) < max(self.target, count):
                    return out
                self._primed = True
            got = min(count, len(self._data))
            out[:got] = self._data[:got]
            self._data = self._data[got:]
            if starting:
                n = min(self.FADE, got)
                out[:n] *= self._ramp[:n]
            if got < count:
                n = min(self.FADE, got)
                if n:
                    out[got - n:got] *= self._ramp[:n][::-1]
                self._primed = False
        return out
