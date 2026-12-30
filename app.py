import csv
import json
import os
import re
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import FastAPI, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response

from tabthat.exports import Performance
from tabthat.vision import bridge as vision_bridge
from tabthat.pipeline import transcribe, render, file_checksum
from tabthat.sheet import engrave, musicxml

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'
app = FastAPI()


@app.get('/')
def index():
    return FileResponse(WEB / 'index.html')


@app.get('/demo/{sample}')
def demo(sample: Literal['riff', 'scale']):
    return FileResponse(ROOT / 'fixtures' / f'{sample}.wav')


# Local review is opt-in. Only serve explicitly chosen samples whose contents
# still match the configured manifest. No arbitrary client-supplied paths.
REVIEW_SET = ('TT-0018', 'TT-0006', 'TT-0002', 'TT-0014', 'TT-0022')


def review_files():
    root = os.getenv('TABTHAT_RAW')
    manifest = os.getenv('TABTHAT_MANIFEST')
    if not root or not manifest:
        return {}
    try:
        folder = Path(root).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError
        with Path(manifest).expanduser().open(encoding='utf-8-sig', newline='') as stream:
            rows = csv.DictReader(stream)
            required = {'Sample ID', 'Original filename', 'Checksum'}
            if not required.issubset(rows.fieldnames or []):
                raise ValueError
            files = {}
            for row in rows:
                if row['Sample ID'] not in REVIEW_SET:
                    continue
                if not row['Original filename'] or not row['Checksum']:
                    raise ValueError
                path = (folder / row['Original filename']).resolve()
                if path.parent == folder and path.is_file() and path.suffix.lower() in ('.mov', '.mp4'):
                    files[row['Sample ID']] = (path, row['Checksum'].lower())
            return files
    except (OSError, RuntimeError, csv.Error, ValueError) as exc:
        raise HTTPException(400, 'Check TABTHAT_RAW and TABTHAT_MANIFEST.') from exc


@app.get('/api/setup')
def setup():
    files = review_files()
    return dict(vision=vision_bridge.is_available(),
                samples=[dict(id=s, name=files[s][0].name) for s in REVIEW_SET if s in files])


@app.get('/api/review/{sample}')
def review_file(sample: str, x_tabthat: str = Header('')):
    if x_tabthat != 'editor':
        raise HTTPException(403, 'Open the local editor to use the review set.')
    entry = review_files().get(sample)
    if not entry or file_checksum(entry[0]) != entry[1]:
        raise HTTPException(404, 'Original unavailable or checksum mismatch.')
    return FileResponse(entry[0], headers={'Cache-Control': 'no-store'})


@app.get('/{asset}')
def editor(asset: Literal['editor.css', 'editor.js', 'drafts.js', 'intake.js', 'calibration.js',
                          'score.js', 'transport.js', 'sheet.js', 'chords.js']):
    return FileResponse(WEB / asset)


def identify(checksum, filename):
    """Opt in to the local manifest. Match file contents, not similar names."""
    location = os.environ.get('TABTHAT_MANIFEST')
    if location:
        with Path(location).expanduser().open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                if (row['Checksum'].lower() == checksum and row['Original filename'] == filename
                        and row['Tuning'].lower() == 'standard'):
                    capo = row['Capo position']
                    if not re.fullmatch(r'TT-[0-9]{4}', row['Sample ID']):
                        raise ValueError('Invalid sample ID in local manifest.')
                    return row['Sample ID'], 0 if capo.lower() == 'none' else int(capo)
    return None, 0


def matching_tracking(checksum):
    """Allow a local Auto upload to reuse a standalone, checksum-tagged analysis."""
    for path in sorted(Path('out/vision').glob('*.jsonl')):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open(encoding='utf-8') as stream:
                first = json.loads(stream.readline(65536))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(first, dict) and first.get('source_checksum') == checksum:
            return path
    return None


@app.post('/transcribe')
def upload(file: UploadFile, capo: int | None = Form(None, ge=0, le=19),
           sample_id: str | None = Form(None, pattern=r'^TT-[0-9]{4}$'),
           vision: UploadFile | None = None, include_audio: bool = Form(False),
           saved_hints: bool = Form(False), auto_hints: bool = Form(False),
           calibration: str | None = Form(None, max_length=4096)):
    with TemporaryDirectory() as folder:
        filename = Path(file.filename or '').name
        source = Path(folder) / ('input' + Path(filename).suffix)
        with source.open('wb') as dest:
            copyfileobj(file.file, dest)
        hints = None
        if vision:
            hints = Path(folder) / 'hints.jsonl'
            with hints.open('wb') as dest:
                copyfileobj(vision.file, dest)
        try:
            checksum = file_checksum(source)
            try:
                known_id, known_capo = identify(checksum, filename)
            except (OSError, RuntimeError, KeyError, csv.Error, ValueError, AttributeError) as exc:
                raise ValueError('Check the configured TABTHAT_MANIFEST file.') from exc
            if calibration and (hints or saved_hints):
                raise ValueError('Choose either calibration or a saved vision file.')
            automatic = auto_hints and not (calibration or hints or saved_hints)
            if automatic:
                if known_id:
                    saved_hints = (Path('out/vision') / f'{known_id}.jsonl').is_file()
                elif not os.getenv('TABTHAT_MANIFEST') and source.suffix.lower() in ('.mp4', '.mov'):
                    hints = matching_tracking(checksum)
            if saved_hints and hints is None:
                if not known_id:
                    raise ValueError('Saved vision hints require a match in TABTHAT_MANIFEST.')
                hints = Path('out/vision') / f'{known_id}.jsonl'
                if not hints.is_file():
                    raise ValueError('No saved vision for this clip. Uncheck saved hints or attach a JSONL.')
            result = transcribe(source, capo=known_capo if capo is None else capo,
                                vision_path=hints, include_audio=include_audio,
                                checksum=checksum, calibration=calibration, auto_hints=automatic)
            return dict(result, sample_id=sample_id or known_id, source_filename=filename,
                        source_checksum=checksum, verified=False)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@app.post('/export')
def export(performance: Performance, format: Literal['txt', 'mid', 'json', 'musicxml', 'sheet'],
           bpm: int = Query(120, ge=40, le=240),
           meter: Literal['2/4', '3/4', '4/4', '6/8'] = '4/4',
           pickup: int = Query(0, ge=0, le=5), width: int = Query(840, ge=240, le=1500)):
    if format in ('sheet', 'musicxml'):
        if len(performance.notes) > 4000:
            raise HTTPException(400, 'Too many notes to engrave at once.')
        try:
            xml = musicxml(performance, bpm, meter, pickup)
            if format == 'sheet':
                return dict(pages=engrave(xml, width))
            return Response(xml, media_type='application/vnd.recordare.musicxml+xml')
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if format == 'json':
        try:
            return performance.annotation()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if format == 'mid':
        return Response(performance.midi(), media_type='audio/midi')
    result = render([n.model_dump() for n in performance.notes], [])
    return PlainTextResponse(result['tab'] + '\n')
