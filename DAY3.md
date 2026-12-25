# Day 3 — sustain and visibility checks

Integrated Jordan’s synth playback and fingering changes from `154bffa`. [Per-clip report](EVAL-DAY3.md) covers all 25 checksum-matched recordings. Only TT-0002, TT-0003 and TT-0022 have calibrated vision. Other clips used audio alone. No human-verified tabs were available, so these are diagnostics. The speed advantage over tabbing by ear is still unknown.

| Measure | Jordan’s branch | Revised |
| --- | ---: | ---: |
| Played notes | 1,351 | 1,352 |
| Shortened detected intervals | 26 | 10 |
| Shortened by over 100 ms | 14 | 3 |
| Same-string overlaps | 0 | 0 |
| Notes receiving hand hints | 114 | 113 |

Compared notes by sample ID, onset and pitch with the untrimmed Day 2 detections (including dropped events). The audio detector was unchanged. A shortened interval may reflect real damping. These numbers measure how often the algorithm changes the detector’s release time.

- Jordan’s 250 ms rule allowed an avoidable cut even for two notes with free strings. The optimizer now tracks actual ends separately from the initial lock. Reusing a string costs more as more sustain is lost. An optional second-pass voice cannot interrupt a held note. The editor shows the original detected end when a string is reused.
- A strong visual penalty previously applied even when isolated observations borrowed support across tracking gaps. Require consecutive evidence at the onset, reduce weight for two frames and cap the penalty for weaker ranges. Masking alternate hand ranges in copies of all three JSONL files produced zero direct hints across 171 played onsets. This tests missing evidence, not a confidently misidentified hand.
- All 32 audio, scoring and integration tests passed. An offline headless Chrome check loaded every revised draft and verified Web Audio start times, durations and stop behavior for 1,352 scheduled notes. Sound quality was not judged. The standalone tracker was unchanged.
- The remaining cuts over 100 ms start at TT-0006 1.289 s (721 ms removed), TT-0018 7.794 s (163 ms) and TT-0025 10.955 s (104 ms). At TT-0006 1.846 s, seven overlapping detections compete for six strings. Review this passage first and verify whether the bass note actually stops or an upper voice is spurious.

## Reproduce

In the audio environment run the following from the repository root with the local dataset and saved vision files present. Compare with the same evaluation command at Jordan’s commit using different output paths.

```sh
.venv/bin/python -m unittest
.venv/bin/python evaluate.py --vision-dir out/vision --output out/day3/final --report EVAL-DAY3.md
```

Drafts in `out/day3/jordan/` and `out/day3/final/` are local only. Place manually checked annotation exports under `02-annotations/verified/` to enable the [accuracy scorer](EVALUATION.md).
