import json
import base64
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
import wave

from tabthat.vision.bridge import analyze_video

from imageio_ffmpeg import get_ffmpeg_exe
from tabthat.detect import detect, sustain_probe
from tabthat.fingering import assign
from tabthat.timing import columns
from tabthat.hints import MAX_FRAME_GAP, MissingChecksum, apply_hints, frame_period
from tabthat.techniques import analyze

FORMATS = {'.mp4': 'mov', '.mov': 'mov', '.mp3': 'mp3', '.wav': 'wav'}


def extract(source, wav):
    fmt = FORMATS.get(source.suffix.lower())
    if not fmt:
        raise ValueError('Choose MP4, MOV, MP3 or WAV.')
    try:
        result = subprocess.run([
            get_ffmpeg_exe(), '-nostdin', '-hide_banner', '-protocol_whitelist', 'file',
            '-f', fmt, '-i', str(source), '-map', '0:a:0', '-t', '121',
            *(['-af', 'aresample=async=1:first_pts=0'] if fmt == 'mov' else []),
            '-ac', '1', '-ar', '22050', '-c:a', 'pcm_s16le', str(wav)
        ], capture_output=True, timeout=45, check=True)
    except subprocess.SubprocessError as exc:
        raise ValueError('Cannot decode audio from this file.') from exc
    duration = re.search(rb'Duration: (\d+):(\d+):([\d.]+)', result.stderr)
    container_duration = 0
    if duration and fmt == 'mov':
        h, m, s = map(float, duration.groups())
        container_duration = h*3600 + m*60 + s
        if container_duration > 120:
            raise ValueError('Maximum duration is two minutes.')
    with wave.open(str(wav)) as audio:
        if audio.getnframes() > 120 * audio.getframerate():
            raise ValueError('Maximum duration is two minutes.')
        if not audio.getnframes():
            raise ValueError('Empty audio.')
    return container_duration


def file_checksum(source):
    with source.open('rb') as stream:
        return hashlib.file_digest(stream, 'md5').hexdigest()


def first_video_time(source):
    # Same FFmpeg container-relative origin as the extracted audio.
    try:
        probe = subprocess.run([
            get_ffmpeg_exe(), '-nostdin', '-hide_banner', '-protocol_whitelist', 'file',
            '-f', 'mov', '-i', str(source), '-map', '0:v:0', '-frames:v', '1',
            '-vf', 'showinfo', '-f', 'null', '-'
        ], capture_output=True, timeout=30, check=True)
        match = re.search(rb'pts_time:\s*([^ ]+)', probe.stderr)
        if match:
            return max(0., float(match[1]))
    except subprocess.SubprocessError:
        pass
    raise ValueError('Cannot determine video timing. Try audio only.')


