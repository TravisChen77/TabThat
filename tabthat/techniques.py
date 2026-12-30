"""Conservative articulation suggestions for isolated guitar lines.

Audio determines the pitch trajectory and attack. A tracked fingertip can
corroborate a gesture, but a missing hand is never a detected finger release.
"""
from collections import defaultdict
from math import log2

import numpy as np
from scipy.io.wavfile import read

from tabthat.fingering import (HARMONIC_INTERVALS, MAX_FRET, TUNING, add_alternatives,
                       compare_placements, describe_placement, fret_allowed)
from tabthat.hints import _range, MAX_FRAME_GAP, frame_period
from tabthat.slides import contour as fundamental_track


def _hz(midi):
    return 440 * 2**((midi - 69) / 12)


def _track(samples, rate):
    """Dominant spectral peak every 12 ms. Work in blocks to bound memory."""
    radius = round(.024 * rate)
    offsets = np.arange(-radius, radius)
    window = np.hanning(2 * radius)
    centers = np.arange(radius, len(samples)-radius, round(.012 * rate))
    frequencies = np.empty(len(centers))
    amplitudes = np.empty(len(centers))
    for start in range(0, len(centers), 128):
        group = slice(start, start+128)
        frames = samples[centers[group, None] + offsets] * window
        spectrum = abs(np.fft.rfft(frames, n=4096))
        i = np.arange(len(frames))
        k = spectrum[:, 12:900].argmax(axis=1) + 12
        left, peak, right = (spectrum[i, k+j] for j in (-1, 0, 1))
        # Parabolic interpolation between FFT bins, including a flat-silence guard.
        delta = .5 * (right - left) / np.maximum(2*peak - left - right, 1e-10)
        frequencies[group] = (k + np.clip(delta, -.5, .5)) * rate / 4096
        amplitudes[group] = peak
    return centers / rate, frequencies, amplitudes


def _fingers(frames):
    """Map rectified tip coordinates into physical fret and string units.

    The tracker deliberately withholds contact during motion and on the
    wire itself. Use visible trajectories between supported anchors instead.
    """
    tracks = defaultdict(list)
    period = frame_period([float(f['time_s']) for f in frames])
    for frame in frames:
        # A moving tip is weak evidence of a fixed hand span, but its path
        # can still confirm a gesture on a board with four observed wires.
        direct = (frame.get('hand_fret_range') or {}).get('method') == 'fingertips'
        if not _range(frame, allow_marginal=direct):
            continue
        wires = frame['wires']
        strings = frame.get('strings') or []
        fingers = frame.get('fingers')
        if not isinstance(fingers, dict) or not isinstance(strings, list) or not strings:
            continue
        if not isinstance(strings[0], dict) or strings[0].get('number') not in (1, 6):
            continue
        first, last = wires[0].get('number'), wires[-1].get('number')
        if not (type(first) is int and type(last) is int and 0 <= first < last <= 36):
            continue
        span = 1 - 2**((first-last)/12)
        for name, finger in fingers.items():
            if not isinstance(finger, dict) or finger.get('visible') is not True:
                continue
            uv = finger.get('uv')
            if not (isinstance(uv, list) and len(uv) == 2
                    and all(type(v) in (int, float) and -1 <= v <= 2 for v in uv)):
                continue
            u, v = uv
            if not 0 <= u <= 1:
                continue
            fret = first - 12 * log2(1 - span*u)
            measured = finger.get('fret_position')
            if direct and measured is None:
                continue
            if type(measured) in (int, float) and first <= measured <= last:
                fret = measured
            # The tracker searches six string rows between 9 and 111 of 120 px.
            row = (v - .075) / .17
            string = 6 - row if strings[0]['number'] == 6 else 1 + row
            measured = finger.get('string_position')
            if type(measured) in (int, float) and 1 <= measured <= 6:
                string = measured
            tracks[name].append((float(frame['time_s']), fret, string, frame.get('frame_period', period)))
    return tracks


