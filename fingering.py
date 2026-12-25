"""Standard tuning. All intervals are half-open. String 1 is high E."""
from functools import lru_cache
from itertools import combinations
from typing import NamedTuple

from timing import onset_us, same_attack

TUNING = (64, 59, 55, 50, 45, 40)
# Conservative upper bound for ordinary simultaneous fretted positions.
MAX_CHORD_SPAN = 7
MAX_FRET = 19
# Natural harmonic touch fret -> semitones above the capoed open string.
HARMONIC_INTERVALS = {5: 24, 7: 19, 12: 12}


class Held(NamedTuple):
    end: float
    fret: int
    start: float
    index: int


class Previous(NamedTuple):
    string: int
    fret: int
    end: float
    anchor: float
    strings: int  # Bit mask of strings in the current strum, including released notes.


def choices(pitch, capo):
    return [(s, pitch - p - capo) for s, p in enumerate(TUNING, 1)
            if capo <= pitch - p <= MAX_FRET]


@lru_cache(maxsize=8192)
def playable_shape(frets):
    """Lower bound on fingers for six simultaneously sounding strings.

    None is unused. A barre can cross unused or higher-fretted strings, but
    cannot cross a sounding open string or a lower fret.
    """
    held = [f for f in frets if f]
    if not held:
        return True
    if max(held) - min(held) > MAX_CHORD_SPAN:
        return False
    fingers = 0
    for fret in set(held):
        barring = False
        for f in frets:
            if f == fret:
                if not barring:
                    fingers += 1
                barring = True
            elif f is not None and f < fret:
                barring = False
    return fingers <= 4


def shape_releases(live, slot, fret, anchor, recovered):
    """Return older fingers to lift, or None if this attack is impossible."""
    shape = [x.fret if x else None for x in live]
    shape[slot] = fret
    if playable_shape(tuple(shape)):
        return ()
    if recovered:
        return None
    # Do not damp a member of the current attack. Prefer lifting fewer
    # fingers, then whichever were going to finish first.
    older = sorted((i for i, x in enumerate(live)
                    if i != slot and x and x.fret and x.start < anchor),
                   key=lambda i: live[i].end)
    for count in range(1, len(older) + 1):
        for cut in combinations(older, count):
            if playable_shape(tuple(None if i in cut else f for i, f in enumerate(shape))):
                return cut
    return None


def sustained_run(previous, note, old_fret, fret, capo):
    """A single range at the new attack cannot establish a melodic run."""
    for n in (previous, note):
        lo, hi, weight = n.get('hand_range', (0, 0, 0))
        if weight < .85 or not all(lo <= f + capo <= hi for f in (old_fret, fret)):
            return False
    return True


def contact_weight(note, string, fret, capo):
    return max((w for s, f, w in note.get('contacts', ())
                if s == string and f == fret + capo), default=0.)


def movement(string, fret, previous, active, hint, capo, contacts=(), continuity=1, position=None):
    # Open strings may ring through changes of hand position.
    cost = .05 * fret
    if previous:
        last_string, last_fret = previous
        base = cost
        cost += .2 * abs(string - last_string)
        if fret and last_fret:
            travel = abs(fret - last_fret)
            if hint and all(hint[0] <= f + capo <= hint[1] for f in (last_fret, fret)):
                # Different fingers can move within one stationary hand shape.
                travel *= 1 - .75 * hint[2]
            if position and position.get('shift'):
                travel *= .25
            cost += travel
        elif last_fret or fret:
            cost += 2.0  # A string change via an open note needs no long slide.
        cost = base + continuity * (cost - base)
    if fret:
        for other_fret in active:
            if other_fret:
                span = abs(other_fret - fret)
                cost += .4 * span + 5 * max(0, span - 4)
    # A repeated, string-specific contact is more local than a hand range.
    exact = max((w for s, f, w in contacts
                 if fret and s == string and f == fret + capo), default=0)
    if hint and not exact:
        # Absolute wire numbers. A hand in a high position doesn't rule out
        # open strings. Even a bad prior can never change the sounding pitch.
        low, high, weight = hint
        distance = max(low - fret - capo, fret + capo - high, 0)
        if fret:
            cost += weight * min(5, 1.5 * distance)
            if distance == 0:
                cost -= weight
        elif low >= capo + 2.5 and any(low-.5 <= capo+TUNING[string-1]-base <= high+.5
                                      for base in TUNING[string:]):
            # Keep open drones possible while favoring a visible fretted unison.
            cost += weight * 1.5
    if position and fret and not exact:
        distance = max(0, abs(fret+capo-position['center']) - 2.5)
        cost += min(6, distance) * (.4 if position['held'] else 1.25)
    if exact:
        cost -= 4 * exact
    else:
        cost -= max((w for s, f, w in contacts
                     if fret and f == fret + capo and s is None), default=0)
    return cost


