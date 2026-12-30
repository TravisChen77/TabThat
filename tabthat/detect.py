"""Run one Basic Pitch inference, then check ambiguous chord tones against audio."""
from functools import cache, lru_cache
from pathlib import Path

import numpy as np
from scipy.io.wavfile import read

from tabthat.timing import STRUM_US, attacks, onset_us, same_attack
from tabthat.fingering import TUNING
from tabthat.slides import recover_slides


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


def sustain_probe(wav):
    """Measure whether a distinct partial of an older note survives a new attack."""
    rate, samples = read(wav)
    width = round(.1 * rate)
    window = np.hanning(width)
    size = 8192

    @lru_cache(maxsize=128)
    def spectrum(start):
        return abs(np.fft.rfft(samples[start:start+width] * window, size))

    @lru_cache(maxsize=1024)
    def ringing(previous, current, t):
        left = round(rate * t) - width
        right = round(rate * (t + .035))
        if left < 0 or right + width > len(samples) or previous == current:
            return None
        before, after = spectrum(left), spectrum(right)
        hz = 440 * 2**((previous - 69) / 12)
        incoming = 440 * 2**((current - 69) / 12)
        # A 100 ms Hann window cannot separate close fundamentals. Use
        # a higher partial only when it is distinct from the new note.
        floor = max(1., before.max() * .12)
        for k in (1, 2, 3):
            freq = hz * k
            if abs(freq - max(1, round(freq / incoming)) * incoming) < 23:
                continue
            center = round(freq * size / rate)
            radius = max(2, round(center * .012))
            band = slice(center-radius, center+radius+1)
            initial = before[band].max()
            if initial < floor:
                continue
            peak = after[band]
            if peak.argmax() in (0, len(peak)-1) and peak.max() > .15 * initial:
                continue
            return float(np.clip((peak.max() / initial - .15) / .55, 0, 1))
        return None

    return ringing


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


def pitch_transition(samples, rate, note):
    """Check for a new dominant pitch, even when the previous note was louder."""
    t, target = note['start'], note['pitch']
    size = round(.048*rate)
    starts = np.rint((t + np.array([-.066, -.048, 0, .014, .028, .042])) * rate).astype(int)
    if starts[0] < 0 or starts[-1]+size > len(samples):
        return False
    frames = samples[starts[:, None] + np.arange(size)] * np.hanning(size)
    spectrum = abs(np.fft.rfft(frames, n=8192))
    # Interpolate the peak so close semitones on the bass strings remain distinct.
    # Cover the guitar's lowest fundamental through its upper partials.
    low, high = round(55*8192/rate), round(1600*8192/rate)
    k = spectrum[:, low:high].argmax(axis=1) + low
    left, peak, right = (spectrum[np.arange(len(k)), k+i] for i in (-1, 0, 1))
    delta = .5 * (right-left) / np.maximum(2*peak-left-right, 1e-10)
    hz = (k + np.clip(delta, -.5, .5)) * rate / 8192
    matches = abs(69 + 12*np.log2(hz/440) - target) <= .55
    return not matches[:2].any() and np.count_nonzero(matches[2:]) >= 2


def connected_run(samples, rate, notes, candidates):
    """Recover short pitches only inside a fast, changing single-note line."""
    events = [n for n in notes if 'reason' not in n]
    rejected = [n for n in notes if 'reason' in n]
    for n in sorted(candidates, key=lambda x: -x['confidence']):
        t = n['start']
        if not (40 <= n['pitch'] <= 83 and n['confidence'] >= .16
                and .04 <= n['end']-t <= .15):
            continue
        # A weaker decode must not reinstate a rejected overtone.
        if any(n['pitch'] == old['pitch'] and same_attack(t, old['start']) for old in rejected):
            continue
        # A sustain can cover a quick excursion and return. A second onset
        # of the same pitch needs an independent pluck (checked separately).
        if any(same_attack(t, old['start']) or
               (n['pitch'] == old['pitch'] and abs(t-old['start']) < .10)
               for old in events):
            continue
        ringing = [v for v in events if v['start'] < t < v['end']-.08]
        if ringing and (len(ringing) > 1 or ringing[0]['end']-ringing[0]['start'] > .35
                        or n['confidence'] < .4):
            continue
        if pitch_transition(samples, rate, n):
            events.append(dict(n, short_attack=True, connected_attack=True))

    run = []
    for group in attacks(events) + [[]]:
        n = group[0] if len(group) == 1 else None
        if run and (not n or n['start']-run[-1]['start'] > .17
                    or abs(n['pitch']-run[-1]['pitch']) > 7):
            pitches = {v['pitch'] for v in run}
            if (len(run) >= 4 and len(pitches) >= 3 and max(pitches)-min(pitches) >= 4
                    and sum(v['confidence'] >= .4 for v in run) >= 2):
                for i, v in enumerate(run):
                    if not v.get('connected_attack'):
                        continue
                    # Weak model evidence needs a real attack on both sides.
                    if v['confidence'] < .3 and i in (0, len(run)-1):
                        continue
                    notes.append(v)
            run = []
        if n:
            run.append(n)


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
        # A split onset and its sustain can be just over one strum apart.
        # Require a second pluck before treating both as repeated picks.
        if any(old['pitch'] == pitch and t < old['start'] < t+.10
               and not fresh_pluck(samples, rate, old['start'], pitch) for old in notes):
            continue
        if fresh_pluck(samples, rate, t, pitch):
            notes.append(dict(n, short_attack=True))
    connected_run(samples, rate, notes, fast + decode(output, .3, .17, 3))


