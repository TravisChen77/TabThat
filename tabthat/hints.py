"""Use Jordan's optional calibrated JSONL without importing computer vision."""
import json
from bisect import bisect_left
from collections import Counter
from math import ceil, floor, isfinite, log2
from statistics import median
from typing import NamedTuple

from tabthat.fingering import MAX_CHORD_SPAN
from tabthat.timing import attacks, same_attack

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


class Contact(NamedTuple):
    fret: int
    string: int | None
    fret_score: float
    string_score: float
    reason: str


def _contacts(frame, tips):
    if frame.get('mode') != 'manual' or frame.get('tracking_lost'):
        return {}
    supported = {w['number'] for w in frame.get('wires', [])
                 if w.get('supported') and type(w.get('number')) is int}
    if len(supported) < 2:
        return {}
    strings = {s.get('number') for s in frame.get('strings', []) if s.get('supported')}
    result = {}
    for finger, pred in frame.get('fingers', {}).items():
        f, s, w = pred.get('fret'), pred.get('string'), pred.get('confidence')
        # Older tip traces omitted the contact field. Require an independently
        # consistent coordinate in that case. Explicit unknown always wins.
        legacy = 'contact' not in pred and finger in tips
        fw = pred.get('fret_confidence', w)
        if (not (legacy or pred.get('contact') == 'possible') or pred.get('visible') is not True
                or type(f) is not int or not 1 <= f <= 19
                or (legacy and abs(tips[finger] - f) >= .8)
                or not {f-1, f} & supported
                or type(w) not in (float, int) or not 0 <= w <= 1
                or type(fw) not in (float, int) or not .6 <= fw <= 1):
            continue
        if (type(s) is not int or not 1 <= s <= 6 or w < .6
                or (s not in strings and not (legacy and 'strings' not in frame))):
            s = None
        reason = 'near fret wire' if pred.get('near_wire') else ''
        if not {f-1, f} <= supported:
            reason = 'one bordering wire visible'
            fw, w = fw * .82, w * .82
        result[finger] = Contact(f, s, fw, min(w, fw) if s else 0., reason)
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
    tips = {}
    for name in ('index', 'middle', 'ring', 'pinky'):
        finger = fingers.get(name)
        if not isinstance(finger, dict) or finger.get('visible') is not True:
            continue
        if finger.get('range_supported') is False:
            # The worker saw motion, an unanchored interval or a boundary.
            # Reconstructing a fret from UV would bypass that decision.
            continue
        uv = finger.get('uv')
        if not (isinstance(uv, list) and len(uv) == 2 and
                all(type(x) in (int, float) and 0 <= x <= 1 for x in uv)):
            continue
        fret = first - 12*log2(1-uv[0]*(1-2**((first-last)/12)))
        measured = finger.get('fret_position')
        if type(measured) in (float, int) and first <= measured <= last:
            fret = measured
        if not min(supported)-1 <= fret <= min(19, max(supported)+1):
            continue
        measured_fret = finger.get('physical_fret')
        if type(measured_fret) is int and first < measured_fret <= last:
            tips[name] = measured_fret
        else:
            tips[name] = round(fret+.45, 2)
    return tips


def nearest_frame(times, t):
    center = bisect_left(times, t)
    return min(range(max(0, center-1), min(len(times), center+1)),
               key=lambda i: abs(times[i]-t), default=None)


