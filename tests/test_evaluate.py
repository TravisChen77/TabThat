import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.evaluate import main, score


def reference(time, string, fret):
    return dict(start_s=time, end_s=time+.1, string=string, fret=fret)


def played(time, pitch, string, fret):
    return dict(start=time, end=time+.1, pitch=pitch, string=string, fret=fret,
                confidence=.4, column=0, vision_used=False)


class ScoringTests(unittest.TestCase):
    def test_capo_chord_and_extra(self):
        truth = [reference(0, 1, 0), reference(0, 2, 0), reference(1, 6, 0),
                 reference(2, 6, 1)]
        notes = [played(.05, 64, 3, 4), played(.01, 69, 1, 0),
                 played(.98, 45, 6, 0), played(2.051, 46, 6, 1)]
        result = score(notes, truth, 15, capo=5)
        self.assertEqual(result['pitch_pct'], 75)
        self.assertEqual(result['chord_pitch_pct'], 100)
        self.assertEqual(result['placement_pct'], 50)
        self.assertEqual(result['spurious_per_min'], 4)
        self.assertEqual(result['missed'], 1)

    def test_chords_anchor_at_first_attack_and_split_on_repeated_string(self):
        # A chained window would include a third attack 80 ms from the first.
        truth = [reference(.08, 3, 0), reference(0, 1, 0), reference(.04, 2, 0)]
        self.assertEqual(score([played(0, 64, 1, 0)], truth, 1)['chord_pitch_pct'], 50)
        repeated = [reference(0, 1, 0), reference(.04, 1, 1)]
        repeated[0]['end_s'] = .04
        self.assertIsNone(score([], repeated, 1)['chord_pitch_pct'])

    def test_repeated_pitch_one_to_one(self):
        # Closest-first would misassign the second detection and miss one onset.
        refs = [reference(.05, 1, 0), reference(.11, 2, 5)]
        notes = [played(.07, 64, 2, 5), played(.01, 64, 1, 0)]
        self.assertEqual(score(notes, refs, 1)['placement_pct'], 100)
        self.assertEqual(score(notes[:1], refs, 1)['pitch_pct'], 50)
        self.assertEqual(score(notes, [], 60)['spurious_per_min'], 2)
        self.assertIsNone(score([], [], 60)['pitch_pct'])

    def test_paired_placement_counts_exclude_unmatched_pitches(self):
        truth = [reference(0, 2, 5), reference(.5, 1, 0), reference(.8, 4, 0)]
        audio = dict(string=1, fret=0)
        notes = [dict(played(0, 64, 2, 5), audio_position=audio, audio_end=.2),
                 dict(played(.5, 64, 2, 5), audio_position=audio),
                 played(.8, 40, 6, 0)]
        metrics = score(notes, truth, 1, compare=True)
        pair = metrics['paired']
        self.assertAlmostEqual(metrics['precision_pct'], 200/3)
        self.assertEqual((pair['hits'], pair['audio'], pair['guided']), (2, 1, 1))
        self.assertEqual((pair['helped'], pair['hurt'], pair['cuts']), (1, 1, 1))
        self.assertAlmostEqual(pair['lost_s'], .1)
        self.assertAlmostEqual(pair['audio_end_ms'], 50.)
        self.assertAlmostEqual(pair['guided_end_ms'], 0.)
        self.assertIsNone(score([], truth, 1, compare=True)['paired']['audio_end_ms'])

    def test_technique_added_or_absorbed_does_not_shift_paired_matches(self):
        truth = [reference(0, 1, 0), reference(.5, 2, 5), reference(.8, 4, 0)]
        audio = [played(0, 64, 1, 0), played(.5, 64, 1, 0)]
        guided = [played(.5, 64, 2, 5), played(.8, 50, 4, 0)]
        pair = score(guided, truth, 1, baseline=audio)['paired']
        self.assertEqual((pair['audio_hits'], pair['guided_hits'], pair['hits']), (2, 2, 1))
        self.assertEqual((pair['helped'], pair['hurt'], pair['cuts']), (1, 0, 0))
        self.assertEqual(pair['lost_s'], 0)

    def test_swapped_unisons_still_match_both_placements(self):
        truth = [reference(0, 1, 0), reference(0, 2, 5)]
        notes = [dict(played(0, 64, 2, 5), audio_position=dict(string=1, fret=0)),
                 dict(played(0, 64, 1, 0), audio_position=dict(string=2, fret=5))]
        pair = score(notes, truth, 1, compare=True)['paired']
        self.assertEqual((pair['audio'], pair['guided'], pair['helped'], pair['hurt']), (2, 2, 0, 0))

    def test_unisons_and_duplicates(self):
        refs = [reference(0, 1, 0), reference(0, 2, 5)]
        notes = [played(0, 64, 2, 5), played(0, 64, 1, 0), played(0, 64, 3, 9)]
        result = score(notes, refs, 30)
        self.assertEqual(result['placement_pct'], 100)
        self.assertEqual(result['spurious_per_min'], 2)


class ManifestTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.raw = root / 'raw'
        self.raw.mkdir()
        self.source = self.raw / 'private.mov'
        self.source.write_bytes(b'synthetic')
        checksum = hashlib.md5(b'synthetic').hexdigest()
        manifest = root / 'manifest.csv'
        manifest.write_text('Sample ID,Original filename,Tuning,Capo position,Checksum\n'
                            f'TT-0013,private.mov,Standard,5,{checksum}\n')
        self.report = root / 'scores.md'
        self.output = root / 'out'
        self.verified = root / 'verified'
        self.verified.mkdir()
        self.args = ['--raw', str(self.raw), '--manifest', str(manifest),
                     '--verified', str(self.verified), '--output', str(self.output),
                     '--vision-dir', str(root), '--report', str(self.report)]
        self.hints = root / 'TT-0013.jsonl'
        self.hints.touch()
        self.label = dict(sample_id='TT-0013', schema_version='1.0', verified=True,
                          source_filename=self.source.name, source_checksum=checksum,
                          tuning='standard', capo=5, notes=[reference(0, 1, 0)])
        transcribe = patch('tools.evaluate.transcribe', return_value=dict(
            notes=[played(0, 69, 1, 0)], dropped=[], duration_s=1, vision_summary=''))
        self.transcribe = transcribe.start()
        self.addCleanup(transcribe.stop)

    def test_draft_and_report(self):
        main(self.args)
        self.transcribe.assert_called_once_with(self.source, capo=5, vision_path=self.hints)
        draft = json.loads((self.output / 'TT-0013.json').read_text())
        self.assertIs(draft['verified'], False)
        self.assertEqual(draft['kind'], 'prediction')
        self.assertNotIn('private.mov', self.report.read_text())
        self.assertIn('No verified', self.report.read_text())
        self.assertFalse(list(self.verified.iterdir()))

    def test_only_verified_matching_labels(self):
        for change in ({'verified': False}, {'source_checksum': 'wrong'},
                       {'capo': 2}, {'notes': [reference(0, 7, 0)]}, {}):
            with self.subTest(change=change):
                label = self.label | change
                (self.verified / 'TT-0013.json').write_text(json.dumps(label))
                main(self.args)
                self.assertEqual('100.0%' in self.report.read_text(), not change)

    def test_paired_report_needs_both_a_verified_reference_and_vision_file(self):
        (self.verified / 'TT-0013.json').write_text(json.dumps(self.label))
        main(self.args)
        self.assertIn('Guided exact', self.report.read_text())
        self.transcribe.assert_called_with(self.source, capo=5)
        self.hints.unlink()
        main(self.args)
        self.assertNotIn('Guided exact', self.report.read_text())

    def test_refuse_checksum_mismatch_before_transcription(self):
        self.source.write_bytes(b'different')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            main(self.args)
        self.transcribe.assert_not_called()

    def test_refuse_verified_directory_as_output(self):
        with self.assertRaises(ValueError):
            main(self.args + ['--output', str(self.verified)])
