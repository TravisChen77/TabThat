# Standalone guitar vision prototype

Use Python 3.11 in its own environment. MediaPipe Hands includes the pretrained
model and needs different protobuf dependencies from the audio app. On macOS
run from a logged-in desktop session with OpenGL available.

```sh
python3.11 -m venv .venv-vision
source .venv-vision/bin/activate
python -m pip install -r requirements-vision.txt
python vision_web.py
```

Open [TabThat Vision](http://127.0.0.1:8001) and drop a trusted local video
under 512 MB onto the page. Enter two known wire numbers and click the four
points on the first frame as prompted. Select Analyze video and keep the page
open during processing. Play or scrub the silent preview, then download the
MP4, JSONL and calibration JSON before leaving the page. Reuse that JSON with
the CLI below.

Uploads and results are stored locally in a temporary folder until the server
exits normally. Allow space for the input, intermediate video and both exports.
Stop the server with Ctrl+C. This local development server processes one job
at a time. It is separate from the audio app.

## Command line

```sh
python vision.py take.mp4 --pick 3 12 --out out/take
python vision.py take.mp4 --calibration out/take.calibration.json --out out/replay
```

Supply either `--pick` or `--calibration` with a local video. Choose a new output
prefix for each run. Existing exports with that prefix are overwritten. Start
with a fixed camera, even lighting, a clear first frame and a close crop of the
neck and whole fretting hand. Trim introductions and split at camera cuts.

## Calibrating the fretboard

Manual calibration is required for every video.

Use the actual numbers of two visible wires as far apart as practical. The nut
is wire 0. Neither end of the neck needs to be in view. In the browser or with
`--pick 3 12` on the command line, click the neck edges in this order.

1. Wire 3 at the thick low E edge
2. Wire 12 at the thick low E edge
3. Wire 12 at the thin high E edge
4. Wire 3 at the thin high E edge

In the command-line picker, press U to undo, Enter to save and process, or
Escape to cancel. A crossed quadrilateral resets the clicks. This example
covers frets 4 through 12.
The browser serves the full-resolution first frame for calibration. The
browser and CLI both save calibration corners in original video pixels.
Reuse a calibration with the same source geometry and resolution, including
when you change the processing size. For headless use supply JSON in
original pixel coordinates, for example

```json
{"corners":[[100,120],[800,90],[810,220],[105,230]],"frets":[3,12],"first_string":6}
```

The first edge can instead be high E if first_string is 1. Omit first_string
to leave string identity unknown. Assumes six strings and equal temperament.

## Reading exports

- Processing caps the video's long side at 1280 pixels by default. The
  annotated MP4 and JSONL pixel coordinates use the processing resolution.
  On the command line, use `--max-side` to set another limit or
  `--max-side 0` to use the original resolution.
- The silent MP4 outlines the tracked fretboard in green and lightly shades
  the estimated fret range. It shows yellow wires, blue strings and gray
  inferred lines without strong edge evidence. Red rings mark fingertips.
  F and S indicate fret and string, with ? for unknown.
- JSONL has one object per decoded frame. frame is zero-based. time_s uses
  video timestamps with a frame-rate fallback. Use JSONL for synchronization,
  since the annotated video uses constant nominal FPS.
- mode is manual when calibrated geometry is available and unknown during
  tracking gaps.
- corners, wires and strings describe the tracked region and line endpoints.
  supported means nearby image edges, which can also come from clutter.
  landmarks contains 21 smoothed MediaPipe pixel pairs in model order,
  starting with the wrist. Coordinates originate at the upper left.
- fingers contains index, middle, ring and pinky. xy is the tip in pixels.
  uv is normalized within the rectified span. visible indicates a model
  estimate for the hand, not independent proof each tip was visible.
  Missing hands yield null coordinates and unknown classifications.
- A possible contact includes relative_fret and the numbered fret.
  string requires nearby string evidence. Confidence is a heuristic score
  from 0 to 1 for the candidate, not a calibrated probability. Unknown
  contacts score zero. A resting or hovering finger can look pressed.
  The tool cannot infer sounding notes, open strings or barre coverage.
- `hand_fret_range` projects the index finger landmarks and maps them to
  fractional frets using adjacent wire spacing. It discards landmarks
  outside the frame plus a 2% margin and points more than two frets from
  the median. If fewer than two points survive, it tries the middle, ring,
  then pinky and shifts the inferred range down by one, two, or three frets.
  With a usable finger, `low` starts half a fret below the lowest point
  after that adjustment, and `high` starts 3.5 frets above `low`.
- Two-sided ranges are clipped to frets 0–19 and to within three frets of
  the calibrated end wires. `center` is the midpoint after clipping.
  Estimates entirely beyond the extrapolation limits report a one-sided
  bound at the corresponding limit. The opposite bound and `center` are
  `null` in those records. The video highlights two-sided ranges.
- Range confidence starts with the fraction of the four landmarks retained
  and falls as their spread exceeds 1.5 frets. Each fallback step multiplies
  confidence by 0.85. Extrapolation confidence decreases linearly to half
  at three frets beyond a calibrated end wire. When available, index
  fingertip speed above the contact threshold multiplies confidence by 0.7.
  `absolute` is true for calibrated numbers and false for offsets from
  the first wire. The range is independent of contact detection and is
  `null` when geometry is missing, all fingers have fewer than two usable
  points, or a two-sided range has no playable overlap.

## Tracking

Optical flow tracks points inside the fretboard quadrilateral. A padded mask
around the previous frame's hand landmarks excludes the moving hand from point
selection. OpenCV's `findHomography` uses RANSAC to estimate the perspective
change and update the quadrilateral. The tracker rejects invalid shapes and
area changes over 25% in one frame. It withholds geometry during tracking gaps
and returns to the original calibration corners after five consecutive failures.

Every tenth frame with a successful optical-flow update, the tracker compares
predicted wires with nearby peaks in the rectified board. When at least half
the wires match and their median offset exceeds two pixels, it translates the
quadrilateral toward the peaks by up to 27 pixels in the rectified strip.
If offsets vary consistently along the neck, it also adjusts the board length
along that axis by up to 2% around its center.
It skips this correction when detected hand landmarks cover more than half
the board or when the tracker has just returned to the calibration corners.
The translated board must improve wire support and retain string evidence
before the tracker keeps the correction. The alignment check counts peaks
within 16% of local wire spacing against the original formula grid, using
unsmoothed detections.

MediaPipe runs on the quadrilateral's bounding box expanded by 40% and clipped
to the frame. Smaller crops are upscaled to 900 pixels on the longer side.
Landmarks map back to full-frame coordinates before a One Euro filter smooths
each coordinate. Smoothing retains its history across gaps of up to 150 ms.
Missing frames have no interpolated landmarks.

Fret wires, including the two end wires, use detected peaks within 40% of
the local spacing. The closest matches are assigned first and the positions
stay in fret order. Missing wires are interpolated between detections or
extrapolated at the ends using the relative equal-temperament spacing. The
tracker takes the median of the last five wire estimates with detections.
It keeps that median through frames with no matching peaks and uses the
formula grid if it has no detection history. Re-anchoring or accepting a quad
correction clears the history. String positions use horizontal gradients
near six expected rows.

## Development results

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
- The vision prototype runs standalone. Fusion with audio onsets is deferred.
