"""Synthetic strum stress test with uneven picks and decaying overtones."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.io.wavfile import read, write

from tools.benchmark_models import matches
from tabthat.detect import connected_run, possible_harmonic, missing_root, fresh_pluck
from tabthat.pipeline import transcribe
from tools.synth import generate, generate_texture, RATE, TEXTURE


class ChordTests(unittest.TestCase):
    def test_uneven_upstrokes_and_downstrokes(self):
        with TemporaryDirectory() as tmp:
            wav = Path(tmp)/'texture.wav'
            generate_texture(wav)
            data = transcribe(wav)
        # Each pitch occurs at most once in any 100 ms of this fixture.
        matched = sum(any(abs(t-n['start']) <= .05 and pitch == n['pitch']
                          for n in data['notes']) for t, pitch in TEXTURE)
        self.assertGreaterEqual(matched, len(TEXTURE)-1)
        self.assertLessEqual(len(data['notes']) - matched, 3)

    def test_overlapping_partials_preserve_independent_upper_voice(self):
        group = [dict(pitch=p, confidence=.7) for p in [55, 62]]
        upper = dict(pitch=74, confidence=.35)
        levels = {55: .9, 62: .8, 74: .68}
        self.assertFalse(possible_harmonic(upper, group[:1], lambda p: levels.get(p, 0)))
        self.assertTrue(possible_harmonic(upper, group, lambda p: levels.get(p, 0)))
        levels[98] = .2
        self.assertFalse(possible_harmonic(upper, group, lambda p: levels.get(p, 0)))

    def test_weak_bass_needs_two_stronger_voices_and_no_root_energy(self):
        bass = dict(pitch=40, confidence=.3)
        group = [dict(pitch=p, confidence=.7) for p in [52, 59]]
        levels = {40: .01, 52: .9, 59: .85}

        def peak(pitch, *, require_peak=True):
            return levels[pitch]

        self.assertFalse(missing_root(bass, group[:1], peak))
        self.assertTrue(missing_root(bass, group, peak))
        levels[40] = .2
        self.assertFalse(missing_root(bass, group, peak))


def connected(path, pitches, spacing):
    audio = np.zeros(round((.6+len(pitches)*spacing)*RATE))
    t = np.arange(round((spacing+.014)*RATE))/RATE
    envelope = np.minimum(t/.004, 1)*np.minimum((t[-1]-t)/.016, 1)*np.exp(-3*t)
    for i, pitch in enumerate(pitches):
        at = round((.3+i*spacing)*RATE)
        phase = 2*np.pi*440*2**((pitch-69)/12)*t
        pluck = np.sin(phase)+.4*np.sin(2*phase)+.19*np.sin(3*phase)
        level = (1., .65, .48, .76)[i % 4]
        audio[at:at+len(t)] += pluck*envelope*level
    write(path, RATE, (audio*12000).astype('int16'))


class ShortNoteTests(unittest.TestCase):
    def test_connected_runs_with_uneven_levels_and_pitch_reversals(self):
        lines = [[50, 52, 54, 55, 57, 59, 61, 62, 64, 66, 67, 69, 71, 73, 74],
                 [74, 71, 69, 68, 64, 66, 64, 62, 59, 57, 55, 54, 52]]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'connected.wav'
            for spacing in (.085, .10, .12):
                for pitches in lines:
                    with self.subTest(spacing=spacing, first=pitches[0]):
                        connected(path, pitches, spacing)
                        notes = transcribe(path)['notes']
                        self.assertEqual([n['pitch'] for n in notes], pitches)
                        for i, n in enumerate(notes):
                            self.assertAlmostEqual(n['start'], .3+i*spacing, delta=.05)

    def test_weak_decode_does_not_restore_resonances_or_fill_chords(self):
        with TemporaryDirectory() as tmp:
            wav = Path(tmp) / 'short.wav'
            connected(wav, [60, 62, 64, 65], .1)
            rate, samples = read(wav)
        candidate = dict(pitch=62, start=.4, end=.49, confidence=.35)
        anchors = [dict(pitch=p, start=t, end=t+.09, confidence=.6)
                   for p, t in [(60, .3), (64, .5), (65, .6)]]
        notes = anchors.copy()
        connected_run(samples, rate, notes, [candidate])
        self.assertEqual(len(notes), 4)
        for extra in (dict(candidate, reason='possible harmonic'), dict(candidate, pitch=55)):
            notes = anchors + [extra]
            connected_run(samples, rate, notes, [candidate])
            self.assertEqual(notes, anchors + [extra])

    def test_fast_plucks_and_repeated_notes(self):
        with TemporaryDirectory() as tmp:
            wav = Path(tmp)/'pluck.wav'
            for spacing in (.075, .100, .150):
                for pitches in ([64]*12, [60, 62, 64, 65]*3):
                    with self.subTest(spacing=spacing, repeat=pitches[0] == pitches[1]):
                        generate(wav, pitches, spacing=spacing, duration=.85*spacing)
                        reference = [(.3 + i*spacing, pitch) for i, pitch in enumerate(pitches)]
                        result = transcribe(wav)
                        pred = [(n['start'], n['pitch']) for n in result['notes']]
                        self.assertEqual(matches(reference, pred), len(pitches))
                        self.assertEqual(len(pred), len(pitches))

    def test_sustain_does_not_count_as_a_new_attack(self):
        with TemporaryDirectory() as tmp:
            wav = Path(tmp)/'single.wav'
            generate(wav, [64])
            rate, samples = read(wav)
            self.assertTrue(fresh_pluck(samples, rate, .3, 64))
            self.assertFalse(fresh_pluck(samples, rate, .45, 64))
            self.assertFalse(fresh_pluck(samples, rate, .3, 76))
