"""Run one Basic Pitch inference, then check ambiguous chord tones against audio."""
from functools import cache
from pathlib import Path

import numpy as np
from scipy.io.wavfile import read

from timing import STRUM_US, onset_us, same_attack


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

    def peak(pitch, *, require_peak=True):
        hz = 440 * 2**((pitch - 69) / 12)
        center = round(hz * 16384 / rate)
        radius = max(2, round(center * .018))
        local = spectrum[center-radius:center+radius+1]
        # A slope from a neighboring semitone is not a peak.
        if require_peak and local.argmax() in (0, len(local)-1):
            return 0.
        return float(local.max()/scale)

    return peak


def possible_harmonic(note, group, peak):
    """Look for an octave or twelfth with little independent harmonic support."""
    pitch = note['pitch']
    amplitude = peak(pitch)
    # A strong third or fourth partial can identify a quiet upper voice
    # even if a lower string accounts for energy at its fundamental.
    if note['confidence'] >= .5 or max(peak(pitch+19), peak(pitch+24)) >= .12 * amplitude:
        return False
    # The octave of one string can coincide with a third harmonic of
    # another. Account for both contributions at this frequency only once.
    partials = {pitch - x['pitch'] for x in group
                if 'reason' not in x and x['confidence'] >= note['confidence'] + .08}
    budget = sum(ratio * peak(pitch - semitones)
                 for semitones, ratio in ((12, .60), (19, .32)) if semitones in partials)
    return amplitude < budget


def missing_root(note, group, peak):
    """A strong fifth pair can make the model infer an absent lower bass."""
    pitch = note['pitch']
    intervals = {x['pitch'] - pitch for x in group
                 if x['confidence'] >= note['confidence'] + .08}
    if note['confidence'] >= .4 or not {12, 19} <= intervals:
        return False
    # Use the full band, including detuned peaks and spectral slopes, to
    # avoid hiding a quiet bass when its local maximum is slightly displaced.
    return peak(pitch, require_peak=False) < .05 * min(peak(pitch+12), peak(pitch+19))


def fresh_pluck(samples, rate, start, pitch):
    """Require a local energy rise and a dominant fundamental near the onset."""
    # The model can place the onset a few frames before the waveform rises.
    # Look for a quiet trough next to the attack, not just a loud sustain.
    left = max(0, round((start - .025) * rate))
    block = round(rate * .005)
    signal = samples[left:left + 16*block].astype(float)
    if len(signal) < 10*block:
        return False
    energy = np.mean(signal[:len(signal)//block*block].reshape(-1, block)**2, axis=1)
    rise = any(np.mean(energy[i:i+3]) > 5 * max(1, np.mean(energy[i-2:i]))
               for i in range(2, min(12, len(energy)-2)))
    if not rise:
        return False
    window = samples[round(start*rate):round((start+.060)*rate)]
    return strengths(window, rate, 0)(pitch, require_peak=False) >= .65


def short_attacks(output, samples, rate, notes):
    """Supplement isolated plucks without treating chord partials as a new strum."""
    fast = decode(output, length=3)
    for n in sorted(fast, key=lambda row: -row['confidence']):
        t, pitch = n['start'], n['pitch']
        if not (40 <= pitch <= 83 and n['confidence'] >= .35
                and 0 <= t < n['end'] <= t + .14):
            continue
        if any(same_attack(t, old['start']) for old in notes):
            continue
        if fresh_pluck(samples, rate, t, pitch):
            notes.append(dict(n, short_attack=True))


def detect(wav, *, refine=True):
    from basic_pitch.inference import run_inference
    rate, samples = read(wav)
    if rate != 22050 or samples.ndim != 1:
        raise ValueError('Detector expects 22050 Hz mono WAV from extract().')
    if len(samples) < rate * .08 or not samples.any():
        return []
    output = run_inference(str(wav), model())
    notes = decode(output)
    if not refine:
        return notes
    short_attacks(output, samples, rate, notes)
    if len(notes) < 2:
        return notes

    # Retain suspected overtones as reviewable events. The audio app
    # normalizes to 22050 Hz, so the first few partials are in band.
    for n in sorted(notes, key=lambda x: x['pitch']):
        if not 40 <= n['pitch'] <= 83 or n['confidence'] >= .5:
            continue
        group = [x for x in notes if abs(n['pitch'] - x['pitch']) in (12, 19)
                 and same_attack(x['start'], n['start'])]
        if not group:
            continue
        peak = strengths(samples, rate, n['start'])
        if missing_root(n, group, peak):
            n['reason'] = 'possible subharmonic'
        elif possible_harmonic(n, group, peak):
            n['reason'] = 'possible harmonic'

    # A permissive decode alone produces many extra notes. Require support
    # from two existing voices and a strong fundamental in the same attack.
    candidates = decode(output, .3, .18, 7)
    anchors = [x for x in notes if 'reason' not in x]
    for n in sorted(candidates, key=lambda row: -row['confidence']):
        start, end, pitch = n['start'], n['end'], n['pitch']
        if not 40 <= pitch <= 83 or n['confidence'] < .22:
            continue
        left, right = onset_us(start) - STRUM_US, onset_us(end) + STRUM_US
        if any(x['pitch'] == pitch and onset_us(x['end']) > left and onset_us(x['start']) < right
               for x in notes):
            continue
        group = [x for x in anchors if same_attack(x['start'], start)]
        nearby = {x['pitch'] for x in group}
        if not 2 <= len(nearby) < 6:
            continue
        peak = strengths(samples, rate, start)
        # An octave or fifth overtone can mimic another chord voice.
        if (peak(pitch) >= .45 and peak(pitch) > .55 * max(peak(pitch-12), peak(pitch-19))
                and not possible_harmonic(n, group, peak)):
            notes.append(dict(n, recovered=True))
    return notes
