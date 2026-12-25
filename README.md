# TabThat

Make and correct a draft guitar tab from one clean performance up to two minutes long. The local FastAPI editor takes MP4, MOV, WAV or MP3, with optional hand-position estimates from the separate vision tool. Standard tuning only.

## Start the editor

Run from the repository root. Tested with Python 3.11 on Apple Silicon macOS.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [TabThat](http://127.0.0.1:8000). For a local dataset, set the following variable **before** starting the server to fill in the sample ID and capo when the filename and file checksum match your manifest.

```sh
export TABTHAT_MANIFEST="$HOME/Downloads/manifest.csv"
```

Use trusted files on localhost. Uploads go to temporary storage, and editor changes live in the current page until exported. No training, external transcription service or API key is required. The audio environment includes ffmpeg via imageio-ffmpeg and the ONNX version of Spotify Basic Pitch. Warnings about other model runtimes are expected.

## Review a recording

1. Choose the file. Leave capo blank for the manifest value (otherwise 0), or enter the physical capo fret. String 1 is high E. Fret 0 is open relative to the capo. The physical fret limit is 19.
2. For audio alone, press **Transcribe**. For visual guidance, first use [TabThat Vision](VISION.md) in its separate Python environment. Under **Optional vision hints**, attach its JSONL for the same recording. Alternatively, save it as `out/vision/TT-####.jsonl` and check **Use saved analysis** with the manifest configured. Attached files take precedence. The editor checks the recording checksum when present. Older JSONL lacks this check.
3. Select a fret to preview a synthesized note. Switch to **Original** for about 1.5 seconds of recorded audio beginning up to half a second before the attack. **Play tab (Synth)** plays the entire current draft with its edited timings. Use the arrow keys to step through notes. Expand the video preview if the browser supports the codec. Yellow indicates model activation below 0.5. Use **Next low score** to jump to uncertain notes.
4. Cycle through available string choices, edit timing and position, or delete a note. Use **Add to chord** for a missing voice and **Add at playhead** for a missed attack. Review dropped detections separately. Edits reject same-string overlap. Use **Undo** to reverse changes.
5. Download the current ASCII text, MIDI or annotation JSON. The tab groups attacks on distinct strings within 55 ms of the first onset. MIDI and JSON keep the original timing. JSON requires a sample ID like `TT-0002`. Save drafts under `02-annotations/pending/`. Only after checking the entire performance, check the verification box and save `TT-####.json` under `02-annotations/verified/`. Any edit clears verification.

To get the original predictions directly without the audio preview, run

```sh
curl -f -F file=@fixtures/scale.wav -F capo=0 http://127.0.0.1:8000/transcribe
```

## Tests and evaluation

```sh
.venv/bin/python -m unittest -v
.venv/bin/python pipeline.py
.venv/bin/python evaluate.py --vision-dir out/vision
```

The first command covers the app, exports, scoring, hint handling, fingering and generated polyphonic tests. The second transcribes the bundled fixtures into `out/`. Regenerate those synthetic WAVs with `.venv/bin/python synth.py`. Run the final command only with the matching local manifest and originals. It replaces `EVAL.md` and the selected predictions under `out/day2/`. See [evaluation instructions](EVALUATION.md) for custom paths and a subset. Real recordings, drafts and vision files stay outside Git.

[Day 3 checks](DAY3.md) · [Day 2 report](REPORT.md) · [Per-clip diagnostics](EVAL.md) · [Vision setup and tests](VISION.md)
