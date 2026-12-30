# Evaluate recordings

Run from the repository root in the audio environment. Use the CSV export of the dataset manifest and a local folder of the matching original files.

```sh
source .venv/bin/activate
python -m tools.evaluate \
  --manifest "$HOME/Downloads/manifest.csv" \
  --raw "$HOME/Downloads/guitar sample videos" \
  --output out/day2 \
  --verified 02-annotations/verified \
  --report docs/EVAL.md
```

These are the defaults. Use `--ids TT-0002 TT-0014` for a subset and `--vision-dir out/vision` to supply optional `TT-####.jsonl` files for the same recordings. Missing vision files leave the audio path active. Clips with both a vision file and a matching verified reference automatically get a paired comparison.

Each manifest row needs a unique `Sample ID` such as `TT-0001`, a basename in `Original filename`, the MD5 digest in `Checksum`, `Standard` in `Tuning`, and `None` or a fret number in `Capo position`. A checksum mismatch stops processing before transcribing that file. Files from earlier rows may already have been written.

Each run replaces the selected `TT-####.json` predictions and report. Keep the output separate from the originals and verified references. Draft JSON includes timing, per-note candidates and confidence, source identity, and `"verified": false`. Keep these files local. The Markdown report uses sample IDs and aggregate counts per clip.

## Time the Day 3 review set

Start the [local review set](../README.md#optional-local-review-set). The five choices exercise different problems.

| Clip | What to check |
| --- | --- |
| TT-0018 | Large disagreement between detectors, especially on electric chords |
| TT-0006 | Overlapping voices and the shortened bass note near 1.85 s |
| TT-0002 | Partial hand visibility and unreliable fret evidence |
| TT-0014 | Chord voicings with a capo at fret 7 |
| TT-0022 | Single-note playing with saved hand-position hints |

1. For each clip, have one reviewer choose **Start with a blank tab** before transcribing. This hides predictions and starts the timer when the empty score appears. Seek in the recording and add notes at the playhead. Use the same playback tools and review standard for both approaches.
2. Have the other reviewer transcribe normally and click **Time review** as soon as the draft appears. Check the entire recording, including missed voices and any unflagged errors. Swap roles on successive clips so neither reviewer sees a draft before their own by-ear attempt.
3. Pause the timer when the tab is checked. Record the clip, reviewer, method and elapsed time locally before leaving the page. The timer measures hands-on time and resets with a new transcription. Record any extra calibration and processing time separately. Keep the two exports in different folders.
4. Resolve disagreements by listening and watching together. Save a verified reference only after that check. Report each pair of times and compare totals at comparable quality. Treat this small sample as preliminary.

## Score a reviewed clip

1. In the editor, transcribe the same recording with its exact sample ID and capo. Review the entire clip including missed notes, extra notes, onset times and string assignments.
2. Export the human-verified annotation as `02-annotations/verified/TT-####.json`. A draft in that folder cannot supply a score.
3. Rerun the command. A missing or mismatched reference is flagged in the table and excluded from scoring. Blank scores should never be interpreted as zero errors.

References must carry `verified: true`, schema version `1.0` and the matching sample ID, filename, checksum, tuning and capo. String 1 is high E. Fret 0 is open relative to the capo. The scorer rejects impossible fret numbers, invalid timings and overlapping notes on the same string.

If scoring articulations, check all techniques across the entire clip. The optional `technique` field accepts `hammer_on`, `pull_off`, `bend` or `harmonic`. Mark the landing note for legato and include `bend_semitones` only for bends. The reference fret is the initial fret for bends and the touch point for natural harmonics. The scorer uses the sounding pitch of harmonics.

## How to read the scores

- Pitch shows the percentage of verified notes recovered at the correct sounding pitch within 50 ms of the annotated onset. Each note can match once. The scorer maximizes the number of matches per pitch, then minimizes total onset error. Equal-time unisons favor exact placement.
- Chord pitch measures the same recovery rate over individual notes in annotated chords only. A group starts at the first onset and admits distinct strings within 55 ms. A repeated string or a later onset starts a new group. Groups with fewer than two notes are excluded. This cannot distinguish every fast arpeggio from a strum.
- String/fret shows the percentage of **all** verified notes that also matched the exact string and capo-relative fret.
- Technique recall and precision count matching pitch, onset and technique, with up to 0.25 semitone error in bend size. Recall divides by the number of labels and precision by the number of suggestions. Clips without technique labels are excluded from these metrics, so unlabelled older references cannot measure false technique suggestions.
- Spurious/min counts unmatched played predictions per minute of decoded audio. Missed counts unmatched verified notes. A wrong pitch can contribute both.
- Precision is the percentage of played predictions matched to a verified pitch and onset. Empty denominators display a dash.

## Compare audio-only and guided placement

For the five review clips, run the following from the project root with the matching files in the default folders.

```sh
.venv/bin/python -m tools.evaluate --vision-dir out/vision --output out/day3/paired \
  --report out/day3/paired.md --ids TT-0018 TT-0006 TT-0002 TT-0014 TT-0022
```

For verified clips with matching tracking, the evaluator runs the full pipeline again with audio alone. Technique detection can recover a harmonic or combine bend targets, so pitch hit counts can differ. The scorer matches each run independently and compares placements and durations on shared reference notes.

- **Audio exact** and **Guided exact** measure correct string and fret among shared pitch hits. Compare **Audio hits**, **Guided hits** and **Shared** alongside these rates.
- **Helped** counts reference notes placed correctly only with guidance. **Hurt** counts those placed correctly only with audio.
- **Cuts** and **Lost s** cover shortened predictions among those shared matches. A shorter duration can be more accurate. Compare mean absolute end-time error in milliseconds on matched notes for each pass.

Keep the review set separate from held-out performances when tuning the heuristics. Record review time separately using the protocol above.

Without verified annotations the report contains diagnostics only. Low activation, dropped notes and predicted chord sizes help select segments to review. They cannot establish accuracy.
