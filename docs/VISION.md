# Hand-position guidance

Use Python 3.11 in its own environment. MediaPipe Hands includes the pretrained
model and needs different protobuf dependencies from the audio app. On macOS
run from a logged-in desktop session with OpenGL available.

```sh
python3.11 -m venv .venv-vision
source .venv-vision/bin/activate
python -m pip install -r requirements/vision.txt
python -m unittest -v tests.vision_tests
deactivate
```

## One upload in the editor

Keep the environment at `.venv-vision/` in the repository root. Start the
[main editor](../README.md) from the audio environment. Choose a video,
set **Fingering & technique guidance** to **Calibrate video** and seek to an early,
clear view of the fretboard. Choose two physical frets from 1 to 19.
Follow the four prompts below. Check the numbered preview, then select
**Transcribe**. The browser sends the original recording and the four points
together.

The editor runs the tracker locally in a separate Python process. It
matches the selected time against video presentation timestamps and
rescales the oriented video coordinates. Frames before calibration have
no direct hint. The worker skips the annotated MP4 and passes temporary
JSONL to the audio pipeline. Exiting the request removes these files.
The editor's **Auto** mode can reuse saved hints for a manifest match or
use the embedded video checksum when there is no configured manifest.
Only checksum-matched tracking can guide fingering or confirm a [technique](TECHNIQUES.md).
Files missing a checksum fall back to audio alone.
To retain a visual overlay or hints for later use, use the standalone
tool below.

On macOS, launching outside a logged-in desktop session can make
MediaPipe's OpenGL initialization fail even if the environment is
installed. Only one editor tracking request runs per server process.
If the worker is busy, unavailable, fails, or exceeds six minutes,
the editor reports the fallback and returns the audio draft. For
videos the browser cannot display, use the standalone calibration
tool and attach its JSONL to the original upload.

## How hints reach the score

**Physical fret limits.** Once the tracker confirms a span, every fretted note in the strum must fit within it. Confidence helps rank the legal choices. A partially visible but repeated span of 6–8 still rules out physical frets 2, 4 and 5. An isolated tip or a hand center inferred across a gap cannot establish limits.

For frames with individual support flags, the tracker must support at least two distinct physical frets at the attack. If they are 6 and 7 and a third fingertip at 8 is partly obscured, the solver keeps the full repeated 6–8 range. A single stable fret, a landing first seen just after the attack, or a legacy palm estimate can guide the choice without ruling out other positions. A lost frame cannot confirm a landing.

The solver groups notes within 55 ms of the first attack. It uses the common interval of compatible measurements so one missing frame cannot leave a chord tone unrestricted. If spans are disjoint, each measured note retains its own interval and an unmeasured voice uses the nearest measurement in that strum. The next attack is evaluated independently. A note already ringing can keep its original placement when the hand moves.

The solver checks the physical fret by adding the capo to the tab fret. An open string needs no fretting finger and stays eligible. For example, with a capo at 2 and physical limits 6–8, fretted choices are 4–6 in the tab. A pitch without a legal position or a voice that cannot fit the chord goes to **Review dropped detections** with its original timing and pitch. Automatic articulations and **Cycle fingering** respect the limit. The editor checks the recorded span for manual edits at that onset. A slide may move between different spans over time.

The tracker projects the previous hand into the current fretboard view before smoothing. It measures fingertip motion relative to the board, so a camera pan or zoom with a stationary hand should preserve contact. Missing hands or unreliable board geometry break the contact history. Regenerate older JSONL files to benefit from the motion correction.

The importer estimates frame spacing from video timestamps. It looks for a supported frame within 55 ms of the attack and at least two observations of the same finger at the same fret. Neighboring attacks split the available contact frames at their midpoint. A skipped timestamp can span up to 2.1 frame periods, capped at 125 ms. A lost board or missing finger breaks contact continuity. A finger visible at the right fret but still moving at the onset can get reduced support if it settles immediately afterward.

The solver scores only positions that produce the detected pitch. A reliable fret can help even if the string is uncertain. A neighboring string estimate gets discounted if it disagrees with the pitch. The solver discards that estimate if the finger already explains another note in the chord or a note still ringing from an earlier attack. When one finger could explain several chord tones, the editor flags the uncertainty unless another contact resolves it. For simultaneous notes at the same pitch, only the voice on the observed string gets credit for that contact.

Only measured string contacts can supply string-specific evidence for shortening an earlier note. When the detector suggests overlapping notes, the solver also checks for a surviving spectral peak from the previous pitch. Unresolved frequencies provide no extra evidence.

