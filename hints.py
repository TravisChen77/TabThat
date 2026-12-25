"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from math import isfinite
from statistics import median

# Independent of musical strumming speed. A long hole must not count as
# continuous support even if the reported frame rate is very low.
MAX_FRAME_GAP = .125
MAX_NEAREST = .055


def _range(frame):
    r = frame.get('hand_fret_range')
    if frame.get('mode') != 'manual' or frame.get('tracking_lost') or not r or not r.get('absolute'):
        return None
    values = r.get('low'), r.get('high'), r.get('confidence')
    if not all(type(v) in (int, float) and isfinite(v) for v in values):
        return None
    low, high, weight = values
    if not (0 <= low <= high <= 19 and .55 <= weight <= 1):
        return None
    # Do not extrapolate a cropped neck from a single wire. A hidden
    # fingertip is OK if the hand range lies between supported wire anchors.
    wires = [w['number'] for w in frame.get('wires', [])
             if w.get('supported') and type(w.get('number')) is int]
    if len(set(wires)) < 2 or not min(wires) <= (low + high)/2 <= max(wires):
        return None
    return values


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


def apply_hints(notes, path, checksum, duration, offset=0.):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges, contacts = [], [], []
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
                ranges.append(_range(frame))
                contacts.append(_contacts(frame))
    except (KeyError, AttributeError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('Expected a TabThat Vision JSONL file.') from exc

    if not identified:
        raise ValueError('Missing recording checksum. Regenerate vision analysis for this clip.')
    steps = [b-a for a, b in zip(times, times[1:]) if 0 < b-a <= MAX_FRAME_GAP]
    period = median(steps) if steps else 1/30
    # Allow one dropped frame, with a small margin for timestamp jitter.
    gap_limit = min(MAX_FRAME_GAP, period * 2.1)
    # Always allow a neighboring frame on either side at low frame rates.
    before, after = max(.075, period * 1.05), max(.090, period * 1.05)
    count = distant = unsupported = unstable = 0
    for n in notes:
        t = n['start']
        center = bisect_left(times, t)
        nearest = min(range(max(0, center-1), min(len(times), center+1)),
                      key=lambda i: abs(times[i]-t), default=None)
        if nearest is None or abs(times[nearest] - t) > MAX_NEAREST:
            distant += 1
            continue
        if not ranges[nearest] and not contacts[nearest]:
            unsupported += 1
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

        valid = [ranges[i] for i in run(lambda i: ranges[i])]
        use_range = bool(valid) and all(max(edge) - min(edge) <= 2
                                        for edge in list(zip(*valid))[:2])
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
        if stable or use_range:
            count += 1
        else:
            unstable += 1
    summary = f'Vision supplied hints for {count} of {len(notes)} candidate notes.'
    if count < len(notes):
        summary += (f' {distant} lacked a nearby frame, {unsupported} lacked visible support, '
                    f'{unstable} lacked consistent frames.')
    return summary
