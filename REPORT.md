# TabThat prototype results

## Verified

All 8 unittest tests passed in 3.982 seconds on Apple Silicon with Python 3.11.1. pip check found no broken requirements. The tests cover open strings, position continuity, overlapping and impossible notes, low pitches, chord formatting, highlight offsets, serving HTML and rejecting corrupt, unsupported and 121-second WAV input.

Both synthetic sequences passed through FastAPI TestClient in all four formats, including generated video with a solid background. ffmpeg decoded mono 22,050 Hz PCM. Spotify Basic Pitch ran locally with ONNX Runtime on CPU. All eight upload combinations returned the exact MIDI sequences with no drops, start errors within 80 ms, end errors within 120 ms and valid string/fret pitches. The browser interaction and visual appearance were not manually verified.

## Fixture results and runtime

The original starter template listed three recordings with blank labels. None were supplied. The batch processed both generated files. Scores compare ordered pitches and times against fixtures/README.md. Each clip lasts 4.6 seconds.

| File | Correct MIDI | Extra / missed | Max onset error | Max end error | Local wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| riff.wav | 8/8 | 0 / 0 | 23.2 ms | 86.7 ms | 1.882 s |
| scale.wav | 8/8 | 0 / 0 | 12.3 ms | 29.9 ms | 0.057 s |

These are individual extraction-through-render timings. The riff ran first in a fresh process including lazy imports and model loading, then the scale reused the model. Disk caches were warm. No paid service calls were made ($0 API cost per transcription). Electricity, hardware cost and two-minute inference time were not measured.

## Limits

Real guitar accuracy and exact string/fret accuracy remain unknown. Synthetic tones have no unique fingering. Basic Pitch can confuse harmonics, ringing notes, bends and accompaniment. Activation is an imperfect proxy for pitch reliability and says nothing about fingering certainty.

Dynamic programming minimizes dropped notes first, then fret distance plus 0.2 per string crossed and 0.05 per fret above open. Only the best 64 states survive each step, so dense passages can lose the global optimum. Release times prevent string reuse during overlap. The algorithm does not enforce finger span or barre feasibility. Slightly staggered chord attacks appear in separate columns. The local prototype has no upload byte cap. Video duration checks rely on container metadata plus decoded audio length.

## Single next step

Record and hand-label one clean solo guitar riff with onset, pitch, string and fret for each note, then measure pitch and fingering accuracy independently on that recording.
