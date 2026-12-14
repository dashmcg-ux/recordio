"""Plays a pretend record through a real Linux sound server. Run by GitHub Actions.

Needs a running PulseAudio or PipeWire server. It changes the default output, so
it is not part of the normal tests.
"""

import subprocess
import time

import numpy as np

from recordio import engine as eng
from recordio.backends import create_backend
from recordio.dsp import ANALYSIS_FRAMES, RATE, level_db
from recordio.engine import Engine
from recordio.system import Config


def pactl(*args):
    return subprocess.run(["pactl", *args], check=True, capture_output=True, text=True).stdout


def wait_for(engine, state, seconds=10):
    deadline = time.monotonic() + seconds
    while engine.state != state:
        assert time.monotonic() < deadline, \
            f"wanted {state}, still {engine.state} {engine.detail} at {engine.level} dB"
        time.sleep(0.05)
    print("ok:", state)


def sleep_blocked():
    return "Recordio" in subprocess.run(["systemd-inhibit", "--list"], check=True,
                                          capture_output=True, text=True).stdout


def speaker_level():
    """Record a second of what the speakers are playing."""
    frames = RATE
    recorder = subprocess.Popen(
        ["parec", "--raw", "--format=float32le", f"--rate={RATE}", "--channels=2",
         "--device=speakers.monitor"], stdout=subprocess.PIPE)
    try:
        audio = np.frombuffer(recorder.stdout.read(frames * 8), "<f4").reshape(-1, 2)
    finally:
        recorder.terminate()
        recorder.wait()
    return level_db(audio[-ANALYSIS_FRAMES:])


pactl("load-module", "module-null-sink", "sink_name=speakers")
pactl("load-module", "module-null-sink", "sink_name=platter")
line_in = pactl("load-module", "module-remap-source", "master=platter.monitor",
                "source_name=line_in", "source_properties=device.description=Line-In").strip()
pactl("set-default-sink", "speakers")

engine = Engine(Config(hold_seconds=1), create_backend())
engine.RETRY_SECONDS = 0.5
engine.start()
try:
    wait_for(engine, eng.WAITING)
    print("input:", engine.input_name)
    time.sleep(1)
    assert engine.state == eng.WAITING, "started playing during silence"
    assert not sleep_blocked()

    record = subprocess.Popen(
        ["pacat", "--raw", "--format=float32le", f"--rate={RATE}", "--channels=2",
         "--device=platter"], stdin=subprocess.PIPE)
    wave = 0.1 * np.sin(2 * np.pi * 1000 * np.arange(RATE * 6) / RATE)
    record.stdin.write(np.column_stack([wave, wave]).astype("<f4").tobytes())
    wait_for(engine, eng.PLAYING)
    time.sleep(1)
    heard = speaker_level()
    print(f"speakers: {heard:.1f} dB (expected about -23)")
    assert -26 < heard < -20
    assert sleep_blocked(), "the computer could sleep during a record"

    record.stdin.close()
    record.wait()
    wait_for(engine, eng.WAITING)
    assert not sleep_blocked()

    pactl("unload-module", line_in)
    wait_for(engine, eng.NO_INPUT)
finally:
    engine.stop()
print("all good")
