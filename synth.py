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


if __name__ == '__main__':
    for name, pitches in CASES.items():
        generate(Path('fixtures') / f'{name}.wav', pitches)
