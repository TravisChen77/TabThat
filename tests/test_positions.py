"""Small calibrated traces with known fingertip positions and tracking gaps."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tabthat.fingering import assign
from tabthat.hints import apply_hints, tip_position


def frame(t, fret):
    fingers = {}
    for name, f in [('index', fret), ('ring', fret+1)]:
        u = (1-2**(-(f-.45)/12))/(1-2**(-14/12))
        fingers[name] = dict(visible=True, uv=[u, .5], fret=f, confidence=.8,
                             string=2 if name == 'index' else None)
    return dict(mode='manual', source_checksum='abc', time_s=t, fingers=fingers,
                wires=[dict(number=i, supported=True) for i in range(15)])


class PositionTests(unittest.TestCase):
    def test_landing_just_after_attack_guides_without_constraining_or_bridging_loss(self):
        from tabthat.fingering import physical_bounds

        rows = [dict(time_s=i/30, mode='manual', source_checksum='abc',
                     wires=[dict(number=j, supported=True) for j in range(15)],
                     hand_fret_range=dict(method='fingertips', low=9, high=11,
                                          absolute=True, confidence=.8) if i >= 4 else None)
                for i in range(8)]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'landing.jsonl'
            for lost in (False, True):
                rows[3]['tracking_lost'] = lost
                path.write_text('\n'.join(map(json.dumps, rows)))
                note = dict(start=.129, end=.3, pitch=69, confidence=.9)
                apply_hints([note], path, 'abc', 1)
                self.assertIsNone(physical_bounds(note))
                if lost:
                    self.assertNotIn('hand_range', note)
                else:
                    self.assertEqual(note['position']['center'], 10)
                    self.assertFalse(note['position']['contacts'])
                    self.assertTrue(note['inferred_range'])

    def test_legacy_palm_and_projected_tips_cannot_exclude_a_pitch(self):
        # Neither a legacy palm estimate nor raw UV points prove that a
        # higher note at fret 8 was impossible. A measured 6–7 span does.
        palm = dict(low=3.2, high=6.7, center=4.95, confidence=.95, absolute=True)
        direct = dict(method='fingertips', low=6, high=7, center=6.5,
                      confidence=.95, absolute=True)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'tips.jsonl'
            for span in (palm, None, direct):
                with self.subTest(span=span):
                    rows = [frame(.5+i/30, 6) for i in range(-4, 5)]
                    for row in rows:
                        row['hand_fret_range'] = span
                        if span is None:
                            row['landmarks'] = []
                    path.write_text('\n'.join(map(json.dumps, rows)))
                    n = dict(start=.5, end=.8, pitch=72, confidence=.9)
                    apply_hints([n], path, 'abc', 1)
                    played, dropped = assign([n])
                    if span is direct:
                        self.assertFalse(played)
                        self.assertEqual(dropped[0]['physical_bounds'], (6, 7))
                    else:
                        self.assertFalse(dropped)
                        self.assertTrue(played[0]['vision_used'])
                        self.assertNotIn('physical_bounds', played[0])
                        self.assertEqual(played[0]['fret'], 8)

    def test_moving_fingers_can_rank_positions_without_discarding_fast_notes(self):
        rows = []
        for i in range(8):
            row = frame(i/30, 6)
            for finger in row['fingers'].values():
                finger.update(physical_fret=finger['fret'], range_supported=False,
                              contact='unknown', string=None)
            row['hand_fret_range'] = dict(method='fingertips', low=6, high=7,
                                          confidence=.5, absolute=True)
            rows.append(row)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'moving.jsonl'
            for one_stable_fret in (False, True):
                with self.subTest(one_stable_fret=one_stable_fret):
                    for row in rows:
                        row['fingers']['index']['range_supported'] = one_stable_fret
                        row['hand_fret_range']['confidence'] = .65 if one_stable_fret else .5
                    path.write_text('\n'.join(map(json.dumps, rows)))
                    n = dict(start=.1, end=.2, pitch=72, confidence=.8)
                    apply_hints([n], path, 'abc', 1)
                    notes, dropped = assign([n])
                    self.assertFalse(dropped)
                    self.assertTrue(notes[0]['vision_used'])
                    self.assertNotIn('physical_bounds', notes[0])
                    self.assertNotIn('vision_contact', notes[0])

    def test_use_the_span_visible_at_the_attack_even_if_the_next_frame_is_closer(self):
        from tabthat.fingering import physical_bounds

        rows = []
        for i in range(7):
            low = 6 if i < 4 else 10
            row = frame(i/30, low)
            row['hand_fret_range'] = dict(method='fingertips', absolute=True, confidence=.65,
                                          low=low, high=low+2)
            rows.append(row)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'span.jsonl'
            for lost, expected in [(False, (6, 8)), (True, None)]:
                rows[3]['tracking_lost'] = lost
                path.write_text('\n'.join(map(json.dumps, rows)))
                note = dict(start=.129, end=.3, pitch=62, confidence=.9)
                apply_hints([note], path, 'abc', 1)
                self.assertEqual(physical_bounds(note), expected)

    def test_two_observed_frames_constrain_a_strum_without_string_evidence(self):
        for score in [.5, .65, .9]:
            rows = [dict(time_s=i/30, mode='manual', source_checksum='abc',
                         wires=[dict(number=j, supported=True) for j in range(13)],
                         hand_fret_range=dict(method='fingertips', low=6, high=8,
                                              confidence=score, absolute=True) if i in (15, 16) else None)
                    for i in range(10, 21)]
            notes = [dict(start=.5+i*.01, end=.8, pitch=p, confidence=.9)
                     for i, p in enumerate((50, 54, 57, 61, 66))]
            with TemporaryDirectory() as tmp:
                path = Path(tmp)/'span.jsonl'
                path.write_text('\n'.join(map(json.dumps, rows)))
                apply_hints(notes, path, 'abc', 1)
            played, review = assign(notes)
            self.assertEqual(len(played), 3)
            self.assertTrue(all(n['physical_bounds'] == (6, 8) for n in played + review))
            self.assertTrue(all(n['fret'] in (0, 6, 7, 8) for n in played))
            self.assertTrue(all(n['range_conflict'] for n in review))

    def test_partial_view_cannot_tighten_direct_tip_span(self):
        from tabthat.fingering import physical_bounds

        rows = []
        for i in range(11):
            row = frame(.5+(i-5)/30, 6)
            for finger in row['fingers'].values():
                finger.update(contact='possible', physical_fret=finger['fret'], range_supported=True)
            row['fingers']['pinky'] = dict(visible=True, uv=[.55, .5], physical_fret=8,
                                          range_supported=False, contact='unknown')
            row['hand_fret_range'] = dict(method='fingertips', low=6, high=8,
                                          confidence=.65, absolute=True)
            rows.append(row)

        def read():
            note = dict(start=.5, end=.8, pitch=62, confidence=.9)
            with TemporaryDirectory() as tmp:
                path = Path(tmp)/'tips.jsonl'
                path.write_text('\n'.join(map(json.dumps, rows)))
                apply_hints([note], path, 'abc', 1)
            self.assertTrue(note['contact_details'])
            return physical_bounds(note)

        # The full measured span persists even if just frets 6 and 7 have
        # individually supported contacts. Confidence cannot remove fret 8.
        self.assertEqual(read(), (6, 8))
        for i in [4, 5]:
            rows[i]['hand_fret_range']['confidence'] = .9
        self.assertEqual(read(), (6, 8))
        rows[6]['hand_fret_range']['confidence'] = .9
        self.assertEqual(read(), (6, 8))
        rows[5]['hand_fret_range']['confidence'] = .65
        self.assertEqual(read(), (6, 8))
        for i in [4, 6]:
            rows[i]['hand_fret_range'] = None
        self.assertIsNone(read())

    def test_persistent_physical_tips_narrow_a_wider_hand_estimate(self):
        rows = []
        for i in range(11):
            row = frame(.5 + (i-5)/30, 6)
            row['fingers']['ring'] = frame(row['time_s'], 7)['fingers']['ring']
            row['hand_fret_range'] = dict(low=5, high=8.5, confidence=.9, absolute=True)
            rows.append(row)

        def place():
            notes = [dict(pitch=64, start=.5, end=.8, confidence=.9)]
            with TemporaryDirectory() as tmp:
                path = Path(tmp)/'range.jsonl'
                path.write_text('\n'.join(map(json.dumps, rows)))
                apply_hints(notes, path, 'abc', 1)
            return assign(notes)[0][0]

        n = place()
        self.assertEqual(n['physical_bounds'], (6, 8))
        self.assertEqual((n['string'], n['fret']), (1, 0))
        # Seeing the second fingertip in only one frame is insufficient.
        for i, row in enumerate(rows):
            if i != 5:
                row['fingers'].pop('ring')
        self.assertEqual(place()['physical_bounds'], (5, 8))

    def place(self, changes, *, next_attack=.75):
        rows = []
        for i in range(-5, 6):
            row = frame(.5+i/30, 5)
            row['fingers'].pop('ring')
            row['fingers']['index'].update(contact='possible', confidence=.89)
            row['strings'] = [dict(number=j, supported=True) for j in range(6, 0, -1)]
            row['hand_fret_range'] = dict(low=4, high=7.5, confidence=.9, absolute=True)
            changes(i, row, row['fingers']['index'])
            rows.append(row)
        notes = [dict(start=t, end=end, pitch=pitch, confidence=.9) for t, end, pitch in
                 [(.25, .5, 40), (.5, next_attack, 64), (next_attack, 1., 40)]]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'contacts.jsonl'
            path.write_text('\n'.join(map(json.dumps, rows)))
            apply_hints(notes, path, 'abc', 1)
        return assign(notes)[0][1]

    def test_one_obscured_wire_or_late_landing_does_not_erase_the_fret(self):
        def obscure(i, row, finger):
            row['wires'][4]['supported'] = False

        def landing(i, row, finger):
            if i <= 0:
                finger.update(contact='unknown', fret=None, string=None, confidence=0.)

        for change in (obscure, landing):
            n = self.place(change)
            self.assertEqual((n['string'], n['fret']), (2, 5))
            self.assertTrue(n['vision_contact']['reasons'])
            self.assertLess(n['vision_contact']['score'], .89)
        self.assertNotIn('vision_contact', self.place(landing, next_attack=.6))

    def test_never_use_contacts_across_loss_or_from_another_finger(self):
        def lost(i, row, finger):
            row['tracking_lost'] = i == 0

        def swap(i, row, finger):
            if i:
                row['fingers']['middle'] = row['fingers'].pop('index')

        for change in (lost, swap):
            self.assertNotIn('vision_contact', self.place(change))

    def test_extra_hovering_finger_cannot_promote_two_of_five_frames(self):
        for extra in (False, True):
            def change(i, row, finger):
                if i not in (0, 1):
                    finger.update(contact='unknown', confidence=0., fret=None, string=None)
                if extra:
                    row['fingers']['middle'] = dict(visible=True, contact='unknown',
                                                    confidence=0., uv=[.315, .5])
            n = self.place(change)
            self.assertNotIn('vision_contact', n)
            self.assertEqual((n['string'], n['fret']), (1, 0))

    def test_reliable_fret_with_unknown_or_jittering_string(self):
        for value in (None, 1, 'jitter'):
            def change(i, row, finger):
                finger.update(fret_confidence=.89, confidence=.664,
                              string=(1 if i % 2 else 2) if value == 'jitter' else value)
            n = self.place(change)
            self.assertEqual((n['string'], n['fret']), (2, 5))
            self.assertLess(n['vision_contact']['string_score'], .664)
            self.assertNotIn('placement_conflict', n)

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


EVAL_DIR = Path(os.getenv('TABTHAT_EVAL_DIR', 'out/shifts'))


@unittest.skipUnless((EVAL_DIR/'TT-0009.json').exists(), 'requires local evaluation output')
class RecordingRegression(unittest.TestCase):
    def test_acoustic_position_shift_and_earlier_scale(self):
        draft = json.loads((EVAL_DIR/'TT-0009.json').read_text())
        phrase = [n for n in draft['notes'] if 26.4 < n['start'] < 27.9]
        self.assertTrue(any(n.get('position', {}).get('shift') == 'up'
                            and n['fret'] >= 8 for n in phrase))
        self.assertEqual([n['fret'] for n in draft['notes'] if 7.45 < n['start'] < 8.6],
                         [5, 7, 8])

    @unittest.skipUnless(os.getenv('TABTHAT_EVAL_DIR'), 'requires a fresh evaluation')
    def test_fast_passage_coverage(self):
        draft = json.loads((EVAL_DIR/'TT-0010.json').read_text())
        starts = [n['start'] for n in draft['notes'] if 12 <= n['start'] < 14]
        # Coverage regression only. The recording has no verified reference.
        self.assertGreaterEqual(len(starts), 14)
        self.assertLess(max(b - a for a, b in zip(starts, starts[1:])), .25)
