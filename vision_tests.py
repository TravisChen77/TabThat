"""Run with .venv-vision/bin/python -m unittest vision_tests."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

import cv2 as cv
import numpy as np

import vision
import vision_web


class GeometryTests(unittest.TestCase):
    def test_small_neck_crop_includes_palm_and_respects_edge(self):
        corners = np.float32([[0, 175], [650, 175], [650, 275], [0, 275]])
        x, y, end_x, end_y = vision.neck_crop(corners, 700, 500)
        self.assertEqual((x, end_x), (0, 700))
        self.assertLess(y, 75)
        self.assertGreater(end_y, 375)

    def test_finger_edge_and_crop_boundary_are_not_wires(self):
        gray = np.full((120, 900), 80, np.uint8)
        gray[:, 480:520] = 220
        hand = np.float32([[480, 0], [520, 0], [520, 120], [480, 120]])
        _, peaks = vision.geometry(gray, vision.RECT, 6)
        self.assertGreater(len(peaks), 0)
        _, peaks = vision.geometry(gray, vision.RECT, 6, [hand])
        self.assertEqual(len(peaks), 0)
        _, peaks = vision.geometry(gray[:, :400], vision.RECT, 6)
        self.assertEqual(len(peaks), 0)

    def estimate(self, matches, x=260, y=50, tip_x=None):
        tracker = vision.Fingers()
        rows = np.array([10, 30, 50, 70, 90, 110])
        board = np.eye(3), vision.grid(6), matches, rows, [True]*6
        points = np.tile(np.float32([x, y+20]), (21, 1))
        points[8] = [x if tip_x is None else tip_x, y]
        for t in [0, .033]:
            _, fingers, region = tracker.update([points], board, 3, 6, t, (1000, 500))
        return fingers['index'], region

    def test_camera_pan_and_zoom_preserve_contact_but_finger_motion_does_not(self):
        for pan, zoom in ((12, 0), (0, .08), (12, .08)):
            tracker = vision.Fingers()
            for i in range(7):
                transform = np.array([[1 + zoom*i, 0., pan*i], [0., 1 + zoom*i, 0.], [0., 0., 1.]])
                board = (np.linalg.inv(transform), vision.grid(6), [True]*7,
                         np.arange(10, 120, 20), [True]*6)
                hand = np.tile(np.float32([260, 70]), (21, 1))
                hand[8] = [260, 50 if i < 6 else 5]
                points = vision.project(transform, hand)
                _, fingers, _ = tracker.update([points], board, 3, 6, i/30, (2000, 500))
                if 0 < i < 6:
                    self.assertEqual(fingers['index']['fret'], 5)
                    self.assertAlmostEqual(fingers['index']['confidence'], .89, delta=.01)
            self.assertEqual(fingers['index']['contact'], 'unknown')

    def test_unknown_with_no_anchors_or_distant_hand(self):
        for matches, y in [([False]*7, 50), ([True]*7, 390)]:
            finger, region = self.estimate(matches, y=y)
            self.assertIsNone(finger['fret'])
            self.assertIsNone(region)

    def test_covered_wire_suppresses_contact_but_keeps_broad_range(self):
        finger, _ = self.estimate([True]*7)
        self.assertEqual(finger['fret'], 5)
        finger, region = self.estimate([True, False, False, True, True, True, False])
        self.assertIsNone(finger['fret'])
        self.assertLessEqual(region['low'], 5)
        self.assertGreaterEqual(region['high'], 5)

    def test_fret_evidence_survives_uncertain_string_and_near_wire_landing(self):
        xs = vision.grid(6)
        x = xs[1] + .94 * (xs[2]-xs[1])
        edge, _ = self.estimate([True]*7, x=x)
        self.assertTrue(edge['near_wire'])
        self.assertEqual(edge['fret'], 5)
        self.assertAlmostEqual(edge['fret_position'], 4.94, places=3)
        self.assertLess(edge['fret_confidence'], .89)
        centered, _ = self.estimate([True]*7, y=50)
        offset, _ = self.estimate([True]*7, y=56.1)
        self.assertIsNone(offset['string'])
        self.assertEqual(offset['fret_confidence'], centered['fret_confidence'])
        self.assertLess(offset['confidence'], centered['confidence'])

    def test_outside_image_rejected_and_missing_hand_not_carried(self):
        finger, _ = self.estimate([True]*7, tip_x=-2)
        self.assertFalse(finger['visible'])
        self.assertIsNone(finger['xy'])
        tracker = vision.Fingers()
        tracker.update([np.ones((21, 2), np.float32)], None, 3, 6, 0, (100, 100))
        points, fingers, region = tracker.update([], None, 3, 6, .03, (100, 100))
        self.assertIsNone(points)
        self.assertIsNone(region)
        self.assertFalse(fingers['index']['visible'])


class VisionWebTests(unittest.TestCase):
    def test_lost_tracking_never_reuses_stale_corners(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / 'blank.mp4'
            out = cv.VideoWriter(str(video), cv.VideoWriter_fourcc(*'mp4v'), 30, (320, 180))
            for _ in range(8):
                out.write(np.zeros((180, 320, 3), np.uint8))
            out.release()
            calibration = folder / 'calibration.json'
            calibration.write_text(json.dumps(dict(frets=[2, 7], first_string=6,
                corners=[[10, 60], [300, 60], [300, 110], [10, 110]])))
            vision.run(SimpleNamespace(video=video, out=folder/'result', calibration=calibration,
                                       pick=None, jsonl_only=True))
            self.assertFalse((folder/'result.mp4').exists())
            rows = [json.loads(line) for line in (folder/'result.jsonl').read_text().splitlines()]
            self.assertEqual(len(rows), 8)
            self.assertTrue(all(r['tracking_lost'] and r['mode'] == 'unknown' for r in rows[1:]))

    def test_late_calibration_keeps_unknown_intro_and_video_identity(self):
        # Real detector, decoder, export and transcode. Requires a macOS desktop GL context.
        client = vision_web.app.test_client()
        headers = {'X-TabThat': 'vision'}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'intro.mp4'
            out = cv.VideoWriter(str(path), cv.VideoWriter_fourcc(*'mp4v'), 30, (320, 180))
            for intensity in [40, 120, 180]:
                out.write(np.full((180, 320, 3), intensity, np.uint8))
            out.release()
            clip = path.read_bytes()
        response = client.post('/upload', headers=headers, data={
            'video': (io.BytesIO(clip), 'intro.mp4')})
        key = response.json['id']
        image = client.get(f'/frame/{key}/1')
        frame = cv.imdecode(np.frombuffer(image.data, np.uint8), cv.IMREAD_GRAYSCALE)
        self.assertAlmostEqual(float(frame.mean()), 120, delta=10)
        self.assertEqual(client.get(f'/frame/{key}/3').status_code, 404)
        data = {'corners': [[10, 60], [300, 60], [300, 110], [10, 110]],
                'frets': [2, 7], 'start_frame': 1}
        response = client.post(f'/analyze/{key}', json=data, headers=headers)
        self.assertEqual(response.status_code, 200, response.data)
        result = response.json['id']
        with client.get(f'/files/{result}/predictions.jsonl') as download:
            rows = [json.loads(line) for line in download.data.splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['source_checksum'], hashlib.md5(clip).hexdigest())
        self.assertEqual(rows[0]['mode'], 'unknown')
        self.assertEqual(rows[1]['mode'], 'manual')
        self.assertTrue(all(r['hand_fret_range'] is None for r in rows))

    def test_editor_timestamp_scales_corners_and_skips_overlay(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / 'sample.mp4'
            writer = cv.VideoWriter(str(video), cv.VideoWriter_fourcc(*'mp4v'), 25, (320, 180))
            for _ in range(4):
                writer.write(np.full((180, 320, 3), 60, np.uint8))
            writer.release()
            config = folder / 'calibration.json'
            config.write_text(json.dumps(dict(
                width=640, height=360, auto_orient=True, time_s=.08, frets=[2, 8],
                corners=[[40, 80], [600, 80], [600, 240], [40, 240]],
            )))
            vision.run(SimpleNamespace(
                video=video, calibration=config, pick=None, no_overlay=True,
                out=folder / 'analysis',
            ))
            self.assertFalse((folder / 'analysis.mp4').exists())
            frames = [json.loads(row) for row in (folder / 'analysis.jsonl').read_text().splitlines()]
            self.assertEqual([f['mode'] for f in frames[:3]], ['unknown', 'unknown', 'manual'])
            self.assertEqual(frames[2]['corners'][0], [20, 40])
            self.assertEqual(frames[2]['corners'][2], [300, 120])
