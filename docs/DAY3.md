# Day 3 — playback, sustain and chord review

The editor now plays the original recording beside a scrolling, editable six-string score. It incorporates Jordan’s synth and fingering work from `154bffa`. The synth follows the same playhead as the recording, including after speed changes and seeks. On narrow screens the video moves above the score. The [README](../README.md) covers playback, editing, exports and the opt-in review set.

**The Day 3 speed comparison is still open.** No human-verified references or timed reviews were available. Real pitch, string, fret and chord accuracy remain unknown. All 25 recordings were processed locally. No weights were trained and no private media or annotations are included.

## Recorded performances

[Per-clip diagnostics](EVAL-DAY3.md) cover 367.8 seconds across 25 checksum-matched sources. TT-0002, TT-0003 and TT-0022 used existing calibrated hand ranges. The other 22 used audio alone. Of 1,352 played notes, 431 had model activation below 0.5. Amber highlights let the reviewer jump to them. The optimizer or detector set aside another 28 events for inspection.

| Measure | Jordan’s branch | Day 3 |
| --- | ---: | ---: |
| Played notes | 1,351 | 1,352 |
| Shortened detected intervals | 26 | 10 |
| Shortened by over 100 ms | 14 | 3 |
| Same-string overlaps | 0 | 0 |
| Played notes receiving hand hints | 114 | 113 |

We compared release times by sample ID, onset and pitch with untrimmed detections, including dropped events. A player may actually damp a string early. These counts measure how often the algorithm shortened a detection. The solver now tracks note ends past the initial 250 ms lock and increases the cost of reusing a ringing string with the duration lost. An optional second-pass voice cannot interrupt a held note. The inspector shows the original detected end for a shortened note.

Three cuts over 100 ms remain. They start at TT-0006 1.289 s (721 ms removed), TT-0018 7.794 s (163 ms) and TT-0025 10.955 s (104 ms). At TT-0006 1.846 s, seven detections compete for six strings. Check whether the bass actually stops or an upper voice is spurious.

## Chords and detector choice

On five [generated chord patterns](CHORDS.md), the revised harmonic checks reduced extra played notes from 14 to 5 and retained all 238 expected pitch/onset pairs. The scale and riff retained all 16 expected pitches. These are development fixtures with no physical string labels. The new chord filter alone left all 1,352 played notes on the recordings unchanged compared with `9f02176`.

We kept Basic Pitch with the TabThat refinements. [Testing Nano Guitar Pitch](MODEL_COMPARISON.md) on the seven generated cases before fingering gave it one extra detection and 14 misses. TabThat had 14 extras and zero misses. On TT-0018, the systems agreed on only 12 pitch/onset pairs out of 90 and 22 detections respectively. That disagreement makes this a useful first recording for human review.

## Hand visibility and playback

- The [optional local tracker](VISION.md) can run from the editor in one upload after four clicks on two visible numbered wires. Auto mode uses saved hints when available. With no usable visual evidence, the solver relies on audio and neighboring fingerings.
- The solver requires consecutive evidence near an onset, reduces the weight for two frames and caps weaker penalties. Masking alternate ranges in copies of the three calibrated files yielded zero direct hints across 171 played notes. A confidently misidentified hand, misleading edges or calibration drift can still produce an incorrect position.
- In a separate single-upload Chrome check, marking TT-0022 in the editor produced visual hints at 26 of 35 onsets. The saved calibration gave 23 of 35. Small changes in point placement can affect coverage. Neither count establishes correct fingering.
- All five review clips loaded in desktop Chrome with the same note data as the batch. After seeking at 0.75× speed, one sample per clip put video and audio clocks within 16 ms. This checks browser playback at those instants. It does not measure continuous drift or the alignment of the original recording. Video decoding depends on browser codec support. The phone check used a 390 px viewport in desktop Chrome.

## Cost and verification

The batch took 5.81 seconds on this Apple Silicon Mac, averaging 0.23 s per clip including ffmpeg and model startup across the batch. That excludes checksums, upload, new vision processing and manual review. Separate runs with fresh calibration took about 21–27 seconds per short recording. Processing uses local CPU and graphics resources with no metered API charges.

All 46 audio, API, scoring and integration tests passed. All 7 separate vision tests passed. The optional Chrome smoke test passed with a generated video, including seeking, speed, looping, switching to Synth, note preview, undo, all three exports, phone layout, a blank session and a WAV demo. Listening quality was not scored.

Run the [setup and tests](../README.md) first. For the local evaluation run this from the repository root with the manifest, originals and saved vision files present.

```sh
.venv/bin/python -m tools.evaluate --vision-dir out/vision --output out/day3/latest --report docs/EVAL-DAY3.md
```

**Next step** — Run the [timed human comparison](EVALUATION.md#time-the-day-3-review-set) on the five review clips, starting with TT-0018. Score verified references before changing detector defaults or declaring the speed goal met.
