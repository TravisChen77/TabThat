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

from tabthat.vision import tracker as vision
from tabthat.vision import web as vision_web


class GeometryTests(unittest.TestCase):
    def track_hand(self, tracker, frame, *shapes, pan=0, matches=None):
        xs = vision.grid(12)
        board = (np.array([[1., 0., -pan], [0., 1., 0.], [0., 0., 1.]]),
                 xs, matches or [True]*13, vision.STRING_ROWS, [True]*6)
        hands = []
        for shape in shapes:
            center = np.mean([xs[f] for f in shape if f]) + pan
            hand = np.tile(np.float32([center, 165]), (21, 1))
            for j, (tip, fret) in enumerate(zip(vision.TIPS.values(), shape)):
                if fret:
                    x, y = xs[fret-1:fret+1].mean() + pan, vision.STRING_ROWS[j+1]
                    hand[tip-2:tip] = [x, y+22]
                    hand[tip] = [x, y]
            hands.append(hand)
        return tracker.update(hands, board, 0, 6, frame/30, (1350, 250))

    def test_follows_fretting_hand_through_camera_motion_and_detector_reordering(self):
        tracker = vision.Fingers()
        fretting, picking = (1, 1, 2, 3), (5, 5, 5, 5)
        self.track_hand(tracker, 0, picking, fretting)
        for i in range(1, 6):
            order = (fretting, picking) if i % 2 else (picking, fretting)
            _, fingers, region = self.track_hand(tracker, i, *order, pan=60*i)
            self.assertEqual([f['fret'] for f in fingers.values()], list(fretting))
            self.assertEqual((region['low'], region['high']), (1, 3))
        # Without history, equally plausible hands must not yield a guess.
        pts, _, region = self.track_hand(vision.Fingers(), 0, fretting, (8, 9, 10, 11))
        self.assertIsNone(pts)
        self.assertIsNone(region)

    def test_actual_finger_span_and_no_lock_during_shift_or_after_loss(self):
        tracker = vision.Fingers()
        for i, shape in enumerate([(6, 6, 7, 8)]*3 + [(9, 10, 11, 12)]*2):
            _, fingers, region = self.track_hand(tracker, i, shape)
            self.assertEqual((region['low'], region['high']), (min(shape), max(shape)))
            if i in (0, 3):
                self.assertLess(region['confidence'], .85)
                self.assertTrue(all(f['contact'] == 'unknown' for f in fingers.values()))
            else:
                self.assertGreaterEqual(region['confidence'], .85)
        self.assertIsNone(self.track_hand(tracker, 5)[2])
        _, fingers, region = self.track_hand(tracker, 6, (9, 10, 11, 12))
        self.assertLess(region['confidence'], .85)
        self.assertTrue(all(not f['range_supported'] for f in fingers.values()))

    def test_lone_tip_and_hidden_endpoint_cannot_create_a_strong_range(self):
        for shape, hidden in [((6, None, None, None), ()), ((6, 6, 7, 8), (7, 8))]:
            tracker = vision.Fingers()
            for i in range(4):
                _, _, region = self.track_hand(tracker, i, shape,
                    matches=[j not in hidden for j in range(13)])
            self.assertLess(region['confidence'], .85)

    def test_measured_6_to_8_reaches_the_tab_and_the_video_at_the_same_time(self):
        from tabthat.fingering import assign
        from tabthat.hints import apply_hints

        tracker = vision.Fingers()
        rows = []
        for i in range(12):
            _, fingers, hand = self.track_hand(tracker, i, (6, 6, 7, 8))
            rows.append(dict(time_s=i/30, source_checksum='abc', mode='manual',
                frame_size=[1350, 250], fingers=fingers, hand_fret_range=hand,
                wires=[dict(number=j, supported=True, line=[[x, 0], [x, 120]])
                       for j, x in enumerate(vision.grid(12))],
                strings=[dict(number=j, supported=True) for j in range(1, 7)]))
        notes = [dict(start=.5, end=.8, pitch=62, confidence=.9)]
        tracking = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'hand.jsonl'
            path.write_text('\n'.join(map(json.dumps, rows)))
            apply_hints(notes, path, 'abc', 1, offset=.3, tracking=tracking)
        self.assertEqual(tracking[6][0], .5)
        pose = tracking[6][1]
        self.assertEqual(pose['span'], [6, 8])
        self.assertEqual(pose['tips']['ring'][2], 7)
        self.assertAlmostEqual(pose['band'][0][0], vision.grid(12)[5]/1350, places=4)
        self.assertAlmostEqual(pose['band'][1][0], vision.grid(12)[8]/1350, places=4)
        for capo in [0, 2]:
            played, dropped = assign(notes, capo)
            self.assertFalse(dropped)
            self.assertEqual(played[0]['physical_bounds'], (6, 8))
            self.assertEqual((played[0]['string'], played[0]['fret']), (3, 7-capo))

    def test_fret_center_calibration_includes_both_end_spaces_under_perspective(self):
        quad = np.float32([[80, 170], [985, 80], [961, 230], [75, 270]])
        for first, last in [(1, 19), (3, 12), (6, 8), (18, 19)]:
            xs = vision.grid(last - first + 1)
            left, right = xs[:2].mean(), xs[-2:].mean()
            for corners in (quad, quad[[1, 0, 3, 2]]):
                transform = cv.getPerspectiveTransform(vision.RECT, corners)
                clicks = vision.project(transform, [[left, 9], [right, 9], [right, 111], [left, 111]])
                start, count, expanded = vision.calibration_board(
                    dict(frets=[first, last], calibration_mode='fret_centers'), clicks)
                self.assertEqual((start, start+count), (first-1, last))
                np.testing.assert_allclose(expanded, corners, atol=.001)
        start, count, legacy = vision.calibration_board(dict(frets=[3, 12]), quad)
        self.assertEqual((start, count), (3, 9))
        np.testing.assert_array_equal(legacy, quad)

    def test_both_e_strings_and_outer_frets_are_measured(self):
        gray = np.full((260, 1100), 35, np.uint8)
        xs = vision.grid(10) + 100
        for x in xs:
            cv.line(gray, (round(x), 50), (round(x), 190), 205, 2)
        for y in range(60, 181, 24):
            cv.line(gray, (90, y), (1010, y), 230, 1)
        a, b = xs[:2].mean(), xs[-2:].mean()
        first, count, quad = vision.calibration_board(
            dict(frets=[3, 12], calibration_mode='fret_centers'),
            np.float32([[a, 60], [b, 60], [b, 180], [a, 180]]))
        board, _ = vision.geometry(gray, quad, count)
        self.assertTrue(all(board[2]))
        self.assertTrue(all(board[4]))
        for x, expected in [(a, 3), (b, 12)]:
            for string, y in enumerate(range(60, 181, 24)):
                hand = np.tile(np.float32([x, y+20]), (21, 1))
                hand[8] = [x, y]
                tracker = vision.Fingers()
                for t in [0, .033]:
                    _, fingers, _ = tracker.update([hand], board, first, 6, t, (1100, 260))
                tip = fingers['index']
                self.assertEqual((tip['fret'], tip['string']), (expected, 6-string))

    def test_camera_motion_with_an_occluding_hand(self):
        image = np.full((340, 1240), 30, np.uint8)
        image[99:241, 128:1067] = np.random.default_rng(2).integers(
            61, 80, size=(142, 939), dtype=np.uint8)
        for x in vision.grid(12)+150:
            cv.line(image, (round(x), 100), (round(x), 240), 210, 2)
        for y in vision.STRING_ROWS+110:
            cv.line(image, (135, round(y)), (1065, round(y)), 230, 1)
        initial = vision.RECT + np.float32([150, 110])
        hand = np.float32([[520, 142], [650, 148], [710, 288], [506, 270]])
        quad = initial.copy()
        for i in range(12):
            affine = cv.getRotationMatrix2D((600, 170), .3*i, 1+.003*i)
            affine[:, 2] += [3*i, i]
            mat = np.vstack([affine, [0, 0, 1]])
            current = cv.warpAffine(image, affine, (1240, 340))
            moving = vision.project(mat, hand + np.float32([4*i, 0]))
            cv.fillConvexPoly(current, np.int32(moving), 113)
            if i:
                quad = vision.motion(previous, current, quad, [occlusion])
                self.assertIsNotNone(quad)
                np.testing.assert_allclose(quad, vision.project(mat, initial), atol=2)
            previous, occlusion = current, moving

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
                'frets': [2, 7], 'start_frame': 1, 'calibration_mode': 'fret_centers'}
        for invalid in [dict(frets=[0, 7]), dict(calibration_mode='unknown')]:
            bad = client.post(f'/analyze/{key}', json=data | invalid, headers=headers)
            self.assertEqual(bad.status_code, 400)
        response = client.post(f'/analyze/{key}', json=data, headers=headers)
        self.assertEqual(response.status_code, 200, response.data)
        result = response.json['id']
        with client.get(f'/files/{result}/calibration.json') as download:
            self.assertEqual(json.loads(download.data)['calibration_mode'], 'fret_centers')
        with client.get(f'/files/{result}/predictions.jsonl') as download:
            rows = [json.loads(line) for line in download.data.splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]['source_checksum'], hashlib.md5(clip).hexdigest())
        self.assertEqual(rows[0]['mode'], 'unknown')
        self.assertEqual(rows[1]['mode'], 'manual')
        self.assertEqual(rows[1]['frame_size'], [320, 180])
        self.assertEqual([w['number'] for w in rows[1]['wires']], list(range(1, 8)))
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
