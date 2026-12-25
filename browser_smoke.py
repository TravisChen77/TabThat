"""Optional editor smoke test against a running local server with Chrome."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import sync_playwright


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
    page.click('#export')
    for fmt in ['json', 'mid', 'txt']:
        with page.expect_download() as result:
            page.click(f'[data-download={fmt}]')
        content = result.value.path().read_bytes()
        if fmt == 'json':
            draft = json.loads(content)
            assert draft['verified'] is False and len(draft['notes']) == 8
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
    page.click('#transcribe')
    page.wait_for_selector('#results')
    assert page.is_hidden('#watch') and page.is_hidden('#show-video')
    assert page.locator('.note').count() == 0 and page.inner_text('#timer').startswith('Pause')
    page.click('#insert')
    page.fill('#fret', '5')
    page.click('#apply')
    assert page.locator('.note').inner_text() == '5'
    page.click('#undo')
    page.click('#new')
    page.click('[data-demo=scale]')
    page.wait_for_selector('#results')
    assert page.locator('.note').count() == 8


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
        browser.close()
        assert not errors, errors
        print('Editor smoke test passed.')


if __name__ == '__main__':
    main()
