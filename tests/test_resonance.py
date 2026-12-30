"""Regression tests for false chords in a single-note run."""
import unittest

import numpy as np

from tabthat.detect import flag_resonance
from tabthat.fingering import assign
from tabthat.pipeline import render


class ResonanceTests(unittest.TestCase):
    def setUp(self):
        self.rate = 22050
        self.audio = np.zeros(self.rate*3)
        self.events = []
        for i, pitch in enumerate([64, 66, 67, 69]):
            self.pluck(.3+.4*i, pitch, [.6, .2, .16])

    def pluck(self, start, pitch, levels, strength=.72, decay=3):
        self.events.append(dict(start=start, end=start+.36, pitch=pitch, confidence=strength))
        hz = 440 * 2**((pitch-69)/12)
        pos = round(start*self.rate)
        t = np.arange(len(self.audio)-pos)/self.rate
        for i, weight in enumerate(levels):
            self.audio[pos:] += weight * np.exp(-decay*t)*np.sin(2*np.pi*(i+1)*hz*t)

    def check_events(self):
        flag_resonance(self.events, self.audio, self.rate)
        return [n for n in self.events if 'reason' not in n]

    def test_strong_second_partial_and_weak_bass_resonance(self):
        self.pluck(1.9, 71, [.35, 1., .85, .12, .3], strength=.62)
        self.pluck(1.89, 83, [], strength=.32)
        self.pluck(1.91, 55, [.32], strength=.36, decay=17)
        self.pluck(1.92, 45, [.4], strength=.40, decay=16)
        self.pluck(2.3, 72, [1., .35, .4])
        kept = self.check_events()
        self.assertEqual([n['pitch'] for n in kept], [64, 66, 67, 69, 71, 72])
        played, _ = assign(kept)
        self.assertEqual([(n['string'], n['fret']) for n in played[-2:]], [(1, 7), (1, 8)])

    def test_real_fret_19_jump_and_quiet_chord_voice_survive(self):
        self.pluck(1.9, 83, [.6, .35, .23], strength=.41)
        self.pluck(2.3, 71, [.4, 1., .9, .12, .3])
        self.pluck(2.3, 83, [.7, .4, .5], strength=.38)
        self.pluck(2.3, 45, [.45, .25, .2], strength=.37)
        kept = self.check_events()
        self.assertEqual(len(kept), len(self.events))
        self.assertEqual(assign(kept)[0][4]['fret'], 19)

    def test_independent_octave_attack_in_a_run_is_preserved(self):
        self.pluck(1.9, 71, [.4, 1., .9, .12, .3])
        self.pluck(1.9, 83, [.7, .4, .6], strength=.38)
        self.assertEqual(len(self.check_events()), len(self.events))

    def test_notation_width_alignment_and_highlights(self):
        notes = [
            dict(start=.1, string=1, fret=10, technique='bend', bend_semitones=1.5, confidence=.3),
            dict(start=.1, string=2, fret=12, technique='harmonic'),
            dict(start=.5, string=1, fret=12, technique='hammer_on'),
            dict(start=.8, string=1, fret=9, technique='pull_off', confidence=.2),
        ]
        result = render(notes, [])
        lines = result['tab'].splitlines()
        self.assertEqual(len(set(map(len, lines))), 1)
        self.assertIn('10b11.5-h12-p9-', lines[0])
        self.assertIn('<12>', lines[1])
        for mark, expected in zip(result['highlights'], ['10b11.5', 'p9'], strict=True):
            row, col, width = mark
            self.assertEqual(lines[row][col:col+width], expected)


class OpenPitchTests(unittest.TestCase):
    def test_quiet_cluster_after_break_and_a_genuine_ending(self):
        from tabthat.detect import flag_open_resonance
        rate = 22050
        t = np.arange(3*rate)/rate
        for level, expected in [(.02, 2), (.55, 0)]:
            audio = (t < 1.3)*np.sin(2*np.pi*440*t)
            notes = [dict(pitch=69, start=.1, end=1.3, confidence=.8)]
            for i, (p, freq) in enumerate([(59, 247), (55, 196)]):
                start = 2.1+i*.08
                audio += level*np.sin(2*np.pi*freq*t)*(t > start)*(t < start+.2)
                notes.append(dict(pitch=p, start=start, end=start+.2, confidence=.51))
            flag_open_resonance(notes, audio, rate)
            self.assertEqual(sum('reason' in n for n in notes), expected)

    def test_weak_open_pitch_requires_an_independent_attack(self):
        from tabthat.detect import flag_open_resonance
        rate = 22050
        t = np.arange(rate)/rate
        for capo in [0, 3]:
            hz = 110 * 2**(capo/12)
            for picked in [False, True]:
                audio = np.sin(2*np.pi*3*hz*t)*(t > .3)
                audio += (.6 if picked else .04)*np.sin(2*np.pi*hz*t)*(t > .3)
                bass = dict(pitch=45+capo, start=.3, end=.6, confidence=.34)
                lead = dict(pitch=64+capo, start=.3, end=.7, confidence=.72)
                flag_open_resonance([bass, lead], audio, rate, capo)
                self.assertEqual('reason' in bass, not picked)
                self.assertNotIn('reason', lead)

    def test_legitimate_open_unison_survives_without_visual_support(self):
        from tabthat.detect import flag_open_resonance
        rate = 22050
        t = np.arange(rate)/rate
        audio = np.sin(2*np.pi*330*t)*(t > .3)
        note = dict(pitch=64, start=.3, end=.7, confidence=.41)
        flag_open_resonance([note], audio, rate)
        self.assertEqual(assign([note])[0][0]['fret'], 0)

    def test_repeated_hand_support_favors_a_fretted_equivalent(self):
        from tabthat.hints import apply_hints
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        frame = dict(mode='manual', source_checksum='abc', hand_fret_range=dict(low=3, high=6, absolute=True, confidence=.52),
                     wires=[dict(number=j, supported=True) for j in (1, 3, 5, 7)])
        with TemporaryDirectory() as folder:
            source = Path(folder)/'hand.jsonl'
            for size, expected in [(2, (1, 0)), (5, (2, 5))]:
                events = [dict(pitch=64, start=.2, end=.7, confidence=.7)]
                source.write_text('\n'.join(json.dumps(dict(frame, time_s=.14+j*.03))
                                            for j in range(size)))
                apply_hints(events, source, 'abc', 1.)
                played, _ = assign(events)
                self.assertEqual((played[0]['string'], played[0]['fret']), expected)
                self.assertIn(dict(string=1, fret=0), played[0]['candidates'])
