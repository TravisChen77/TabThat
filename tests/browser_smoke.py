"""Optional editor smoke test against a running local server with Chrome."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from imageio_ffmpeg import get_ffmpeg_exe
from playwright.sync_api import sync_playwright

from tabthat.pipeline import file_checksum
from tools.synth import generate, generate_chords, generate_bright_chords, generate_texture


def check_techniques(page):
    """Exercise the real editor and all technique exports on a manual tab."""
    page.fill('#sample', 'TT-9998')
    page.click('#transcribe')
    page.wait_for_selector('#results')
    assert page.is_hidden('#watch') and page.is_hidden('#show-video')
    assert page.locator('.note').count() == 0 and page.inner_text('#timer').startswith('Pause')
    page.click('#insert')
    page.fill('#fret', '2')
    page.click('#apply')
    page.click('#add')
    page.fill('#fret', '15')
    page.click('#apply')
    assert 'reach' in page.inner_text('#feedback')
    page.click('#cancel')
    for i, (technique, fret) in enumerate([('slide_up', 15), ('slide_down', 4)], 1):
        page.click('#insert')
        page.select_option('#string', '1')
        page.fill('#start', str(i / 4))
        page.fill('#end', str((i+1) / 4))
        page.fill('#fret', str(fret))
        page.select_option('#technique', technique)
        page.click('#apply')
    assert page.locator('.note').all_text_contents() == ['2', '/15', r'\4']
    # Give this manual tab the measured timings of an automatic slide.
    # Check the source cuts off at the sweep, including seeks at half speed.
    assert page.evaluate("""() => {
      const landing = notes[1]
      const sweep = landing.start - .1
      landing.glide_start = sweep
      landing.slide_origin = notes[0].start
      const [source, target] = synthEvents(0, 1)
      const [during] = synthEvents(sweep + .05, .5)
      delete landing.glide_start
      delete landing.slide_origin
      const close = (a, b) => Math.abs(a-b) < 1e-6
      return close(source.offset + source.duration, sweep) &&
        close(target.offset + target.glideDuration, landing.start) &&
        during.note === landing && close(during.elapsed, .1) && close(during.glideDuration, .2)
    }""")
    for _ in range(3):
        page.click('#undo')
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


def check_drafts(page):
    # Start from the scale demo. Pending edits must survive every way out.
    page.fill('#fret', '13')
    page.select_option('#technique', 'bend')
    page.fill('#bend', '1.5')
    for selector in ('#next', '#delete', '#add', '#new', '.note:last-of-type'):
        page.locator(selector).last.click()
        assert page.input_value('#fret') == '13'
        assert 'Apply or cancel' in page.inner_text('#feedback')
    page.click('#apply')
    page.click('#next')
    page.fill('#fret', '7')
    page.select_option('#technique', 'harmonic')
    assert page.evaluate('hasChanges() && pendingEdit')
    dialogs = []

    def accept(dialog):
        dialogs.append(dialog.type)
        dialog.accept()

    page.on('dialog', accept)
    page.reload()
    # The same demo with a different capo must start clean.
    page.set_input_files('#file', 'fixtures/scale.wav')
    page.fill('#capo', '2')
    page.click('#transcribe')
    page.wait_for_selector('#results')
    assert not page.evaluate('hasChanges()')
    assert 'confirm' not in dialogs
    page.click('#new')
    page.click('[data-demo=scale]')
    page.wait_for_selector('#results')
    assert 'beforeunload' in dialogs and 'confirm' in dialogs, dialogs
    assert page.input_value('#fret') == '7'
    assert page.input_value('#technique') == 'harmonic'
    assert 'Touch fret 7' in page.inner_text('#technique-info')
    assert not page.is_checked('#verified')
    page.click('#cancel')
    page.click('#prev')
    assert page.input_value('#fret') == '13'
    assert page.input_value('#technique') == 'bend' and page.input_value('#bend') == '1.5'
    page.click('#cycle')
    assert page.evaluate("current.technique === 'bend' && current.bend_semitones === 1.5")
    page.click('#discard-draft')
    assert not page.evaluate('hasChanges() || localStorage.getItem(draftKey)')
    assert page.input_value('#fret') != '13'
    # A pending insertion in a blind session has no selected prediction.
    page.click('#new')
    page.check('#blank')
    page.set_input_files('#file', 'fixtures/scale.wav')
    page.click('#transcribe')
    page.wait_for_selector('#results')
    page.click('#insert')
    page.fill('#fret', '0')
    page.fill('#start', '.5')
    page.fill('#end', '1')
    page.reload()
    page.check('#blank')
    page.set_input_files('#file', 'fixtures/scale.wav')
    page.click('#transcribe')
    page.wait_for_selector('#results')
    assert page.inner_text('#selection') == 'New note'
    assert float(page.input_value('#start')) == .5
    assert page.locator('.note').count() == 0
    page.click('#apply')
    assert 'String 5, fret 19' in page.inner_text('#choices')
    for string in (2, 3, 4, 5, 1):
        page.click('#cycle')
        assert page.input_value('#string') == str(string)
    page.click('#add')
    page.fill('#start', '.555')
    page.click('#apply')
    assert page.evaluate('notes[0].column === notes[1].column')
    page.fill('#start', '.556')
    page.click('#apply')
    assert page.evaluate('notes[0].column !== notes[1].column')
    page.click('#discard-draft')
    assert page.locator('.note').count() == 0
    page.remove_listener('dialog', accept)


def check_alternatives(page, path):
    generate_chords(path)
    page.click('#new')
    page.set_input_files('#file', path)
    page.click('#transcribe')
    page.wait_for_selector('#results')
    high = page.locator('.note[title^="String 1, fret 0 "]').first
    second = page.locator('.note[title^="String 2, fret 0 "]').first
    high.click()
    assert page.is_disabled('#cycle')
    second.click()
    page.click('#delete')
    high.click()
    assert 'String 2, fret 5' in page.inner_text('#choices')
    page.click('#cycle')
    assert page.input_value('#string') == '2' and page.input_value('#fret') == '5'
    page.click('#undo')
    page.click('#undo')
    high.click()
    assert page.is_disabled('#cycle')
    # Changing time also releases the neighboring string. Applying the same
    # values again must not insert another step in the undo history.
    page.fill('#start', '.5')
    page.click('#apply')
    assert page.is_disabled('#cycle')
    second.click()
    page.fill('#end', '.5')
    page.click('#apply')
    page.click('#apply')
    high.click()
    assert 'String 2, fret 5' in page.inner_text('#choices')
    page.click('#undo')
    high.click()
    assert page.is_disabled('#cycle')


def check_fret_calibration(page):
    page.select_option('#guidance', 'manual')
    page.wait_for_selector('#frame')
    page.fill('#first', '0')
    assert '1 to 19' in page.inner_text('#cal-info')
    page.fill('#first', '6')
    page.fill('#last', '8')
    canvas = page.locator('#frame')
    box = canvas.bounding_box()
    points = [(.24, .3), (.73, .32), (.72, .7), (.25, .68)]
    for (x, y), prompt in zip(points, ['thick E string at the center of fret 6',
                                        'thick E string at the center of fret 8',
                                        'thin E string at the center of fret 8',
                                        'thin E string at the center of fret 6']):
        assert prompt in page.inner_text('#cal-info')
        canvas.click(position={'x': x*box['width'], 'y': y*box['height']})
    assert 'Check that each number' in page.inner_text('#cal-info')
    grid = page.evaluate('fretCalibration.grid(points, fretNumbers())')
    assert len(grid['labels']) == 3 and len(grid['lines']) == 4
    assert grid['lines'][0][0][0] < 320*.24 and grid['lines'][-1][0][0] > 320*.73
    assert page.evaluate('fretCalibration.payload(points, fretNumbers()).calibration_mode') == 'fret_centers'
    page.click('#undo-point')
    assert 'Point 4 of 4' in page.inner_text('#cal-info')
    page.click('#clear')
    assert 'Point 1 of 4' in page.inner_text('#cal-info')


def check_vision_evidence(page, folder):
    """A physical fret 7 contact is fret 5 in the tab with capo 2."""
    wav = folder / 'contact.wav'
    path = wav.with_suffix('.mp4')
    generate(wav, [66])
    subprocess.run([get_ffmpeg_exe(), '-loglevel', 'error', '-i', str(wav),
                    '-f', 'lavfi', '-i', 'color=size=320x180:rate=30:duration=1.1',
                    '-c:v', 'libx264', '-c:a', 'aac', str(path)], check=True)
    trace = path.with_suffix('.jsonl')
    frame = dict(mode='manual', source_checksum=file_checksum(path), frame_size=[320, 180],
                 hand_fret_range=dict(method='fingertips', low=6, high=8, confidence=.65, absolute=True),
                 wires=[dict(number=i, supported=True, line=[[20*i, 40], [20*i, 100]])
                        for i in range(13)],
                 strings=[dict(number=2, supported=True)],
                 fingers=dict(index=dict(visible=True, fret=7, string=2, contact='possible',
                                         confidence=.86, fret_confidence=.89,
                                         xy=[130, 80], physical_fret=7, range_supported=True,
                                         uv=[.63, .755], fret_position=6.55)))
    # Only the index has a string contact. The projected span becomes
    # enforceable when a second fingertip settles on another fret.
    frame['fingers'].update(middle=dict(visible=True, physical_fret=6, xy=[110, 65],
                                       contact='unknown', range_supported=False),
                            ring=dict(visible=True, physical_fret=8, xy=[150, 75],
                                      contact='unknown', range_supported=False))
    for settled in (False, True):
        frame['fingers']['middle']['range_supported'] = settled
        trace.write_text('\n'.join(json.dumps(dict(frame, time_s=i/30, tracking_lost=i==28))
                                   for i in range(33)))
        page.click('#new')
        page.set_input_files('#file', path)
        if not settled and page.evaluate('availability'):
            check_fret_calibration(page)
        page.fill('#capo', '2')
        page.select_option('#guidance', 'attach')
        page.set_input_files('#vision', trace)
        page.click('#transcribe')
        page.wait_for_selector('#watch')
        detail = page.inner_text('#note-detail')
        assert 'Index at S2 fret 5' in detail and 'string score 0.86' in detail, detail
        if not settled:
            assert 'Physical fret limit' not in detail, detail
    assert 'Physical fret limit 6–8' in detail, detail
    assert 'String 3' not in page.inner_text('#choices')
    assert '1 had string and fret evidence' in page.inner_text('#evidence')
    assert page.is_visible('#tracking-layer')
    assert page.inner_text('#tracking') == 'Hide tracking'
    page.click('#tracking')
    assert page.is_hidden('#tracking-layer')
    page.click('#tracking')
    page.evaluate('seekTo(.42)')
    overlay = page.inner_text('#tracking-label')
    assert 'I 7' in overlay and 'Onset contacts (capo 2)  S2 fret 5' in overlay, overlay
    assert 'Enforced at onset  6–8' in overlay, overlay
    assert 'Hand span  6–8 · partial evidence' in overlay, overlay
    alpha = """() => {
        const c = document.querySelector('#tracking-layer')
        return c.getContext('2d').getImageData(c.width*130/320,c.height*80/180,1,1).data[3]
    }"""
    assert page.evaluate(alpha) == 255
    page.evaluate('seekTo(.94)')
    assert 'unavailable' in page.inner_text('#tracking-label')
    assert page.evaluate(alpha) == 0
    page.evaluate('seekTo(.42)')
    page.click('#cycle')
    assert page.input_value('#fret') == '0'
    assert 'String 3' not in page.inner_text('#choices')
    assert 'Index at' not in page.inner_text('#note-detail')
    assert 'S2 fret 5' not in page.inner_text('#tracking-label')
    page.click('#undo')
    assert 'Index at S2 fret 5' in page.inner_text('#note-detail')


def check_ambiguous_chord(page, folder):
    """One visible finger at fret 5 could belong to either note at 8.3 s."""
    path = folder / 'ambiguous.wav'
    generate_chords(path)
    trace = path.with_suffix('.jsonl')
    frame = dict(mode='manual', source_checksum=file_checksum(path),
                 wires=[dict(number=i, supported=True) for i in range(13)],
                 fingers=dict(index=dict(visible=True, fret=5, string=None, contact='possible',
                                         confidence=.65, fret_confidence=.88,
                                         uv=[.46, .55], fret_position=4.55)))
    trace.write_text('\n'.join(json.dumps(dict(frame, time_s=8+i/30)) for i in range(18)))
    page.click('#new')
    page.set_input_files('#file', path)
    page.select_option('#guidance', 'attach')
    page.set_input_files('#vision', trace)
    page.click('#transcribe')
    page.wait_for_selector('#results')
    summary = page.inner_text('#evidence')
    assert 'Unclear finger assignment on 2 chord notes' in summary, summary
    assert '0 had string and fret evidence, 0 had fret evidence only' in summary, summary
    chord = page.locator('.note.low[title*=" at 8."]')
    assert chord.count() == 2
    for i in range(2):
        chord.nth(i).click()
        assert 'Fret alone cannot identify this chord tone' in page.inner_text('#note-detail')


def check_measured_edits(page):
    """Exercise the real edit and reload paths with deterministic attack evidence."""
    data = dict(source_filename='scale.wav', source_checksum='a'*32, duration_s=4.6,
                audio_url='/demo/scale', capo=0, vision_summary='Measured test attacks',
                notes=[dict(start=.2, end=.5, string=1, fret=5, pitch=69, confidence=.35,
                            physical_bounds=[5, 7], vision_used=True, vision_evidence='Measured',
                            placement_conflict=True),
                       dict(start=2, end=2.05, string=1, fret=5, pitch=69, confidence=.9,
                            physical_bounds=[5, 7]),
                       dict(start=2.06, end=2.4, string=2, fret=10, pitch=69, confidence=.9,
                            physical_bounds=[10, 12])],
                dropped=[dict(start=1, end=1.2, pitch=66, physical_bounds=[5, 6],
                              reason='outside physical frets 5–6', range_conflict=True)])

    def load():
        page.reload()
        page.click('[data-demo=scale]')
        page.wait_for_selector('#results')

    page.on('dialog', lambda dialog: dialog.accept())
    page.route('**/transcribe', lambda route: route.fulfill(json=data))
    load()
    # 01. Restore through localStorage and re-derive evidence from the prediction.
    page.fill('#end', '0.6')
    page.click('#apply')
    load()
    assert page.evaluate("""current.end === .6 && current.confidence === .35 &&
        current.vision_evidence === 'Measured' && current.placement_conflict &&
        needsReview(current) && current.physical_bounds.join() === '5,7'""")
    assert page.is_disabled('#cycle')
    assert 'String 2' not in page.inner_text('#choices')
    # Even a stale candidate cannot bypass the final check at commit time.
    assert page.evaluate("""() => {
        const original = alternatives
        try {
            alternatives = () => [{string:2, fret:10}]
            $('cycle').onclick()
            return current.fret === 5 && $('feedback').textContent.includes('5–7')
        } finally { alternatives = original }
    }""")

    # 02. A dropped-only attack stays unresolved until a valid correction.
    page.click('#review summary')
    page.click('#restore')
    page.click('#apply')
    assert '5–6' in page.inner_text('#feedback')
    assert page.evaluate('pendingEdit && notes.length === 3')
    page.click('#cancel')
    assert page.is_enabled('#restore')
    page.click('#restore')
    page.fill('#fret', '5')
    load()  # Preserve the pending detection identity as well as form fields.
    page.click('#apply')
    page.click('#review summary')
    assert page.is_disabled('#restore')
    assert 'Resolved' in page.locator('#dropped option').first.text_content()
    assert page.evaluate("notes.length === 4 && current.physical_bounds.join() === '5,6'")
    page.click('#undo')
    assert page.is_enabled('#restore')
    assert page.evaluate('notes.length === 3')
    page.click('#restore')
    page.fill('#fret', '5')
    page.click('#apply')
    load()
    assert page.is_disabled('#restore')
    page.click('#undo')
    assert page.is_enabled('#restore')

    # 05. The first edit stays on the original attack. A nearby second
    # strum takes over once closer, even within 55 ms of the first onset.
    page.click('#next')
    page.fill('#start', '2.001')
    page.fill('#fret', '12')
    page.click('#apply')
    assert '5–7' in page.inner_text('#feedback')
    page.fill('#fret', '5')
    page.click('#apply')
    assert page.evaluate("current.start === 2.001 && current.physical_bounds.join() === '5,7'")
    page.fill('#start', '2.045')
    page.fill('#end', '2.3')
    page.click('#apply')
    assert '10–12' in page.inner_text('#feedback')
    page.fill('#fret', '12')
    page.click('#apply')
    assert page.evaluate("current.fret === 12 && current.physical_bounds.join() === '10,12'")
    page.fill('#fret', '0')
    page.click('#apply')
    assert page.evaluate('current.fret === 0')

    # With capo 2, tab fret 5 is physical fret 7. The only other legal
    # position for MIDI 66 is open on string 1.
    data.update(capo=2, notes=[dict(start=.2, end=.5, string=2, fret=5, pitch=66,
                                   physical_bounds=[6, 8], confidence=.35)], dropped=[])
    load()
    page.fill('#end', '0.6')
    page.click('#apply')
    load()
    assert page.evaluate('alternatives(current)') == [dict(string=1, fret=0)]
    page.click('#cycle')
    assert page.evaluate("current.fret === 0 && current.physical_bounds.join() === '6,8'")
    page.click('#cycle')
    assert page.evaluate('current.string === 2 && current.fret === 5')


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
        check_drafts(page)
        check_vision_evidence(page, Path(tmp))
        check_ambiguous_chord(page, Path(tmp))
        check_chords(page, Path(tmp))
        check_alternatives(page, Path(tmp) / 'chords.wav')
        check_measured_edits(page)
        browser.close()
        assert not errors, errors
        print('Editor smoke test passed.')


if __name__ == '__main__':
    main()
