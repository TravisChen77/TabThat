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

Run `.venv/bin/python -m unittest tests.test_chords tests.test_day2.ChordTests` for regression checks. The synthetic fixtures in `tools/synth.py` helped tune these rules. As a sensitivity check, `generate_texture(path, seed=seed)` for seeds 292 through 296 varies the detuning, volume, noise, length and phase while retaining the same 18 chord shapes. Both versions recovered 324 of 325 notes across those runs. Extras fell from 43 to 25. These variations still share the same generator and voicings.

## Local recordings

Reprocessing all 25 checksum-matched videos with the same three vision files gave the same 1,352 played notes as the earlier Day 3 batch. The conservative filter leaves ambiguous cases for review. In particular, it does not resolve the seven overlapping detections in TT-0006 at 1.846 seconds. Soft upper strings, strong overtones and bass roll-off remain difficult to distinguish. Human-verified labels are needed to measure real-world effects.

## Chord names and shapes

Select a name above the tab to preview the whole strum using Original or Synth.
Select any fret in a group to inspect the six strings, low E on the left.
A circle means open. A cross means no attack was detected on that string.
The diagram follows the current edited fingering, including mistakes.
Names use sounding pitches and shapes use capo-relative frets.

The editor matches distinct pitch classes in each 55 ms attack group against
common chord shapes. It prefers the bass as root when several names fit.
It allows a missing fifth in seventh chords and marks inversions with slash
bass. Ambiguous groups can remain unnamed. A fifth alone gets a power chord
label even if other notes were missed. This does not analyze longer arpeggios
or sustain across separate attacks. Labels are editor-only.

The Chrome regression test transcribes 40 generated attacks. It checks 36
names and four unnamed pairs. A new check on dense three-octave stacks
reduced extra notes on the bright exercise from three to one while retaining
47 of 47 expected pitches. The five texture variants still yielded 324 of
325 hits and 25 extras. In the isolated chord experiment all 25 private
recordings kept their previous note lists. Their chord names have no
verified references. See the [combined results](REPORT.md) for the later
fast-note and tracking changes.