def _partials(samples, rate, start):
    """Comparable peak heights across 120 ms windows, in harmonic order."""
    pos = max(0, round(rate * start))
    block = samples[pos:pos+round(rate*.12)]
    spectrum = abs(np.fft.rfft(block * np.hanning(len(block)), n=16384))

    def measure(pitch):
        bins = 440 * 2**((pitch-69)/12) * 16384/rate
        levels = []
        for i in range(1, 6):
            center = bins*i
            radius = max(4, center*.017)
            band = spectrum[round(center-radius):round(center+radius)+1]
            levels.append(band.max() if len(band) and 0 < band.argmax() < len(band)-1 else 0.)
        return levels
    return measure


def flag_octave_stack(notes, samples, rate):
    """Check the highest of three octaves in a dense strum for independent partials."""
    for n in notes:
        p = n['pitch']
        if 'reason' in n or not 64 <= p <= 83 or n['confidence'] >= .55:
            continue
        pitches = {v['pitch'] for v in notes if 'reason' not in v
                   and same_attack(v['start'], n['start'])}
        if len(pitches) < 5 or not {p-12, p-24} <= pitches or max(pitches) != p:
            continue
        peak = strengths(samples, rate, n['start'])
        level = peak(p)
        if (0 < level < .6*max(peak(p-12), peak(p-24))
                and peak(p+12) < .22*level and max(peak(p+19),peak(p+24)) < .08*level):
            n['reason'] = 'possible upper overtone in octave stack'


def flag_resonance(notes, samples, rate):
    """Identify incidental energy underneath an otherwise single-note phrase.

    A strong second partial can exceed the fundamental. Also, a guitar body or
    an unmuted string can resonate through unrelated attacks. Require both a
    local melodic context and spectral evidence before setting anything aside.
    """
    groups = []
    for n in sorted(notes, key=lambda x: x['start']):
        if 'reason' in n or not 40 <= n['pitch'] <= 83:
            continue
        if not groups or n['start'] - groups[-1][0]['start'] > .08:
            groups.append([])
        groups[-1].append(n)

    history = []
    for group in groups:
        lead = max(group, key=lambda x: x['confidence'])
        pitch, t = lead['pitch'], lead['start']
        if history and (t-history[-1]['start'] > .75 or abs(pitch-history[-1]['pitch']) > 5):
            history.clear()
        if len(history) >= 3 and len(group) > 1 and lead['confidence'] >= .55:
            attack = _partials(samples, rate, t)
            before = _partials(samples, rate, t-.17)
            after = _partials(samples, rate, t+.13)
            base, octave, third, _, fifth = attack(pitch)
            peak = max(base, octave, third)
            for n in group:
                p = n['pitch']
                if not peak or n['confidence'] > min(.53, lead['confidence']-.15):
                    continue
                fundamental, second, triple, _, fifth_upper = attack(p)
                if (p == pitch+12 and abs(n['start']-t) <= .035 and n['confidence'] < .45
                        and base > .1*peak and third > .45*peak and fifth > .14*peak
                        and max(triple, fifth_upper) < .14*octave):
                    # Strong odd partials identify the lower string even when
                    # its octave dominates. An independent bright octave has
                    # additional upper partials of its own.
                    n['reason'] = 'possible octave overtone in melodic run'
                elif (p <= pitch-12 and n['confidence'] < .46
                      and max(second, triple) < .11*peak and fundamental < .65*peak
                      and after(p)[0] < max(.20*peak, .40*fundamental)
                      and max(after(pitch)[:3]) > .25*peak):
                    n['reason'] = 'possible short bass resonance'
                elif (any(x['pitch'] == p and t-x['start'] < 1.25 for x in history[-3:])
                      and 0 < fundamental < .4*peak and fundamental <= 1.1*before(p)[0]
                      and max(second, triple) < .1*peak):
                    n['reason'] = 'possible ringing note without a new attack'
        # A confident chord or sustained second voice breaks the run.
        if any(n is not lead and 'reason' not in n for n in group):
            history.clear()
        elif lead['confidence'] >= .50:
            history.append(lead)
        else:
            history.clear()


