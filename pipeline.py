import json
from itertools import groupby
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
import wave

from imageio_ffmpeg import get_ffmpeg_exe
from detect import detect
from fingering import assign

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


def transcribe(source):
    with TemporaryDirectory() as folder:
        wav = Path(folder) / 'mono.wav'
        extract(source, wav)
        notes, dropped = assign(detect(wav))
    return render(notes, dropped)


def render(notes, dropped):
    lines = [name + '|' for name in 'eBGDAE']
    highlights = []
    for _, group in groupby(notes, key=lambda n: n['start']):
        column = ['---'] * 6
        for note in group:
            row = note['string'] - 1
            fret = str(note['fret'])
            if note['confidence'] < .5:
                highlights.append([row, len(lines[row]), len(fret)])
            column[row] = fret.ljust(3, '-')
        for i, cell in enumerate(column):
            lines[i] += cell
    return dict(engine='Basic Pitch', notes=notes, dropped=dropped,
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
