from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from imageio_ffmpeg import get_ffmpeg_exe
from app import app
from fingering import TUNING
from synth import CASES, generate

client = TestClient(app)


def post(path):
    return client.post('/transcribe', files={'file': (path.name, path.read_bytes())})


class PipelineTests(unittest.TestCase):
    def test_synthetic_uploads(self):
        with TemporaryDirectory() as folder:
            wav = Path(folder) / 'input.wav'
            for name, pitches in CASES.items():
                generate(wav, pitches)
                for ext in ('wav', 'mp3', 'mp4', 'mov'):
                    with self.subTest(name=name, ext=ext):
                        path = wav.with_suffix('.'+ext)
                        video = ['-f', 'lavfi', '-i', 'color=s=64x64:d=4.6',
                                 '-c:v', 'mpeg4'] if ext in ('mov', 'mp4') else []
                        if path != wav:
                            subprocess.run([get_ffmpeg_exe(), '-y', '-loglevel', 'error',
                                            '-i', str(wav), *video, str(path)], check=True)
                        response = post(path)
                        self.assertEqual(response.status_code, 200, response.text)
                        data = response.json()
                        self.assertEqual(len(data['tab'].splitlines()), 6)
                        self.assertFalse(data['dropped'])
                        self.assertEqual([n['pitch'] for n in data['notes']], pitches)
                        for i, n in enumerate(data['notes']):
                            self.assertAlmostEqual(n['start'], .3+.5*i, delta=.08)
                            self.assertAlmostEqual(n['end'], .7+.5*i, delta=.12)
                            self.assertIn(n['fret'], range(20))
                            self.assertEqual(TUNING[n['string']-1]+n['fret'], pitches[i])

    def test_rejections(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'long.wav'
            subprocess.run([get_ffmpeg_exe(), '-loglevel', 'error', '-f', 'lavfi',
                            '-i', 'anullsrc=r=8000:cl=mono', '-t', '121', str(path)], check=True)
            self.assertEqual(post(path).status_code, 400)
            path.write_bytes(b'bad')
            self.assertEqual(post(path).status_code, 400)
            self.assertEqual(post(path.rename(path.with_suffix('.txt'))).status_code, 400)

    def test_chord_highlight(self):
        from pipeline import render
        data = render([dict(start=0, string=1, fret=12, confidence=.3),
                       dict(start=0, string=2, fret=9, confidence=.9)], [])
        self.assertEqual(data['tab'].splitlines()[:2], ['e|12-|', 'B|9--|'])
        self.assertEqual(data['highlights'], [[0, 2, 2]])
        self.assertIn('text/html', client.get('/').headers['content-type'])
