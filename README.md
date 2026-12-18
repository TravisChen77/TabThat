# TabThat

Turn one clean solo guitar recording into a draft tab using audio alone. The local FastAPI app accepts MP4, MOV, WAV and MP3 up to 120 seconds.

## Run

From this repo on Apple Silicon macOS with Python 3.11 (tested with 3.11.1), run

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/ and choose a file. For JSON from another terminal run

```sh
curl -f -F file=@fixtures/scale.wav http://127.0.0.1:8000/transcribe
```

The pinned environment includes ffmpeg via imageio-ffmpeg and Spotify Basic Pitch 0.4.0 with its packaged ONNX model. Optional backend warnings about TensorFlow, TFLite or Core ML conversion are expected. No training or API key is needed.

## Reproduce the evaluation

With the virtual environment active, run

```sh
python synth.py
python -m unittest -v
python pipeline.py
```

The first command regenerates fixtures/scale.wav and fixtures/riff.wav. The last processes every supported file directly in fixtures/ and writes out/<filename>.json and out/<filename>.txt. Tests check the synthetic reference sequences in synth.py documented in fixtures/README.md.

## Read the output

Times are seconds, pitch is MIDI, string 1 is high E and string 6 is low E. Frets range from 0 to 19. Confidence is Basic Pitch's note activation. Yellow marks scores below 0.5. The JSON lists up to three available fingerings per played note, selected first and then alternatives ranked by movement from the preceding note. Alternatives may affect later notes. Dropped detections include a reason.

ASCII columns indicate distinct onset times in order. Exactly simultaneous notes share a column. Consult JSON for durations and rhythm. Uploads use temporary files. Run locally with trusted media only.

## Standalone vision prototype

See [VISION.md](VISION.md) for separate setup, interactive fret calibration and annotated video export.

After installing the vision dependencies, start the local browser interface with
`.venv-vision/bin/python vision_web.py` and open [TabThat Vision](http://127.0.0.1:8001).
