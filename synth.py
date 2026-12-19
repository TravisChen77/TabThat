from pathlib import Path
import numpy as np
from scipy.io.wavfile import write

CASES = {'scale': [60, 62, 64, 65, 67, 69, 71, 72],
         'riff': [40, 47, 52, 47, 43, 45, 47, 40]}
RATE = 22050


def generate(path, pitches):
    audio = np.zeros(round((.6 + .5 * len(pitches)) * RATE))
    t = np.arange(round(.4 * RATE)) / RATE
    for i, midi in enumerate(pitches):
        phase = 2*np.pi*440*2**((midi-69)/12)*t
        tone = np.sin(phase) + .32*np.sin(2*phase) + .15*np.sin(3*phase)
        envelope = np.exp(-5*t)*np.minimum(1, t/.003)*np.minimum(1, (.4-t)/.02)
        start = round((.3 + .5*i)*RATE)
        audio[start:start+len(t)] = tone * envelope
    write(path, RATE, (20000*audio).astype('int16'))


# Sounding MIDI pitches only. No unique string labels for synthesized tones.
CHORDS = [
    (40, 47, 52, 56, 59, 64), (48, 52, 55, 60, 64), (50, 57, 62, 66),
    (43, 47, 50, 55, 59, 67), (45, 52, 57, 60, 64), (41, 48, 53, 57, 60, 65),
    (55, 59), (52, 55, 59), (60, 64), (62, 65, 69),
]


def generate_chords(path, spread=.006, duration=.52):
    """One attack per second, plucked low to high with configurable stagger."""
    audio = np.zeros((1 + len(CHORDS)) * RATE)
    t = np.arange(round(duration * RATE)) / RATE
    envelope = np.exp(-4*t)*np.minimum(1, t/.003)*np.minimum(1, (duration-t)/.02)
    for i, pitches in enumerate(CHORDS):
        for k, pitch in enumerate(pitches):
            phase = 2*np.pi*440*2**((pitch-69)/12)*t
            tone = np.sin(phase) + .32*np.sin(2*phase) + .15*np.sin(3*phase)
            start = round((.3 + i + spread*k)*RATE)
            audio[start:start+len(t)] += tone * envelope
    write(path, RATE, (28000*audio/np.max(abs(audio))).astype('int16'))


# Brighter, uneven plucks can be mistaken for extra notes an octave up.
BRIGHT_CHORDS = [
    (45, 52, 55, 61, 64), (47, 54, 59, 62, 66), (42, 49, 54, 57, 61, 66),
    (50, 57, 60, 66), (43, 50, 55, 59, 62, 67), (48, 52, 58, 60, 64),
    (52, 56, 59, 64), (55, 60, 64), (53, 57, 62), (57, 61), (54, 57), (60, 67),
]


def generate_bright_chords(path):
    rng = np.random.default_rng(11)
    samples = np.zeros((1 + len(BRIGHT_CHORDS)) * RATE)
    t = np.arange(round(.4*RATE)) / RATE
    envelope = np.exp(-4*t) * np.minimum(1,t/.003) * np.minimum(1,(.4-t)/.02)
    for i, pitches in enumerate(BRIGHT_CHORDS):
        for k, pitch in enumerate(pitches):
            start = round((.3 + i + .008*k) * RATE)
            phase = 2*np.pi*440*2**((pitch-69)/12)*t
            tone = sum(a*np.sin(m*phase + rng.uniform(0, 6.28))
                       for m, a in enumerate((0, 1, .49, .23, .1, .08, .03)))
            samples[start:start+len(t)] += tone * envelope * rng.uniform(.5, 1)
    write(path, RATE, (28000*samples/np.max(abs(samples))).astype('int16'))


if __name__ == '__main__':
    for name, pitches in CASES.items():
        generate(Path('fixtures') / f'{name}.wav', pitches)
