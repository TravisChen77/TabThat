"""Run one Basic Pitch inference, then check ambiguous chord tones against audio."""
from functools import cache
from pathlib import Path

import numpy as np
from scipy.io.wavfile import read

from fingering import STRUM_S


@cache
def model():
    import basic_pitch
    from basic_pitch.inference import Model
    return Model(Path(basic_pitch.__file__).parent / 'saved_models/icassp_2022/nmp.onnx')


def decode(output, onset=.5, frame=.3, length=11):
    from basic_pitch.note_creation import model_output_to_notes
    _, events = model_output_to_notes(output, onset_thresh=onset, frame_thresh=frame,
                                     min_note_len=length, include_pitch_bends=False)
    return [dict(start=float(start), end=float(end), pitch=int(pitch),
                 confidence=float(conf)) for start, end, pitch, conf, _ in events]


def strengths(samples, rate, start):
    """Relative local spectral peaks in the first 160 ms of a pluck."""
    first = round(rate * start)
    window = samples[first:first + round(rate * .16)]
    spectrum = abs(np.fft.rfft(window * np.hanning(len(window)), n=16384))
    scale = max(spectrum.max(), 1)

    def peak(pitch):
        hz = 440 * 2**((pitch - 69) / 12)
        center = round(hz * 16384 / rate)
        radius = max(2, round(center * .018))
        local = spectrum[center-radius:center+radius+1]
        # A slope from a neighboring semitone is not a peak.
        if local.argmax() in (0, len(local)-1):
            return 0.
        return float(local.max()/scale)

    return peak


def possible_harmonic(note, group, peak):
    """Look for an octave or twelfth with little independent harmonic support."""
    pitch = note['pitch']
    amplitude = peak(pitch)
    if note['confidence'] >= .5 or peak(pitch+19) >= .12 * amplitude:
        return False
    for other in group:
        if 'reason' in other or other['confidence'] < note['confidence'] + .08:
            continue
        interval = pitch - other['pitch']
        if interval in (12, 19) and amplitude < (.60 if interval == 12 else .32) * peak(other['pitch']):
            return True
    return False


def detect(wav, *, refine=True):
    from basic_pitch.inference import run_inference
    rate, samples = read(wav)
    if rate != 22050 or samples.ndim != 1:
        raise ValueError('Detector expects 22050 Hz mono WAV from extract().')
    if len(samples) < rate * .08 or not samples.any():
        return []
    output = run_inference(str(wav), model())
    notes = decode(output)
    if not refine or len(notes) < 2:
        return notes

    # Retain suspected overtones as reviewable events. The audio app
    # normalizes to 22050 Hz, so the first few partials are in band.
    for n in sorted(notes, key=lambda x: x['pitch']):
        if not 40 <= n['pitch'] <= 83 or n['confidence'] >= .5:
            continue
        group = [x for x in notes if n['pitch'] - x['pitch'] in (12, 19)
                 and abs(x['start'] - n['start']) <= STRUM_S]
        if group and possible_harmonic(n, group, strengths(samples, rate, n['start'])):
            n['reason'] = 'possible harmonic'

    # A permissive decode alone produces many extra notes. Require support
    # from two existing voices and a strong fundamental in the same attack.
    candidates = decode(output, .3, .18, 7)
    anchors = [x for x in notes if 'reason' not in x]
    for n in sorted(candidates, key=lambda row: -row['confidence']):
        start, end, pitch = n['start'], n['end'], n['pitch']
        if not 40 <= pitch <= 83 or n['confidence'] < .22:
            continue
        if any(x['pitch'] == pitch and x['end'] > start-STRUM_S and x['start'] < end+STRUM_S
               for x in notes):
            continue
        group = [x for x in anchors if abs(x['start']-start) <= STRUM_S]
        nearby = {x['pitch'] for x in group}
        if not 2 <= len(nearby) < 6:
            continue
        peak = strengths(samples, rate, start)
        # An octave or fifth overtone can mimic another chord voice.
        if (peak(pitch) >= .45 and peak(pitch) > .55 * max(peak(pitch-12), peak(pitch-19))
                and not possible_harmonic(n, group, peak)):
            notes.append(dict(n, recovered=True))
    return notes
