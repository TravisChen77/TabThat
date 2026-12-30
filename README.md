# TabThat

Turn one solo guitar performance into editable six-string tab and sheet music. Watch the original video beside the score, slow down a passage and compare your recording with the synthesized tab. The local editor accepts MP4, MOV, WAV or MP3 files up to two minutes long in standard tuning.

## Start the editor

Run from the repository root. Tested with Python 3.11 on Apple Silicon macOS. If you have a `.venv` already, skip the first command and run the install command to pick up the local Verovio sheet music renderer.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [TabThat](http://127.0.0.1:8000). Try **Guitar riff** or **Scale** for an audio demo. To see synchronized video, drop a recording into the upload area and click **Transcribe**.

Use trusted files on localhost. Uploads go to temporary storage. The editor saves working drafts in local browser storage. Export a copy for permanent storage. The audio environment includes ffmpeg via imageio-ffmpeg and Spotify Basic Pitch with ONNX. Warnings about unused model runtimes are expected. No training, hosted transcription service or API key is required.

## Project layout

Run commands from the repository root. The editor starts from `app.py`. Run supporting Python modules with `python -m` so the editor and command-line tools use the same imports.

| Folder | Contents |
| --- | --- |
| [tabthat/](tabthat/) | Audio detection, fingering, techniques, notation and exports |
| [tabthat/vision/](tabthat/vision/) | Calibration, tracker, worker bridge and standalone tracker server |
| [web/](web/) | HTML, CSS and JavaScript for both interfaces |
| [tests/](tests/) | App, tracker and Chrome tests |
| [tools/](tools/) | Evaluation, benchmarking and fixture generation |
| [fixtures/](fixtures/) | Demo recordings and expected notes |
| [docs/](docs/) | [Issue register](docs/ISSUES.md), guides and evaluation reports |
| [requirements/](requirements/) | Optional tracker and benchmark dependencies. The main app uses `requirements.txt` |
| `out/` | Local generated files and saved tracking, excluded from Git |

## Review a recording

1. Leave **Capo** blank for the manifest value or fret 0. Enter a physical capo fret to override it. String 1 is high E. Fret 0 is open relative to the capo. The physical fret limit is 19.
2. For new videos, choose **Calibrate video** after [installing the optional tracker](docs/VISION.md). Pick two physical frets from 1–19. Click each E string halfway across each fret space and check the numbered grid. **Show tracking** lets you compare the fingertips, hand span and enforced limits with the video. **Auto** reuses saved tracking in `out/vision/` and falls back to audio alone. With a manifest, Auto matches filename and checksum to a sample ID. Without one, it looks for the video's checksum in the first line of a JSONL file. You can also choose **Audio only** or **Attach vision file**. Check the status below the score for hand-position coverage.
3. Press **Play** or click the video. The moving blue line follows playback and sounding frets light up. Click the staff to seek, or use the scrubber, speed selector and repeat button. **Follow** scrolls to the playing row. The browser displays the original video locally when it supports the codec. The extracted audio and tab work independently of video playback.
4. Switch between **Original** and **Synth** at any point. Select a fret or step with the arrow keys to preview one note. Original plays about 1.5 seconds of recording, starting up to half a second before the attack. Synth plays the selected pitch. During full playback it plays the edited tab. The inspector stays on the selected note.
5. Use **Next flagged** to review amber notes. They include low audio scores, disputed contacts, close fingering choices, uncertain techniques and shortened sustains. **Cycle fingering** checks pitch-equivalent positions against the current tab and the physical fret limit at the attack. Edits check simultaneous hand reach and confirmed fret limits at the original attack. If tracking is wrong, recalibrate or select **Audio only**. Use **+ Chord note** for a missing voice and **+ At playhead** for a missed attack. Check dropped detections when a chord sounds thin. Edits reject same-string overlaps. **Undo** reverses changes.
6. Use **Next technique** to check suggestions. Select a note and change **Technique** to add, correct or remove a marking. Set a hammer-on (`h7`) or pull-off (`p5`) on the destination note. For slides, select the destination note and choose **Slide up** (`5/9`) or **Slide down** (`9\5`). Both notes must be fretted on the same string. A bend (`7b9`) starts at fret 7 and rises two semitones. A natural harmonic (`<7>`) gives the touch fret, relative to the capo. Supported nodes are 5, 7 and 12. See [detection and limitations](docs/TECHNIQUES.md).
7. Switch from **Tab** to **Sheet music**. Both views share the same performance and playhead. Adjust **BPM**, **Meter** and **First note on beat** to correct the estimated rhythm, then use **Print** for paper or PDF. The beat grid only changes the staff and MusicXML. Strums group distinct strings within 55 ms of the first attack.
8. **Export** downloads edited ASCII text, MIDI, MusicXML or annotation JSON. MIDI and JSON preserve individual timings. For JSON, provide an ID like `TT-0002`. Save drafts under `02-annotations/pending/`. After checking the entire performance including technique markings, tick the verification box and save `TT-####.json` under `02-annotations/verified/`. Editing clears verification.

Click a chord name above the tab to hear the full strum. Select a fret to inspect
its [chord shape and sounding pitches](docs/CHORDS.md#chord-names-and-shapes).

## Recover an edit

Use **Apply** or **Cancel** before switching notes or recordings. After a reload, transcribe the same recording in the same browser, at the same address, with the same capo and blank-tab setting. Accept the restore prompt to recover applied edits and unfinished fields. **Undo** treats all previously applied changes as one step. **Discard draft** clears the local copy and returns to the initial tab. A restored draft always needs fresh verification.

The browser saves note positions, timing, techniques, bend amounts, selection and pending form values under the recording checksum. Audio, video and verification stay out of the draft. Browser storage can be cleared, blocked or unavailable. Use JSON export for a separate copy, especially on a shared machine.

## How the draft is chosen

The detector checks isolated short notes for a fresh pluck. In quick single-note runs it also checks for a change in the dominant pitch, so a quieter note can follow a louder one without a volume spike. Select a note marked **Fast pitch change recovered** to compare it with the original at half speed. Overlapping voices, bends, ringing strings and very short attacks can still cause misses or extras.

The audio pass detects pitches and attacks. A confirmed physical hand span limits every fretted note in the strum, even when a fingertip is partly obscured. Open strings remain available. If the pitches cannot fit together, the editor keeps a playable subset and lists the other pitches in **Review dropped detections**. A lone fingertip or missing tracking cannot establish a span. Technique detection can combine bend targets, identify legato transitions or recover a harmonic within the same limits. Only reviewed references can establish accuracy. The Day 3 batch results predate this integration.

Strums use a 55 ms inclusive window anchored to the first attack, rounded to microseconds. A sounding note constrains the hand until its release, including across strums. The solver checks a seven-fret span and estimates the minimum number of fingers, allowing barres. If a new position requires lifting a finger, the inspector shows the earlier release. These checks approximate ordinary playing and can exclude unusual techniques.

**Show tracking** separates moving finger estimates in physical frets from the contacts accepted at each onset and the final tab. Contacts and tab positions are relative to the capo. The inspector shows the audio note score separately from the evidence for a fret and string. All scores are heuristic. The summary describes the original prediction before edits.

One broad hand range alone cannot cut more than 100 ms from an audio sustain. For longer overlaps, the solver weighs support at both attacks and checks whether the previous pitch keeps ringing. Consistent hand ranges can support a short run. Recovered chord tones cannot cut a sustain. The inspector shows the time lost. The [paired evaluation](docs/EVALUATION.md) compares placement and release times on verified clips.

For the original predictions including confidence, alternatives and dropped notes, expand **Original predictions** or call the API.

```sh
curl -f -F file=@fixtures/scale.wav -F capo=0 http://127.0.0.1:8000/transcribe
```

## Optional local review set

To fill in IDs and capo on uploads, set `TABTHAT_MANIFEST`. Setting `TABTHAT_RAW` as well lets the editor serve the five [Day 3 review clips](docs/DAY3.md) from disk to local clients. Only enable this on a trusted computer. Keep the server on loopback. Restart it with the paths to your local copies.

```sh
TABTHAT_MANIFEST="$HOME/Downloads/manifest.csv" \
TABTHAT_RAW="$HOME/Downloads/guitar sample videos" \
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Select a clip under **Review set** and click **Transcribe**. See [evaluation instructions](docs/EVALUATION.md) for timing manual sessions and scoring verified annotations. The originals, manifest, vision files and annotation exports stay outside Git.

## Tests and evaluation

```sh
.venv/bin/python -m unittest -v
.venv/bin/python -m tabthat.pipeline
.venv/bin/python -m tools.evaluate --vision-dir out/vision --output out/tech/latest --report out/tech/latest.md
```

The first command covers the API, exports, scoring, hint handling, fingering and synthetic polyphonic tests. The second transcribes the bundled fixtures into `out/`. Regenerate the synthetic WAVs with `.venv/bin/python -m tools.synth`. The final command needs the matching local manifest and originals. It replaces the selected predictions and report. Run the [tracker tests](docs/VISION.md) in the separate vision environment.

For an optional end-to-end browser test, keep the editor running on port 8000 and run these commands in a second terminal from the repository root with Google Chrome installed.

```sh
.venv/bin/python -m pip install playwright==1.52.0
.venv/bin/python -m tests.browser_smoke --port 8000
```

This creates a temporary MP4 from the scale fixture and checks playback, seeking, looping, technique edits, chord previews, calibration, switching views, print generation, downloads, the phone layout, blank tabs, draft recovery and fingering alternatives after edits.

[Latest results](docs/REPORT.md) · [Day 3 results](docs/DAY3.md) · [Per-clip diagnostics](docs/EVAL-DAY3.md) · [Model comparison](docs/MODEL_COMPARISON.md) · [Chord checks](docs/CHORDS.md)
