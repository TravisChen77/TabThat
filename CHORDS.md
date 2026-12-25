# Chord detector checks

Basic Pitch sometimes detects a high note where two lower strings contribute energy at the same frequency. For example, the octave of D and the third harmonic of the G below it nearly coincide. The updated filter accounts for both contributions. It retains upper voices with strong third or fourth partials. It also flags a weak bass detection when the octave and twelfth are stronger and the bass frequency band has almost no energy. Suspected notes appear in the editor’s dropped list for manual review.

## Development results

Compared `9f02176` and the updated detector with the same fingering algorithm, using the notes that made it into the tab. A hit requires matching MIDI pitch within 50 ms of the individual onset. Extra counts are unmatched played notes. No fixture repeats a pitch within the matching window.

| Pluck pattern | Expected | Earlier hits | Earlier extras | Updated hits | Updated extras |
|---|---:|---:|---:|---:|---:|
| Staggered (6 ms) | 42 | 42 | 0 | 42 | 0 |
| Simultaneous | 42 | 42 | 1 | 42 | 0 |
| Staccato | 42 | 42 | 0 | 42 | 0 |
| Bright, uneven volume | 47 | 47 | 4 | 47 | 3 |
| Alternating strums, seed 291 | 65 | 65 | 9 | 65 | 2 |
| **Total** | **238** | **238** | **14** | **238** | **5** |

Run `.venv/bin/python -m unittest test_chords test_day2.ChordTests` for regression checks. The synthetic fixtures in `synth.py` helped tune these rules. As a sensitivity check, `generate_texture(path, seed=seed)` for seeds 292 through 296 varies the detuning, volume, noise, length and phase while retaining the same 18 chord shapes. Both versions recovered 324 of 325 notes across those runs. Extras fell from 43 to 25. These variations still share the same generator and voicings.

## Local recordings

Reprocessing all 25 checksum-matched videos with the same three vision files gave the same 1,352 played notes as the earlier Day 3 batch. The conservative filter leaves ambiguous cases for review. In particular, it does not resolve the seven overlapping detections in TT-0006 at 1.846 seconds. Soft upper strings, strong overtones and bass roll-off remain difficult to distinguish. Human-verified labels are needed to measure real-world effects.
