# TabThat

Turn one solo guitar performance into an editable six-string tab. Watch the original video beside the score, slow down a passage and compare your recording with the synthesized tab. The local editor accepts MP4, MOV, WAV or MP3 files up to two minutes long in standard tuning.

## Start the editor

Run from the repository root. Tested with Python 3.11 on Apple Silicon macOS. Skip the first two commands if the audio environment is already installed.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [TabThat](http://127.0.0.1:8000). Try **Guitar riff** or **Scale** for an audio demo. To see synchronized video, drop a recording into the upload area and click **Transcribe**.

Use trusted files on localhost. Uploads go to temporary storage. Changes live in this page until exported. The audio environment includes ffmpeg via imageio-ffmpeg and Spotify Basic Pitch with ONNX. Warnings about unused model runtimes are expected. No training, hosted transcription service or API key is required.

## Review a recording

1. Leave **Capo** blank for the manifest value or fret 0. Enter a physical capo fret to override it. String 1 is high E. Fret 0 is open relative to the capo. The physical fret limit is 19.
2. **Auto** uses saved hand-position hints from `out/vision/TT-####.jsonl` for a recording matched by filename and checksum in the optional manifest. Otherwise it uses audio alone. Choose **Calibrate video** after [installing the optional tracker](VISION.md) to mark two numbered fret wires with four clicks and analyze the video in the same upload. You can also choose **Audio only** or **Attach vision file**. Check the status below the editor to see how much visual evidence was used.
3. Press **Play** or click the video. The moving blue line follows playback and sounding frets light up. Click the staff to seek, or use the scrubber, speed selector and repeat button. **Follow** scrolls to the playing row. The browser displays the original video locally when it supports the codec. The extracted audio and tab work independently of video playback.
4. Switch between **Original** and **Synth** at any point. Select a fret or step with the arrow keys to preview one note. Original plays about 1.5 seconds of recording, starting up to half a second before the attack. Synth plays the selected pitch. During full playback it plays the edited tab. The inspector stays on the selected note.
5. Amber marks model scores below 0.5. These scores are uncalibrated. Use **Next low score**, cycle fingerings, adjust timing or delete a note. Use **+ Chord note** for a missing voice and **+ At playhead** for a missed attack. Check dropped detections when a chord sounds thin. Edits reject same-string overlaps. **Undo** reverses changes.
6. **Export** downloads the edited ASCII text, MIDI or annotation JSON. The score groups attacks on distinct strings within 55 ms of the first onset. MIDI and JSON preserve individual timings. For JSON, provide an ID like `TT-0002`. Save drafts under `02-annotations/pending/`. Only after checking the entire performance, tick the verification box and save `TT-####.json` under `02-annotations/verified/`. Editing clears verification.

The audio pass selects notes. A second pass uses visual evidence to choose
strings for those same notes. A changed note shows its audio-only position.
The editor reports how many placements changed. The counts do not measure
accuracy. Day 3 batch results describe the original PR before this integration.

During a 55 ms strum, overlapping notes need distinct strings. Later ordinary
attacks may replace a ringing note, especially for a repeated pitch or a
supported finger contact. Optional recovered tones cannot cut off a sustain.
The seven-fret span limit can exclude unconventional chord shapes.

For the original predictions including confidence, alternatives and dropped notes, expand **Original predictions** or call the API.

```sh
curl -f -F file=@fixtures/scale.wav -F capo=0 http://127.0.0.1:8000/transcribe
```

## Optional local review set

To fill in IDs and capo on uploads, set `TABTHAT_MANIFEST`. Setting `TABTHAT_RAW` as well lets the editor serve the five [Day 3 review clips](DAY3.md) from disk to local clients. Only enable this on a trusted computer. Keep the server on loopback. Restart it with the paths to your local copies.

```sh
TABTHAT_MANIFEST="$HOME/Downloads/manifest.csv" \
TABTHAT_RAW="$HOME/Downloads/guitar sample videos" \
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Select a clip under **Review set** and click **Transcribe**. See [evaluation instructions](EVALUATION.md) for timing manual sessions and scoring verified annotations. The originals, manifest, vision files and annotation exports stay outside Git.

## Tests and evaluation

```sh
.venv/bin/python -m unittest -v
.venv/bin/python pipeline.py
.venv/bin/python evaluate.py --vision-dir out/vision --output out/day3/latest --report EVAL-DAY3.md
```

The first command covers the API, exports, scoring, hint handling, fingering and synthetic polyphonic tests. The second transcribes the bundled fixtures into `out/`. Regenerate the synthetic WAVs with `.venv/bin/python synth.py`. The final command needs the matching local manifest and originals. It replaces the selected predictions and report. Run the [tracker tests](VISION.md) in the separate vision environment.

For an optional end-to-end browser test, keep the editor running on port 8000 and run these commands in a second terminal from the repository root with Google Chrome installed.

```sh
.venv/bin/python -m pip install playwright==1.52.0
.venv/bin/python browser_smoke.py --port 8000
```

This creates a temporary MP4 from the scale fixture, tests playback, seeking, looping, editing and downloads, and checks the phone layout, blank tab and audio demo.

[Day 3 results](DAY3.md) · [Per-clip diagnostics](EVAL-DAY3.md) · [Model comparison](MODEL_COMPARISON.md) · [Chord checks](CHORDS.md) · [Day 2 report](REPORT.md)