def _gesture(tracks, kind, fret, string, t, stop):
    """Return support (+1), conflicting motion (-1), or insufficient evidence."""
    # Observe a landing for h, a departing higher finger for p, a brief
    # touch at a wire for harmonics, and sideways travel during a bend.
    node = kind == 'harmonic'
    bend = kind == 'bend'
    center = fret if node else fret-.45
    conflict = False
    for path in tracks.values():
        points = [point for point in path if t-.115 <= point[0] <= stop+.09]
        # Use the original video cadence, including frames with no visible hand.
        # Avoid bridging a missing observation with a false gesture.
        if len(points) < 3:
            continue
        gap_limit = min(MAX_FRAME_GAP, 1.6 * points[0][3])
        for i, (start, f0, s0, _) in enumerate(points):
            if start > t+.04:
                break
            for j in range(i+2, len(points)):
                end, f1, s1, _ = points[j]
                if end - points[j-1][0] > gap_limit or points[i+1][0]-start > gap_limit:
                    break
                if end < stop or end-start < .05:
                    continue
                # A visible finger moving along the neck suggests a slide.
                near0 = abs(f0-center) <= (.3 if node else .65) and abs(s0-string) < .7
                near1 = abs(f1-center) <= .55 and abs(s1-string) < .7
                if bend and near0:
                    if abs(f1-f0) < .55 and .5 <= abs(s1-s0) <= 2:
                        return 1
                    if abs(f1-f0) > .85 and abs(s1-s0) < .5:
                        conflict = True
                elif kind == 'hammer_on' and near1 and abs(s0-string) > 1.05:
                    return 1
                elif kind in ('pull_off', 'harmonic') and near0 and abs(s1-string) > 1.05:
                    return 1
                elif not bend and near0 and near1 and end-start > .13:
                    conflict = True
    return -1 if conflict else 0


def _mark(n, kind, video, detail):
    n.pop('technique_suggestion', None)
    n.pop('placement_alternative', None)
    n.update(technique=kind, technique_source='audio+video' if video else 'audio',
             technique_evidence=detail)


def _keep_contact(n, kind, gesture):
    """An audio-only articulation is insufficient to displace a supported finger."""
    c = n.get('vision_contact')
    if (gesture or not c or n.get('placement_conflict')
            or c['score'] < (.60 if c['string'] else .70)):
        return False
    n['technique_suggestion'] = kind
    return True


def _bend(track, group, capo, tracks):
    """Identify one rising pitch, even if Basic Pitch split it at semitone boundaries."""
    n, last = group[0], group[-1]
    times, frequencies, levels = track
    if n['fret'] == 0 or last['end']-n['start'] < .14:
        return False
    a, b = times.searchsorted([n['start']+.018, min(n['start']+.95, last['end']-.01)])
    # Basic Pitch can place the start a few frames before the actual pluck.
    # Skip leading silence only. A gap during the bend still disqualifies it.
    if b > a:
        limit = levels[a:b].max() * .12
        while a < b and times[a] < n['start']+.07 and levels[a] < limit:
            a += 1
    if b-a < 8:
        return False
    # The strongest peak on electric guitar often swaps between f, 2f and 3f.
    ratio = frequencies[a:b] / _hz(n['pitch'])
    partial = np.clip(np.rint(ratio), 1, 3)
    contour = 12 * np.log2(ratio / partial)
    baseline = np.median(contour[:4])
    if abs(baseline) > .4 or np.ptp(contour[:4]) > .32:
        return False
    smooth = np.median(np.lib.stride_tricks.sliding_window_view(contour, 3), axis=1)
    top = int(np.argmax(smooth))
    amount = smooth[top] - baseline
    if top < 4 or not .46 <= amount <= 4.25:
        return False
    # Require a held crest, no silence, and no sharp pitch step. An independently
    # attacked upper note should not be swallowed by a preceding scoop.
    rise = smooth[:top+1]-baseline
    if (np.count_nonzero(smooth > smooth[top]-.2) < 2 or rise.min() < -.32
            or np.max(np.abs(np.diff(rise))) > .68
            or levels[a:a+top+1].min() < levels[a:a+top+1].max()*.09):
        return False
    if len(group) > 1:
        # Several picked chromatic notes also ascend. Look for sustained
        # travel *between* semitones and reject a new strong attack.
        if (abs(last['pitch']-n['pitch']-amount) > .4
                or times[a+top+1] < last['start']-.055
                or np.count_nonzero(abs(rise-np.rint(rise)) > .21) < 4):
            return False
        for note in group[1:]:
            k = times.searchsorted(note['start'])
            if k < 5 or k >= len(levels) or levels[k:k+5].max() > 2 * levels[k-5:k].mean():
                return False
    begin = int(np.where(rise < .15*amount)[0][-1]) if np.any(rise < .15*amount) else 0
    gesture = _gesture(tracks, 'bend', n['fret']+capo, n['string'],
                       times[a+begin+1], times[a+top+1])
    middle = np.count_nonzero((rise > .15*amount) & (rise < .85*amount))
    if (gesture < 0 or np.diff(rise).clip(max=0).sum() < -.6
            or (not gesture and (amount < .78 or middle < 3
                                 or np.count_nonzero(smooth > smooth[top]-.36) < 3))):
        return False
    if any(not fret_allowed(target, n['fret'], capo) for target in group[1:]):
        return False
    if any(_keep_contact(target, 'bend', gesture) for target in group[1:]):
        return False
    n['bend_semitones'] = round(float(amount)*2)/2
    _mark(n, 'bend', gesture, 'Rising pitch with sideways fingertip motion.' if gesture else
          'Continuous rise in pitch without a new attack.')
    return True


