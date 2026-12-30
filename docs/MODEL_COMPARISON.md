# Day 3 detector comparison

Keep the current model for now. [Nano Guitar Pitch](https://huggingface.co/izureta/nano-guitar-pitch) made fewer extra detections on generated chords, but missed some of the short and simultaneous voices. No human-verified annotations were available to choose a winner on the 25 recordings.

## Synthetic development cases

Each detector received the same 22,050 Hz mono WAV. One hit requires the same sounding MIDI pitch within 50 ms of its intended onset, with each event matched at most once. We counted detector outputs **before** fingering, playable-range checks, and vision. TabThat excludes detections already flagged as suspected harmonics. The editor can show fewer notes after the string solver runs.

| Detector | Hits / 254 | Missed | Extras | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| Basic Pitch, default decoding | 249 | 5 | 57 | 81.4% | 98.0% | 88.9% |
| TabThat before chord changes (`9f02176`) | 254 | 0 | 23 | 91.7% | 100% | 95.7% |
| TabThat after chord changes | 254 | 0 | 14 | 94.8% | 100% | 97.3% |
| Nano Guitar Pitch 0.1.0 | 240 | 14 | 1 | 99.6% | 94.5% | 97.0% |

The seven cases in `tools/synth.py` cover the scale, riff, staggered chords, simultaneous chords, short strums, bright chords and a noisy alternating strum pattern. The fixtures informed tuning, so these pooled scores describe development performance only. Nano missed six pitches on short strums and five on simultaneous chords. The updated TabThat detector still added seven extras on bright chords. These scores do not evaluate release timing, string choice or fret choice.

## All 25 local recordings

After warming up on the generated cases, total detector times on this Apple Silicon Mac were 5.94 seconds for Basic Pitch (1,351 events), 6.75 seconds for TabThat (1,378) and 13.98 seconds for Nano (1,073). These are single CPU runs with other work active. They exclude file decoding by ffmpeg, metadata checks, fingering, and vision. Nano used two PyTorch threads.

The two candidate systems agreed on 855 pitch/onset pairs. Event counts and agreement are useful for selecting clips to review. Neither tells us which system is correct.

| Suggested review | TabThat events | Nano events | Shared |
|---|---:|---:|---:|
| TT-0018 | 90 | 22 | 12 |
| TT-0020 | 92 | 118 | 82 |
| TT-0002 | 55 | 43 | 35 |
| TT-0014 | 42 | 30 | 24 |
| TT-0022 | 35 | 23 | 21 |

Verify TT-0018 first to distinguish missing electric chord voices from extra harmonic detections. TT-0020 is a useful counterexample where Nano produced more events. Use the [review workflow](EVALUATION.md) and rerun the comparison with the verified files.

## Reproduce on Apple Silicon with Python 3.11

From the repo root with the [audio environment](../README.md) already installed, add the optional benchmark wheels under ignored output storage. These packages are separate from normal app dependencies.

```sh
.venv/bin/python -m pip install --target out/benchmark/deps --no-deps --only-binary=:all: -r requirements/benchmark.txt
PYTHONPATH=out/benchmark/deps .venv/bin/python -m pip check
PYTHONPATH=out/benchmark/deps .venv/bin/python -m tools.benchmark_models --synthetic-only
PYTHONPATH=out/benchmark/deps .venv/bin/python -m tools.benchmark_models
```

The last command checks the manifest and source checksums. Override paths with `--manifest`, `--raw`, and `--verified` as for the evaluator. The script writes per-case counts, elapsed seconds, and agreement to `out/benchmark/comparison.json` or `synthetic.json` for generated cases alone. A missing or invalid label produces null hits. To reproduce the pre-change synthetic row with the new stress fixture, use the same generator and benchmark script alongside the original detector.

```sh
mkdir -p out/benchmark/base
git archive 9f02176 -- '*.py' | tar -x -C out/benchmark/base
git archive efbe246 -- synth.py benchmark_models.py | tar -x -C out/benchmark/base
PYTHONPATH=out/benchmark/deps .venv/bin/python out/benchmark/base/benchmark_models.py --synthetic-only
```

The optional package includes its checkpoint. No recordings were sent to a hosted model. The package metadata did not specify a license, so confirm terms before considering redistribution. The app continues to use [Basic Pitch](https://github.com/spotify/basic-pitch).
