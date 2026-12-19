import csv
import os
import re
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response

from exports import Performance
from pipeline import transcribe, render, file_checksum

app = FastAPI()


@app.get('/')
def index():
    return FileResponse(Path(__file__).with_name('index.html'))


@app.get('/{asset}')
def editor(asset: Literal['editor.css', 'editor.js']):
    return FileResponse(Path(__file__).with_name(asset))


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


@app.post('/transcribe')
def upload(file: UploadFile, capo: int | None = Form(None, ge=0, le=19),
           sample_id: str | None = Form(None, pattern=r'^TT-[0-9]{4}$'),
           vision: UploadFile | None = None, include_audio: bool = Form(False),
           saved_hints: bool = Form(False)):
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
            except (OSError, KeyError, csv.Error, ValueError, AttributeError) as exc:
                raise ValueError('Check the configured TABTHAT_MANIFEST file.') from exc
            if saved_hints and hints is None:
                if not known_id:
                    raise ValueError('Saved vision hints require a match in TABTHAT_MANIFEST.')
                hints = Path('out/vision') / f'{known_id}.jsonl'
                if not hints.is_file():
                    raise ValueError('No saved vision for this clip. Uncheck saved hints or attach a JSONL.')
            result = transcribe(source, capo=known_capo if capo is None else capo,
                                vision_path=hints, include_audio=include_audio,
                                checksum=checksum)
            return dict(result, sample_id=sample_id or known_id, source_filename=filename,
                        source_checksum=checksum, verified=False)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@app.post('/export')
def export(performance: Performance, format: Literal['txt', 'mid', 'json']):
    if format == 'json':
        try:
            return performance.annotation()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if format == 'mid':
        return Response(performance.midi(), media_type='audio/midi')
    result = render([n.model_dump() for n in performance.notes], [])
    return PlainTextResponse(result['tab'] + '\n')
