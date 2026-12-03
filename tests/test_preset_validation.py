"""Boundary/type checks for user-editable JSON presets."""
from __future__ import annotations

import unittest

from magic_encoder.core import EncoderError, Preset


class PresetValidationTests(unittest.TestCase):
    def test_valid_fraction_and_optional_exact_duration(self):
        preset = Preset.from_dict({**Preset().to_dict(), "fps": "30000/1001", "duration_seconds": None})
        self.assertAlmostEqual(preset.fps, 30000 / 1001)
        self.assertIsNone(preset.duration_seconds)

    def test_integer_fields_do_not_accept_boolean_or_float(self):
        values = {"width": [True, 180.0, 181, 0, 8194], "height": [False, 320.0, 319, -2],
                  "crf": [True, 20.0, -1, 41], "audio_bitrate": [True, 192000.0, 1],
                  "sample_rate": [48000.0, True, 0, 96000], "channels": [True, False, 2.0, 0, 3],
                  "min_bytes": [True, .5, -1], "max_bytes": [True, 1000000.0, float("nan"), float("inf")]}
        for key, invalid in values.items():
            for value in invalid:
                with self.subTest(field=key, value=value), self.assertRaises(EncoderError):
                    Preset.from_dict({**Preset().to_dict(), key: value})

    def test_nonfinite_numbers_are_rejected(self):
        for key in ("fps", "duration_seconds", "min_duration", "max_duration", "max_peak_dbfs"):
            for value in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(field=key, value=value), self.assertRaises(EncoderError):
                    Preset.from_dict({**Preset().to_dict(), key: value})

    def test_boolean_duration_is_not_a_numeric_duration(self):
        for patch in ({"min_duration": False}, {"duration_seconds": True, "min_duration": 0},
                      {"min_duration": 0, "max_duration": True, "duration_seconds": None}):
            with self.subTest(patch=patch), self.assertRaises(EncoderError):
                Preset.from_dict({**Preset().to_dict(), **patch})

    def test_bad_fraction_strings_and_unsafe_identifiers_are_rejected(self):
        for value in ("1/0", "nan", "inf", "29.97; command", True, ""):
            with self.subTest(fps=value), self.assertRaises(EncoderError):
                Preset.from_dict({**Preset().to_dict(), "fps": value})
        for value in ("../destination", "/absolute", "a/b", "a\\b", "", "-leading", "a" * 49):
            with self.subTest(id=value), self.assertRaises(EncoderError):
                Preset.from_dict({**Preset().to_dict(), "id": value})

    def test_inconsistent_bounds_and_unknown_json_keys_are_rejected(self):
        invalid = [{"min_duration": 10, "max_duration": 3}, {"duration_seconds": 2},
                   {"min_bytes": 1000, "max_bytes": 100}, {"fit": "automatic"},
                   {"require_captions": "false"}, {"name": " "}, {"name": "a" * 121}, {"unknown": 1}]
        for patch in invalid:
            with self.subTest(patch=patch), self.assertRaises(EncoderError):
                Preset.from_dict({**Preset().to_dict(), **patch})


if __name__ == "__main__":
    unittest.main()
