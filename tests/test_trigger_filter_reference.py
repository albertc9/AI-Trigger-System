"""The Trigger Filter integer reference is the exact RTL prediction."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'trigger_filter_reference', ROOT / 'scripts/trigger_filter_reference.py')
REFERENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REFERENCE)


class TriggerFilterReferenceTest(unittest.TestCase):
    def test_lookahead_coefficients_follow_from_the_serial_sections(self):
        self.assertEqual(REFERENCE.derive_sections(), REFERENCE.SECTIONS)

    def test_integer_filter_stays_within_one_code_of_the_serial_oracle(self):
        raw = REFERENCE.stimulus()
        for ch in range(REFERENCE.TRIGGER_CHANNELS):
            with self.subTest(channel=ch):
                exact = REFERENCE.filter_samples(raw[ch])
                oracle = REFERENCE.serial_oracle(raw[ch])
                self.assertLessEqual(max(abs(a - b) for a, b in zip(exact, oracle)), 1)

    def test_filter_removes_a_constant_input(self):
        self.assertEqual(REFERENCE.filter_samples([700] * 512)[-256:], [0] * 256)

    def test_impulse_response_is_the_fixed_point_recurrence(self):
        # First outputs for 2047; the first is round(2047 * b0) of section 0.
        # Values agree with gateware's integer recurrence (make_cnn_reference.py).
        self.assertEqual(REFERENCE.filter_samples([2047] + [0] * 7)[:6],
                         [1509, -905, -516, -239, -37, 93])

    def test_reference_file_lists_raw_and_filtered_codes_per_beat(self):
        raw = REFERENCE.stimulus()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'trigger_filter.txt'
            filtered = REFERENCE.write_reference(path, raw)
            lines = path.read_text().splitlines()
        self.assertEqual(len(lines), REFERENCE.STIMULUS_BEATS)
        beat = 300
        values = list(map(int, lines[beat].split()))
        self.assertEqual(len(values), 48)
        self.assertEqual(values[:32], [raw[ch][4 * beat + s] for ch in range(8) for s in range(4)])
        self.assertEqual(values[32:], [filtered[ch][4 * beat + s] for ch in range(4) for s in range(4)])

    @unittest.skipUnless(shutil.which('ghdl') and shutil.which('bender'), 'requires local HDL tools')
    def test_rtl_matches_the_reference_bit_for_bit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'trigger_filter.txt'
            REFERENCE.write_reference(path, REFERENCE.stimulus())
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/run_ghdl_tests.py'), 'tb_trigger_filter',
                 '--generic', f'REFERENCE_FILE={path}'],
                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