def tip_position(times, samples, t, period=1/30, *, bounds=(-float('inf'), float('inf')),
                 infer_bounds=True):
    """Require a stable cluster. Bridge a brief loss only between agreeing sides."""
    rows = [(times[i], samples[i][0]) for i in range(bisect_left(times, max(bounds[0], t-.16)),
            bisect_left(times, min(bounds[1], t+.18))) if samples[i] and samples[i][0]]
    near = [r for r in rows if t-max(.06, 1.1*period) <= r[0] <= t+max(.105, 1.5*period)]
    closest = nearest_frame(times, t)
    held = (len(near) < 3 or closest is None or not samples[closest] or not samples[closest][0]
            or abs(times[closest]-t) > MAX_NEAREST)
    if held:
        if sum(r[0] < t for r in rows) < 2 or sum(r[0] > t for r in rows) < 2:
            return
        near = rows
    centers = [median(tips.values()) for _, tips in near if len(tips) >= 2]
    if len(centers) < 3:
        return
    center = median(centers)
    if held and max(centers)-min(centers) > 1.5:
        return
    stable = [row for row in near if abs(median(row[1].values())-center) <= 1]
    if len(stable) < 3 or len(stable)*2 <= len(near):
        return
    if not held and not any(moment == times[closest] for moment, _ in stable):
        return
    # Contacts come exclusively from the per-finger onset check below.
    position = dict(center=round(center, 2), held=held, contacts=[])
    if not held and infer_bounds:
        # Match the physical fret numbers in Show tracking. A single tip
        # cannot define the reach of a hand, nor can a gap or a passing tip.
        at_attack = samples[closest][0]
        persistent = []
        for finger, estimate in at_attack.items():
            fret = floor(estimate + .5)
            count = sum(finger in tips and floor(tips[finger] + .5) == fret
                        for _, tips in stable)
            if 1 <= fret <= 19 and count >= 3 and 2 * count > len(near):
                persistent.append(fret)
        if len(set(persistent)) >= 2 and max(persistent) - min(persistent) <= MAX_CHORD_SPAN:
            position['bounds'] = (min(persistent), max(persistent))
    return position


def onset_range(times, ranges, direct_spans, index, start, end, gap_limit):
    """Validate a measured hand span independently of pressed-string contacts."""
    current = ranges[index]
    if not current:
        return None
    if index in direct_spans:
        # Confirm both ends against a neighboring frame. Small changes in a
        # visible edge must not replace the actual span with a median shape.
        for i in (index-1, index+1):
            if not start <= i < end or abs(times[i]-times[index]) > gap_limit:
                continue
            other = ranges[i]
            if not other or i not in direct_spans:
                continue
            if current[0] < current[1] and other[0] == other[1]:
                continue
            if max(abs(current[j]-other[j]) for j in (0, 1)) <= 1:
                return current
        return None

    # Older traces estimated the palm. Require a contiguous, stable run.
    left = right = index
    while left > start and times[left] - times[left-1] <= gap_limit and ranges[left-1]:
        left -= 1
    while right+1 < end and times[right+1] - times[right] <= gap_limit and ranges[right+1]:
        right += 1
    valid = ranges[left:right+1]
    if len(valid) < 2 or 2*len(valid) < end-start:
        return None
    lows, highs, weights = zip(*valid)
    if max(lows)-min(lows) > 2 or max(highs)-min(highs) > 2:
        return None
    if current[2] < .55 and (len(valid) < 4 or max(lows)-min(lows) > 1 or not left < index < right):
        return None
    weight = min(median(weights), current[2], .65 if len(valid) == 2 else 1.)
    return median(lows), median(highs), weight


def onset_contacts(times, samples, t, nearest, start, end, gap_limit):
    """Require repeated evidence for the same finger and fret, voting on string separately."""
    if not start <= nearest < end or not samples[nearest]:
        return []
    tips, at_attack = samples[nearest]
    confirmed = []
    for finger in at_attack.keys() | tips.keys():
        center = at_attack.get(finger)
        # A moving tip may still be visible at the right fret before it
        # settles. Only the immediately following frame may start this run.
        if center is None:
            after = nearest + 1
            if (after >= end or not samples[after] or times[after] - t > MAX_NEAREST
                    or times[after] - times[nearest] > gap_limit):
                continue
            landing = samples[after][1].get(finger)
            if not landing or abs(tips[finger] - landing.fret) > .5:
                continue
            fret = landing.fret
        else:
            fret = center.fret
        run = [center] if center else []
        for step, stop in ((-1, start-1), (1, end)):
            for i in range(nearest+step, stop, step):
                if not samples[i] or abs(times[i]-times[i-step]) > gap_limit:
                    break
                observation = samples[i][1].get(finger)
                if not observation or observation.fret != fret:
                    break
                run.append(observation)
        available = end - start - int(center is None)
        if len(run) < 2 or 2 * len(run) < available:
            continue
        reasons = sorted({c.reason for c in run if c.reason})
        cap = 1.
        if len(run) == 2:
            cap = .65
            reasons.append('two frames')
        if not center:
            cap = min(cap, .70)
            reasons.append('settled after attack')
        if len(run) < 3 and all(c.reason for c in run):
            continue
        fw = min(cap, median(c.fret_score for c in run))
        votes = Counter(c.string for c in run if c.string)
        string = None
        sw = 0.
        if votes:
            s, count = votes.most_common(1)[0]
            if count * 2 > len(run) and (not center or center.string in (None, s)):
                string = s
                sw = min(fw, median(c.string_score for c in run if c.string == s))
                if count < len(run):
                    sw = min(sw, .65)
        if not string:
            reasons.append('string uncertain')
        confirmed.append(dict(finger=finger, fret=fret, string=string, frames=len(run),
                              fret_score=round(fw, 4), string_score=round(sw, 4),
                              reasons=reasons))
    return sorted(confirmed, key=lambda c: c['finger'])


