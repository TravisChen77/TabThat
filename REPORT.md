# TabThat results

The [guitar technique and notation report](TECHNIQUES.md) covers the latest 25-clip run, investigation of the high frets and open strings, and sheet music checks.

The [Day 3 report](DAY3.md) covers synchronized video and tab playback, the sustain and visibility fixes, chord tests, detector comparison, runtime and outstanding human review. The remaining sections document the Day 2 baseline.

## Day 2 results

The editor now supports correction, capo-relative tabs, and optional hand-position guidance. **Real accuracy and correction speed remain unmeasured.** All 25 sources matched the manifest checksums. No verified note annotations were available. No clips were used for training or assigned to dataset splits.

## What changed after reviewing Jordan’s PR

The open [PR #10](https://github.com/TravisChen77/TabThat/pull/10) targeted `vision_stage1` from `main` at review time. PR #9 in the other direction was closed. This branch integrates Jordan’s `ce0da1d` locally on top of `main` at `3497a6a`. The remote branches and PR were left alone.

The vision prototype was independent of transcription. Day 2 now connects them through timestamped JSONL while keeping the two dependency environments separate. Vision contributes a soft preference over fret positions. It cannot identify which fingers are pressing or supply missing pitches. A hand range must be calibrated, sufficiently confident, stable across nearby frames, and bracketed by supported wires. An unknown nearest frame supplies no direct hint. Dynamic programming still considers neighboring positions when choosing a path.

For the audio path, a second decode reuses Basic Pitch’s neural activations. A lower threshold on its own produced too many extras. The new pass considers simultaneous voices with strong spectral peaks, flags likely harmonics for review and lets the optimizer decline speculative additions. It costs overlapping frets together, favors stronger detections during conflicts and excludes occupied strings from alternative fingerings. The search retains at most 96 states. Wide stretches are penalized, with no guarantee of anatomically feasible finger placement.

## Chord checks

These are development fixtures used to tune the heuristics. Each hit requires the expected sounding MIDI pitch within 50 ms of its individual pluck. Each pitch appears at most once per attack. Extra counts include any remaining played predictions. The baseline used the unmodified pipeline from `3497a6a` on the same WAVs.

| Synthetic pattern | Expected | Day 1 hits | Day 1 extra | Day 2 hits | Day 2 extra |
|---|---:|---:|---:|---:|---:|
| 6 ms stagger, 520 ms sustain | 42 | 41 | 1 | 42 | 0 |
| Simultaneous, 500 ms sustain | 42 | 42 | 1 | 42 | 1 |
| 3 ms stagger, 190 ms sustain | 42 | 38 | 2 | 42 | 0 |
| Brighter harmonics, 8 ms stagger, uneven volume | 47 | 45 | 18 | 47 | 4 |
| **Total** | **173** | **166** | **22** | **173** | **5** |

The scale and riff also retained all 16 pitches through WAV, MP3, MP4 and MOV. Synthetic tones have no physical string labels. The five remaining extras illustrate why pitch recovery alone is insufficient. The octave check can also suppress a genuine quiet upper voice. Review the dropped list when a chord sounds thin.

## Local recordings and costs

[Per-clip results](EVAL.md) include every sample, duration, detection count, dropped notes, low activations, chord columns, hint coverage and runtime. Local predictions are in `out/day2/TT-####.json`, with audio-only comparisons in `out/audio/`. Drafts remain unverified. The decoded duration differs slightly from the manifest because of container and audio timing.

- 1,349 played notes, 428 below 0.5 activation and 31 dropped (19 outside range, five conflicts, five uncertain chord tones and two suspected harmonics). Low activation is a review cue, not a false-positive label.
- Day 1 grouped only identical timestamps, yielding 129 multi-note columns. Day 2 grouped 229. This is a display and detection change. A 55 ms window can combine fast arpeggios or split slow strums.
- 5.98 s for all 25 clips on an Apple M1 Pro, including ffmpeg, detection, fingering and reading the three existing vision files. Median 0.158 s, first clip 1.562 s. No paid API calls. Hardware and energy costs were not measured.

| Clip | Hand range frames before → after | Played notes with direct hints | String choices changed vs audio alone | Vision runtime |
|---|---:|---:|---:|---:|
| TT-0002 | 13 → 156 of 329 | 13 | 16 | 23.8 s |
| TT-0003 | 379 → 401 of 415 | 77 | 16 | 30.4 s |
| TT-0022 | 213 → 296 of 299 | 24 | 18 | 20.9 s |

The three comparison runs retained the same pitches and onsets. Coverage improved, while stricter checks reduced possible fingertip contacts on two clips. The other 22 clips used audio only. Phone orientation, calibration after an obscured intro, a wider hand crop and masking hand edges help with partial views. At least two identifiable wires and manual calibration are still required. A completely hidden hand, motion blur or drifting calibration can leave gaps or misleading estimates. [Vision notes](VISION.md) include the comparison setup.

## Verification

- 28 audio, API, editing, export and evaluation tests passed. Six additional vision tests passed in the isolated environment. Both environments passed `pip check`.
- Headless Chrome exercised real uploads for TT-0002 (saved hints), TT-0014 (capo 7) and TT-0022 (attached hints). Checked playback start and stop, delete and undo, downloads of text, MIDI and draft JSON, plus cycling and adding a chord voice on TT-0022. Playback sound quality and human review speed were not measured.
- Checked all 25 drafts for valid time intervals, capo-relative pitch, one to three alternatives and no overlapping use of a string by the selected or alternative position against the rest of the chosen tab.

## Worst unresolved case and next step

**TT-0018** has the most low-activation notes, 56 of 88. Dense electric chords and overtones make it difficult to tell which voices are genuine. Without references we cannot rank clips by true error rate.

Run one timed comparison on TT-0018. Have one guitarist tab it independently by ear and another correct the draft. Reconcile the two against the recording, save the agreed annotation as verified, then rescore the original draft. This measures the editing benefit and identifies whether missing or extra chord tones deserve priority.