def transcribe(source, capo=0, vision_path=None, *, include_audio=False, checksum=None,
               calibration=None, auto_hints=False):
    metadata = dict(capo=capo)
    with TemporaryDirectory() as folder:
        wav = Path(folder) / 'mono.wav'
        container_duration = extract(source, wav)
        with wave.open(str(wav)) as audio:
            duration = audio.getnframes() / audio.getframerate()
        metadata['duration_s'] = duration
        if include_audio:
            metadata['audio_url'] = 'data:audio/wav;base64,' + base64.b64encode(
                wav.read_bytes()).decode('ascii')
        bend_candidates = []
        detected = detect(wav, capo=capo, bend_candidates=bend_candidates)
        detected = [n for n in detected if 0 <= n['start'] < min(duration, n['end'])]
        for n in detected:
            n['end'] = min(n['end'], duration)
        usable = [n for n in detected if 'reason' not in n]
        observations, trace, tracking = [], [], []
        warning = None
        offset = 0.
        try:
            if (calibration or vision_path) and source.suffix.lower() in ('.mov', '.mp4'):
                offset = first_video_time(source)
            if calibration:
                vision_path, warning = analyze_video(
                    source, calibration, video_offset=offset, workspace=Path(folder))
            if vision_path and not checksum:
                checksum = file_checksum(source)
            metadata['vision_summary'] = warning or apply_hints(
                usable, vision_path, checksum, max(duration, container_duration), offset,
                observations=observations, trace=trace if include_audio else None,
                tracking=tracking if include_audio else None)
            if trace:
                metadata['tip_trace'] = trace
            if any(frame for _, frame in tracking):
                metadata['tracking_trace'] = tracking
            if trace or tracking:
                period = frame_period([t for t, _ in tracking or trace])
                metadata['tip_display_s'] = min(MAX_FRAME_GAP, max(.06, period * 1.05))
        except MissingChecksum:
            vision_path = None
            metadata['vision_fallback'] = True
            metadata['vision_summary'] = 'Audio only. Regenerate tracking with the recording checksum.'
        except (OSError, ValueError):
            if not (calibration or auto_hints):
                raise
            vision_path = None
            metadata['vision_fallback'] = True
            metadata['vision_summary'] = 'Audio only. Could not align vision with this recording.'
        audio_reference = [] if vision_path else None
        notes, dropped = assign(usable, capo, sustain=sustain_probe(wav) if vision_path else None,
                                audio_reference=audio_reference)
        absorbed = analyze(wav, notes, capo, observations, out_of_range=dropped,
                           bend_candidates=bend_candidates, audio_reference=audio_reference)
        dropped.extend(absorbed)
    if vision_path:
        used = sum(bool(n.get('vision_used')) for n in notes)
        changed = sum(n.get('vision_changed', False) for n in notes)
        contacts = [n['vision_contact'] for n in notes if n.get('vision_contact')]
        exact = sum(c['string'] is not None for c in contacts)
        conflicts = sum(bool(n.get('placement_conflict')) for n in notes)
        close = sum(bool(n.get('placement_alternative')) for n in notes)
        uncertain = sum(bool(n.get('ambiguous_contact')) for n in notes)
        limited = sum(bool(n.get('physical_bounds')) for n in notes)
        reviewed = sum(bool(n.get('range_conflict')) for n in dropped)
        metadata['vision_counts'] = dict(played=len(notes), guided=used, string_and_fret=exact,
                                         fret_only=len(contacts)-exact, changed=changed,
                                         conflicts=conflicts, ambiguous=close, ambiguous_contacts=uncertain,
                                         range_limited=limited, range_conflicts=reviewed)
        metadata['vision_summary'] += (
            f' {used} of {len(notes)} played notes used guidance. '
            f'{exact} had string and fret evidence, {len(contacts)-exact} had fret evidence only. '
            f'{changed} changed string vs audio alone.')
        if conflicts or close:
            metadata['vision_summary'] += f' {conflicts} contact conflicts, {close} close choices.'
        if uncertain:
            metadata['vision_summary'] += f' Unclear finger assignment on {uncertain} chord notes.'
        if limited or reviewed:
            metadata['vision_summary'] += f' Physical fret limits applied to {limited} played notes.'
        if reviewed:
            metadata['vision_summary'] += f' {reviewed} could not fit. See Review dropped detections.'
        cuts = [n['audio_end'] - n['end'] for n in notes if n.get('audio_end', 0) > n['end']]
        if cuts:
            metadata['vision_summary'] += f' {len(cuts)} shorter sustains ({sum(cuts):.3f} s total).'
    dropped.extend(n for n in detected if 'reason' in n)
    return render(notes, sorted(dropped, key=lambda n: n['start'])) | metadata


def tab_token(note):
    fret = note['fret']
    technique = note.get('technique')
    if technique == 'bend':
        return f"{fret}b{fret + note['bend_semitones']:g}"
    if technique == 'harmonic':
        return f'<{fret}>'
    return {'slide_up': '/', 'slide_down': '\\', 'hammer_on': 'h', 'pull_off': 'p'}.get(technique, '') + str(fret)


def render(notes, dropped):
    # Anchor each strum to its first onset. Never chain adjacent short
    # intervals together or overwrite a repeated string.
    ordered = sorted(notes, key=lambda n: (n['start'], n.get('pitch', 0)))
    lines = [name + '|' for name in 'eBGDAE']
    highlights = []
    for index, group in enumerate(columns(ordered)):
        width = max(3, 1 + max(len(tab_token(n)) for n in group))
        column = ['-'*width] * 6
        for note in group:
            note['column'] = index
            row = note['string'] - 1
            fret = tab_token(note)
            if ((note.get('confidence') is not None and note['confidence'] < .5)
                    or note.get('placement_conflict') or note.get('placement_alternative')
                    or note.get('ambiguous_contact')
                    or note.get('technique_suggestion') or note.get('damped')
                    or note.get('audio_end', 0) > note.get('end', 0)):
                highlights.append([row, len(lines[row]), len(fret)])
            column[row] = fret.ljust(width, '-')
        for i, cell in enumerate(column):
            lines[i] += cell
    return dict(engine='Basic Pitch', notes=ordered, dropped=dropped,
                tab='\n'.join(line + '|' for line in lines), highlights=highlights)


if __name__ == '__main__':
    Path('out').mkdir(exist_ok=True)
    for source in sorted(Path('fixtures').iterdir()):
        if source.suffix.lower() in FORMATS:
            start = perf_counter()
            data = transcribe(source)
            print(source, round(perf_counter()-start, 3), [n['pitch'] for n in data['notes']])
            base = Path('out') / source.name
            Path(str(base)+'.json').write_text(json.dumps(data, indent=2)+'\n')
            Path(str(base)+'.txt').write_text(data['tab']+'\n')