def attack_windows(notes):
    """Adjacent strums split the available frames halfway between their attacks."""
    groups = attacks(notes)
    lower = -float('inf')
    for i, group in enumerate(groups):
        upper = ((group[-1]['start'] + groups[i+1][0]['start']) / 2
                 if i+1 < len(groups) else float('inf'))
        for n in group:
            yield n, (lower, upper)
        lower = upper


def tracking_frame(frame, hand):
    """Compact normalized coordinates for playback, independent of tab choices."""
    size = frame.get('frame_size')
    if (frame.get('tracking_lost') or frame.get('mode') != 'manual'
            or not isinstance(size, list) or len(size) != 2
            or any(type(n) is not int or not 0 < n <= 65536 for n in size)):
        return None

    def point(xy):
        if (isinstance(xy, list) and len(xy) == 2
                and all(type(n) in (int, float) and -limit <= n <= 2*limit
                        for n, limit in zip(xy, size))):
            return [round(n/limit, 5) for n, limit in zip(xy, size)]

    tips = {}
    for name in ('index', 'middle', 'ring', 'pinky'):
        pred = frame.get('fingers', {}).get(name, {})
        xy = point(pred.get('xy'))
        if pred.get('visible') and xy:
            fret = pred.get('physical_fret')
            if type(fret) is not int or not 1 <= fret <= 19:
                fret = None
            tips[name] = [*xy, fret, bool(pred.get('range_supported'))]
    if not tips:
        return None
    result = dict(tips=tips)
    if hand:
        low, high, confidence = hand
        low, high = ceil(low), floor(high)
        lines = {w.get('number'): w.get('line') for w in frame['wires']
                 if type(w.get('number')) is int}
        a, b = lines.get(low-1), lines.get(high)
        if low <= high and all(isinstance(line, list) and len(line) == 2 for line in (a, b)):
            band = [point(p) for p in (a[0], b[0], b[1], a[1])]
            if all(band):
                result.update(band=band, span=[low, high], confidence=confidence)
    return result


