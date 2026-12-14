import unittest

import numpy as np

from recordio.backends import Device, guess_turntable, parse_sources
from recordio.dsp import ANALYSIS_FRAMES, RATE, Gate, JitterBuffer, level_db


def tone(hz, amplitude, frames=ANALYSIS_FRAMES):
    wave = amplitude * np.sin(2 * np.pi * hz * np.arange(frames) / RATE)
    return np.column_stack([wave, wave]).astype(np.float32)


class LevelTest(unittest.TestCase):
    def test_known_level(self):
        self.assertAlmostEqual(level_db(tone(1000, 0.1)), -23.0, delta=0.2)

    def test_ignores_mains_hum(self):
        self.assertLess(level_db(tone(60, 0.1)), -60)

    def test_digital_silence(self):
        self.assertLess(level_db(tone(1000, 0)), -100)


class GateTest(unittest.TestCase):
    def test_single_pop_does_not_open(self):
        gate = Gate(-60, 30)
        self.assertFalse(any(gate.update(db) for db in [-80, -10, -80, -80, -80, -80, -10, -80]))

    def test_opens_quickly_and_survives_quiet_passages(self):
        gate = Gate(-60, 30)
        for _ in range(3):
            gate.update(-50)
        self.assertTrue(gate.open)
        for _ in range(20 * 29):
            gate.update(-80)
        self.assertTrue(gate.open)
        gate.update(-64)  # surface noise just under the opening level restarts the wait
        for _ in range(20 * 29):
            gate.update(-80)
        self.assertTrue(gate.open)
        for _ in range(20 * 2):
            gate.update(-80)
        self.assertFalse(gate.open)


class JitterBufferTest(unittest.TestCase):
    def run_clocks(self, write_size, read_size, blocks=2000):
        buffer = JitterBuffer()
        source = tone(440, 0.5, write_size * blocks)
        out = []
        for i in range(blocks):
            buffer.write(source[i * write_size:(i + 1) * write_size])
            out.append(buffer.read(read_size))
            self.assertLessEqual(len(buffer), buffer.limit)
        return np.concatenate(out)

    def test_matched_clocks_pass_audio_unchanged(self):
        buffer = JitterBuffer()
        source = tone(440, 0.5, 480 * 100)
        out = np.concatenate([(buffer.write(source[i:i + 480]), buffer.read(480))[1]
                              for i in range(0, len(source), 480)])
        delay = buffer.target - 480
        body = out[delay + 480:]
        np.testing.assert_array_equal(body, source[480:480 + len(body)])

    def test_clock_drift_never_clicks(self):
        # 2 % is hundreds of times worse than real hardware.
        biggest_step = 0.5 * 2 * np.pi * 440 / RATE
        for write, read in [(490, 480), (480, 490)]:
            out = self.run_clocks(write, read)
            self.assertLess(np.abs(np.diff(out[:, 0])).max(), biggest_step * 2)


class DeviceTest(unittest.TestCase):
    def test_finds_line_in_and_never_a_microphone(self):
        mic = Device("a", "Microphone (Gaming Headset)")
        phone = Device("b", "Headphone Microphone")
        line = Device("c", "Line in at rear panel (black) (Realtek High Definition Audio)")
        self.assertEqual(guess_turntable([mic, phone, line]), line)
        self.assertIsNone(guess_turntable([mic, phone]))

    def test_linux_ports_become_inputs(self):
        card = "alsa_input.pci-0000_00_1b.0.analog-stereo"
        sources = [
            {"name": "alsa_output.pci-0000_00_1b.0.analog-stereo.monitor", "ports": []},
            {"name": card, "description": "Built-in Audio Analog Stereo", "ports": [
                {"name": "analog-input-rear-mic", "description": "Rear Microphone"},
                {"name": "analog-input-linein", "description": "Line In"}]},
            {"name": "alsa_input.usb-headset", "description": "G430", "ports": [
                {"name": "analog-input-mic", "description": "Microphone"}]},
        ]
        inputs = parse_sources(sources)
        self.assertEqual(len(inputs), 3)
        self.assertEqual(guess_turntable(inputs).id, f"{card}|analog-input-linein")


if __name__ == "__main__":
    unittest.main()
