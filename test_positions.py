"""Small calibrated traces with known fingertip positions and tracking gaps."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fingering import assign
from hints import apply_hints, tip_position


def frame(t, fret):
    fingers = {}
    for name, f in [('index', fret), ('ring', fret+1)]:
        u = (1-2**(-(f-.45)/12))/(1-2**(-14/12))
        fingers[name] = dict(visible=True, uv=[u, .5], fret=f, confidence=.8,
                             string=2 if name == 'index' else None)
    return dict(mode='manual', source_checksum='abc', time_s=t, fingers=fingers,
                wires=[dict(number=i, supported=True) for i in range(15)])


class PositionTests(unittest.TestCase):
    def test_shift_with_missing_palm_and_same_pitch(self):
        times = [.3, .7, 1.1]
        notes = [dict(start=t, end=t+.2, pitch=69, confidence=.8) for t in times]
        frames = [frame(t+j/30, f) for t, f in zip(times, [5, 10, 5])
                  for j in range(-2, 4)]
        trace = []
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'tips.jsonl'
            path.write_text('\n'.join(map(json.dumps, frames)))
            apply_hints(notes, path, 'abc', 2, trace=trace)
        self.assertEqual(len(trace), len(frames))
        played, dropped = assign(notes)
        self.assertFalse(dropped)
        self.assertEqual([n['fret'] for n in played], [5, 10, 5])
        self.assertEqual([n['position'].get('shift') for n in played], [None, 'up', 'down'])
        self.assertIn((10, 2), played[1]['position']['contacts'])

    def test_shift_overlay_and_gestures_share_clock_and_ignore_lost_tracking(self):
        rows = [frame(i/15, 10) for i in range(9)]
        for row in rows:
            row['hand_fret_range'] = dict(low=9, high=12, confidence=.9, absolute=True)
        rows[6]['tracking_lost'] = True
        observations, trace = [], []
        notes = [dict(start=.5, end=.6, pitch=69, confidence=.9)]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'offset.jsonl'
            path.write_text('\n'.join(map(json.dumps, rows)))
            apply_hints(notes, path, 'abc', 1, .3, observations=observations, trace=trace)
        self.assertAlmostEqual(observations[0]['time_s'], .3)
        self.assertAlmostEqual(trace[0][0], .3)
        self.assertEqual(len(observations), len(trace))
        self.assertEqual(len(trace), 8)
        self.assertNotIn(.7, [t for t, _ in trace])
        result = assign(notes)[0][0]
        self.assertEqual((result['string'], result['fret']), (2, 10))
        self.assertTrue(result['vision_used'])

    def test_only_bridge_short_agreeing_gaps_without_inventing_contacts(self):
        a = ({'index': 6, 'middle': 7}, [('index', 6, 2)])
        b = ({'index': 11, 'middle': 12}, [])
        times = [.86, .90, 1.12, 1.15]
        pos = tip_position(times, [a]*4, 1)
        self.assertTrue(pos['held'])
        self.assertFalse(pos['contacts'])
        self.assertIsNone(tip_position(times, [a,a,b,b], 1))
        self.assertIsNone(tip_position(times, [a]*4, 1.5))

    def test_repeated_contact_can_outweigh_shorter_movement(self):
        first = dict(pitch=69, confidence=.9, start=0, end=.3,
                     position=dict(center=5, held=False, contacts=[(5,1)]))
        second = dict(pitch=69, confidence=.9, start=.4, end=.7,
                      position=dict(center=7.5, held=False, contacts=[(10,2)]))
        self.assertEqual([n['fret'] for n in assign([first, second])[0]], [5,10])


@unittest.skipUnless(Path('out/shifts/TT-0009.json').exists(), 'requires local evaluation output')
class RecordingRegression(unittest.TestCase):
    def test_acoustic_position_shift_and_earlier_scale(self):
        draft = json.loads(Path('out/shifts/TT-0009.json').read_text())
        phrase = [n for n in draft['notes'] if 26.4 < n['start'] < 27.9]
        self.assertTrue(any(n.get('position', {}).get('shift') == 'up'
                            and n['fret'] >= 8 for n in phrase))
        self.assertEqual([n['fret'] for n in draft['notes'] if 7.45 < n['start'] < 8.6],
                         [5, 7, 8])
