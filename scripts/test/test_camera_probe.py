"""Unit tests for USB capture card V4L2 probing and mode selection."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import camera_probe


OLD_CARD_DEVICES = """NVIDIA Tegra Video Input Device (platform:tegra-camrtc-ca):
\t/dev/media0

USB2 Video: USB2 Video (usb-3610000.usb-2.4):
\t/dev/video0
\t/dev/video1
\t/dev/media1
"""

OLD_CARD_FORMATS = """ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.020s (50.000 fps)
\t\t\tInterval: Discrete 0.033s (30.000 fps)
\t\tSize: Discrete 1280x720
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t[1]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.100s (10.000 fps)
"""

NV12_120_CARD_FORMATS = """ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.008s (120.000 fps)
\t[1]: 'NV12' (Y/UV 4:2:0)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.008s (120.000 fps)
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t[2]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.017s (60.000 fps)
"""

VC009PRO_FORMATS = """ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\t\tInterval: Discrete 0.020s (50.000 fps)
\t[1]: 'NV12' (Y/UV 4:2:0)
\t\tSize: Discrete 2560x1440
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.008s (120.000 fps)
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\t\tInterval: Discrete 0.100s (10.000 fps)
\t[2]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 3840x2160
\t\t\tInterval: Discrete 0.017s (60.000 fps)
\t\tSize: Discrete 2560x1440
\t\t\tInterval: Discrete 0.007s (144.000 fps)
\t\t\tInterval: Discrete 0.008s (120.000 fps)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Discrete 0.004s (240.004 fps)
\t\t\tInterval: Discrete 0.008s (120.000 fps)
\t\t\tInterval: Discrete 0.017s (60.000 fps)
"""


class CameraProbeTests(unittest.TestCase):
    def test_parse_devices_skips_tegra_internal_and_picks_primary_video_node(self):
        devices = camera_probe.parse_devices(OLD_CARD_DEVICES)
        self.assertEqual(devices, [{'name': 'USB2 Video: USB2 Video (usb-3610000.usb-2.4)', 'device': '/dev/video0'}])

    def test_old_usb2_card_selects_1080p50_mjpeg_roi(self):
        def fake_run(argv):
            return OLD_CARD_DEVICES if '--list-devices' in argv else OLD_CARD_FORMATS
        info = camera_probe.probe_camera(fake_run)
        self.assertTrue(info['ready'])
        self.assertEqual(info['device'], '/dev/video0')
        self.assertEqual(info['selected'], {
            'device': '/dev/video0',
            'format': 'MJPG',
            'width': 1920,
            'height': 1080,
            'fps': 50,
            'mjpeg_roi': True,
        })

    def test_120hz_card_prefers_uncompressed_nv12_over_120hz_mjpeg(self):
        def fake_run(argv):
            return OLD_CARD_DEVICES if '--list-devices' in argv else NV12_120_CARD_FORMATS
        info = camera_probe.probe_camera(fake_run)
        self.assertTrue(info['ready'])
        self.assertEqual(info['selected'], {
            'device': '/dev/video0',
            'format': 'NV12',
            'width': 1920,
            'height': 1080,
            'fps': 120,
            'mjpeg_roi': False,
        })

    def test_240hz_card_prefers_hw_nvdec_mjpg_240_and_curates_modes(self):
        def fake_run(argv):
            return OLD_CARD_DEVICES if '--list-devices' in argv else VC009PRO_FORMATS
        info = camera_probe.probe_camera(fake_run)
        self.assertTrue(info['ready'])
        self.assertEqual(info['selected'], {
            'device': '/dev/video0',
            'format': 'MJPG',
            'width': 1920,
            'height': 1080,
            'fps': 240,
            'mjpeg_roi': False,
        })
        ids = [m['id'] for m in info['modes']]
        self.assertEqual(ids[0], 'MJPG:1920x1080:240')
        self.assertIn('NV12:1920x1080:120', ids)
        self.assertIn('MJPG:2560x1440:144', ids)
        self.assertIn('YUY2:1920x1080:60', ids)
        self.assertNotIn('NV12:1920x1080:10', ids)
        found = camera_probe.find_mode(info['modes'], '/dev/video0', 'NV12:1920x1080:120')
        self.assertEqual(found, {
            'device': '/dev/video0',
            'format': 'NV12',
            'width': 1920,
            'height': 1080,
            'fps': 120,
            'mjpeg_roi': False,
        })
        self.assertIsNone(camera_probe.find_mode(info['modes'], '/dev/video0', 'MJPG:9999x9999:60'))

    def test_missing_device_returns_not_ready(self):
        info = camera_probe.probe_camera(lambda argv: 'NVIDIA Tegra Video Input Device:\n\t/dev/media0\n')
        self.assertFalse(info['ready'])
        self.assertIsNone(info['selected'])


if __name__ == '__main__':
    unittest.main()
