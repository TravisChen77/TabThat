"""Synthetic strum stress test with uneven picks and decaying overtones."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmark_models import matches
from detect import possible_harmonic, missing_root, fresh_pluck
from scipy.io.wavfile import read
from pipeline import transcribe
from synth import generate, generate_texture, TEXTURE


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


class ShortNoteTests(unittest.TestCase):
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