def _bend_start(track, candidates, target, previous_end, capo, tracks):
    """Recover a missing attack only if its pitch rises into an isolated target."""
    for origin in candidates:
        if origin['start'] > target['start']-.18:
            break
        distance = target['pitch'] - origin['pitch']
        if (not 1 <= distance <= min(4, target['fret']-1)
                or not .18 <= target['start']-origin['start'] <= .48
                or origin['start'] < previous_end or origin['end'] > target['start']+.02):
            continue
        start = dict(origin, string=target['string'], fret=target['fret']-distance)
        if _bend(track, [start, target], capo, tracks):
            start['end'] = target['end']
            if target.get('physical_bounds'):
                start['physical_bounds'] = target['physical_bounds']
            start['vision_used'] = bool(start.get('physical_bounds') or start['technique_source'] == 'audio+video')
            return start


def _open_target(samples, rate, target, previous_end, capo, tracks):
    """Recover a bent fretted note mistaken for an open-string landing."""
    if (not tracks or target['fret'] or target.get('vision_contact') or
            target['start']-previous_end < .13 or target['end']-target['start'] < .18):
        return
    start = max(previous_end, target['start']-.2)
    stop = target['start']+.17
    times, pitch, score, level = fundamental_track(samples[round(start*rate):round(stop*rate)], rate)
    times += start
    # The sustained pitch may have much stronger upper partials than its root.
    if np.median(score[-8:]) < .8 or abs(np.median(pitch[-8:])-target['pitch']) > .45:
        return
    for i in range(len(times)-14):
        rise = pitch[i:]
        base = round(float(rise[0]))
        amount = target['pitch']-base
        if (not 1 <= amount <= 4 or abs(rise[0]-base) > .38 or score[i:].min() < .55
                or level[i:].min() < level[i:].max()*.15 or np.max(abs(np.diff(rise))) > .45
                or np.minimum(0, np.diff(rise)).sum() < -.45
                or np.count_nonzero((rise-base > .35) & (target['pitch']-rise > .55)) < 4):
            continue
        for string, tuning in enumerate(TUNING, 1):
            fret = base-tuning-capo
            if not 1 <= fret <= MAX_FRET-capo or not fret_allowed(target, fret, capo):
                continue
            if _gesture(tracks, 'bend', fret+capo, string, times[i], target['start']) == 1:
                return dict(start=float(times[i]), end=target['end'], pitch=base, fret=fret,
                            string=string, bend_semitones=amount, contour_only=True,
                            confidence=min(.49, target['confidence']))


def _slide_support(path, note, fret, string):
    """Position near the sounding pitch, including the first frames after landing."""
    return [f for t, f, s, _ in path if note['start']-.05 <= t < min(note['start']+.19, note['end'])
            and abs(s-string) < 1.55 and abs(f-(fret-.45)) < 1.5]


