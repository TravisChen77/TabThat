"""Reconcile noisy polyphonic detections with sustained single-string slides."""
from typing import NamedTuple

import numpy as np


def contour(samples, rate):
    """Estimate the guitar fundamental every 10 ms via normalized autocorrelation.

    The loudest spectral peak can be an octave or twelfth above the note.
    Find the first strong period of the entire waveform, compensating for
    the different number of overlapping samples at each lag.
    """
    radius = round(.022 * rate)
    centers = np.arange(radius, len(samples)-radius, round(.01 * rate))
    lo, hi = round(rate / 1030), round(rate / 78)
    lags = np.arange(hi+2)
    size = 1 << (2*radius + hi + 1).bit_length()
    offsets = np.arange(-radius, radius)
    midi, score, level = np.empty((3, len(centers)))
    for start in range(0, len(centers), 128):
        sl = slice(start, start+128)
        frames = samples[centers[sl, None] + offsets].astype(float)
        frames -= frames.mean(axis=1, keepdims=True)
        power = np.pad(np.cumsum(frames**2, axis=1), ((0, 0), (1, 0)))
        level[sl] = np.sqrt(power[:, -1] / frames.shape[1])
        norm = power[:, -1:] - power[:, lags] + power[:, -1-lags]
        spectrum = np.fft.rfft(frames, n=size)
        ac = np.fft.irfft(abs(spectrum)**2, n=size)[:, :hi+2]
        similarity = 2*ac / np.maximum(norm, 1e-20)
        region = similarity[:, lo:hi+1]
        peaks = (similarity[:, lo-1:hi] < region) & (similarity[:, lo+1:hi+2] <= region)
        best = np.max(region*peaks, axis=1, keepdims=True)
        k = lo + np.argmax(peaks & (region >= .91*best), axis=1)
        a, b, c = [similarity[np.arange(len(k)), k+i] for i in (-1, 0, 1)]
        shift = .5*(c-a) / np.maximum(2*b-a-c, 1e-12)
        midi[sl] = 69 + 12*np.log2(rate / (k + np.clip(shift, -.5, .5)) / 440)
        score[sl] = np.where(best[:, 0] > 0, b, 0)
    return centers/rate, midi, score, level


class Hold(NamedTuple):
    start: int
    stop: int
    pitch: int


def plateaus(pitch, periodicity, rms, floor):
    """Collapse repeated detections over a stable fundamental."""
    good = (periodicity > .55) & (rms > floor)
    step = np.where(good, np.rint(pitch), 0).astype(int)
    # Bridge single-frame dropouts.
    gaps = np.flatnonzero(step[2:] == step[:-2])
    step[gaps+1] = step[gaps]
    edges = np.r_[0, np.flatnonzero(np.diff(step))+1, len(step)]
    held = []
    for i, j in zip(edges, edges[1:]):
        n = int(step[i])
        if not 40 <= n <= 83 or j-i < 4:
            continue
        if held and n == held[-1].pitch+12 and j-i <= 6 and i-held[-1].stop < 3:
            continue
        if (held and held[-1].pitch == n and i-held[-1].stop <= 7
                and min(rms[held[-1].stop-1:i+1]) > floor):
            i = held.pop().start
        held.append(Hold(int(i), int(j), n))
    return held


def anchors(holds, q, rms):
    """Keep sustained targets and the short initial pitches of picked glides."""
    result = []
    for i, h in enumerate(holds):
        a, b, p = h
        sustain = b-a >= 13 and np.median(q[a:b]) > .70
        # A slide often lingers one fret short before settling.
        if i+1 < len(holds):
            u, v, target = holds[i+1]
            if u-b <= 3 and abs(p-target) == 1 and b-a < v-u and b-a < 20:
                continue
        if not sustain:
            if np.median(q[a:b]) < .60:
                continue
            # Require a quiet trough just before a short initial pitch.
            previous = rms[max(0, a-13):a+1]
            if min(previous) > .36*np.median(rms[a:b]):
                continue
        result.append(h)
    return result


def strength(left, right, p, q, rms, floor):
    """Count distinct intermediate pitches and check the direction of travel."""
    a, b = left.stop, right.start
    delta = right.pitch-left.pitch
    if right.stop-right.start < 8 or b-a > 48 or b-a < 2 or not 2 <= abs(delta) <= 17:
        return 0
    if np.any(rms[a:b] < .1*floor):
        return 0
    x = (p[a:b]-left.pitch)*np.sign(delta)
    ok = (x > .4) & (x < abs(delta)-.4) & (q[a:b] > .42) & (rms[a:b] > floor)
    path = x[ok]
    if not len(path):
        return 0
    steps = np.diff(np.r_[0, path, abs(delta)])
    if np.sum(np.maximum(0, -steps)) > max(1, .22*abs(delta)):
        return 0
    # Confident sweeps cross several frets with consistent periodic motion.
    distinct = len(np.unique(np.rint(path)))
    if (distinct >= 4 and ok.mean() >= .75 and steps.max() < 1.6 and
            np.mean(steps > .18) >= .60 and
            len(path) >= 7 and q[a:b].mean() > .58):
        return 2
    if distinct >= 2 or (len(path) >= 2 and (abs(delta) == 2 or abs(delta) >= 5)):
        return 1
    return 0


