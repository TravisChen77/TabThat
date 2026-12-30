import csv
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from mido import MidiFile

from app import app
from tabthat.fingering import TUNING
from tabthat.hints import apply_hints
from tabthat.pipeline import render, transcribe
from tools.synth import BRIGHT_CHORDS, CHORDS, generate_bright_chords, generate_chords

client = TestClient(app)


class ChordTests(unittest.TestCase):
    def test_strums_with_staggered_onsets_and_staccato(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'strums.wav'
            for spread, duration in ((.006, .52), (0, .50), (.003, .19)):
                with self.subTest(spread=spread, duration=duration):
                    generate_chords(path, spread, duration)
                    data = transcribe(path)
                    notes = data['notes']
                    matched = 0
                    release = [0.] * 6
                    for n in notes:
                        s = n['string'] - 1
                        self.assertLessEqual(release[s], n['start'])
                        release[s] = n['end']
                        self.assertEqual(n['pitch'], TUNING[s] + n['fret'])
                    for i, chord in enumerate(CHORDS):
                        onset = i + .3
                        voices = [n for n in notes if abs(n['start']-onset) < .08]
                        self.assertEqual(len({n['column'] for n in voices}), 1)
                        for j, pitch in enumerate(chord):
                            matched += any(n['pitch'] == pitch and
                                           abs(n['start']-onset-j*spread) <= .05 for n in voices)
                    self.assertGreaterEqual(matched, 41)
                    self.assertLessEqual(len(notes) - matched, 1)

    def test_bright_strums_keep_octave_doubles_and_reduce_harmonics(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bright.wav'
            generate_bright_chords(path)
            data = transcribe(path)
        expected = [(.3+i+.008*k, p) for i, pitches in enumerate(BRIGHT_CHORDS)
                    for k, p in enumerate(pitches)]
        hits = sum(any(abs(t-n['start']) <= .05 and p == n['pitch'] for n in data['notes'])
                   for t, p in expected)
        self.assertEqual(hits, len(expected))
        self.assertLessEqual(len(data['notes'])-hits, 1)
        self.assertEqual(sorted(n['pitch'] for n in data['notes'] if n['start'] < 1),
                         sorted(BRIGHT_CHORDS[0]))
        self.assertTrue(any(d['reason'] == 'possible harmonic' for d in data['dropped']))

    def test_strum_columns_do_not_hide_repeated_strings_or_chain(self):
        notes = [dict(start=t, fret=2, string=s) for t, s in
                 [(0, 1), (.04, 2), (.08, 3), (.09, 3)]]
        self.assertEqual([n['column'] for n in render(notes, [])['notes']], [0, 0, 1, 2])

    def test_manifest_capo_and_playback(self):
        path = Path('fixtures/scale.wav')
        checksum = hashlib.md5(path.read_bytes()).hexdigest()
        with TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.csv'
            with manifest.open('w') as f:
                writer = csv.writer(f)
                writer.writerow(['Sample ID','Checksum','Original filename','Capo position','Tuning'])
                writer.writerow(['TT-0001',checksum,path.name,5,'Standard'])
            with patch.dict(os.environ, TABTHAT_MANIFEST=str(manifest)):
                result = client.post('/transcribe', files={'file': (path.name, path.read_bytes())},
                                     data={'include_audio': True}).json()
            self.assertEqual(result['sample_id'], 'TT-0001')
            self.assertEqual(result['capo'], 5)
            self.assertTrue(result['audio_url'].startswith('data:audio/wav;base64,UklG'))
            for n in result['notes']:
                self.assertEqual(n['pitch'], TUNING[n['string']-1]+5+n['fret'])
            self.assertFalse(result['verified'])


class VisionHintTests(unittest.TestCase):
    def test_contact_requires_identity_and_consistent_evidence(self):
        finger = dict(contact='possible', visible=True, fret=7, string=2, confidence=.85)
        frames = [dict(mode='manual', time_s=i*.033, fingers={'index': finger},
                       hand_fret_range=dict(absolute=True, low=5, high=8, confidence=.9),
                       wires=[dict(number=x, supported=True) for x in (5, 6, 7, 10)],
                       strings=[dict(number=2, supported=True)]) for i in range(3)]
        with TemporaryDirectory() as tmp:
            def read(offset=0, onset=.033):
                path = Path(tmp) / 'contacts.jsonl'
                path.write_text('\n'.join(map(json.dumps, frames)))
                note = dict(start=onset)
                apply_hints([note], path, 'abc', 1, offset)
                return note

            with self.assertRaisesRegex(ValueError, 'checksum'):
                read()
            frames[0]['source_checksum'] = 'abc'
            self.assertEqual(read()['contacts'], [(2, 7, .85)])
            self.assertNotIn('contacts', read(.3))
            self.assertEqual(read(.3, .333)['contacts'], [(2, 7, .85)])
            saved = frames[1].pop('hand_fret_range')
            self.assertEqual(read()['contacts'], [(2, 7, .85)])
            self.assertNotIn('hand_range', read())
            frames[1]['tracking_lost'] = True
            self.assertNotIn('contacts', read())
            frames[1]['tracking_lost'] = False
            frames[1]['hand_fret_range'] = saved
            frames[0]['fingers'] = frames[2]['fingers'] = {}
            self.assertNotIn('contacts', read())
            frames[0]['hand_fret_range']['high'] = 11
            self.assertNotIn('hand_range', read())

    def test_contacts_at_video_cadence_and_tracking_gaps(self):
        from tabthat.fingering import assign
        frame = dict(mode='manual', source_checksum='abc',
                     hand_fret_range=dict(absolute=True, low=4, high=7.5, confidence=.97),
                     wires=[dict(number=i, supported=True) for i in (4, 5, 7)],
                     strings=[dict(number=2, supported=True)],
                     fingers={'index': dict(contact='possible', visible=True, fret=5,
                                            string=2, confidence=.98)})
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'hints.jsonl'

            def read(times, onset=.5, lost=None):
                path.write_text('\n'.join(json.dumps(dict(frame, time_s=t, tracking_lost=i == lost))
                                          for i, t in enumerate(times)))
                n = dict(pitch=64, start=onset, end=1, confidence=.9)
                apply_hints([n], path, 'abc', 1)
                return n

            for fps in (12, 15, 18, 19, 20, 24, 30, 60):
                with self.subTest(fps=fps):
                    n = read([i/fps for i in range(fps)])
                    self.assertIn('hand_range', n)
                    self.assertIn('contacts', n)
                    self.assertEqual(assign([n])[0][0]['string'], 2)
            self.assertIn('contacts', read([.34, .41, .488, .57, .64]))
            self.assertIn('contacts', read([.34, .373, .406, .439, .502, .57, .603, .636]))
            for n in (read([.33, .5, .67]), read([.42, .5, .58], lost=1)):
                self.assertNotIn('hand_range', n)
                self.assertNotIn('contacts', n)

    def test_occlusion_and_crops(self):
        r = dict(absolute=True, low=6, high=9, confidence=.9)
        frame = dict(mode='manual', hand_fret_range=r,
                     wires=[dict(number=x, supported=True) for x in (3, 12)])
        frames = [dict(frame, time_s=i*.033) for i in range(11)]
        frames[0].update(source_checksum='abc', time_s=-.002)
        notes = [dict(start=i*.033) for i in [1, 3, 5, 7, 9]]
        frames[3]['hand_fret_range'] = None
        frames[5]['wires'] = [dict(number=1, supported=True)]
        frames[7]['hand_fret_range'] = dict(r, confidence=.2)
        frames[9]['hand_fret_range'] = dict(r, absolute=False)
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'hints.jsonl'
            p.write_text('\n'.join(map(json.dumps, frames)))
            apply_hints(notes, p, 'abc', 1.)
            self.assertEqual(['hand_range' in n for n in notes], [True, False, False, False, False])
            with self.assertRaises(ValueError):
                apply_hints(notes, p, 'wrong', 1.)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(capo=5, sample_id='TT-0002', duration_s=2, source_filename='clip.mov',
                         source_checksum='a'*32, notes=[
                             dict(string=2, fret=5, start=.2, end=1., pitch=69),
                             dict(string=1, fret=0, start=.22, end=.8, pitch=69)])

    def export(self, fmt):
        return client.post('/export?format=' + fmt, json=self.data)

    def test_midi_unisons_independent_channels_and_time(self):
        midi = MidiFile(file=BytesIO(self.export('mid').content))
        self.assertAlmostEqual(midi.length, 1.)
        self.assertEqual([(m.type, m.note, m.channel, m.time) for m in midi.tracks[0]
                          if not m.is_meta], [('note_on',69,1,200), ('note_on',69,0,20),
                                              ('note_off',69,0,580), ('note_off',69,1,200)])

    def test_annotation_verification_opt_in(self):
        self.assertFalse(self.export('json').json()['verified'])
        self.data['verified'] = True
        annotation = self.export('json').json()
        self.assertTrue(annotation['verified'])
        self.assertEqual(annotation['schema_version'], '1.0')
        self.assertEqual(annotation['notes'][0], dict(start_s=.2, end_s=1., string=2, fret=5))
        self.data['sample_id'] = None
        self.assertEqual(self.export('json').status_code, 400)
        self.assertEqual(self.export('txt').text.splitlines()[:2], ['e|0--|', 'B|5--|'])

    def test_invalid_edits(self):
        for note in [dict(string=2, fret=5), dict(fret=15, pitch=84),
                     dict(pitch=70), dict(end=3), dict(end=.1)]:
            with self.subTest(note=note):
                self.data['notes'][1] = dict(string=1, fret=0, start=.22, end=.8, pitch=69) | note
                self.assertEqual(self.export('mid').status_code, 422)


class OcclusionTests(unittest.TestCase):
    def test_isolated_detection_cannot_borrow_support_across_tracking_gap(self):
        frame = dict(mode='manual', hand_fret_range=dict(
            absolute=True, low=6, high=9, confidence=.98),
            wires=[dict(number=x, supported=True) for x in (3, 12)])
        frames = [dict(frame, time_s=i*.033) for i in range(5)]
        frames[0]['source_checksum'] = 'abc'
        for i in (1, 3):
            frames[i]['mode'] = 'unknown'
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'hints.jsonl'
            path.write_text('\n'.join(map(json.dumps, frames)))
            notes = [dict(start=.066)]
            apply_hints(notes, path, 'abc', 1)
            self.assertNotIn('hand_range', notes[0])
