import json
import base64
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
import wave

from imageio_ffmpeg import get_ffmpeg_exe
from detect import detect
from fingering import assign, STRUM_S
from hints import apply_hints
from techniques import analyze

FORMATS = {'.mp4': 'mov', '.mov': 'mov', '.mp3': 'mp3', '.wav': 'wav'}


def extract(source, wav):
    fmt = FORMATS.get(source.suffix.lower())
    if not fmt:
        raise ValueError('Choose MP4, MOV, MP3 or WAV.')
    try:
        result = subprocess.run([
            get_ffmpeg_exe(), '-nostdin', '-hide_banner', '-protocol_whitelist', 'file',
            '-f', fmt, '-i', str(source), '-map', '0:a:0', '-t', '121',
            '-ac', '1', '-ar', '22050', '-c:a', 'pcm_s16le', str(wav)
        ], capture_output=True, timeout=45, check=True)
    except subprocess.SubprocessError as exc:
        raise ValueError('Cannot decode audio from this file.') from exc
    duration = re.search(rb'Duration: (\d+):(\d+):([\d.]+)', result.stderr)
    if duration and fmt == 'mov':
        h, m, s = map(float, duration.groups())
        if h*3600 + m*60 + s > 120:
            raise ValueError('Maximum duration is two minutes.')
    with wave.open(str(wav)) as audio:
        if audio.getnframes() > 120 * audio.getframerate():
            raise ValueError('Maximum duration is two minutes.')
        if not audio.getnframes():
            raise ValueError('Empty audio.')


def file_checksum(source):
    with source.open('rb') as stream:
        return hashlib.file_digest(stream, 'md5').hexdigest()


def transcribe(source, capo=0, vision_path=None, *, include_audio=False, checksum=None, calibration=None):
    metadata = dict(capo=capo)
    with TemporaryDirectory() as folder:
        wav = Path(folder) / 'mono.wav'
        extract(source, wav)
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
        if vision_path and not checksum:
            checksum = file_checksum(source)
        usable = [n for n in detected if 'reason' not in n]
        warning = None
        if calibration:
            from vision_bridge import analyze_video
            vision_path, warning = analyze_video(source, calibration, workspace=Path(folder))
            checksum = checksum or file_checksum(source)
        observations, trace = [], []
        try:
            metadata['vision_summary'] = warning or apply_hints(
                usable, vision_path, checksum, duration, observations=observations,
                trace=trace if include_audio else None)
            if trace:
                metadata['tip_trace'] = trace
        except ValueError:
            if not calibration:
                raise
            metadata['vision_summary'] = 'Audio only. Could not align vision with this recording.'
        notes, dropped = assign(usable, capo)
        absorbed = analyze(wav, notes, capo, observations, out_of_range=dropped,
                           bend_candidates=bend_candidates)
        dropped.extend(absorbed)
    dropped.extend(n for n in detected if 'reason' in n)
    return render(notes, sorted(dropped, key=lambda n: n['start'])) | metadata


def tab_token(note):
    fret = note['fret']
    technique = note.get('technique')
    if technique == 'bend':
        return f"{fret}b{fret + note['bend_semitones']:g}"
    if technique == 'harmonic':
        return f'<{fret}>'
    return {'hammer_on': 'h', 'pull_off': 'p'}.get(technique, '') + str(fret)


def render(notes, dropped):
    # Anchor each strum to its first onset. Never chain adjacent short
    # intervals together or overwrite a repeated string.
    columns = []
    ordered = sorted(notes, key=lambda n: (n['start'], n.get('pitch', 0)))
    for note in ordered:
        if (not columns or note['start'] - first > STRUM_S
                or note['string'] in columns[-1]):
            first = note['start']
            columns.append({})
        note['column'] = len(columns) - 1
        columns[-1][note['string']] = note
    lines = [name + '|' for name in 'eBGDAE']
    highlights = []
    for group in columns:
        width = max(3, 1 + max(len(tab_token(n)) for n in group.values()))
        column = ['-'*width] * 6
        for note in group.values():
            row = note['string'] - 1
            fret = tab_token(note)
            if note.get('confidence') is not None and note['confidence'] < .5:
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
