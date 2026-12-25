"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from math import isfinite, log2
from statistics import median

from timing import same_attack

# Independent of musical strumming speed. A long hole must not count as
# continuous support even if the reported frame rate is very low.
MAX_FRAME_GAP = .125
MAX_NEAREST = .055


def frame_period(times):
    steps = [b-a for a, b in zip(times, times[1:]) if 0 < b-a <= MAX_FRAME_GAP]
    return median(steps) if steps else 1/30


def _range(frame, *, allow_marginal=False):
    r = frame.get('hand_fret_range')
    if frame.get('mode') != 'manual' or frame.get('tracking_lost') or not r or not r.get('absolute'):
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


class MissingChecksum(ValueError):
    """Unidentified tracking must never affect placement or technique."""


def _contacts(frame):
    if frame.get('mode') != 'manual' or frame.get('tracking_lost'):
        return {}
    supported = {w['number'] for w in frame.get('wires', []) if w.get('supported')}
    strings = {s.get('number') for s in frame.get('strings', []) if s.get('supported')}
    result = {}
    for finger, pred in frame.get('fingers', {}).items():
        f, s, w = pred.get('fret'), pred.get('string'), pred.get('confidence')
        if (pred.get('contact') != 'possible' or not pred.get('visible')
                or type(f) is not int or not 1 <= f <= 19
                or not {f-1, f} <= supported
                or type(w) not in (float, int) or not .6 <= w <= 1):
            continue
        if type(s) is not int or s not in strings or not 1 <= s <= 6:
            s = None
        result[finger, s, f] = w
    return result


def fingertip_frame(frame):
    """Convert visible tips to physical fret space independently of palm confidence."""
    wires = frame.get('wires') or []
    fingers = frame.get('fingers')
    if frame.get('mode') != 'manual' or frame.get('tracking_lost') or not isinstance(fingers, dict):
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
        if (finger.get('contact', 'possible') == 'possible' and type(f) is int
                and 1 <= f <= 19 and f-1 in supported and f in supported
                and abs(f-tips[name]) < .8 and type(confidence) in (int, float)
                and .6 <= confidence <= 1):
            if type(string) is not int or not 1 <= string <= 6 or (
                    'strings' in frame and not any(r.get('number') == string and r.get('supported')
                                                   for r in frame['strings'])):
                string = None
            contacts.append((name, f, string))
    return (tips, contacts) if tips else None


def nearest_frame(times, t):
    center = bisect_left(times, t)
    return min(range(max(0, center-1), min(len(times), center+1)),
               key=lambda i: abs(times[i]-t), default=None)


def tip_position(times, samples, t, period=1/30):
    """Require a stable cluster. Bridge a brief loss only between agreeing sides."""
    rows = [(times[i], *samples[i]) for i in range(bisect_left(times, t-.16),
            bisect_left(times, t+.18)) if samples[i]]
    near = [r for r in rows if t-max(.06, 1.1*period) <= r[0] <= t+max(.105, 1.5*period)]
    closest = nearest_frame(times, t)
    held = (len(near) < 3 or closest is None or not samples[closest]
            or abs(times[closest]-t) > MAX_NEAREST)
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
    # The same finger must be visible at the attack and an adjacent frame.
    contacts = []
    if not held and any(row[0] == times[closest] for row in stable):
        neighbors = {times[i] for i in (closest-1, closest+1)
                     if 0 <= i < len(times) and abs(times[i]-times[closest]) <= min(MAX_FRAME_GAP, 2.1*period)}
        adjacent = {c for moment, _, cs in stable if moment in neighbors for c in cs}
        contacts = [c for c in samples[closest][1] if c in adjacent]
    confirmed = sorted({(f, s) for _, f, s in contacts},
                       key=lambda c: (c[0], c[1] or 0))
    return dict(center=round(center, 2), held=held, contacts=confirmed)


