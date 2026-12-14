"""Audio in and out: PortAudio/WASAPI on Windows, PipeWire/PulseAudio on Linux.

Both backends offer the same methods, all called from the engine thread:
  rescan()                        refresh .inputs and .outputs
  open_capture(id, on_audio)      calls on_audio(float32 frames x 2)
  open_playback(id, pull)         calls pull(frame_count) for audio; id None = default
Streams have .active and .close().
"""

import json
import os
import re
import subprocess
import sys
import threading
from typing import NamedTuple

import numpy as np

from .dsp import CHANNELS, RATE


class AudioError(Exception):
    pass


class Device(NamedTuple):
    id: str
    name: str


_LIKELY = [r"turntable|phono(?!e)|record player", r"line[ -]?in\b|linein", r"usb audio codec"]


def guess_turntable(inputs):
    """Pick the likeliest input, or None. Never falls back to a microphone,
    because playing a mic through speakers causes feedback."""
    for pattern in _LIKELY:
        for device in inputs:
            if re.search(pattern, f"{device.name} {device.id}", re.I):
                return device
    return None


def create_backend():
    return PulseBackend() if sys.platform.startswith("linux") else PortAudioBackend()


# --- Windows -----------------------------------------------------------------

class PortAudioBackend:
    def __init__(self):
        import sounddevice
        self.sd = sounddevice
        self.inputs, self.outputs = [], []

    def rescan(self):
        # PortAudio only looks for devices when it initialises. Doing it here also
        # sets up COM on the engine thread, which WASAPI requires.
        sd = self.sd
        sd._terminate()
        sd._initialize()
        apis = sd.query_hostapis()
        self._api = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]),
                         sd.default.hostapi)
        self._wasapi = "WASAPI" in apis[self._api]["name"]
        self._default_out = apis[self._api]["default_output_device"]
        devices = [d for d in sd.query_devices() if d["hostapi"] == self._api]
        self._in = {d["name"]: d["index"] for d in devices if d["max_input_channels"]}
        self._out = {d["name"]: d["index"] for d in devices if d["max_output_channels"]}
        self.inputs = [Device(n, n) for n in self._in]
        self.outputs = [Device(n, n) for n in self._out]

    def _options(self, index):
        return dict(
            device=index, samplerate=RATE, channels=CHANNELS, dtype="float32", latency=0.1,
            extra_settings=self.sd.WasapiSettings(auto_convert=True) if self._wasapi else None)

    def open_capture(self, device_id, on_audio):
        def callback(data, frames, time, status):
            on_audio(data.copy())
        return self._start(self.sd.InputStream, self._in[device_id], callback)

    def open_playback(self, device_id, pull):
        def callback(data, frames, time, status):
            data[:] = pull(frames)
        index = self._out.get(device_id, self._default_out)
        if index < 0:
            raise AudioError("no speakers found")
        return self._start(self.sd.OutputStream, index, callback)

    def _start(self, stream_type, index, callback):
        try:
            stream = stream_type(callback=callback, **self._options(index))
            stream.start()
            return stream
        except self.sd.PortAudioError as e:
            raise AudioError(str(e)) from e


# --- Linux -------------------------------------------------------------------

def _pactl(*args):
    try:
        done = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5,
                              env={**os.environ, "LC_ALL": "C.UTF-8"})
    except FileNotFoundError:
        raise AudioError("pactl is missing (install pulseaudio-utils)") from None
    except subprocess.TimeoutExpired:
        raise AudioError("the sound server is not responding") from None
    if done.returncode:
        raise AudioError(done.stderr.strip() or f"pactl {args[0]} failed")
    return done.stdout


def parse_sources(sources):
    """One entry per source, or per port where a card has several sockets.

    Built-in sound cards show up on Linux as a single source whose ports are the
    physical sockets, so "Line In" has to be picked as source + port.
    """
    found = []
    for source in sources:
        if source["name"].endswith(".monitor"):
            continue  # a recording of the speakers, not an input
        label = source.get("description") or source["name"]
        ports = source.get("ports") or []
        if len(ports) > 1:
            found += [Device(f"{source['name']}|{p['name']}", f"{p['description']} ({label})")
                      for p in ports]
        else:
            suffix = f"{ports[0]['description']} ({label})" if ports else label
            found.append(Device(source["name"], suffix))
    return found


class PulseBackend:
    def __init__(self):
        self.inputs, self.outputs = [], []

    def rescan(self):
        self.inputs = parse_sources(json.loads(_pactl("-f", "json", "list", "sources")))
        self.outputs = [Device(s["name"], s.get("description") or s["name"])
                        for s in json.loads(_pactl("-f", "json", "list", "sinks"))]

    def open_capture(self, device_id, on_audio):
        source, _, port = device_id.partition("|")
        if port:
            _pactl("set-source-port", source, port)
        return _PipeStream("parec", source, on_audio=on_audio)

    def open_playback(self, device_id, pull):
        known = {d.id for d in self.outputs}
        return _PipeStream("pacat", device_id if device_id in known else None, pull=pull)


class _PipeStream:
    """A parec (record) or pacat (play) process with a thread moving its audio."""

    FRAMES = 960  # 20 ms
    FRAME_BYTES = CHANNELS * 4

    def __init__(self, tool, device, on_audio=None, pull=None):
        command = [tool, "--raw", "--format=float32le", f"--rate={RATE}",
                   f"--channels={CHANNELS}", "--latency-msec=60", "--client-name=Recordio",
                   "--stream-name=Turntable"]
        if device:
            command.append(f"--device={device}")
        pipes = {"stdout": subprocess.PIPE} if on_audio else {"stdin": subprocess.PIPE}
        try:
            self._process = subprocess.Popen(command, bufsize=0, stderr=subprocess.DEVNULL,
                                             **pipes)
        except FileNotFoundError:
            raise AudioError(f"{tool} is missing (install pulseaudio-utils)") from None
        self._source = device if on_audio else None
        work = (self._capture, on_audio) if on_audio else (self._play, pull)
        self._thread = threading.Thread(target=work[0], args=work[1:], daemon=True)
        self._thread.start()

    def _capture(self, on_audio):
        size = self.FRAMES * self.FRAME_BYTES
        pending = b""
        while chunk := self._process.stdout.read(size):
            pending += chunk
            whole = len(pending) - len(pending) % self.FRAME_BYTES
            if whole:
                on_audio(np.frombuffer(pending[:whole], "<f4").reshape(-1, CHANNELS))
                pending = pending[whole:]

    def _play(self, pull):
        pipe = self._process.stdin
        try:
            import fcntl
            # The default 64 KB pipe would add about 170 ms of delay.
            fcntl.fcntl(pipe, getattr(fcntl, "F_SETPIPE_SZ", 1031), 8192)
        except (ImportError, OSError):
            pass
        try:
            while True:
                data = memoryview(pull(self.FRAMES).astype("<f4").tobytes())
                while data:
                    data = data[pipe.write(data):]
        except (OSError, ValueError):
            pass  # closed, or the sound server went away

    @property
    def active(self):
        return self._process.poll() is None and self._thread.is_alive()

    def still_connected(self):
        """False once the source is unplugged. The sound server may otherwise
        quietly move the recording to another input, such as a microphone."""
        if not self._source:
            return True
        names = [line.split("\t")[1] for line in _pactl("list", "short", "sources").splitlines()
                 if "\t" in line]
        return self._source in names

    def close(self):
        self._process.terminate()
        try:
            self._process.wait(2)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._thread.join(2)
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe:
                try:
                    pipe.close()
                except OSError:
                    pass
