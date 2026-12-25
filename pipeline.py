import json
import base64
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
import wave

from vision_bridge import analyze_video

from imageio_ffmpeg import get_ffmpeg_exe
from detect import detect
from fingering import assign
from timing import columns
from hints import apply_hints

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
               calibration=None):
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
        detected = detect(wav)
    detected = [n for n in detected if 0 <= n['start'] < min(duration, n['end'])]
    for n in detected:
        n['end'] = min(n['end'], duration)
    usable = [n for n in detected if 'reason' not in n]
    with TemporaryDirectory() as folder:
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
                usable, vision_path, checksum, max(duration, container_duration), offset)
        except ValueError:
            if not calibration:
                raise
            vision_path = None
            metadata['vision_summary'] = 'Audio only. Could not align vision with this recording.'
    notes, dropped = assign(usable, capo)
    if vision_path:
        used = sum(n['vision_used'] for n in notes)
        changed = sum(n.get('vision_changed', False) for n in notes)
        metadata['vision_summary'] += f' {used} played notes had hints. {changed} changed string vs audio alone.'
        cuts = [n['audio_end'] - n['end'] for n in notes if n.get('audio_end', 0) > n['end']]
        if cuts:
            metadata['vision_summary'] += f' {len(cuts)} shorter sustains ({sum(cuts):.3f} s total).'
    dropped.extend(n for n in detected if 'reason' in n)
    return render(notes, sorted(dropped, key=lambda n: n['start'])) | metadata


def render(notes, dropped):
    # Anchor each strum to its first onset. Never chain adjacent short
    # intervals together or overwrite a repeated string.
    ordered = sorted(notes, key=lambda n: (n['start'], n.get('pitch', 0)))
    lines = [name + '|' for name in 'eBGDAE']
    highlights = []
    for index, group in enumerate(columns(ordered)):
        column = ['---'] * 6
        for note in group:
            note['column'] = index
            row = note['string'] - 1
            fret = str(note['fret'])
            if ((note.get('confidence') is not None and note['confidence'] < .5)
                    or note.get('placement_conflict') or note.get('damped')
                    or note.get('audio_end', 0) > note.get('end', 0)):
                highlights.append([row, len(lines[row]), len(fret)])
            column[row] = fret.ljust(3, '-')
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