def assign(events, capo=0):
    if type(capo) is not int or not 0 <= capo <= MAX_FRET:
        raise ValueError('Capo must be an integer from 0 to 19.')
    played, dropped = _assign(list(events), capo)
    for n in played + dropped:
        n.pop('_audio_end', None)
        n.pop('_index', None)
        n.pop('hand_range', None)
        n.pop('contacts', None)
    return played, dropped


def _assign(events, capo):
    # Contacts elsewhere in the chord provide no evidence for this pitch.
    def relevant_contacts(n):
        # A clustered tip and direct tracking can describe the same finger.
        # Count that observation once. A cluster alone cannot justify damping.
        contacts = {(s, f): w for s, f, w in n.get('contacts', ())}
        position = n.get('position')
        if position and not position['held']:
            for f, s in position['contacts']:
                contacts.setdefault((s, f), .75 if s else .6)
        options = choices(n['pitch'], capo)
        return [(s, f, w) for (s, f), w in contacts.items()
                if any(pos == f - capo > 0 and s in (None, string) for string, pos in options)]

    events = [dict(n, contacts=relevant_contacts(n)) for n in events]
    baseline, dropped = _solve(events, capo, False)
    if not any(n.get('hand_range') or n.get('contacts') or n.get('position') for n in baseline):
        return baseline, dropped
    # Keep the audio pass's exact events and original durations. A bounded
    # search can lose feasible paths, so fall back if any event is lost.
    retained = [dict(events[n['_index']], _audio_end=n['end']) for n in baseline]
    guided, missing = _solve(retained, capo, True)
    if missing:
        return baseline, dropped
    for n, original in zip(guided, baseline):
        n['vision_changed'] = n['string'] != original['string']
        if n['vision_changed']:
            n['audio_position'] = dict(string=original['string'], fret=original['fret'])
        if n['end'] != original['end']:
            n['audio_end'] = original['end']
        if n['vision_used']:
            exact = any(s == n['string'] and f == capo + n['fret']
                        for s, f, _ in n.get('contacts', ()))
            fret_only = any(s is None and f == capo + n['fret']
                            for s, f, _ in n.get('contacts', ()))
            if exact:
                n['vision_evidence'] = 'Possible string and fret contact'
            elif fret_only:
                n['vision_evidence'] = 'Possible fret contact'
            elif n['contacts']:
                s, f, _ = max(n['contacts'], key=lambda contact: contact[2])
                where = f'string {s}, ' if s else ''
                n['vision_evidence'] = f'Check placement · contact suggests {where}fret {f-capo}'
                n['placement_conflict'] = True
            else:
                n['vision_evidence'] = 'Hand range considered'
    return guided, dropped


