"""Single-upload adapter tests, no OpenCV or MediaPipe needed."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tabthat.vision import bridge as vision_bridge


class VisionBridgeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / 'input.mov'
        self.source.write_bytes(b'untouched')
        self.data = dict(width=320, height=180, frets=[3, 12], time_s=1.25,
                         corners=[[10, 45], [295, 60], [310, 110], [10, 115]])

    def request(self, **changes):
        return vision_bridge.analyze_video(self.source, json.dumps(self.data | changes))

    def test_preserves_center_clicks_and_accepts_zero_only_for_legacy_wires(self):
        data = self.data | dict(calibration_mode='fret_centers', frets=[1, 19])
        validated = vision_bridge._calibration(json.dumps(data))
        self.assertEqual(validated, data | dict(first_string=6, auto_orient=True))
        legacy = self.data | dict(frets=[0, 19])
        self.assertEqual(vision_bridge._calibration(json.dumps(legacy))['frets'], [0, 19])
        for invalid in [data | dict(frets=[0, 19]), data | dict(calibration_mode='other')]:
            with self.assertRaises(ValueError):
                vision_bridge._calibration(json.dumps(invalid))

    @patch('tabthat.vision.bridge.is_available', return_value=True)
    def test_validated_parameters_and_private_output(self, _):
        def worker(command, **kwargs):
            self.assertEqual(command[1:3], ['-m', 'tabthat.vision.tracker'])
            self.assertEqual(kwargs['cwd'], Path(__file__).resolve().parents[1])
            self.assertGreater(kwargs['timeout'], 0)
            self.assertIn('--no-overlay', command)
            calibration = json.loads(Path(command[command.index('--calibration')+1]).read_text())
            self.assertEqual(calibration, dict(self.data, first_string=1, auto_orient=True))
            output = Path(command[command.index('--out')+1] + '.jsonl')
            output.write_text('{}\n')

        with patch('tabthat.vision.bridge.subprocess.run', side_effect=worker):
            with TemporaryDirectory() as workspace:
                path, warning = vision_bridge.analyze_video(
                    self.source, json.dumps(self.data | dict(first_string=1, out='/not-used', start_frame=100)),
                    workspace=Path(workspace),
                )
                self.assertIsNone(warning)
                self.assertTrue(path.is_file() and path.is_relative_to(workspace))
        self.assertFalse(path.exists())
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), b'untouched')

    @patch('tabthat.vision.bridge.is_available', return_value=True)
    @patch('tabthat.vision.bridge.subprocess.run')
    def test_invalid_geometry_and_bad_values(self, launch, _):
        for change in [dict(frets=[3, 20]), dict(frets=[3, 3]), dict(frets=[True, 2]), dict(time_s=-1),
                       dict(time_s=float('nan')), dict(first_string=3), dict(width=0),
                       dict(height=80), dict(corners=[None]*4),
                       dict(corners=[[0, 0], [10, 10], [0, 10], [10, 0]])]:
            with self.subTest(change=change):
                path, message = self.request(**change)
                self.assertIsNone(path)
                self.assertIn('Audio only', message)
        launch.assert_not_called()

    @patch('tabthat.vision.bridge.is_available', return_value=True)
    def test_worker_timeout_or_failure_returns_audio_only(self, _):
        for failure in [subprocess.TimeoutExpired('vision.py', 1),
                        subprocess.CalledProcessError(1, ['vision.py']), OSError('failed')]:
            with patch('tabthat.vision.bridge.subprocess.run', side_effect=failure):
                self.assertIsNone(self.request()[0])
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])

    @patch('tabthat.vision.bridge.is_available', return_value=False)
    def test_absent_environment_returns_audio_only(self, _):
        path, message = self.request()
        self.assertIsNone(path)
        self.assertIn('Audio only', message)
