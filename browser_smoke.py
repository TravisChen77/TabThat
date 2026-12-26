"""Optional editor smoke test against a running local server with Chrome."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import sync_playwright


def check_techniques(page):
    """Exercise the real editor and all technique exports on a manual tab."""
    page.fill('#sample', 'TT-9998')
    page.click('#transcribe')
    page.wait_for_selector('#results')
    assert page.is_hidden('#watch') and page.is_hidden('#show-video')
    assert page.locator('.note').count() == 0 and page.inner_text('#timer').startswith('Pause')
    page.click('#insert')
    page.fill('#fret', '5')
    page.select_option('#technique', 'hammer_on')
    page.click('#apply')
    assert 'previous note' in page.inner_text('#feedback')
    page.select_option('#technique', '')
    page.click('#apply')
    assert page.locator('.note').inner_text() == '5'
    for i, (technique, fret) in enumerate([('hammer_on', 7), ('pull_off', 5),
                                           ('bend', 7), ('harmonic', 7)], start=1):
        page.click('#insert')
        page.select_option('#string', '1')
        page.fill('#start', str(i / 4))
        page.fill('#end', str((i+1) / 4))
        page.select_option('#technique', technique)
        page.fill('#fret', str(fret))
        page.click('#apply')
        assert page.locator('.note').count() == i+1
    symbols = ['5', 'h7', 'p5', '7b9', '<7>']
    assert page.locator('.note').all_text_contents() == symbols
    assert page.evaluate('current.pitch === 83')
    assert 'B5' in page.inner_text('#technique-info')
    assert page.evaluate('document.body.scrollWidth <= innerWidth')
    page.click('#synth + span')
    page.click('#next-technique')
    assert page.evaluate("current.technique === 'hammer_on'")
    page.wait_for_function('synthPlayback?.sources.size === 2')
    page.locator('.note').nth(3).click()
    page.wait_for_function('synthPlayback && [...synthPlayback.sources][0]?.detune.value >= 199')
    page.locator('.note').last.click()
    page.wait_for_function('synthPlayback && [...synthPlayback.sources][0] instanceof OscillatorNode')
    page.locator('.note').first.click()
    page.click('#delete')
    assert page.locator('.note').first.inner_text() == '7'
    page.click('#undo')
    assert page.locator('.note').all_text_contents() == symbols

    page.click('#export')
    for fmt in ['json', 'txt', 'mid']:
        with page.expect_download() as result:
            page.click(f'[data-download={fmt}]')
        content = result.value.path().read_bytes()
        if fmt == 'json':
            notes = json.loads(content)['notes']
            assert [n.get('technique') for n in notes] == [
                None, 'hammer_on', 'pull_off', 'bend', 'harmonic']
            assert notes[3]['bend_semitones'] == 2
        elif fmt == 'txt':
            assert all(s in content.decode().splitlines()[0] for s in symbols)
        else:
            assert content.startswith(b'MThd')
    page.click('#exports [data-close]')
    for _ in symbols:
        page.click('#undo')
    assert page.locator('.note').count() == 0


def check_editor(page, path):
    page.set_input_files('#file', path)
    page.fill('#sample', 'TT-9999')
    page.click('#transcribe')
    page.wait_for_selector('#watch', timeout=60000)
    assert page.locator('.note').count() == 8
    assert page.locator('#watch').bounding_box()['x'] > page.locator('#tab').bounding_box()['x']

    page.click('#play')
    page.wait_for_function("audio.currentTime > .4 && !video.paused && video.currentTime > .2")
    page.wait_for_function("Math.abs(audio.currentTime - video.currentTime) < .12")
    assert page.evaluate("parseFloat(document.querySelector('.cursor').style.left) > 0")
    page.select_option('#speed', '.5')
    page.click('#synth + span')
    page.wait_for_function("audio.muted && synthPlayback?.wholeTab && synthPlayback.sources.size > 0")
    assert page.evaluate("audio.playbackRate === .5 && video.playbackRate === .5")

    # Interrupt a playing tab. An asynchronous recording pause must not
    # prematurely cancel the separate, single-note Web Audio preview.
    page.locator('.note').nth(3).click()
    page.wait_for_function("audio.paused && video.paused && !audio.seeking && !video.seeking")
    page.wait_for_timeout(200)
    assert page.evaluate("!synthPlayback?.wholeTab && synthPlayback?.sources.size === 1")
    assert page.evaluate("Math.abs(video.currentTime - current.start) < .12")
    page.click('#original + span')
    assert page.evaluate("!synthPlayback && !audio.muted")
    page.click('#video-play')
    page.wait_for_function("!audio.paused && !video.paused")
    page.click('#play')
    page.click('#seek', position={'x': 10, 'y': 3})
    page.wait_for_function("audio.currentTime < .5 && video.currentTime < .5")
    page.click('#repeat')
    page.locator('#seek').press('End')
    page.locator('#seek').press('PageDown')
    page.wait_for_function("audio.currentTime > 4 && !audio.ended")
    page.click('#play')
    page.wait_for_function("audio.currentTime < 1 && !audio.paused")
    page.click('#play')
    page.click('#repeat')

    page.click('#delete')
    assert page.locator('.note').count() == 7
    page.click('#undo')
    assert page.locator('.note').count() == 8
    page.click('#music-view')
    page.wait_for_function('written.size === notes.length')
    page.locator('#paper g.note .notehead').nth(2).click()
    page.wait_for_function('current === notes[2] && !audio.paused && !video.paused')
    page.wait_for_function("written.get(current)[0].el.classList.contains('sounding')")
    assert page.evaluate('parseFloat(sheetCursor.style.left) > 0')
    page.select_option('#meter', '3/4')
    page.wait_for_function('written.size === notes.length && !document.querySelector("#print-sheet").disabled')
    assert page.pdf().startswith(b'%PDF')
    page.click('#tab-view')
    assert page.evaluate('buttons.get(current).classList.contains("selected")')
    page.click('#export')
    for fmt in ['json', 'mid', 'musicxml', 'txt']:
        with page.expect_download() as result:
            page.click(f'[data-download={fmt}]')
        content = result.value.path().read_bytes()
        if fmt == 'json':
            draft = json.loads(content)
            assert draft['verified'] is False and len(draft['notes']) == 8
        elif fmt == 'musicxml':
            score = ElementTree.fromstring(content)
            assert score.findtext('.//beats') == '3'
            assert len(score.findall('.//note/pitch')) == 8
        elif fmt == 'mid':
            assert content.startswith(b'MThd')
        else:
            assert len(content.splitlines()) == 6
    page.click('#exports [data-close]')
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('#watch').bounding_box()['y'] < page.locator('#tab').bounding_box()['y']
    assert page.evaluate('document.body.scrollWidth <= innerWidth')

    page.click('#new')
    page.check('#blank')
    page.set_input_files('#file', 'fixtures/riff.wav')
    check_techniques(page)
    page.click('#new')
    page.click('[data-demo=scale]')
    page.wait_for_selector('#results')
    assert page.locator('.note').count() == 8


def check_chords(page, folder):
    from synth import generate_chords, generate_bright_chords, generate_texture
    for generator, expected in [
        (generate_chords, 'E C D G Am F ? Em ? Dm'),
        (generate_bright_chords, 'A7 Bm F♯m D7 G C7 E C/G Dm/F ? ? C5'),
        (generate_texture, 'E5 A5 G5 D5 C A G B D/F♯ F E G Em F♯m Am Bm7 Am C'),
    ]:
        path = folder / (generator.__name__ + '.wav')
        generator(path)
        page.click('#new')
        page.set_input_files('#file', path)
        page.click('#transcribe')
        page.wait_for_selector('#results')
        assert page.evaluate("[...chords.values()].map(g=>g.name || '?')") == expected.split()
        assert page.evaluate('document.body.scrollWidth <= innerWidth')
        page.locator('.chord-tag').first.click()
        assert page.inner_text('#chord-title') == expected.split()[0]
        assert page.locator('#shape span').count() == 6
        page.click('#synth + span')
        page.click('#hear-chord')
        page.wait_for_function("synthPlayback?.sources.size === [...chords.values()][0].voices.length")
        if generator == generate_chords:
            page.click('#delete')
            assert page.locator('#shape .finger, #shape .open').count() == 5
            page.click('#undo')
            assert page.locator('#shape .finger, #shape .open').count() == 6
        page.set_viewport_size({'width': 1300, 'height': 940})


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--port', type=int, default=8000)
    port = args.parse_args().port
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        path = Path(tmp) / 'scale.mp4'
        subprocess.run([get_ffmpeg_exe(), '-loglevel', 'error', '-i', 'fixtures/scale.wav',
                        '-f', 'lavfi', '-i', 'testsrc2=size=320x180:duration=4.6',
                        '-c:v', 'libx264', '-c:a', 'aac', str(path)], check=True)
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('response', lambda r: errors.append(str(r.status) + ' ' + r.url[:120])
                if r.status >= 400 else None)
        page.goto(f'http://127.0.0.1:{port}/')
        check_editor(page, path)
        check_chords(page, Path(tmp))
        browser.close()
        assert not errors, errors
        print('Editor smoke test passed.')


if __name__ == '__main__':
    main()
