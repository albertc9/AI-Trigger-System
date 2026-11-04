"""Normalized model fixtures must keep their scale through per-channel calibrated ingress."""
import importlib.util
import json
import os
from pathlib import Path
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'build_native_reference', ROOT / 'scripts/build_native_reference.py')
REFERENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REFERENCE)
FILTER_SPEC = importlib.util.spec_from_file_location(
    'trigger_filter_reference', ROOT / 'scripts/trigger_filter_reference.py')
FILTER = importlib.util.module_from_spec(FILTER_SPEC)
FILTER_SPEC.loader.exec_module(FILTER)


class NativeReferenceInputTest(unittest.TestCase):
    def test_normalized_inputs_are_encoded_before_the_fixed_gain(self):
        model = np.array([[0., 0., 0., 0.], [1., 1., 1., 1.], [-1., -1., -1., -1.]])
        raw = REFERENCE.normalized_to_adc(model)
        # Worked inverse encodings: gain only, no fixed baseline.
        np.testing.assert_array_equal(raw, [[0, 0, 0, 0], [13, 13, 13, 13], [-13, -13, -13, -13]])

    def test_trigger_filter_case_records_raw_beats_and_feeds_filtered_features(self):
        words, features = REFERENCE.trigger_filter_case()
        raw = FILTER.stimulus()
        self.assertEqual(len(words), 4096)
        self.assertEqual(features.shape, (64, 1024))
        beat = 1000
        self.assertEqual(words[beat], sum((raw[ch][4 * beat + s] & 0xfff) << (12 * (ch * 4 + s))
                                          for ch in range(8) for s in range(4)))
        # The filter runs over the continuous stream, not window by window.
        filtered = FILTER.filter_samples(raw[2])
        window, sample = 37, 100
        self.assertAlmostEqual(features[window, sample * 4 + 2],
                               filtered[window * 256 + sample] * REFERENCE.GAINS[2] / 64)

    def test_float32_features_quantize_like_the_rtl_table(self):
        REFERENCE.check_float32_quantization()

    @unittest.skipUnless(os.environ.get('AI_NATIVE_REFERENCE'),
                         'Set AI_NATIVE_REFERENCE to a generated amphp reference bundle')
    def test_amphp_calibrated_first_fixture_uses_the_reported_native_unit(self):
        reference = Path(os.environ['AI_NATIVE_REFERENCE'])
        metadata = json.loads((reference / 'reference.json').read_text())
        word = int((reference / 'all_expected.hex').read_text().splitlines()[0], 16)
        code = word - 0x200000 if word & 0x100000 else word
        # Independent HLS first-fixture result with the HPF-fitted gains: 0x001ff787.
        self.assertEqual(code / metadata['native_score_scale'], -2.1181640625)


if __name__ == '__main__':
    unittest.main()
