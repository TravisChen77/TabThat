"""Exercise local review and upload routing without private recordings or a tracker."""
from contextlib import chdir
import csv
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from tabthat.pipeline import file_checksum


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(tmp))
        self.raw = tmp / 'raw'
        self.raw.mkdir()
        self.video = self.raw / 'sample.MOV'
        self.video.write_bytes(b'local recording')
        self.manifest = tmp / 'manifest.csv'
        self.write_manifest(('TT-0018', self.video.name))
        self.enterContext(patch.dict(os.environ, TABTHAT_MANIFEST=str(self.manifest),
                                     TABTHAT_RAW=str(self.raw)))
        self.client = self.enterContext(TestClient(app))
        self.hints = Path('out/vision/TT-0018.jsonl')
        self.transcribe = self.enterContext(patch('app.transcribe', return_value={}))

    def write_manifest(self, *entries):
        with self.manifest.open('w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.writer(stream)
            writer.writerow(['Sample ID', 'Original filename', 'Checksum', 'Tuning', 'Capo position'])
            for sample, name in entries:
                writer.writerow([sample, name, file_checksum(self.video), 'Standard', 3])

    def review(self, sample='TT-0018'):
        return self.client.get('/api/review/' + sample, headers={'X-TabThat': 'editor'})

    def test_requires_both_settings_and_editor_header(self):
        self.assertEqual(self.client.get('/api/review/TT-0018').status_code, 403)
        for key in ('TABTHAT_RAW', 'TABTHAT_MANIFEST'):
            with self.subTest(key=key), patch.dict(os.environ, {key: ''}):
                self.assertEqual(self.client.get('/api/setup').json()['samples'], [])
                self.assertEqual(self.review().status_code, 404)

    def test_only_chosen_videos_inside_folder_with_matching_checksum(self):
        for name in ('other.mp4', '../outside.mov', 'audio.wav'):
            (self.raw / name).write_bytes(self.video.read_bytes())
        (self.raw / 'link.mov').symlink_to('../outside.mov')
        self.write_manifest(('TT-0006', 'other.mp4'), ('TT-0018', self.video.name),
                            ('TT-0001', self.video.name), ('TT-0014', 'audio.wav'),
                            ('TT-0022', '../outside.mov'), ('TT-0002', 'link.mov'))
        self.assertEqual(self.client.get('/api/setup').json()['samples'], [
            {'id': 'TT-0018', 'name': self.video.name}, {'id': 'TT-0006', 'name': 'other.mp4'}])
        for sample in ('TT-0001', 'TT-0014', 'TT-0022', 'TT-0002'):
            self.assertEqual(self.review(sample).status_code, 404)
        response = self.review()
        self.assertEqual(response.content, self.video.read_bytes())
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.video.write_bytes(b'replaced')
        self.assertEqual(self.review().status_code, 404)

    def test_bad_configuration_reports_no_private_paths(self):
        with patch.dict(os.environ, TABTHAT_RAW=str(self.raw / 'missing')):
            response = self.client.get('/api/setup')
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(str(self.raw), response.text)
        self.manifest.unlink()
        for content in (None, 'wrong,headers\n', 'Sample ID,Original filename,Checksum\nTT-0018\n'):
            if content:
                self.manifest.write_text(content)
            for response in (self.client.get('/api/setup'), self.review()):
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(str(self.manifest), response.text)

    def upload(self, name=None, attached=False, **data):
        files = {'file': (name or self.video.name, self.video.read_bytes())}
        if attached:
            files['vision'] = ('positions.jsonl', b'{}')
        return self.client.post('/transcribe', files=files, data=data)

    def test_auto_requires_matching_content_filename_and_saved_file(self):
        self.assertEqual(self.upload(auto_hints=True).status_code, 200)
        self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
        self.assertEqual(self.upload(saved_hints=True).status_code, 400)
        self.hints.parent.mkdir(parents=True)
        self.hints.touch()
        result = self.upload(auto_hints=True).json()
        self.assertEqual(result['sample_id'], 'TT-0018')
        self.assertFalse(result['verified'])
        self.assertEqual(self.transcribe.call_args.kwargs['vision_path'], self.hints)
        self.assertEqual(self.transcribe.call_args.kwargs['capo'], 3)
        self.upload(name='renamed.MOV', auto_hints=True, sample_id='TT-0018')
        self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
        self.video.write_bytes(b'replaced')
        self.upload(auto_hints=True, sample_id='TT-0018')
        self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
        self.assertEqual(self.upload(saved_hints=True, sample_id='TT-0018').status_code, 400)

    def test_explicit_calibration_or_attachment_takes_priority_over_auto(self):
        self.hints.parent.mkdir(parents=True)
        self.hints.touch()
        self.upload(auto_hints=True, calibration='{}')
        self.assertEqual(self.transcribe.call_args.kwargs['calibration'], '{}')
        self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
        self.upload(auto_hints=True, attached=True)
        path = self.transcribe.call_args.kwargs['vision_path']
        self.assertEqual(path.name, 'hints.jsonl')
        self.assertFalse(path.exists())
        self.assertEqual(self.upload(calibration='{}', attached=True).status_code, 400)
        self.assertEqual(self.upload(calibration='{}', saved_hints=True).status_code, 400)
        self.assertEqual(self.transcribe.call_count, 2)

    def test_auto_without_manifest_uses_embedded_checksum_only(self):
        self.hints.parent.mkdir(parents=True)
        (self.hints.parent / 'broken.jsonl').write_text('{')
        self.hints.write_text(json.dumps({'source_checksum': file_checksum(self.video)}) + '\n')
        with patch.dict(os.environ, TABTHAT_MANIFEST=''):
            result = self.upload(auto_hints=True).json()
            self.assertIsNone(result['sample_id'])
            self.assertEqual(self.transcribe.call_args.kwargs['vision_path'], self.hints)
            self.upload(auto_hints=False)
            self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
            self.video.write_bytes(b'different video')
            self.upload(auto_hints=True)
            self.assertIsNone(self.transcribe.call_args.kwargs['vision_path'])
