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
            source = before.get("capture", {}).get("source", "camera")
            self.assertEqual(after["source_tuning"][source]["delay_ms"], 23.3)
            self.assertEqual(after["source_tuning"][source]["control"], before["control"])

    def test_camera_calibration_updates_camera_slot_without_touching_pc_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "valorant.json"
            profile = json.loads((ROOT / "profiles" / "valorant.json").read_text(encoding="utf-8"))
            profile["capture"].update(source="camera", width=1920, height=1080, fps=50, format="MJPG")
            profile["source_tuning"] = {
                "pc": {"delay_ms": 21.0, "control": {"response_scale": 1.0, "integral_cap_scale": 0.15}},
                "camera": {"delay_ms": 55.0, "control": {"response_scale": 0.75, "integral_cap_scale": 0.1}},
            }
            profile["control"] = {"response_scale": 0.75, "integral_cap_scale": 0.1}
            dst.write_text(json.dumps(profile), encoding="utf-8")

            res = calib_writeback.apply_calibration(dst, channel_ms=67.5, proc_ms=8.88)
            self.assertEqual(res, {"operating_ms": 76.4, "delay_ms": 80.4})

            after = json.loads(dst.read_text(encoding="utf-8"))
            models.validate_profile(after, "valorant")
            self.assertEqual(after["delay_ms"], 80.4)
            self.assertEqual(after["source_tuning"]["camera"]["delay_ms"], 80.4)
            self.assertEqual(after["source_tuning"]["camera"]["control"], profile["control"])
            self.assertEqual(after["source_tuning"]["pc"], profile["source_tuning"]["pc"])
            self.assertIn("CAMERA 1920×1080@50", after["calibration"]["scene"])
            self.assertNotIn("native_roi_size", after["calibration"])

    def test_xy_speed_writeback_updates_hip_and_ads_per_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "valorant.json"
            profile = json.loads((ROOT / "profiles" / "valorant.json").read_text(encoding="utf-8"))
            profile["capture"].update(source="camera", width=1920, height=1080, fps=50, format="MJPG")
            profile["speed"] = [200, 200]
            profile["ads_speed"] = [250, 250]
            profile["source_tuning"] = {
                "pc": {"delay_ms": 21.0, "control": {"response_scale": 1.0}, "speed": [180, 180], "ads_speed": [220, 220]},
            }
            dst.write_text(json.dumps(profile), encoding="utf-8")

            res_hip = calib_writeback.apply_calibration(
                dst,
                channel_ms=67.5,
                proc_ms=8.88,
                speed_mode="hip",
                speed_x=208,
                speed_y=260,
                px_per_count_x=0.4801,
                px_per_count_y=0.3849,
            )
            self.assertEqual(res_hip["speed_mode"], "hip")
            self.assertEqual(res_hip["speed"], [208, 260])
            after_hip = json.loads(dst.read_text(encoding="utf-8"))
            models.validate_profile(after_hip, "valorant")
            self.assertEqual(after_hip["speed"], [208, 260])
            self.assertEqual(after_hip["ads_speed"], [250, 250])
            self.assertEqual(after_hip["source_tuning"]["camera"]["speed"], [208, 260])
            self.assertEqual(after_hip["source_tuning"]["camera"]["ads_speed"], [250, 250])
            self.assertEqual(after_hip["source_tuning"]["pc"]["speed"], [180, 180])
            self.assertEqual(after_hip["calibration"]["source_px_per_count"], [0.4801, 0.3849])

            res_ads = calib_writeback.apply_calibration(
                dst,
                channel_ms=67.5,
                proc_ms=8.88,
                speed_mode="ads",
                speed_x=286,
                speed_y=357,
            )
            self.assertEqual(res_ads["speed_mode"], "ads")
            self.assertEqual(res_ads["ads_speed"], [286, 357])
            after_ads = json.loads(dst.read_text(encoding="utf-8"))
            models.validate_profile(after_ads, "valorant")
            self.assertEqual(after_ads["speed"], [208, 260])
            self.assertEqual(after_ads["ads_speed"], [286, 357])
            self.assertEqual(after_ads["source_tuning"]["camera"]["ads_speed"], [286, 357])
            self.assertEqual(after_ads["source_tuning"]["pc"]["ads_speed"], [220, 220])

    def test_obs_calibration_updates_obs_slot_without_touching_camera_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "valorant.json"
            profile = json.loads((ROOT / "profiles" / "valorant.json").read_text(encoding="utf-8"))
            profile["capture"].update(source="obs", obs={"port": 18805, "codec": "h264", "fps": 120})
            profile["source_tuning"] = {
                "camera": {"delay_ms": 39.3, "control": {"response_scale": 0.9}, "speed": [254, 253], "ads_speed": [254, 253]},
            }
            dst.write_text(json.dumps(profile), encoding="utf-8")

            res = calib_writeback.apply_calibration(
                dst,
                channel_ms=19.8,
                proc_ms=6.4,
                speed_mode="hip",
                speed_x=250,
                speed_y=248,
            )
            self.assertEqual(res["operating_ms"], 26.2)
            self.assertEqual(res["delay_ms"], 30.2)

            after = json.loads(dst.read_text(encoding="utf-8"))
            models.validate_profile(after, "valorant")
            self.assertEqual(after["delay_ms"], 30.2)
            self.assertEqual(after["source_tuning"]["obs"]["delay_ms"], 30.2)
            self.assertEqual(after["source_tuning"]["obs"]["speed"], [250, 248])
            self.assertEqual(after["source_tuning"]["camera"]["delay_ms"], 39.3)
            self.assertEqual(after["source_tuning"]["camera"]["speed"], [254, 253])
            self.assertIn("OBS UDP", after["calibration"]["scene"])
            self.assertIn("@120", after["calibration"]["scene"])


if __name__ == "__main__":
    unittest.main()