The inspector separates direct contact evidence from hand-only guidance. An amber close alternative is another playable position with a similar local score in the chosen voicing. The summary counts accepted contacts, conflicts and close choices, then compares the final assisted and audio-only positions for matching attacks. A gesture can justify a technique change. An audio-only technique that would displace a well-supported finger remains a review suggestion.

## Standalone tracker

```sh
.venv-vision/bin/python -m tabthat.vision.web
```

Open [TabThat Vision](http://127.0.0.1:8001) and drop a trusted local video
under 512 MB onto the page. Pick the earliest frame where two numbered fret
spaces are clearly visible. The slider lets you skip an obscured introduction.
Enter the two numbers and click four points as prompted. Select Analyze video and keep the page
open during processing. Play or scrub the silent preview, then download the
MP4, JSONL and calibration JSON before leaving the page. Reuse that JSON with
the CLI below.

Uploads and results are stored locally in a temporary folder until the server
exits normally. Allow space for the input, intermediate video and both exports.
Stop the server with Ctrl+C. This local development server processes one job
at a time. It is separate from the audio app.

## Command line

```sh
source .venv-vision/bin/activate
python -m tabthat.vision.tracker take.mp4 --pick 3 12 --out out/take
python -m tabthat.vision.tracker take.mp4 --pick 3 12 --start-frame 40 --out out/later
python -m tabthat.vision.tracker take.mp4 --calibration out/take.calibration.json --out out/replay
python -m tabthat.vision.tracker take.mp4 --calibration out/take.calibration.json --out out/hints --no-overlay
```

Supply either `--pick` or `--calibration` with a local video. Choose a new output
prefix for each run. Existing exports with that prefix are overwritten. Start
with a fixed camera and even lighting. Keep enough space for the wrist. Before
the selected zero-based calibration frame, predictions stay unknown and the
original timeline is preserved. For camera cuts use separate clips.

Attach the downloaded predictions JSONL in the audio app alongside the same
original recording. Frame zero contains a `source_checksum` (MD5 of the source
bytes) for matching with the recording. Regenerate older JSONL without a matching checksum.
The editor considers hand ranges and fingertip contacts independently.
A contact needs repeated support across at least half the usable onset
window. Two frames cap the weight at 0.65. Near-wire contacts and estimates
with only one bordering wire get reduced weight and need extra support.
The same finger and fret must agree before frames vote on string identity.
Grouping visible fingers can estimate hand position but cannot add contacts.
The editor adds the first video presentation offset to frame times and preserves
initial audio silence. Variable frame rates can still affect which frame is selected.
Audio provides pitch and timing, including when no visual evidence survives.

## Calibrating the fretboard

Manual calibration is required for every video.

Choose two visible frets as far apart as practical. Fret 1 is the first space
after the nut. Count from the nut even with a capo. Neither end of the neck
needs to be in view. For each point click on the indicated string halfway
between the two metal strips that bound the fret. For example, for frets 3
through 12 in the browser or with `--pick 3 12`, click in this order.

1. Thick low E at the center of fret 3
2. Thick low E at the center of fret 12
3. Thin high E at the center of fret 12
4. Thin high E at the center of fret 3

Both selections are included. The browser previews numbers inside the fret
spaces. Check that the lines coincide with the metal strips and undo a point
if needed. In the command-line picker, press U to undo, Enter to accept or
Escape to cancel. A crossed quadrilateral resets the clicks.

The tracker maps the centers to an equal-tempered fretboard under perspective.
It expands the two ends to the boundaries of the selected frets and allows a
small margin beyond the E strings. The worker still detects metal strips as
landmarks to refine the fret positions. Saved calibrations with
`"calibration_mode":"fret_centers"` use the new clicks. Untagged files
retain their original wire numbering and corner coordinates, including wire 0.
Regenerate predictions to apply the new tracker to an older calibration.

The browser serves the full-resolution selected frame. The browser and CLI
save calibration corners in original video pixels, along with `start_frame`
and `auto_orient`. New calibrations request display rotation from OpenCV so
phone videos appear upright. Calibrations without `auto_orient` retain the
old decoder default. Re-pick corners if the backend or orientation changes.
Reuse a calibration with the same source geometry and resolution, including
when you change the processing size. For headless use supply JSON in
original pixel coordinates, for example

```json
{"calibration_mode":"fret_centers","corners":[[100,120],[800,90],[810,220],[105,230]],"frets":[3,12],"first_string":6,"start_frame":0,"auto_orient":true}
```

The first edge can instead be high E if first_string is 1. Omit first_string
to leave string identity unknown. Assumes six strings and equal temperament.

## Reading exports

- Processing caps the video's long side at 1280 pixels by default. The
  annotated MP4 and JSONL pixel coordinates use the processing resolution,
  recorded as `frame_size` in width, height order.
  On the command line, use `--max-side` to set another limit or
  `--max-side 0` to use the original resolution.
- The silent MP4 outlines the tracked fretboard in green and lightly shades
  the estimated fret range. It shows yellow wires, blue strings and gray
  inferred lines without strong edge evidence. Red rings mark fingertips.
  F and S indicate fret and string, with ? for unknown.
- JSONL has one object per decoded frame. frame is zero-based. time_s uses
  video timestamps with a frame-rate fallback. Use JSONL for synchronization,
  since the annotated video uses constant nominal FPS. Phone videos can
  have a first presentation timestamp slightly below zero.
- mode is manual when calibrated geometry is available and unknown during
  tracking gaps.
- corners, wires and strings describe the tracked region and line endpoints.
  supported means nearby image edges, which can also come from clutter.
  landmarks contains 21 smoothed MediaPipe pixel pairs in model order,
  starting with the wrist. Coordinates originate at the upper left.
- fingers contains index, middle, ring and pinky. xy is the tip in pixels.
  uv is normalized within the rectified span. visible indicates an in-frame
  model estimate for the tip. Occlusions can still fool the model.
  Missing hands yield null coordinates and unknown classifications.
- A possible contact includes `relative_fret` and the numbered fret.
  `string` requires nearby string evidence. New traces include
  `fret_confidence` for the location between wires. The existing
  `confidence` also accounts for distance to the nearest string.
  Both scores range from 0 to 1. Where measurable, `fret_position` and
  `string_position` store fractional coordinates from the tracked wire
  and string lines. Older traces still load using their existing scores
  and normalized coordinates. A resting or hovering finger can look pressed.
  The tool cannot infer sounding notes, open strings or barre coverage.
- `physical_fret` is the space containing the fingertip when the raw and
  smoothed landmarks agree. The tip can be visible without a contact.
  `range_supported` requires a settled tip away from the fret boundaries,
  at least one neighboring wire and observed anchors on both sides.
- `hand_fret_range` with `method` set to `fingertips` spans the lowest and
  highest observed fingertip frets. An isolated tip or an uncertain endpoint
  yields a weak cue. Two distinct supported endpoints score 0.9. A span
  over seven frets, a missing hand or an unanchored board yields no range.
  These scores are heuristics. They do not measure the probability of contact.
- For a direct span, the importer uses the frame visible at the attack and
  checks an adjacent frame for two distinct frets with each endpoint within
  one fret. It keeps the observed endpoints even when only some fingertips
  have individual contact evidence. A lost frame breaks this check.
- Older palm estimates must pass a stability check across the attack.
  Repeated fingertip measurements can narrow those estimates or supply
  limits when a palm estimate is missing. Two distinct fret positions must
  persist for at least three frames and a majority of nearby observations.

## Tracking

Optical flow tracks points inside the fretboard quadrilateral. A padded mask
around the previous frame's hand landmarks excludes the moving hand from point
selection. Tracked points must return within 1.5 pixels of their starting
locations when followed backward. OpenCV's `findHomography` uses RANSAC to estimate the perspective
change and update the quadrilateral. The tracker rejects invalid shapes and
area changes over 25% in one frame. It withholds geometry during tracking gaps
and retries from the last tracked frame. Resuming requires separated wire
anchors and at least three supported strings. A cut can require recalibration.

Every tenth frame with a successful optical-flow update, the tracker compares
predicted wires with nearby peaks in the rectified board. When at least half
the wires match and their median offset exceeds two pixels, it translates the
quadrilateral toward the peaks by up to 27 pixels in the rectified strip.
If offsets vary consistently along the neck, it also adjusts the board length
along that axis by up to 2% around its center.
It skips this correction when detected hand landmarks cover more than half
the board or on the initial calibration frame.
The translated board must improve wire support and retain string evidence
before the tracker keeps the correction. The alignment check counts peaks
within 16% of local wire spacing against the original formula grid, using
unsmoothed detections.

MediaPipe runs on the quadrilateral's bounding box. Each edge is padded by
the larger of 20% of that dimension or 1.3 times the greatest neck width
at either end, clipped to the frame. This includes more of the palm on
horizontal necks. Smaller crops are upscaled to 900 pixels on the longer side.
The tracker ranks hands by fingertips over the neck, finger direction,
spread and palm continuity relative to the moving guitar. It abstains when
two hands score equally. A One Euro filter smooths the selected landmarks.
A missing hand, an identity change, a tracking gap over 150 ms or a loss
of board anchors resets contact history. Speed is measured in local fret
widths along the neck and board heights across it.

The projected hand hull and out-of-frame image regions are masked before
detecting wire and string edges. Fret wires use detected peaks within 40% of
the local spacing. The closest matches are assigned first and the positions
stay in fret order. Missing wires are interpolated between detections or
extrapolated at the ends using the relative equal-temperament spacing. The
tracker takes the median of the last five wire estimates with enough anchors.
Losing tracking, losing wire anchors or accepting a quad
correction clears the history. String positions use horizontal gradients
near six expected rows.

## Day 2 checks on local clips

The same two physical wires were calibrated on frame zero for each run
with Jordan's baseline (`ce0da1d`) and the update. Baseline clicks were
rotated into the decoder's original orientation. Processing used the
1280-pixel cap. Runs overlapped, so timings are approximate.

| Clip | Wires | Decoded frames | Two-sided range, before → after | Possible fingertip contacts, before → after | Updated seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| TT-0002 | 7–14 | 329 | 13 → 156 | 3 → 42 | 23.8 |
| TT-0003 | 0–11 | 415 | 379 → 401 | 502 → 309 | 30.4 |
| TT-0022 | 4–11 | 299 | 213 → 296 | 106 → 66 | 20.9 |

Counts measure coverage. Individual contacts can decline with the tighter
wire checks even when hand coverage improves. On TT-0002, the fretting hand
was out of view at 3.6 s and the tracker withheld a range. It appeared on
the neck at 6.5 and 8.4 s. The picking hand stayed near the sound hole in
these spot checks. No human-verified contact or note accuracy is available.

## Earlier development results

| Clip | Total frames | Board frames | Hand frames | Fret predictions |
| --- | ---: | ---: | ---: | --- |
| Side angle | 809 | 765 | 808 | About 2 hits with fingertips occluded |
| Frontal | 1,045 | 1,043 | 1,015 | About 300–400 hits per finger, with 77–84% of fingertip positions inside the board |

The frontal clip followed the expected one-finger-per-fret pattern. The index
finger was on fret 4, middle on 5, ring on 6, and pinky on 6–7. Hits count
individual frame predictions.

## Known limitations

- String predictions are less reliable than fret predictions.
- Occluded fingertips can be rejected even when the hand is detected.
- Before ingest downscaling, processing a 15-second 4K clip took about two
  minutes. The pipeline still processes every frame.
- The analyzer still runs separately. Moving necks, misleading edges or
  a hidden palm can still yield bad ranges or no hint. Inspect the overlay
  and omit the JSONL if calibration drifts. Missing hints default to audio.

## Checking position changes

With checksum-matched tracking, choose **Show tracking** beside **Video**.
New tracking files draw fingertips for the index, middle, ring and pinky
(I, M, R, P) and shade the current hand span. Green indicates support and
amber indicates partial evidence. A repeated amber span can still set a limit. A question mark flags a tentative fret.
The readout below the video distinguishes the current physical span from the
limit applied at the attack. Onset contacts and tab frets are relative to
the capo. A hovering finger can appear over a fret without pressing it.
Older tracking files without frame dimensions retain the text readout.

The solver uses a cluster of visible tips on a calibrated board even when
palm tracking is weak. Repeated contact from the same finger carries more
weight when the string also matches. A change of at least 2.5 frets between
nearby supported attacks reduces the cost of moving the hand. A short gap
can borrow a position only when stable frames on both sides agree. The
overlay labels these estimates separately. It never invents a contact
during a gap. Audio-only clips retain the original fingering path.

To check both private acoustic regressions locally, regenerate predictions
and point the tests at that evaluation directory. These checks cover the
position shift and the number and spacing of attacks in the fast passage.

```sh
.venv/bin/python -m tools.evaluate --vision-dir out/vision --output out/shifts --report out/shifts.md
TABTHAT_EVAL_DIR=out/shifts .venv/bin/python -m unittest -v tests.test_positions
```

On the earlier position-tracking run, eight recordings had saved calibration. Compared with
the previous technique-aware drafts, 49 placements changed, with the same
1,326 pitches and onsets. TT-0009 moved to B-string fret 10 at 26.86 s.
The observed movement supports a higher position. Exact fingerings still
need review against the player's tab.
