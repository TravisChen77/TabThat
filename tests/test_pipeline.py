from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from imageio_ffmpeg import get_ffmpeg_exe
from app import app
from tabthat.fingering import TUNING
from tools.synth import CASES, generate

client = TestClient(app)


def post(path):
    return client.post('/transcribe', files={'file': (path.name, path.read_bytes())})


class PipelineTests(unittest.TestCase):
    def test_strummed_chord_outside_observed_frets_goes_to_review(self):
        import json
        from unittest.mock import patch
        from tabthat.pipeline import file_checksum
        from tools.synth import generate_chords

        with TemporaryDirectory() as folder:
            wav = Path(folder) / 'chord.wav'
            with patch('tools.synth.CHORDS', [(50, 54, 57, 61, 66)]):
                generate_chords(wav, duration=.55)
            audio = post(wav).json()
            self.assertEqual([line[2] for line in audio['tab'].splitlines()], list('22245-'))
            frame = dict(mode='manual', source_checksum=file_checksum(wav),
                         hand_fret_range=dict(absolute=True, low=6, high=8, confidence=.93),
                         wires=[dict(number=i, supported=True) for i in range(13)],
                         strings=[dict(number=i, supported=True) for i in range(6, 0, -1)],
                         fingers={name: dict(visible=True, contact='possible', fret=fret,
                                             string=string, confidence=.86)
                                  for name, string, fret in [('index', 3, 6), ('middle', 4, 7), ('ring', 2, 7)]})
            for score in (.93, .65):
                if score == .65:
                    frame['hand_fret_range'].update(method='fingertips', confidence=score)
                trace = '\n'.join(json.dumps(dict(frame, time_s=i/30)) for i in range(30))
                response = client.post('/transcribe', files={
                    'file': (wav.name, wav.read_bytes()), 'vision': ('limits.jsonl', trace.encode())})
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual([line[2] for line in data['tab'].splitlines()], list('-767--'))
                self.assertEqual(data['vision_counts']['range_limited'], 3)
                self.assertEqual(data['vision_counts']['range_conflicts'], 2)
                self.assertEqual(sorted(n['pitch'] for n in data['dropped'] if n.get('range_conflict')),
                                 [50, 54])
                self.assertIn('Review dropped detections', data['vision_summary'])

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

    def test_stale_automatic_tracking_falls_back_but_attachment_rejects(self):
        from tabthat.pipeline import transcribe
        source = Path('fixtures/scale.wav')
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'wrong.jsonl'
            path.write_text('{"time_s":0,"source_checksum":"different"}')
            result = transcribe(source, vision_path=path, auto_hints=True)
            self.assertTrue(result['vision_fallback'])
            self.assertEqual([n['pitch'] for n in result['notes']], CASES['scale'])
            with self.assertRaisesRegex(ValueError, 'different recording'):
                transcribe(source, vision_path=path)

    def test_integrated_calibration(self):
        import json
        from unittest.mock import patch
        from tabthat.pipeline import first_video_time
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'offset.mp4'
            subprocess.run([get_ffmpeg_exe(), '-loglevel', 'error', '-itsoffset', '0.3',
                            '-f', 'lavfi', '-i', 'color=size=320x180:rate=10:duration=1',
                            '-i', 'fixtures/scale.wav', '-fps_mode', 'passthrough',
                            '-c:v', 'libx264', str(path)], check=True)
            self.assertAlmostEqual(first_video_time(path), .3, places=3)
            calibration = dict(frets=[3, 12], width=320, height=180, time_s=.4,
                               corners=[[0, 36], [320, 36], [320, 144], [0, 144]])
            files = {'file': (path.name, path.read_bytes())}
            data = {'calibration': json.dumps(calibration)}
            def fake_vision(source, raw, video_offset, workspace):
                from tabthat.pipeline import file_checksum
                self.assertAlmostEqual(video_offset, .3)
                hints = workspace / 'test.jsonl'
                hints.write_text(json.dumps(dict(source_checksum=file_checksum(source),time_s=0)))
                return hints, None
            with patch('tabthat.pipeline.analyze_video', side_effect=fake_vision) as run:
                response = client.post('/transcribe', data=data, files=files)
                self.assertEqual(response.status_code, 200, response.text)
                run.assert_called_once()
                self.assertIn('changed string', response.json()['vision_summary'])
            response = client.post('/transcribe', data=dict(data, saved_hints='true'), files=files)
            self.assertEqual(response.status_code, 400)
            calibration['frets'] = [5, 20]
            response = client.post('/transcribe', data={'calibration': json.dumps(calibration)}, files=files)
            self.assertEqual(response.status_code, 200)
            self.assertIn('Audio only', response.json()['vision_summary'])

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
        from tabthat.pipeline import render
        data = render([dict(start=0, string=1, fret=12, confidence=.3),
                       dict(start=0, string=2, fret=9, confidence=.9)], [])
        self.assertEqual(data['tab'].splitlines()[:2], ['e|12-|', 'B|9--|'])
        self.assertEqual(data['highlights'], [[0, 2, 2]])
        self.assertIn('text/html', client.get('/').headers['content-type'])
