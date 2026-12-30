"""Round-trip the editable articulation fields through exports and scoring."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from fastapi.testclient import TestClient
from mido import MidiFile

from app import app
from tools.benchmark_models import cases
from tools.evaluate import load_reference, report, score
from tabthat.exports import Performance
from tabthat.pipeline import file_checksum

client = TestClient(app)


def note(start, fret, pitch, technique=None, string=1, **extra):
    return dict(start=start, end=start+.5, string=string, fret=fret, pitch=pitch,
                technique=technique, **extra)


def draft(notes, capo=0):
    return dict(notes=notes, capo=capo, sample_id='TT-0001', source_filename='take.mov',
                source_checksum='a'*32, duration_s=5)


class TechniqueExportTests(unittest.TestCase):
    def test_benchmark_uses_capo_and_harmonic_interval(self):
        # A C4 can also sound as the third partial of a capoed low E.
        source = Path('fixtures/scale.wav')
        digest = file_checksum(source)
        data = draft([note(.3, 7, 60, 'harmonic', string=6)], capo=1)
        data.update(verified=True, source_filename=source.name, source_checksum=digest)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest = folder / 'manifest.csv'
            manifest.write_text('Sample ID,Original filename,Tuning,Capo position,Checksum\n'
                                f'TT-0001,{source.name},Standard,1,{digest}\n')
            (folder / 'TT-0001.json').write_text(json.dumps(Performance(**data).annotation()))
            args = SimpleNamespace(manifest=manifest, raw=source.parent, verified=folder,
                                   synthetic_only=False)
            sid, _, capo, pitches = list(cases(folder, args))[-1]
            self.assertEqual((sid, capo, pitches), ('TT-0001', 1, [(.3, 60)]))

    def test_annotation_and_verified_scores_use_sounding_pitches(self):
        # With capo 2, touching relative fret 5 sounds E4 + 2 + 24.
        notes = [note(0, 0, 66), note(.5, 2, 68, 'hammer_on'), note(1, 0, 66, 'pull_off'),
                 note(1.5, 4, 70, 'bend', bend_semitones=1.5, technique_confidence=.9),
                 note(2, 5, 90, 'harmonic'), note(2.5, 7, 85, 'harmonic'),
                 note(3, 12, 78, 'harmonic')]
        response = client.post('/export?format=json', json=draft(notes, 2) | {'verified': True})
        self.assertEqual(response.status_code, 200, response.text)
        annotation = response.json()
        labels = annotation['notes']
        self.assertEqual([n.get('technique') for n in labels], [n['technique'] for n in notes])
        self.assertNotIn('technique', labels[0])
        self.assertNotIn('bend_semitones', labels[1])
        self.assertEqual(labels[3], dict(start_s=1.5, end_s=2, fret=4, string=1,
                                         technique='bend', bend_semitones=1.5))

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'TT-0001.json'
            path.write_text(json.dumps(annotation))
            verified, status = load_reference(path, {'capo': 2}, 5)
            self.assertEqual(status, 'verified')
            wrong = annotation | {'notes': labels[1:]}
            path.write_text(json.dumps(wrong))
            self.assertIsNone(load_reference(path, {'capo': 2}, 5)[0])
        metrics = score(notes, verified, 5, capo=2)
        for field in ('pitch_pct', 'placement_pct', 'technique_recall_pct', 'technique_precision_pct'):
            self.assertEqual(metrics[field], 100)
        # A wrong bend size or missing harmonic mark can still match a pitch.
        notes[3]['bend_semitones'] = 2
        del notes[-1]['technique']
        metrics = score(notes, verified, 5, capo=2)
        self.assertEqual(metrics['pitch_pct'], 100)
        self.assertAlmostEqual(metrics['technique_recall_pct'], 400 / 6)
        self.assertEqual(metrics['technique_precision_pct'], 80)
        self.assertIsNone(score(notes, verified[:1], 5, capo=2)['technique_precision_pct'])
        row = dict(sample='TT-0001', capo=2, duration=5, elapsed=1, detected=7, played=7,
                   dropped=0, low=0, chords=0, vision=0, status='verified', metrics=metrics)
        self.assertIn('| TT-0001 | 66.7% | 80.0% |', report([row]))

    def test_invalid_techniques_rejected(self):
        cases = [
            [note(0, 4, 68, 'slide')],
            [note(0, 1, 65, 'bend')],
            [note(0, 1, 65, bend_semitones=1)],
            [note(0, 7, 71, 'harmonic')],  # pitch of a fretted seventh
            [note(0, 6, 70, 'harmonic')],
            [note(0, 2, 66, 'hammer_on')],
            [note(0, 3, 67), note(.5, 2, 66, 'hammer_on')],
            [note(0, 3, 67), note(.5, 3, 67, 'pull_off')],
            [note(0, 3, 67), note(.5, 0, 59, 'pull_off', string=2)],
            [note(0, 12, 76, 'harmonic'), note(.5, 0, 64, 'pull_off')],
        ]
        cases.extend([note(0, 0, 64, 'bend', bend_semitones=v)] for v in (.4, 4.1, True, '1'))
        for notes in cases:
            with self.subTest(notes=notes):
                self.assertEqual(client.post('/export?format=mid', json=draft(notes)).status_code, 422)
        invalid = draft([note(0, 12, 84, 'harmonic')], capo=8)
        self.assertEqual(client.post('/export?format=json', json=invalid).status_code, 422)

    def test_midi_pitchwheel_is_local_to_string_and_centers_before_next_onset(self):
        notes = [note(0, 0, 64, 'bend', bend_semitones=2),
                 note(0, 7, 78, 'harmonic', string=2),
                 note(.5, 2, 66), note(1, 4, 68, 'hammer_on'), note(2, 0, 64, 'pull_off')]
        data = Performance.model_validate(draft(notes)).midi()
        midi = MidiFile(file=BytesIO(data))
        tick = 0
        events = []
        for m in midi.tracks[0]:
            tick += m.time
            if not m.is_meta:
                events.append((tick, m))
        settings = [(m.control, m.value) for t, m in events if m.type == 'control_change']
        self.assertEqual(settings, [(101, 0), (100, 0), (6, 4), (38, 0), (101, 127), (100, 127)])
        wheel = [(t, m.pitch) for t, m in events if m.type == 'pitchwheel']
        self.assertEqual(wheel[-2:], [(300, 4096), (500, 0)])
        self.assertGreater(len(wheel), 2)
        self.assertTrue(all(0 < a[1] < b[1] for a, b in zip(wheel[:-2], wheel[1:])))
        self.assertEqual([m.type for t, m in events if m.channel == 0 and t == 500],
                         ['note_off', 'pitchwheel', 'note_on'])
        self.assertEqual([m.type for _, m in events if m.channel == 1], ['note_on', 'note_off'])
        attacks = {m.note: m.velocity for _, m in events if m.type == 'note_on'}
        self.assertEqual(attacks, {78: 90, 66: 90, 68: 63, 64: 63})
        self.assertAlmostEqual(midi.length, 2.5)
