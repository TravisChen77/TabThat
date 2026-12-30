"""Generated slide trajectories, export round trips and reach limits."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from mido import MidiFile
import numpy as np
from scipy.io.wavfile import write

from tabthat.exports import Performance
from tabthat.fingering import assign
from tabthat.pipeline import render, transcribe
from tabthat.sheet import musicxml, engrave
from tabthat.slides import recover_slides
from tabthat.techniques import analyze
from tests.test_sheet import draft, event
from tests.test_techniques import RATE, frames, tone


def glides(pitches, partials=(.37, 1, .41, .24)):
    """Hold each pitch for 240 ms and travel to the next in 250 ms."""
    starts = .15 + .49*np.arange(len(pitches))
    t = np.arange(round(RATE*(starts[-1]+.39))) / RATE
    times = np.column_stack((starts, starts+.24)).ravel()
    midi = np.interp(t, times, np.repeat(pitches, 2))
    phase = 2*np.pi*np.cumsum(440*2**((midi-69)/12)) / RATE
    signal = sum(a*np.sin(h*phase) for h, a in enumerate(partials, 1))
    envelope = np.clip(np.minimum(t-.15, times[-1]-t)/.012, 0, 1)
    noise = np.random.default_rng(4).normal(0, .015, len(t))
    return ((signal*envelope+noise)*9000).astype('int16')


class SlideTests(unittest.TestCase):
    def test_slide_reversals_with_loud_octaves_end_to_end(self):
        with TemporaryDirectory() as folder:
            wav = Path(folder)/'glides.wav'
            for pitches in ([48, 57, 48], [55, 66, 55], [61, 71, 60], [62, 52, 62], [65, 73, 65]):
                for partials in ((.37, 1, .41, .24), (1, .5, .3)):
                    with self.subTest(pitches=pitches, partials=partials):
                        write(wav, RATE, glides(pitches, partials))
                        notes = transcribe(wav)['notes']
                        self.assertEqual([n['pitch'] for n in notes], pitches)
                        self.assertEqual(len({n['string'] for n in notes}), 1)
                        for n, time in zip(notes, (.15, .64, 1.13)):
                            self.assertAlmostEqual(n['start'], time, delta=.05)
                        for prev, n in zip(notes, notes[1:]):
                            up = prev['pitch'] < n['pitch']
                            self.assertEqual(n['technique'], 'slide_up' if up else 'slide_down')
                            self.assertLess(prev['start'], n['glide_start'])
                            self.assertLess(n['glide_start'], n['start'])

    def test_preserve_chord_or_strong_octave_during_glide(self):
        audio = glides([48, 57, 48])
        for pitch in (53, 60):
            notes = [dict(start=.15, end=.37, pitch=p, confidence=.87) for p in (48, pitch)]
            original = [n.copy() for n in notes]
            recover_slides(notes, audio, RATE)
            self.assertEqual(notes, original)

    def test_split_attack_and_weak_octave_remain_reviewable(self):
        notes = [dict(start=.15, end=.25, pitch=48, confidence=.8),
                 dict(start=.25, end=.38, pitch=48, confidence=.5),
                 dict(start=.16, end=.36, pitch=60, confidence=.3)]
        recover_slides(notes, glides([48, 57, 48]), RATE)
        played = [n for n in notes if 'reason' not in n]
        self.assertEqual([n['pitch'] for n in played], [48, 57, 48])
        self.assertEqual([n['pitch'] for n in notes if 'reason' in n], [48, 60])
        self.assertEqual(played[0]['confidence'], .8)
        self.assertTrue(played[1]['contour_only'])
        self.assertLess(played[1]['confidence'], .5)

    def test_preserve_new_pick_on_the_same_pitch(self):
        audio = glides([48, 57, 48])
        trough = slice(round(.215*RATE), round(.295*RATE))
        audio[trough] = audio[trough]*.2
        notes = [dict(start=.15, end=.23, pitch=48, confidence=.8),
                 dict(start=.29, end=.38, pitch=48, confidence=.8)]
        recover_slides(notes, audio, RATE)
        self.assertEqual([n['start'] for n in notes if 'reason' not in n and n['start'] < .4],
                         [.15, .29])

    def test_separate_picks_are_not_a_slide(self):
        audio = np.zeros(RATE)
        notes = []
        for i, pitch in enumerate([48, 57, 48]):
            start = .1 + .3*i
            tone(audio, start, .23, pitch)
            notes.append(dict(start=start, end=start+.23, pitch=pitch, confidence=.9))
        original = [n.copy() for n in notes]
        recover_slides(notes, audio, RATE)
        self.assertEqual(notes, original)

    def test_open_string_landing_needs_sideways_motion_to_become_a_bend(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .7, 62, bend=2)
        trace = list(frames(.15, .9, lambda t: (6.55, 3+float(np.clip((t-.33)/.22, 0, 1)))))
        with TemporaryDirectory() as folder:
            wav = Path(folder)/'bend.wav'
            write(wav, RATE, (audio*16000).astype('int16'))
            for video in (trace, []):
                notes = [dict(start=.47, end=.85, pitch=64, string=1, fret=0, confidence=.6)]
                analyze(wav, notes, 0, video)
                n = notes[0]
                if video:
                    self.assertEqual((n['string'], n['fret'], n.get('technique')), (3, 7, 'bend'))
                    self.assertEqual(n['bend_semitones'], 2)
                else:
                    self.assertEqual((n['string'], n['fret']), (1, 0))

    def test_fretted_motion_distinguishes_short_slide_from_bend(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .65, 69, bend=3)
        trace = list(frames(.2, .85, lambda t: (4.55+3*float(np.clip((t-.33)/.22, 0, 1)), 1)))
        with TemporaryDirectory() as folder:
            wav = Path(folder)/'slide.wav'
            write(wav, RATE, (audio*16000).astype('int16'))
            for video in (trace, []):
                notes = [event(.2, .43, 5), event(.55, .85, 8)]
                for n in notes:
                    n.pop('technique')
                analyze(wav, notes, 0, video)
                if video:
                    self.assertEqual(notes[1]['technique'], 'slide_up')
                    self.assertEqual(notes[1]['technique_source'], 'audio+video')
                else:
                    self.assertFalse(any(n.get('technique') == 'slide_up' for n in notes))

    def test_both_directions_and_wide_midi_glides(self):
        notes = [event(0, .4, 2), event(.4, .8, 15, 'slide_up'), event(.8, 1.2, 4, 'slide_down')]
        score = Performance(**draft(notes))
        self.assertIn('/15', render(notes, [])['tab'])
        self.assertIn('\\4', render(notes, [])['tab'])
        xml = musicxml(score)
        self.assertEqual([s.get('type') for s in ElementTree.fromstring(xml).findall('.//notations/slide')],
                         ['start', 'stop', 'start', 'stop'])
        self.assertTrue(engrave(xml, 900))
        wheels = [m.pitch for m in MidiFile(file=BytesIO(score.midi())).tracks[0] if m.type=='pitchwheel']
        self.assertLess(min(wheels), 0)
        self.assertGreater(max(wheels), 0)
        self.assertEqual(wheels[-1], 0)

    def test_invalid_and_impossible_positions(self):
        for start, end in [(0, 5), (5, 0), (5, 5), (7, 5)]:
            with self.assertRaises(ValueError):
                Performance(**draft([event(0, .4, start), event(.4, .8, end, 'slide_up')]))
        with self.assertRaises(ValueError):
            Performance(**draft([event(0, .5, 15), event(.3, 1, 2, string=6, pitch=42)]))
        notes = [dict(start=0, end=.5, pitch=p, confidence=.8, hand_range=(2, 4, .9))
                 for p in (42, 79)]
        played, review = assign(notes)
        self.assertEqual([n['fret'] for n in played], [2])
        self.assertTrue(review[0]['range_conflict'])
