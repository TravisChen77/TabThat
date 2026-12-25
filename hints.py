"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from math import isfinite, log2
from statistics import median

from fingering import STRUM_S


def _range(frame, *, allow_marginal=False):
    r = frame.get('hand_fret_range')
    if frame.get('mode') != 'manual' or not r or not r.get('absolute'):
        return None
    values = r.get('low'), r.get('high'), r.get('confidence')
    if not all(type(v) in (int, float) and isfinite(v) for v in values):
        return None
    low, high, weight = values
    if not (0 <= low <= high <= 19 and .5 <= weight <= 1):
        return None
    # Do not extrapolate a cropped neck from a single wire. A hidden
    # fingertip is OK if the hand range lies between supported wire anchors.
    wires = [w['number'] for w in frame.get('wires', [])
             if w.get('supported') and type(w.get('number')) is int]
    if len(set(wires)) < 2 or not min(wires) <= (low + high)/2 <= max(wires):
        return None
    if weight < .55 and (not allow_marginal or len(set(wires)) < 4):
        return None
    return values


def fingertip_frame(frame):
    """Convert visible tips to physical fret space independently of palm confidence."""
    wires = frame.get('wires') or []
    fingers = frame.get('fingers')
    if frame.get('mode') != 'manual' or not isinstance(fingers, dict):
        return None
    supported = [w['number'] for w in wires if w.get('supported') and type(w.get('number')) is int]
    if len(set(supported)) < 4:
        return None
    first, last = wires[0].get('number'), wires[-1].get('number')
    if not (type(first) is int and type(last) is int and 0 <= first < last <= 36):
        return None
    tips, contacts = {}, []
    for name in ('index', 'middle', 'ring', 'pinky'):
        finger = fingers.get(name)
        if not isinstance(finger, dict) or finger.get('visible') is not True:
            continue
        uv = finger.get('uv')
        if not (isinstance(uv, list) and len(uv) == 2 and
                all(type(x) in (int, float) and 0 <= x <= 1 for x in uv)):
            continue
        fret = first - 12*log2(1-uv[0]*(1-2**((first-last)/12)))
        if not min(supported)-1 <= fret <= min(19, max(supported)+1):
            continue
        tips[name] = round(fret+.45, 2)
        f, string = finger.get('fret'), finger.get('string')
        confidence = finger.get('confidence')
        if (type(f) is int and 1 <= f <= 19 and abs(f-tips[name]) < .8
                and type(confidence) in (int, float) and .5 <= confidence <= 1):
            contacts.append((name, f, string if type(string) is int and 1 <= string <= 6 else None))
    return (tips, contacts) if tips else None


def tip_position(times, samples, t):
    """Require a stable cluster. Bridge a brief loss only between agreeing sides."""
    rows = [(times[i], *samples[i]) for i in range(bisect_left(times, t-.16),
            bisect_left(times, t+.18)) if samples[i]]
    near = [r for r in rows if t-.06 <= r[0] <= t+.105]
    held = len(near) < 3
    if held:
        if sum(r[0] < t for r in rows) < 2 or sum(r[0] > t for r in rows) < 2:
            return
        near = rows
    centers = [median(tips.values()) for _, tips, _ in near if len(tips) >= 2]
    if len(centers) < 3:
        return
    center = median(centers)
    if held and max(centers)-min(centers) > 1.5:
        return
    stable = [row for row in near if abs(median(row[1].values())-center) <= 1]
    if len(stable) < 3 or len(stable)*2 <= len(near):
        return
    # Physical contacts need repeated observations of the same finger.
    contacts = [] if held else [c for _, _, cs in stable for c in cs]
    confirmed = sorted({(f, s) for name, f, s in contacts if contacts.count((name,f,s)) >= 2},
                       key=lambda c: (c[0], c[1] or 0))
    return dict(center=round(center, 2), held=held, contacts=confirmed)


def apply_hints(notes, path, checksum, duration, *, observations=None, trace=None):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges, frames, samples = [], [], [], []
    identified = False
    try:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                frame = json.loads(line)
                if frame.get('source_checksum'):
                    if frame['source_checksum'] != checksum:
                        raise ValueError('Vision file belongs to a different recording.')
                    identified = True
                t = float(frame['time_s'])
                if not -.05 <= t <= duration + .5 or (times and t <= times[-1]):
                    raise ValueError('Invalid or mismatched vision timestamps.')
                times.append(t)
                hand = _range(frame, allow_marginal=True)
                ranges.append(hand)
                samples.append(fingertip_frame(frame))
                if observations is not None and hand and hand[2] >= .55:
                    # The gesture classifier uses rectified fingertip tracks.
                    # Keep timestamps so that it can reject gaps in tracking.
                    frames.append({k: frame[k] for k in (
                        'mode', 'time_s', 'hand_fret_range', 'wires', 'strings', 'fingers'
                    ) if k in frame})
    except (KeyError, AttributeError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('Expected a TabThat Vision JSONL file.') from exc

    # Never pass partial or mismatched files into gesture recognition.
    if observations is not None and identified:
        observations.extend(frames)
    if trace is not None and identified:
        trace.extend([round(t, 4), sample[0]] for t, sample in zip(times, samples) if sample)
    count = 0
    for n in notes:
        t = n['start']
        center = bisect_left(times, t)
        nearest = min(range(max(0, center-1), min(len(times), center+1)),
                      key=lambda i: abs(times[i]-t), default=None)
        if nearest is None or abs(times[nearest] - t) > STRUM_S or not ranges[nearest]:
            continue
        # Only the uninterrupted run around the onset can support a hint.
        # Missing frames must not join two unrelated hand positions.
        left = right = nearest
        while (left > 0 and times[left-1] >= t-.075 and ranges[left-1]
               and times[left] - times[left-1] <= STRUM_S):
            left -= 1
        while (right+1 < len(times) and times[right+1] <= t+.09 and ranges[right+1]
               and times[right+1] - times[right] <= STRUM_S):
            right += 1
        valid = ranges[left:right+1]
        window_size = bisect_left(times, t+.09) - bisect_left(times, t-.075)
        if len(valid) < 2 or 2 * len(valid) < window_size:
            continue
        spread = max(r[0] for r in valid) - min(r[0] for r in valid)
        # A partially visible hand can provide a weak position preference
        # only with several stable, well-anchored frames across the attack.
        if ranges[nearest][2] < .55 and (len(valid) < 4 or spread > 1 or not left < nearest < right):
            continue
        if spread > 2:
            continue
        low, high, weight = map(median, zip(*valid))
        n['hand_range'] = (low, high, weight if len(valid) >= 3 else min(weight, .65))
        count += 1
    if identified:
        previous = None
        for n in sorted(notes, key=lambda x: x['start']):
            t = n['start']
            position = tip_position(times, samples, t)
            if not position:
                continue
            c = position['center']
            if 'hand_range' not in n:
                count += 1
            # Hovering fingers can be several frets above the index. Keep
            # an anchored palm estimate when it agrees with the cluster.
            hand = n.get('hand_range')
            if not hand or (not position['held'] and not hand[0]-1 <= c <= hand[1]+1):
                n['hand_range'] = (max(0, c-1.65), min(19, c+1.65),
                                   .65 if position['held'] else .95)
            n['position'] = position
            if not position['held']:
                if previous and .055 < t-previous[0] < 1.4 and abs(c-previous[1]) >= 2.5:
                    position['shift'] = 'up' if c > previous[1] else 'down'
                previous = (t, c)
    label = 'Vision' if identified else 'Vision (legacy file, identity unchecked)'
    return f'{label} provided a hand-position hint at {count} of {len(notes)} onsets.'
