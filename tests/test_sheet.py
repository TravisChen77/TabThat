"""The engraved preview and MusicXML use the same editable performance."""
from concurrent.futures import ThreadPoolExecutor
import unittest
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient

from app import app
from tabthat.exports import Performance
from tabthat.sheet import engrave, musicxml, rhythm, DIVISIONS


def draft(notes):
    return dict(source_filename='exercise.wav', source_checksum='a'*32, capo=0,
                duration_s=8, notes=notes)


def event(start, end, fret, technique=None, **kwargs):
    return dict(start=start, end=end, string=1, fret=fret, pitch=64+fret,
                technique=technique) | kwargs


class SheetTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(app))
        self.notes = [
            event(0, .25, 3), event(.25, .50, 5, 'hammer_on'),
            event(.5, .75, 3, 'pull_off'), event(.75, 1, 6, 'bend', bend_semitones=1.5),
            event(1, 1.5, 5, 'harmonic', pitch=88),
            event(1.03, 1.51, 1, string=2, pitch=60),
            event(1.5, 4.5, 5),
        ]

    def test_sheet_and_tab_agree_at_shifted_strum_boundary(self):
        from tabthat.pipeline import render
        for offset in (0, .5):
            for gap, count in ((.055, 1), (.056, 2)):
                notes = [event(offset, 1, 0),
                         dict(start=offset+gap, end=1, string=2, fret=0, pitch=59)]
                tab = render(notes, [])['notes']
                played = Performance(**draft(notes)).notes
                groups = [group for group, _ in rhythm(played, 120, 32, 0) if group]
                self.assertEqual(len({n['column'] for n in tab}), count)
                self.assertEqual(len(groups), count)

    def test_timing_across_bars_and_preserved_articulations(self):
        performance = Performance(**draft(self.notes))
        for meter in ('4/4', '3/4', '2/4', '6/8'):
            with self.subTest(meter=meter):
                root = ET.fromstring(musicxml(performance, 120, meter, pickup=1))
                beats, unit = map(int, meter.split('/'))
                for measure in root.findall('./part/measure'):
                    ticks = sum(int(n.findtext('duration')) for n in measure.findall('note')
                                if n.find('chord') is None)
                    self.assertEqual(ticks, beats*DIVISIONS*4//unit)
                self.assertEqual(root.findtext('.//clef-octave-change'), '-1')
                self.assertEqual(root.findtext('.//per-minute'), '120')
                self.assertEqual(root.findtext('.//bend-alter'), '1.5')
                self.assertEqual(root.findtext('.//note[@id="tt4-0"]/pitch/octave'), '6')
                self.assertIsNotNone(root.find('.//harmonic/natural'))
                self.assertIsNotNone(root.find('.//chord'))
                self.assertIsNotNone(root.find('.//beam'))
                for kind in ('hammer-on', 'pull-off', 'tie'):
                    self.assertGreater(len(root.findall(f'.//{kind}[@type="start"]')), 0)
                    self.assertEqual(len(root.findall(f'.//{kind}[@type="start"]')),
                                     len(root.findall(f'.//{kind}[@type="stop"]')))
        self.assertEqual(performance.notes[5].start, 1.03)

    def test_fonts_load_on_new_rendering_threads(self):
        xml = musicxml(Performance(**draft(self.notes)))
        with ThreadPoolExecutor(max_workers=3) as workers:
            for pages in workers.map(lambda w: engrave(xml, w), [480, 720, 900]):
                self.assertIn('tt0-0', pages[0])

    def test_editor_and_download_endpoints(self):
        payload = draft(self.notes)
        response = self.client.post('/export?format=musicxml&meter=3/4&bpm=100', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn('musicxml', response.headers['content-type'])
        self.assertEqual(ET.fromstring(response.text).findtext('.//beats'), '3')
        for width in (350, 860):
            result = self.client.post(f'/export?format=sheet&width={width}', json=payload)
            self.assertEqual(result.status_code, 200, result.text[:80])
            ids = {e.get('id') for page in result.json()['pages'] for e in ET.fromstring(page).iter()}
            for i in range(len(self.notes)):
                self.assertIn(f'tt{i}-0', ids)
        for bad in ('bpm=0', 'meter=5/0', 'meter=3/4&pickup=3'):
            response = self.client.post('/export?format=sheet&'+bad, json=payload)
            self.assertIn(response.status_code, (400, 422))

    def test_blank_staff_and_repeated_attacks(self):
        for notes in [[], [event(.1,.12,1), event(.12,.16,2), event(.2,.4,3)]]:
            score = ET.fromstring(musicxml(Performance(**draft(notes))))
            self.assertEqual(len(score.findall('.//pitch')), len(notes))
            self.assertIsNotNone(score.find('.//rest'))
