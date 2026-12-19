# Fixtures — record these before Day 1 (15–30s each, clean solo guitar)
1. `single-notes.mp4` — a single-note line / scale
2. `riff.mp4` — a simple riff or arpeggio you know note-for-note
3. `chords.mp4` — simple chords (add a capo clip later if handy)

For each, note the true tab for at least the first few notes below —
that's the ground truth the pipeline gets scored against.

## Ground truth
- single-notes:
- riff:
- chords:

## Synthetic ground truth

Both WAV files are 4.6 seconds. Note i (zero-based) starts at 0.300 + 0.500 × i seconds and ends 0.400 seconds later. MIDI pitches in order follow.

- scale.wav — 60 62 64 65 67 69 71 72
- riff.wav — 40 47 52 47 43 45 47 40

These are synthesized plucks with no physical string or fret labels. The MP4 entries above are placeholders for future recordings.
