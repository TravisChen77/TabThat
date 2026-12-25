"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from math import isfinite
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


def apply_hints(notes, path, checksum, duration, *, observations=None):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges, frames = [], [], []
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
    label = 'Vision' if identified else 'Vision (legacy file, identity unchecked)'
    return f'{label} provided a hand-position hint at {count} of {len(notes)} onsets.'