def _slide_run(run, capo, tracks):
    """Place a sequence of slides as a unit. A reversal keeps its starting string."""
    candidates = []
    for string, base in enumerate(TUNING, 1):
        frets = [n['pitch']-base-capo for n in run]
        if any(not 1 <= f <= MAX_FRET-capo or not fret_allowed(n, f, capo)
               or (n.get('vision_contact') and not n.get('placement_conflict') and n['string'] != string)
               for n, f in zip(run, frets)):
            continue
        # Observed tips guide the choice among equivalent positions. A single
        # visible endpoint can't prove a trajectory through an occlusion.
        supports = [[_slide_support(path, n, f+capo, string) for path in tracks.values()]
                    for n, f in zip(run, frets)]
        fit = sum(max((min(3, len(points)) for points in row), default=0) for row in supports)
        moved = []
        for i in range(1, len(run)):
            delta = frets[i]-frets[i-1]
            moved.append(any(a and b and abs(np.median(b)-np.median(a)-delta) < min(2, abs(delta)*.65)
                             for a, b in zip(supports[i-1], supports[i])))
        # A short ascending transition could equally be a bend.
        if any(0 < b-a <= 4 and not motion for a, b, motion in zip(frets, frets[1:], moved)):
            continue
        changes = sum(n['string'] != string for n in run)
        candidates.append((-(fit + 3*sum(moved)), changes, max(frets), string, frets, moved))
    if not candidates:
        return False
    score, _, _, string, frets, moved = min(candidates)
    for n, fret in zip(run, frets):
        n.update(string=string, fret=fret, vision_used=bool(score or n.get('vision_used')))
    for prev, n, motion in zip(run, run[1:], moved):
        up = n['pitch'] > prev['pitch']
        detail = ('Part of the pitch path is unclear. Check for a new pick.'
                  if n.get('partial_glide') else 'Pitch moves between sustained notes.')
        if motion:
            detail += ' Fingertip positions agree at both ends.'
        elif score:
            detail += ' Visible frets helped choose the string.'
        _mark(n, 'slide_up' if up else 'slide_down', motion, detail)
        if n['glide_start']-prev['end'] < .05:
            prev['end'] = n['start']
    return True


def _slide(track, prev, n, capo, tracks):
    """Require audible intermediate pitches between two isolated attacks."""
    delta = n['pitch'] - prev['pitch']
    t = n['start']
    if (not 2 <= abs(delta) <= 17 or not 0 <= t-prev['end'] <= .35
            or t-prev['start'] < .09 or n['end']-t < .06):
        return False
    times, freq, levels = track
    a, b = times.searchsorted([max(prev['start'], prev['end']-.16), min(t+.09, n['end'])])
    if b-a < 7 or levels[a:b].min() < .035*levels[a:b].max():
        return False
    progress = (69 + 12*np.log2(freq[a:b]/440) - prev['pitch']) / delta
    origin = np.flatnonzero(abs(progress*delta) < .7)
    target = np.flatnonzero(abs((progress-1)*delta) < .7)
    if len(origin) < 2 or len(target) < 2:
        return False
    start, stop = origin[-1], target[0]
    if stop-start < 4:
        return False
    middle = progress[start+1:stop]
    # Ignore brief peaks on higher partials, but require ordered travel.
    inside = middle[(middle > 0) & (middle < 1)]
    if (len(inside) < max(3, .32*len(middle)) or
            np.diff(np.r_[0, inside, 1]).min() < -.18 or
            np.diff(np.r_[0, inside, 1]).max() > .49):
        return False
    left, right = times[a+start], times[a+stop]
    motion = []
    for path in tracks.values():
        points = [v for v in path if left-.09 <= v[0] <= right+.09]
        for first, last in zip(points, points[1:]):
            if (last[0]-first[0] <= min(MAX_FRAME_GAP, 1.7*first[3])
                    and abs(last[2]-first[2]) < 1.25):
                motion.append((first[1], last[1]))
    options = []
    for string, base in enumerate(TUNING, 1):
        f, g = prev['pitch']-base-capo, n['pitch']-base-capo
        if not 1 <= min(f, g) <= max(f, g) <= MAX_FRET-capo:
            continue
        if any(not fret_allowed(note, fret, capo) or
               (note.get('vision_contact') and note['string'] != string)
               for note, fret in ((prev, f), (n, g))):
            continue
        lo, hi = sorted((f+capo, g+capo))
        travel = sum((y-x)*np.sign(delta) for x,y in motion
                     if lo-2 <= x <= hi+1 and lo-2 <= y <= hi+1)
        video = travel >= 1
        changes = (prev['string'] != string) + (n['string'] != string)
        if not video and (changes or 0 < delta <= 4 or travel < -1):
            continue
        options.append((changes, -travel, string, f, g, video))
    if not options:
        return False
    _, _, string, f, g, video = min(options)
    prev.update(string=string, fret=f, end=t, vision_used=bool(video or prev.get('vision_used')))
    n.update(string=string, fret=g)
    _mark(n, 'slide_up' if delta > 0 else 'slide_down', video,
          'Pitch crossed intermediate frets.' + (' Hand moved along the neck.' if video else ''))
    return True


