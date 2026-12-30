# Guitar techniques and sheet music

## Slides

Mark the destination with `slide_up` or `slide_down`. Two fretted notes on one string can span the neck in sequence. Overlapping notes still need to fit a single hand shape. The editor, annotation JSON, ASCII tab and MusicXML preserve direction. During full playback Synth uses the measured sweep when available, reaching the target pitch at the tab timestamp. Manual slides, previews and MIDI approximate the glide with a short ramp at the destination.

Basic Pitch sometimes splits a sustained note or reports its louder octave as another string. For solo phrases with a clear sweep through several pitches, `tabthat/slides.py` checks the waveform period every 10 ms. It groups stable pitches, checks for intermediate pitches moving in the same direction and keeps displaced detections available for review. Evidence of another voice, a strong simultaneous octave or a fresh pick can prevent a rewrite. **Pitch estimated from waveform** indicates an endpoint without a matching model pitch. Its heuristic score is capped below 0.5.

The solver places connected slides on a common string, including reversals. It checks the physical limits at each endpoint and uses visible fingertips to choose among playable strings. An ascending slide of four semitones or less needs supporting hand movement because a bend can sound similar. Video may help choose the string even when the motion itself is obscured. The detector can miss slides in chords, isolated short slides and one-fret slides. When part of a glide is unclear, use **Next flagged** to check for a separate pick.

### ElectricSlidesgoodAngle (TT-0024)

The previous draft showed repeated open D notes and a simultaneous octave from about 1.6 to 2.8 seconds. The revised draft sustains the D on A-string fret 5. The local calibration now covers the nut through fret 17. The opening estimates are `3/5`, `5/7` and `7/12` on the A string. At 13.04 seconds the pitch rises while a fingertip moves across the strings, suggesting a bend from G-string fret 7. Check the transitions at 5.5–7.2 and 8.7–9.4 seconds by ear. The recording has no verified reference.


## What changed around 8 seconds

In TT-0009, the old draft put notes at frets 15, 16 and 19 together. At 7.99 s the audio has a B4 near 494 Hz and a very strong octave near 988 Hz. The octave peak was about 2.4 times the fundamental in a 120 ms window. Strong third and fifth partials of B4 and little independent support for B5 point to an overtone. Simultaneous weak bass detections made the solver choose a high position for the whole group.

The revised draft plays high E frets **5 → 7 → 8** at 7.50, 7.99 and 8.48 s. The filter checks for a preceding single-note line, compares partials and looks for fresh attacks. A high fret by itself never triggers removal. Synthetic controls retain an isolated fret 19 and an independently picked octave.

For open strings, TabThat checks whether a low-scoring pitch is already ringing or mostly explained by another voice. It also checks for a very quiet cluster after a gap at the end. Separately, a sustained view of the hand can favor a fretted equivalent of an open pitch. In TT-0009 the E4 at 37.20 s now appears at fret 5 on the B string. Review discarded pitches under **Review dropped detections**. Use **Cycle fingering** for the same pitch on another string.

## Reading a suggestion

The model is still Basic Pitch. A second pass checks the waveform and uses calibrated fingertip paths when available. No new model was trained. **Next technique** steps through the proposed markings. The inspector says which signals contributed. The audio score measures support for the note. A high score can still accompany an uncertain technique.

| Marking | Audio evidence | Video evidence |
| --- | --- | --- |
| Bend | A continuous rise into a held pitch, including cases where the model splits the rise | Finger moves across strings while staying near the same fret. Motion along the neck can veto the bend. |
| Hammer-on or pull-off | A connected, softer transition to a nearby higher or lower note on the same string | A finger lands or lifts around the transition. A gap in tracking never counts as a lift. |
| Natural harmonic | A ringing, nearly pure pitch matching a node at fret 5, 7 or 12 | A brief touch and release near the corresponding wire resolves ambiguous pitches. |

Only tracking matched to the recording checksum can support a gesture. The method favors isolated notes and can miss quiet playing, techniques inside chords, bends that start immediately, or gestures behind the neck. Slides and vibrato can resemble bends. Pinch harmonics and bend releases have no dedicated marking. Synth and MIDI approximate bends with a rising ramp.

**Sheet music** uses a single octave-down guitar staff. A short initial sequence of attack intervals suggests a tempo. The editor starts in 4/4. Adjust the grid before printing or downloading MusicXML. Strummed notes share one written duration. Overlapping independent rhythms, tempo changes, swing and tuplets can give misleading rests or ties. Playback follows the recorded attacks through edits and view changes.

## Earlier checks before slide detection

- 71 app tests and 7 tracker tests passed. The two bundled WAVs recovered all 16 expected pitches in order. The synthetic technique exercise recovered four bends of one to four semitones, one hammer-on, one pull-off and a natural harmonic. Picked notes and mild vibrato were left unmarked.
- Chrome exercised video synchronization, note selection in both views, editing and undo, the synth, print generation and downloads. All 25 drafts retained every note ID in the engraved score at both 350 and 850 pixels.
- The local set covered 367.8 s across 25 clips. Eight had saved calibrated tracking. Processing took 7.78 s total, about 0.31 s per clip, excluding checksums and generating tracking. The 39 s TT-0009 video took about 63 s to track separately. There were no external inference charges.
- Against the stored Day 3 drafts, total notes changed from 1,352 to 1,326. Open-string placements changed from 328 to 272 overall and from 40 to 30 in the final second ending at each old draft's last onset. This comparison includes new tracking for five clips, so it combines changes in detection and fingering.
- The drafts suggest two bends, two hammer-ons and one pull-off. Finger motion supported the first bend in TT-0016 and the hammer-on in TT-0009. No natural harmonic was suggested on these recordings. There were no verified references for these clips. Accuracy, including whether any valid notes were filtered out, remains unknown.

**Next step** — Verify one short take containing each technique, ordinary picked controls and a deliberate open-string ending. Export the checked JSON and run the [scorer](EVALUATION.md) with and without tracking.
