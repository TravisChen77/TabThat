from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pipeline import transcribe

app = FastAPI()


@app.get('/')
def index():
    return FileResponse(Path(__file__).with_name('index.html'))


@app.post('/transcribe')
def upload(file: UploadFile):
    with TemporaryDirectory() as folder:
        source = Path(folder) / ('input' + Path(file.filename or '').suffix)
        with source.open('wb') as dest:
            copyfileobj(file.file, dest)
        try:
            return transcribe(source)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