def _legato(samples, rate, prev, n, capo, tracks):
    diff = n['pitch'] - prev['pitch']
    t = n['start']
    fret = prev['fret'] + diff
    if (not 1 <= abs(diff) <= 4 or not -.02 <= t-prev['end'] <= .04
            or not fret_allowed(n, fret, capo)
            or not 0 <= fret <= MAX_FRET-capo or 'technique' in n
            or prev.get('technique') in ('harmonic', 'bend') or t-prev['start'] < .1):
        return False
    # Compare energy over the transition to the preceding attack. A hard
    # pick or damped/silent gap makes this an ordinary note.
    def power(at):
        x = samples[round(at*rate):round((at+.015)*rate)]
        return np.mean(x*x) if len(x) else 0.
    early = max(power(prev['start']+d) for d in (.01, .03, .05))
    transition = [power(t+i*.01) for i in range(-5, 7)]
    if early <= 0 or min(transition) < early*.018:
        return
    kind = 'hammer_on' if diff > 0 else 'pull_off'
    gesture = _gesture(tracks, kind, max(fret, prev['fret'])+capo, prev['string'], t, t+.045)
    if gesture < 0 or max(transition[5:]) > early*(.95 if gesture else .55):
        return
    if not gesture and max(transition[5:]) > np.mean(transition[:3])*1.5:
        return
    # A single Basic Pitch frame of overlap can force the optimizer onto
    # another string. Only resolve it after the attack and gesture checks.
    moved = prev['string'] != n['string']
    if moved and not gesture and t >= prev['end']:
        return False
    if moved:
        if _keep_contact(n, kind, gesture):
            return False
        n.update(string=prev['string'], fret=fret)
        if t < prev['end']:
            prev.setdefault('detected_end', prev['end'])
            prev['end'] = t
    message = 'Same string, continuous sound and a softer attack.'
    if gesture:
        message += ' Fingertip landed.' if diff > 0 else ' Fingertip lifted.'
    _mark(n, kind, gesture, message)
    return moved


def _harmonic(samples, rate, n, capo, tracks):
    options = [(string, fret) for string, base in enumerate(TUNING, 1)
               for fret, offset in HARMONIC_INTERVALS.items() if base+capo+offset == n['pitch']
               and fret+capo <= MAX_FRET and fret_allowed(n, fret, capo)]
    t = n['start']
    if not options or n['end']-t < .26:
        return
    x = samples[round((t+.035)*rate):round((t+.235)*rate)]
    if not len(x):
        return
    spectrum = abs(np.fft.rfft(x*np.hanning(len(x)), 8192))
    hz = _hz(n['pitch'])
    peak = spectrum.argmax()
    if not spectrum[peak] or abs(peak*rate/8192/hz-1) > .02:
        return
    # A pure, bell-like spectrum is only suggestive. Require a matching
    # touch and release to resolve ambiguous nodes or an open-string unison.
    ratio = max((spectrum[round(peak*k*.98):round(peak*k*1.02)+1].max()
                 for k in (2, 3, 4) if peak*k < len(spectrum)), default=1) / spectrum[peak]
    if ratio > .22:
        return
    for string, fret in options:
        gesture = _gesture(tracks, 'harmonic', fret+capo, string, t, t+.08)
        if gesture < 0 or (not gesture and (len(options) > 1 or ratio > .06 or not n.get('fret'))):
            continue
        if ((string, fret) != (n.get('string'), n.get('fret'))
                and _keep_contact(n, 'harmonic', gesture)):
            continue
        n.update(string=string, fret=fret)
        _mark(n, 'harmonic', gesture, 'Clear ringing tone and a brief touch at the wire.'
              if gesture else 'Very weak upper partials at a natural harmonic pitch.')
        return


def analyze(wav, notes, capo, observations, *, out_of_range=None, bend_candidates=(),
            audio_reference=None):
    """Annotate played notes in place, returning any absorbed bend targets for review."""
    if not notes and not (out_of_range and observations):
        return []
    rate, samples = read(wav)
    samples = samples.astype(float)
    track = _track(samples, rate)
    if audio_reference:
        _analyze(samples, rate, track, audio_reference, capo, [], None, bend_candidates)
    absorbed = _analyze(samples, rate, track, notes, capo, observations, out_of_range, bend_candidates)
    if audio_reference is not None:
        compare_placements(notes, audio_reference)
    for n in notes:
        if n.get('technique_source') == 'audio+video':
            n['vision_used'] = True
        if n.get('vision_used'):
            describe_placement(n)
    return absorbed


