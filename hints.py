"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from math import isfinite
from statistics import median

from fingering import STRUM_S


def _range(frame):
    r = frame.get('hand_fret_range')
    if frame.get('mode') != 'manual' or not r or not r.get('absolute'):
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


def apply_hints(notes, path, checksum, duration):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges = [], []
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
                ranges.append(_range(frame))
    except (KeyError, AttributeError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('Expected a TabThat Vision JSONL file.') from exc

    count = 0
    for n in notes:
        t = n['start']
        center = bisect_left(times, t)
        nearest = min(range(max(0, center-1), min(len(times), center+1)),
                      key=lambda i: abs(times[i]-t), default=None)
        if nearest is None or abs(times[nearest] - t) > STRUM_S or not ranges[nearest]:
            continue
        window = ranges[bisect_left(times, t-.075):bisect_left(times, t+.09)]
        valid = [row for row in window if row]
        if len(valid) < 2 or len(valid) * 2 < len(window):
            continue
        if max(r[0] for r in valid) - min(r[0] for r in valid) > 2:
            continue
        n['hand_range'] = tuple(map(median, zip(*valid)))
        count += 1
    label = 'Vision' if identified else 'Vision (legacy file, identity unchecked)'
    return f'{label} provided a hand-position hint at {count} of {len(notes)} onsets.'
