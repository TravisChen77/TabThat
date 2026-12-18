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
Reuse the saved calibration only for the same starting geometry and resolution.
For headless use supply JSON in original pixel coordinates, for example

```json
{"corners":[[100,120],[800,90],[810,220],[105,230]],"frets":[3,12],"first_string":6}
```

The first edge can instead be high E if first_string is 1. Omit first_string
to leave string identity unknown. Assumes six strings and equal temperament.

## Reading exports

- The silent MP4 outlines the tracked fretboard in green. It shows yellow
  wires, blue strings and gray inferred lines without strong edge evidence.
  Red rings mark fingertips. F and S indicate fret and string, with ? for
  unknown. Open the MP4 in a video player.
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

## Tracking

Optical flow tracks points inside the fretboard quadrilateral. A padded mask
around the previous frame's hand landmarks excludes the moving hand from point
selection. OpenCV's `findHomography` uses RANSAC to estimate the perspective
change and update the quadrilateral. The tracker rejects invalid shapes and
area changes over 25% in one frame. It withholds geometry during tracking gaps
and returns to the original calibration corners after five consecutive failures.

MediaPipe runs on the quadrilateral's bounding box expanded by 40% and clipped
to the frame. Smaller crops are upscaled to 900 pixels on the longer side.
Landmarks map back to full-frame coordinates before a One Euro filter smooths
each coordinate. Smoothing retains its history across gaps of up to 150 ms.
Missing frames have no interpolated landmarks. Wire positions follow the
exponential spacing model with local edge refinement, and string positions
use horizontal gradients near six expected rows.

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
- Processing a 15-second 4K clip took about two minutes. The pipeline processes
  every frame. Performance optimization is deferred.
- The vision prototype runs standalone. Fusion with audio onsets is deferred.