def apply_hints(notes, path, checksum, duration, offset=0., *, observations=None, trace=None,
                tracking=None):
    if path is None:
        return 'Audio only. No vision file supplied.'
    times, ranges = [], []
    direct_spans, partial_spans, lost = set(), set(), set()
    legacy_palm = False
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
                span = frame.get('hand_fret_range') or {}
                direct = span.get('method') == 'fingertips'
                if frame.get('tracking_lost') or frame.get('mode') != 'manual':
                    lost.add(len(times)-1)
                if direct:
                    direct_spans.add(len(times)-1)
                    # During motion several tips may still project onto the
                    # board, yet only one fret is stable. It can't bound reach.
                    tips = [f for f in frame.get('fingers', {}).values()
                            if f.get('physical_fret') is not None]
                    if tips and all('range_supported' in f for f in tips):
                        supported = {f['physical_fret'] for f in tips if f['range_supported']}
                        if len(supported) < 2:
                            partial_spans.add(len(times)-1)
                elif 'method' not in span and ('center' in span or
                        ('landmarks' in frame and 'frame_size' not in frame)):
                    # The old tracker projected a palm center onto a fixed
                    # width. Its UV tips also lack physical support flags,
                    # including frames where the palm briefly disappears.
                    legacy_palm = True
                hand = _range(frame, allow_marginal=True)
                ranges.append(hand)
                if tracking is not None and 'frame_size' in frame:
                    # Include empty frames so a lost hand clears immediately.
                    tracking.append([round(t, 4), tracking_frame(frame, hand)])
                tips = fingertip_frame(frame) or {}
                contacts = _contacts(frame, tips)
                samples.append((tips, contacts) if tips or contacts else None)
                if observations is not None and hand and (direct or hand[2] >= .55):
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
        trace.extend([round(t, 4), sample[0]] for t, sample in zip(times, samples)
                     if sample and sample[0])
    # Allow one dropped frame, with a small margin for timestamp jitter.
    gap_limit = min(MAX_FRAME_GAP, period * 2.1)
    # Always allow a neighboring frame on either side at low frame rates.
    before, after = max(.075, period * 1.05), max(.090, period * 1.05)
    count = distant = unsupported = unstable = 0
    for n, bounds in attack_windows(notes):
        t = n['start']
        nearest = nearest_frame(times, t)
        # The new worker measures the entire tip span directly. Deriving a
        # second limit from just the clear fingers can drop a hidden endpoint.
        at_frame = nearest
        # The overlay shows the last presented frame. A closer, upcoming
        # frame may already show the next hand position.
        if (nearest and times[nearest] > t+.0001
                and (nearest in direct_spans or nearest-1 in direct_spans)
                and t-times[nearest-1] <= MAX_NEAREST):
            at_frame = nearest-1
        direct = at_frame in direct_spans or nearest in direct_spans
        position = tip_position(times, samples, t, period, bounds=bounds,
                                infer_bounds=not (direct or legacy_palm))
        if position:
            n['position'] = position
            count += 1
        if nearest is None or abs(times[nearest] - t) > MAX_NEAREST:
            distant += int(not position)
            continue
        if not ranges[at_frame] and not ranges[nearest] and not samples[nearest]:
            unsupported += int(not position)
            continue
        start, end = bisect_left(times, t-before), bisect_left(times, t+after)
        hand = onset_range(times, ranges, direct_spans, at_frame, start, end, gap_limit)
        inferred = at_frame in partial_spans or (legacy_palm and at_frame not in direct_spans)
        if (not hand and not ranges[at_frame] and at_frame not in lost
                and nearest != at_frame and nearest in direct_spans
                and times[nearest] < bounds[1]):
            # The pick can lead the first visible landing by a fraction of
            # a frame. A repeated landing may guide, never constrain, it.
            hand = onset_range(times, ranges, direct_spans, nearest, nearest,
                               min(end, bisect_left(times, bounds[1])), gap_limit)
            inferred = True
        if hand:
            n['hand_range'] = hand
            # A repeated span can show a shift even when fingertip identities
            # are unstable. Its midpoint must not produce a contact.
            if direct and not position and hand[0] < hand[1]:
                position = dict(center=(hand[0]+hand[1])/2, held=False, contacts=[])
                n['position'] = position
                count += 1
            if inferred:
                n['inferred_range'] = True
        stable = onset_contacts(times, samples, t, nearest, max(start, bisect_left(times, bounds[0])),
                                min(end, bisect_left(times, bounds[1])), gap_limit)
        n['contact_details'] = stable
        if samples[nearest] and not stable:
            n['contact_status'] = ('Contact lacked repeated support' if samples[nearest][1]
                                   else 'Visible fingertip without a stable contact')
        if stable:
            n['contacts'] = [(c['string'], c['fret'], c['string_score'] or c['fret_score'])
                             for c in stable]
            if position and not position['held']:
                position['contacts'] = [(c['fret'], c['string']) for c in stable]
        if not position:
            if stable or hand:
                count += 1
            else:
                unstable += 1
    previous = None
    for n in sorted(notes, key=lambda n: n['start']):
        position = n.get('position')
        if position:
            c = position['center']
            t = n['start']
            if not position['held']:
                if (previous and not same_attack(t, previous[0]) and t-previous[0] < 1.4
                        and abs(c-previous[1]) >= 2.5):
                    position['shift'] = 'up' if c > previous[1] else 'down'
                previous = (t, c)
            hand = n.get('hand_range')
            if not hand:
                # Visible hovering fingers provide a weak position cue only.
                weight = .65 if position['held'] else (.95 if n.get('contacts') else .70)
                n['hand_range'] = (max(0, c-1.65), min(19, c+1.65),
                                   weight)
                n['inferred_range'] = True
    summary = f'Vision found evidence near {count} of {len(notes)} candidate notes.'
    if count < len(notes):
        summary += (f' {distant} lacked a nearby frame, {unsupported} lacked visible support, '
                    f'{unstable} lacked consistent frames.')
    return summary