def _analyze(samples, rate, track, notes, capo, observations, out_of_range, bend_candidates):
    tracks = _fingers(observations)
    changed = False
    if out_of_range and tracks:
        # Some natural harmonics sound above the ordinary fret limit.
        # Require a visible touch and release for these extra events.
        for n in out_of_range.copy():
            if (n.get('reason') != 'out of range' and not n.get('range_conflict')) or any(
                    x['start'] < n['end'] and x['end'] > n['start'] for x in notes):
                continue
            _harmonic(samples, rate, n, capo, tracks)
            if n.get('technique') == 'harmonic':
                out_of_range.remove(n)
                n.pop('reason')
                n.pop('range_conflict', None)
                n['vision_used'] = True
                notes.append(n)
                changed = True
        notes.sort(key=lambda x: x['start'])
    if not notes:
        return []
    bend_candidates = sorted(bend_candidates, key=lambda x: x['start'])
    absorbed = []
    # Never merge or relabel notes in a chord. Intervals that overlap the
    # note by even one frame could indicate independent ringing strings.
    isolated = [all(other is n or other['end'] <= n['start'] or n['end'] <= other['start']
                    for other in notes) for n in notes]
    i = 0
    while i < len(notes):
        end = i+1
        while (end < len(notes) and isolated[end-1] and isolated[end]
               and notes[end].get('slide_origin') == notes[end-1]['start']):
            end += 1
        if end > i+1 and _slide_run(notes[i:end], capo, tracks):
            isolated[i:end] = [False]*(end-i)
            changed = True
        i = end
    for j in range(1, len(notes)):
        prev, n = notes[j-1:j+1]
        if (isolated[j-1] and isolated[j] and not prev.get('technique') and not n.get('technique')
                and _slide(track, prev, n, capo, tracks)):
            changed = True
            isolated[j-1] = isolated[j] = False
    i = 0
    while i < len(notes):
        n = notes[i]
        if isolated[i] and 'technique' not in n:
            j = i+1
            while (j < len(notes) and isolated[j] and 'technique' not in notes[j]
                   and notes[j]['start']-notes[j-1]['end'] <= .14
                   and notes[j-1]['pitch'] < notes[j]['pitch'] <= n['pitch']+4):
                j += 1
            for end in range(j, i, -1):
                if _bend(track, notes[i:end], capo, tracks):
                    if end > i+1:
                        n['end'] = notes[end-1]['end']
                        absorbed.extend(dict(x, reason='merged bend target') for x in notes[i+1:end])
                        del notes[i+1:end], isolated[i+1:end]
                        changed = True
                    break
            else:
                previous_end = max((p['end'] for p in notes[:i]), default=0)
                start = _bend_start(track, bend_candidates, n, previous_end, capo, tracks)
                if not start:
                    start = _open_target(samples, rate, n, previous_end, capo, tracks)
                    if start:
                        if n.get('physical_bounds'):
                            start['physical_bounds'] = n['physical_bounds']
                        _mark(start, 'bend', True, 'Rising fundamental and sideways fingertip motion.')
                if start:
                    absorbed.append(dict(n, reason='merged bend target'))
                    notes[i] = start
                    changed = True
                else:
                    _harmonic(samples, rate, n, capo, tracks)
                    if n.get('technique') == 'harmonic':
                        changed = True
        i += 1
    # Allow one frame of overlap with the following attack on a different
    # string, but never move a note onto a string another voice will need.
    slide_origins = {id(prev) for prev, dest in zip(notes, notes[1:])
                     if dest.get('technique', '').startswith('slide')}
    for prev, n in zip(notes, notes[1:]):
        if not -.02 <= n['start']-prev['end'] <= .04:
            continue
        if any(x is not prev and x is not n
               and x['start'] < n['end'] - (0 if x['string'] == prev['string'] else .02)
               and x['end'] > prev['start'] for x in notes):
            continue
        if id(n) in slide_origins or any(x.get('technique', '').startswith('slide') for x in (prev, n)):
            continue
        if _legato(samples, rate, prev, n, capo, tracks):
            changed = True
    if changed:
        add_alternatives(notes, capo)
        for n in notes:
            if n.get('technique') == 'harmonic':
                n['candidates'] = [dict(string=n['string'], fret=n['fret'])]
    return absorbed
