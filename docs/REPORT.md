# TabThat results

## Electric guitar slides

The [slide detector](TECHNIQUES.md#slides) and a wider local fretboard calibration changed TT-0024 from 32 played notes, four apparent chords and two slide suggestions to 20 played notes, zero chords and 13 slide suggestions. Six notes scored below 0.5. The editor flagged 14 notes in total, including uncertain transitions. These counts describe the draft. No verified reference was available to score pitch, position or slide accuracy.

The other 24 recordings retained identical note lists compared with the previous slide detector. The 25 recordings took 11.81 seconds to process locally, including 0.47 seconds for TT-0024, excluding checksums and generating hand tracking. Eight recordings had saved tracking. MIDI and MusicXML generation passed for all 25.

All 142 app tests and 17 tracker tests passed. Ten generated three-note runs recovered all pitches and both slide directions within 50 ms of the expected note times, including signals with a louder octave. Chrome passed the editor checks. Uploading the original MOV in Auto mode reproduced the evaluated pitches, fingerings and slide times.

**Next step** — Hand-label TT-0024, especially the possible separate picks from 5.5 to 7.2 seconds and the fast reversal from 8.7 to 9.4 seconds.

## Fast runs, chords and video tracking

Basic Pitch often merged short notes or omitted them when a quieter note followed a louder one. The detector now reuses the same model output to look for shorter candidates. In a fast single-note line it checks whether a new pitch dominates multiple short audio windows. It requires a run of at least four attacks with changing pitches and two strong detections. An isolated weak candidate or a gap in a scale alone cannot add a note.

| Check | Result |
|---|---|
| Two synthesized lines at 85, 100 and 120 ms per note | 33 of 84 pitches recovered before the connected-note pass, 84 of 84 after, all within 50 ms with no extras |
| Bundled scale and riff | 16 of 16 pitches within 24 ms, no extras |
| TT-0010, 12.0 to 14.0 seconds | 6 attacks in the prior draft, 8 with the isolated pluck check, 14 with the combined detector |
| TT-0009 | Both tracking runs retained high E frets 5, 7 and 8 around 8 s and shifted up to B fret 10 at 26.86 s |

The private recordings have no verified note labels. Counts measure coverage. The extra detections could include mistakes, and the exact fingerings still need review. In TT-0010 the gap between 13.278 and 13.498 s has no clear intermediate pitch. The detector leaves the gap open. The synthetic lines helped tune this detector and are development tests.

All 25 recordings matched their checksums. Eight used fresh tracking with existing calibrations, and 17 ran audio only. The batch produced 1,385 played notes in 11.16 s for 367.8 s of audio, averaging 0.45 s per clip on this Mac. This includes extraction and reading tracking files. It excludes generating tracking, checksums and the paired audio-only rerun. There is no paid inference API. Treating a single supported fret as a preference reduced range conflicts from 29 to 8 in this batch. Those eight remain in **Review dropped detections**. The older palm-based tracking files also yielded 14 attacks in the fast passage.

All 133 application tests and 17 tracker tests passed, including the local recording regressions. Chrome passed the editor smoke test, including [chord names and shapes](CHORDS.md), tracking, calibration, playback and draft recovery. The fast passage was also checked in Chrome with Auto and an attached tracker file. See [test commands](../README.md#tests-and-evaluation) and [private regression setup](VISION.md).

**Next step** — Verify the fast passage by hand, marking each pitch, onset and string. Score missed and extra notes separately before relaxing the detector further.

## Earlier reports

The [guitar technique and notation report](TECHNIQUES.md) covers an earlier 25-clip run, investigation of the high frets and open strings, and sheet music checks.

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