def apply_hints(notes, path, checksum, duration, offset=0., *, observations=None, trace=None):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges, contacts = [], [], []
    frames, samples = [], []
    identified = False
    try:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                frame = json.loads(line)
                if frame.get('source_checksum'):
                    if frame['source_checksum'] != checksum:
                        raise ValueError('Vision file belongs to a different recording.')
                    identified = True
                t = float(frame['time_s']) + offset
                if not -.05 <= t <= duration + .5 or (times and t <= times[-1]):
                    raise ValueError('Invalid or mismatched vision timestamps.')
                times.append(t)
                hand = _range(frame, allow_marginal=True)
                ranges.append(hand)
                contacts.append(_contacts(frame))
                samples.append(fingertip_frame(frame))
                if observations is not None and hand and hand[2] >= .55:
                    # Gestures, position overlays and audio share a container clock.
                    frames.append({k: frame[k] for k in (
                        'mode', 'hand_fret_range', 'wires', 'strings', 'fingers'
                    ) if k in frame} | dict(time_s=t))
    except (KeyError, AttributeError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('Expected a TabThat Vision JSONL file.') from exc

    if not identified:
        raise MissingChecksum('Missing recording checksum. Regenerate vision analysis for this clip.')
    period = frame_period(times)
    if observations is not None:
        for frame in frames:
            frame['frame_period'] = period
        observations.extend(frames)
    if trace is not None:
        trace.extend([round(t, 4), sample[0]] for t, sample in zip(times, samples) if sample)
    # Allow one dropped frame, with a small margin for timestamp jitter.
    gap_limit = min(MAX_FRAME_GAP, period * 2.1)
    # Always allow a neighboring frame on either side at low frame rates.
    before, after = max(.075, period * 1.05), max(.090, period * 1.05)
    count = distant = unsupported = unstable = 0
    previous = None
    for n in sorted(notes, key=lambda x: x['start']):
        t = n['start']
        position = tip_position(times, samples, t, period)
        if position:
            c = position['center']
            n['position'] = position
            if not position['held']:
                if (previous and not same_attack(t, previous[0]) and t-previous[0] < 1.4
                        and abs(c-previous[1]) >= 2.5):
                    position['shift'] = 'up' if c > previous[1] else 'down'
                previous = (t, c)
            count += 1
        nearest = nearest_frame(times, t)
        if nearest is None or abs(times[nearest] - t) > MAX_NEAREST:
            distant += int(not position)
            continue
        if not ranges[nearest] and not contacts[nearest]:
            unsupported += int(not position)
            continue
        start, end = bisect_left(times, t-before), bisect_left(times, t+after)
        # Range and fingertip evidence can fail independently. Each must
        # have uninterrupted support at the onset, including the nearest frame.
        def run(supported):
            if not supported(nearest):
                return []
            left = right = nearest
            while left > start and times[left] - times[left-1] <= gap_limit and supported(left-1):
                left -= 1
            while right+1 < end and times[right+1] - times[right] <= gap_limit and supported(right+1):
                right += 1
            size = right - left + 1
            return range(left, right+1) if size >= 2 and 2 * size >= end-start else []

        indices = run(lambda i: ranges[i])
        valid = [ranges[i] for i in indices]
        use_range = bool(valid) and all(max(edge) - min(edge) <= 2
                                        for edge in list(zip(*valid))[:2])
        if use_range and ranges[nearest][2] < .55:
            spread = max(x[0] for x in valid) - min(x[0] for x in valid)
            use_range = len(valid) >= 4 and spread <= 1 and indices[0] < nearest < indices[-1]
        if use_range:
            low, high, weight = map(median, zip(*valid))
            n['hand_range'] = (low, high, min(weight, .65) if len(valid) == 2 else weight)
        stable = []
        for key in contacts[nearest]:
            weights = [contacts[i][key] for i in run(lambda i: key in contacts[i])]
            if weights:
                _, string, fret = key
                weight = median(weights)
                stable.append((string, fret, min(weight, .65) if len(weights) == 2 else weight))
        if stable:
            n['contacts'] = stable
        if not position:
            if stable or use_range:
                count += 1
            else:
                unstable += 1
    # Keep a supported palm range if it agrees with the visible fingertips.
    for n in notes:
        position = n.get('position')
        if position:
            c = position['center']
            hand = n.get('hand_range')
            if not hand or (not position['held'] and not hand[0]-1 <= c <= hand[1]+1):
                n['hand_range'] = (max(0, c-1.65), min(19, c+1.65),
                                   .65 if position['held'] else .95)
    summary = f'Vision supplied hints for {count} of {len(notes)} candidate notes.'
    if count < len(notes):
        summary += (f' {distant} lacked a nearby frame, {unsupported} lacked visible support, '
                    f'{unstable} lacked consistent frames.')
    return summary