def _solve(events, capo, guided):
    # Bounded dynamic programming. Track both release times and active frets
    # so simultaneous fingers are costed together. A speculative second-pass
    # voice can be left for review when it would distort the main voicing.
    # Ordinary detections take priority, then strength, then movement.
    states = {((None,) * 6, None): ((0, 0, 0), None)}
    indexed = [dict(n, _index=i) for i, n in enumerate(events)]
    for note in sorted(indexed, key=lambda n: (n['start'], n['pitch'])):
        options = choices(note['pitch'], capo)
        t = note['start']
        following = {}

        def keep(key, cost, choice):
            if key not in following or cost < following[key][0]:
                following[key] = cost, (path, note, choice)

        for (occupied, prev), ((lost, strength, cost), path) in states.items():
            live = tuple(x if x and x.end > t else None for x in occupied)
            # Strum membership is anchored, while the shape constraint
            # below applies to all sounding strings regardless of attack age.
            together = prev is not None and same_attack(prev.anchor, t)
            anchor = prev.anchor if together else t
            mask = prev.strings if together else 0
            gap = max(0, t - prev.end) if prev else 0
            continuity = 0 if together else max(0, 1 - gap / .75)
            if note.get('recovered'):
                # A weak extra voice is worth a short shift, never a large stretch.
                skip = (lost, strength, cost + 10 + 20 * note['confidence'])
            else:
                skip = (lost + 1, strength + note['confidence'], cost)
            if not guided:
                keep((live, prev), skip, None)
            for string, fret in options:
                slot = string - 1
                ringing = live[slot]
                if ringing and (ringing.start >= anchor or note.get('recovered')):
                    continue
                repeated = mask & (1 << slot)
                first = t if repeated else anchor
                cut = shape_releases(live, slot, fret, first, note.get('recovered'))
                if cut is None:
                    continue
                contact = contact_weight(note, string, fret, capo) if guided else 0.
                penalty = 0.
                if ringing:
                    old = indexed[ringing.index]
                    remaining = ringing.end - t
                    run = (guided and fret and ringing.fret
                           and onset_us(ringing.end) - onset_us(t) <= 300_000
                           and sustained_run(old, note, ringing.fret, fret, capo))
                    # A new contact alone does not locate the previous note.
                    # Preserve its audio sustain unless both attacks support reuse.
                    if guided and old['_audio_end'] - t > .1 and not run:
                        if contact < .8 or contact_weight(old, string, ringing.fret, capo) < .8:
                            continue
                    if ringing.fret != fret and not contact:
                        penalty = (2 if run else 12) * min(1, remaining / .3)
                if guided and any(indexed[live[i].index]['_audio_end'] - t > .1 for i in cut):
                    continue
                updated = list(live)
                for i in cut:
                    penalty += 15 + 12 * min(1, (live[i].end - t) / .3)
                    updated[i] = None
                active = [x.fret for i, x in enumerate(updated) if x and i != slot]
                # A specific contact indicates a hand shift. Do not charge
                # the entire distance from the previous hand position again.
                delta = movement(string, fret, prev[:2] if prev else None, active,
                                 note.get('hand_range') if guided else None, capo,
                                 note.get('contacts', ()) if guided else (),
                                 continuity * (.25 if contact else 1),
                                 position=note.get('position') if guided else None)
                updated[slot] = Held(note['end'], fret, t, note['_index'])
                used = (0 if repeated else mask) | (1 << slot)
                previous = Previous(string, fret, note['end'], first, used)
                keep((tuple(updated), previous), (lost, strength, cost + delta + penalty),
                     (string, fret, cut))
        if not following:
            return [], events
        states = dict(sorted(following.items(), key=lambda x: x[1][0])[:96])

    _, path = min(states.values(), key=lambda x: x[0])
    played, dropped = [], []
    next_onset = {}
    damped = set()
    while path:
        path, note, choice = path
        if choice:
            # Backtracking sees the next attack or required lift first.
            string, fret, cut = choice
            end = min(note['end'], next_onset.get(string, note['end']))
            if end < note['end']:
                note = dict(note, detected_end=note['end'], damped=string in damped)
            damped.discard(string)
            for i in cut:
                next_onset[i+1] = note['start']
                damped.add(i+1)
            next_onset[string] = note['start']
            played.append(dict(note, string=string, fret=fret, end=end,
                               vision_used=guided and bool(note.get('hand_range') or note.get('contacts') or note.get('position'))))
        else:
            if not choices(note['pitch'], capo):
                reason = 'out of range'
            else:
                reason = 'uncertain chord tone' if note.get('recovered') else 'string or stretch conflict'
            dropped.append(dict(note, reason=reason))
    played.reverse()
    add_alternatives(played, capo)
    return played, dropped[::-1]


def add_alternatives(played, capo):
    """Keep only alternatives compatible with the entire chosen voicing."""
    prior = None
    overlaps = [[] for _ in played]
    live = []
    for i, n in enumerate(played):
        live = [j for j in live if played[j]['end'] > n['start']]
        for j in live:
            overlaps[i].append(played[j])
            overlaps[j].append(n)
        live.append(i)

    for n, others in zip(played, overlaps):
        busy = {x['string'] for x in others}
        # Overlaps are ordered by onset. Only a new finger can invalidate
        # a shape, so check each addition without pairing disjoint neighbors.
        shapes = []
        live = []
        for other in others:
            live = [x for x in live if x['end'] > other['start']]
            live.append(other)
            shape = [None] * 6
            for x in live:
                shape[x['string'] - 1] = x['fret']
            shapes.append(tuple(shape))
        active = [x['fret'] for x in others if x['start'] <= n['start']]
        choice = (n['string'], n['fret'])
        hint = n.get('hand_range') if n.get('vision_used') else None
        contacts = n.get('contacts', ()) if n.get('vision_used') else ()
        options = [(s, f) for s, f in choices(n['pitch'], capo)
                   if s not in busy and all(playable_shape(shape[:s-1] + (f,) + shape[s:])
                                            for shape in shapes)]
        position = n.get('position') if n.get('vision_used') else None
        ranked = sorted(options, key=lambda pos: (
            pos != choice, movement(*pos, prior, active, hint, capo, contacts, position=position)))
        n['candidates'] = [dict(string=s, fret=f) for s, f in ranked][:3]
        prior = choice