def _return_origins(spans, pitch, q, rms, floor):
    """A picked out-and-back slide can start moving almost immediately.

    Only restore a short initial pitch if it was audible before the
    outward sweep and independently sustained after the return.
    """
    result = []
    for i, center in enumerate(spans):
        if i and i+1 < len(spans) and center.start-spans[i-1].stop >= 12:
            previous, target = spans[i-1], spans[i+1]
            if (previous.pitch != target.pitch and abs(target.pitch-center.pitch) >= 5
                    and not strength(previous, center, pitch, q, rms, floor)
                    and strength(center, target, pitch, q, rms, floor)):
                a, b = max(previous.stop, center.start-35), center.start
                trough = a + int(np.argmin(rms[a:b]))
                for j in range(trough+1, b-7):
                    section = slice(j, j+3)
                    if (min(rms[section]) < max(floor, 2*rms[trough])
                            or min(q[section]) < .3 or np.mean(q[section]) < .38
                            or max(abs(pitch[section]-target.pitch)) > .6):
                        continue
                    initial = Hold(j, j+3, target.pitch)
                    if strength(initial, center, pitch, q, rms, floor):
                        result.append(initial)
                        break
        result.append(center)
    return result


def _coherent(notes, holds, edges, times, pitch, rms):
    """Preserve separate voices, including independent high-confidence octaves."""
    matched = False
    for n in notes:
        accounted = False
        for h in holds:
            overlap = min(n['end'], times[h.stop-1]) - max(n['start'], times[h.start])
            if overlap > 0 and n['pitch'] == h.pitch:
                # A new pick can have the same pitch as a ringing note. A
                # pronounced dip followed by a fresh attack is worth keeping.
                i = int(np.searchsorted(times, n['start']))
                if (h.start+6 <= i < h.stop-2 and
                        rms[i-4:i+2].min() < .35*rms[i:i+7].max()):
                    return False
                accounted = True
                matched = True
            if overlap < .06 or n['pitch'] == h.pitch:
                continue
            if n['pitch']-h.pitch not in (12, 19, 24, 28) or n['confidence'] >= .60:
                return False
            accounted = True
        if not accounted:
            # A short model event during the glide may be an intermediate
            # fret. Never erase pitches outside that sweep or across rests.
            if n['end']-n['start'] > .18:
                return False
            for a, b, edge in zip(holds, holds[1:], edges):
                if (edge and times[a.stop-1]-.04 <= n['start'] < times[b.start]
                        and n['end'] <= times[b.start]+.04
                        and min(a.pitch, b.pitch) <= n['pitch'] <= max(a.pitch, b.pitch)):
                    start = max(a.stop, times.searchsorted(n['start']-.03))
                    end = min(b.start, times.searchsorted(n['end']+.03))
                    if np.any(abs(pitch[start:end]-n['pitch']) < .75):
                        break
            else:
                return False
    return matched


def recover_slides(notes, samples, rate):
    """Rebuild only local solo passages with clear continuous glides.

    An ordinary scale can have the same endpoints. Require a strong sweep
    through multiple intermediate pitches before using shorter transitions
    in that phrase. Keep displaced detections available for review.
    """
    if not notes or len(samples) < .25*rate:
        return
    t, pitch, q, rms = contour(samples, rate)
    floor = .15*np.percentile(rms, 95)
    spans = anchors(plateaus(pitch, q, rms, floor), q, rms)
    spans = _return_origins(spans, pitch, q, rms, floor)
    links = [strength(a, b, pitch, q, rms, floor) for a, b in zip(spans, spans[1:])]
    if 2 not in links:
        return
    # A rest or a run of unrelated notes ends the local phrase.
    boundaries = [0] + [i for i in range(1, len(spans))
                       if spans[i].start-spans[i-1].stop > 48 or
                       (i < len(links) and not links[i] and not links[i-1])] + [len(spans)]
    for start, stop in zip(boundaries, boundaries[1:]):
        # Do not re-time unrelated notes at either end of the phrase.
        while start+1 < stop and not links[start]:
            start += 1
        while start+1 < stop and not links[stop-2]:
            stop -= 1
        phrase = spans[start:stop]
        edges = links[start:stop-1]
        if 2 not in edges:
            continue
        begin, end = t[phrase[0].start], t[phrase[-1].stop-1]+.01
        group = [n for n in notes if 'reason' not in n and 40 <= n['pitch'] <= 83
                 and n['start'] < end and n['end'] > begin]
        if (not group or min(n['start'] for n in group) < begin-.1
                or max(n['end'] for n in group) > end+.2
                or not _coherent(group, phrase, edges, t, pitch, rms)):
            continue
        replaced = {id(n) for n in group}
        new = []
        for i, h in enumerate(phrase):
            onset = float(t[h.start])
            release = float(t[h.stop-1]+.01)
            matches = [n for n in group if n['pitch'] == h.pitch
                       and n['start'] < release and n['end'] > onset]
            note = dict(start=onset, end=release, pitch=h.pitch)
            if matches:
                best = max(matches, key=lambda n: n['confidence'])
                note['confidence'] = best['confidence']
                group.remove(best)
            else:
                # Distinguish a period estimate from a model activation.
                note.update(confidence=min(.49, float(np.median(q[h.start:h.stop]))*.5),
                            contour_only=True)
            if i and edges[i-1]:
                note['slide_origin'] = new[-1]['start']
                a = phrase[i-1].stop
                quiet = np.flatnonzero(rms[a:h.start] < floor)
                if len(quiet):
                    a += int(quiet[-1])+1
                note['glide_start'] = float(t[a]) if a < h.start else new[-1]['end']
                # A whole-step slide crosses only one intermediate fret.
                # Its direction can be confirmed separately by the fingertip.
                if len(quiet) or (edges[i-1] == 1 and abs(h.pitch-phrase[i-1].pitch) != 2):
                    note['partial_glide'] = True
            new.append(note)
        for n in group:
            n['reason'] = 'possible overtone or split attack during slide'
        notes[:] = [n for n in notes if 'reason' in n or id(n) not in replaced]
        notes.extend(new)
