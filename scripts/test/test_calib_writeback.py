"""Unit tests for automatic calibration profile write-back."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import calib_writeback
import models


class CalibWritebackTests(unittest.TestCase):
    def test_compute_safe_delay_enforces_margin_and_bounds(self):
        self.assertEqual(calib_writeback.compute_safe_delay(9.4, 4.94), (14.3, 20.0))
        self.assertEqual(calib_writeback.compute_safe_delay(16.5, 5.5), (22.0, 26.0))
        self.assertEqual(calib_writeback.compute_safe_delay(110.0, 20.0), (130.0, 120.0))
        for bad in ((0, 5), (-1, 5), (10, -1), (float("nan"), 5), (150, 0)):
            with self.assertRaises(ValueError):
                calib_writeback.compute_safe_delay(*bad)

    def test_apply_calibration_preserves_profile_and_passes_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "apex.json"
            shutil.copy2(ROOT / "profiles" / "apex.json", dst)
            before = json.loads(dst.read_text(encoding="utf-8"))

            res = calib_writeback.apply_calibration(
                dst,
                channel_ms=14.2,
                proc_ms=5.12,
                mad_ms=0.8,
                readings=8,
                stop_ms=15.0,
                onset_ms=16.5,
                x_ms=14.4,
                y_ms=14.0,
                sample_interval_ms=6.25,
            )
            self.assertEqual(res, {"operating_ms": 19.3, "delay_ms": 23.3})

            after = json.loads(dst.read_text(encoding="utf-8"))
            models.validate_profile(after, "apex")
            self.assertEqual(after["delay_ms"], 23.3)
            self.assertEqual(after["control"], before["control"])
            self.assertEqual(after["speed"], before["speed"])
            self.assertEqual(after["ads_speed"], before["ads_speed"])
            self.assertEqual(after["targets"], before["targets"])
            self.assertEqual(after["calibration"]["ads"], before["calibration"]["ads"])
            self.assertEqual(after["calibration"]["hip"], before["calibration"]["hip"])
            self.assertEqual(after["calibration"]["channel_delay_ms"], 14.2)
            self.assertEqual(after["calibration"]["processing_ms_estimate"], 5.12)
            self.assertEqual(after["calibration"]["operating_delay_ms_estimate"], 19.3)
            self.assertEqual(after["calibration"]["delay_ms"], 23.3)


if __name__ == "__main__":
    unittest.main()