def flag_open_resonance(notes, samples, rate, capo=0):
    """Set aside open-string pitches without evidence of a fresh pluck.

    This runs before fingering. The same mistaken pitch can force a fretted
    assignment as well as a zero. Leave isolated attacks and strong voices alone.
    """
    opened = {pitch+capo for pitch in TUNING}
    events = sorted((n for n in notes if 'reason' not in n), key=lambda n: n['start'])
    if len(events) < 2:
        return
    last = events[-1]['start']
    tail = [n for n in events if last-n['start'] <= .2]
    earlier = events[:-len(tail)]
    # Some takes finish with a small cluster of strings brushing against
    # the hand well after the performance. Require a gap and very low level.
    if (len(tail) >= 2 and earlier and tail[0]['start']-max(n['end'] for n in earlier) > .5
            and all(n['pitch'] in opened and n['confidence'] < .55
                    and n['end']-n['start'] < .3 for n in tail)):
        size = round(rate*.02)
        blocks = samples[:len(samples)//size*size].reshape(-1, size).astype(float)
        rms = np.sqrt(np.mean(blocks*blocks, axis=1))
        level = np.percentile(rms, 90)
        onset = max(0, int(tail[0]['start']*rate/size)-1)
        if level and onset < len(rms) and rms[onset:].max() < .08*level:
            for n in tail:
                n['reason'] = 'possible quiet string noise after the phrase'

    for n in events:
        t, p = n['start'], n['pitch']
        if p not in opened or 'reason' in n or n['confidence'] >= .43 or t < .2:
            continue
        voices = [x for x in events if x is not n and 'reason' not in x
                  and x['start'] <= t+.085 and x['end'] > t+.01]
        if not voices:
            continue
        before = np.maximum(_partials(samples, rate, t-.19)(p), _partials(samples, rate, t-.13)(p))
        now = np.maximum(_partials(samples, rate, t)(p), _partials(samples, rate, t+.07)(p))
        if not now.max():
            continue
        # Remove spectral bins explained by a simultaneous higher voice.
        # A strong third partial on the A string can just be a played E4.
        independent = np.ones(5, dtype=bool)
        for x in voices:
            if x['pitch'] <= p or x['confidence'] < n['confidence']+.08:
                continue
            ratio = 2**((x['pitch']-p)/12)
            harmonics = np.arange(1, 6) / ratio
            independent &= abs(harmonics-np.rint(harmonics)) > .025
        rise = (now-before)[independent].max(initial=0)
        if (not independent.all() and now[0] < .18*now.max() and rise < .12*now.max()
                and now[independent].max(initial=0) < .23*now.max()):
            n['reason'] = 'possible open-string resonance under a higher voice'
        elif (rise < .09*now.max() and before.max() >= .85*now.max()
              and (last-t < .3 or n['end']-t < .26)):
            n['reason'] = 'possible open string already ringing'


def detect(wav, *, refine=True, capo=0, bend_candidates=None):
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
    if bend_candidates is not None:
        # A moving pitch can split the start of a bend into pieces too
        # short for the first decode. Never add these as independent picks.
        bend_candidates.extend(x for x in candidates if x['confidence'] >= .5)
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
            # An octave pair alone cannot corroborate its fifth partial.
            if nearby == {pitch-28, pitch-16} and n['confidence'] < .32:
                n['reason'] = 'possible fifth harmonic of an octave pair'
            notes.append(dict(n, recovered=True))
    flag_octave_stack(notes, samples, rate)
    flag_resonance(notes, samples, rate)
    flag_open_resonance(notes, samples, rate, capo)
    short_attacks(output, samples, rate, notes)
    recover_slides(notes, samples, rate)
    return notes
