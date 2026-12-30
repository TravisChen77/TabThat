"""Standard tuning. All intervals are half-open. String 1 is high E."""
from collections import defaultdict, deque
from functools import lru_cache
from itertools import combinations
from math import ceil, floor
from typing import NamedTuple

from tabthat.timing import attacks, same_attack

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


def physical_bounds(note):
    """A measured span limits placement. Its score only ranks legal options."""
    hand = note.get('hand_range')
    measured = None
    if hand and not note.get('inferred_range') and hand[0] < hand[1]:
        low, high = ceil(hand[0]), floor(hand[1])
        if 0 <= low <= high <= MAX_FRET:
            measured = (low, high)
    position = note.get('position') or {}
    tips = position.get('bounds')
    if tips and not position.get('held'):
        if measured and measured[0] <= tips[0] <= tips[1] <= measured[1]:
            return tips
        if not measured:
            # A stable span can be measured without identifying a pressed string.
            return tips
    return measured


def constrain_strums(events):
    """Share a measured position within one strum, never across attacks."""
    for group in attacks(events):
        measured = []
        for note in group:
            bounds = physical_bounds(note)
            if bounds:
                note['physical_bounds'] = bounds
                measured.append(note)
        if not measured:
            continue
        # Every assigned fret must satisfy its own observation. Small changes
        # in the visible span during a strum leave a common playable interval.
        low = max(n['physical_bounds'][0] for n in measured)
        high = min(n['physical_bounds'][1] for n in measured)
        for note in group:
            if low <= high:
                note['physical_bounds'] = (low, high)
            elif not note.get('physical_bounds'):
                # Disjoint observations can accompany a quick position shift.
                nearest = min(measured, key=lambda n: abs(n['start'] - note['start']))
                note['physical_bounds'] = nearest['physical_bounds']


def fret_allowed(note, fret, capo):
    bounds = note.get('physical_bounds')
    # An open string is stopped by the nut or capo, not the fretting hand.
    return not bounds or fret == 0 or bounds[0] <= fret + capo <= bounds[1]


def allowed_choices(note, capo):
    return [(s, f) for s, f in choices(note['pitch'], capo) if fret_allowed(note, f, capo)]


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


def run_support(previous, note, old_fret, fret, capo):
    """Two measured hand positions can support a short melodic run."""
    weight = 1.
    for n in (previous, note):
        lo, hi, w = n.get('hand_range', (0, 0, 0))
        if n.get('inferred_range') or not all(lo <= f + capo <= hi for f in (old_fret, fret)):
            return 0.
        weight = min(weight, w)
    return min(1., max(0., (weight - .75) / .10))


def release_cost(old, note, string, old_fret, fret, capo, contact, sustain):
    """Compare reusing a string with preserving the audio pass's ringing voice."""
    t = note['start']
    tail = max(0., old['_audio_end'] - t)
    remaining = old['end'] - t
    paired = min(contact, contact_weight(old, string, old_fret))
    # Taper rather than rejecting a pair just below 0.80. A range on its
    # own is weaker and loses influence as the estimated tail grows.
    direct = min(1., max(0., (paired - .60) / .22))
    run = 0.
    if old_fret and fret:
        run = run_support(old, note, old_fret, fret, capo) * min(1., max(0., (.5 - tail) / .2))
    if tail > .1 and not (direct or run):
        return None
    support = max(direct, .84 * run)
    if tail <= .1 and (old_fret == fret or contact):
        return 0.
    cost = 12 * min(1., remaining / .3) * (1 - support)
    if tail > .1:
        cost += max(0., tail - .3) * (2 - direct)
    if sustain and tail >= .14 and t - old['start'] >= .1 and old_fret != fret:
        ringing = sustain(old['pitch'], note['pitch'], t)
        if ringing is not None:
            cost = cost * (.5 + ringing) + 10 * ringing
    return cost


def contact_weight(note, string, fret):
    # Only measured string identity can justify shortening a ringing voice.
    return max((c['string_score'] for c in note.get('contacts', ())
                if c['string'] == string and c['fret'] == fret), default=0.)


def movement(string, fret, previous, active, hint, capo, contacts=(), continuity=1, position=None):
    # Open strings may ring through changes of hand position.
    cost = .05 * fret
    observed = next((c for c in contacts if c['fret'] == fret and c['string'] in (None, string)), None)
    if observed:
        # Pitch + fret identifies one string in standard tuning. Uncertain
        # string identity should not erase a reliable location on the neck.
        continuity *= 1 - min(.75, .75 * observed['fret_score'] + .25 * observed['string_score'])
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
    if hint and not observed:
        # Absolute wire numbers. A hand in a high position doesn't rule out
        # open strings. Even a bad prior can never change the sounding pitch.
        low, high, weight = hint
        distance = max(low - fret - capo, fret + capo - high, 0)
        if fret:
            cost += weight * min(5, 1.5 * distance)
            if distance == 0:
                cost -= weight
        elif contacts and low >= capo + 2.5 and any(low-.5 <= capo+TUNING[string-1]-base <= high+.5
                                      for base in TUNING[string:]):
            # Keep open drones possible while favoring a visible fretted unison.
            cost += weight * 1.5
    if position and fret and not observed:
        distance = max(0, abs(fret+capo-position['center']) - 2.5)
        cost += min(6, distance) * (.4 if position['held'] else 1.25)
    if observed:
        cost -= 3 * observed['fret_score'] + observed['string_score']
    return cost


def assign(events, capo=0, *, sustain=None, audio_reference=None):
    if type(capo) is not int or not 0 <= capo <= MAX_FRET:
        raise ValueError('Capo must be an integer from 0 to 19.')
    played, dropped = _assign(list(events), capo, sustain, audio_reference)
    for n in played + dropped:
        n.pop('_audio_end', None)
        n.pop('_index', None)
        n.pop('hand_range', None)
        n.pop('contacts', None)
        n.pop('contact_details', None)
        n.pop('inferred_range', None)
    return played, dropped


def compare_placements(played, baseline):
    """Compare the same attacks, even after a bend absorbed a note or a harmonic was added."""
    by_attack = defaultdict(deque)
    for n in baseline:
        by_attack[n['start'], n['pitch']].append(n)
    for n in played:
        n.pop('audio_position', None)
        n.pop('audio_end', None)
        n.pop('vision_changed', None)
        matches = by_attack[n['start'], n['pitch']]
        if not matches:
            continue
        original = matches.popleft()
        n['vision_changed'] = n['string'] != original['string']
        if n['vision_changed'] or n['fret'] != original['fret']:
            n['audio_position'] = dict(string=original['string'], fret=original['fret'])
        if n['end'] != original['end']:
            n['audio_end'] = original['end']


def describe_placement(n):
    """Keep the observed position distinct from the final tab position."""
    n.pop('placement_conflict', None)
    n.pop('vision_evidence', None)
    n.pop('vision_contact', None)
    contacts = n.get('vision_contacts')
    if contacts:
        def rank(c):
            matches = c['fret'] == n['fret'] and c['string'] in (None, n['string'])
            return matches, c['string'] is not None, c['score']

        c = max(contacts, key=rank)
        matches, specific, _ = rank(c)
        if matches:
            n['vision_evidence'] = ('Possible string and fret contact' if specific
                                    else 'Possible fret contact')
        else:
            where = f"string {c['string']}, " if specific else ''
            n['vision_evidence'] = f"Check placement · contact suggests {where}fret {c['fret']}"
            n['placement_conflict'] = True
        n['vision_contact'] = c
    elif n.get('technique_source') == 'audio+video':
        n['vision_evidence'] = 'Gesture supported by video'
    elif n.get('physical_bounds'):
        n['vision_evidence'] = 'Fretted choices limited by video'
    elif n.get('vision_used'):
        n['vision_evidence'] = 'Hand range considered'


def relevant_contacts(n, capo, chord):
    """One scored observation per playable fret, in capo-relative tab coordinates."""
    details = n.get('contact_details')
    if details is None:
        # Compatibility for callers supplying a scored tuple or a legacy
        # position alone. The tracker always supplies the per-finger records.
        raw = n.get('contacts')
        position = n.get('position')
        if raw is None and position and not position.get('held'):
            raw = [(s, f, .6) for f, s in position.get('contacts', ())]
        details = [dict(string=s, fret=f, fret_score=w, string_score=w if s else 0.)
                   for s, f, w in raw or ()]
    options = {f: s for s, f in allowed_choices(n, capo) if f}
    selected = {}
    for obs in details:
        f, s = obs['fret'] - capo, obs['string']
        if f not in options:
            continue
        c = dict(obs, fret=f)
        if s and s != options[f]:
            # A neighboring string may have been misidentified. Never borrow
            # a finger explaining a different sounding pitch in this attack.
            if not 1 <= s <= 6 or abs(s - options[f]) != 1 or TUNING[s-1] + obs['fret'] in chord:
                continue
            c.update(string=None, observed_string=s, string_score=0.,
                     fret_score=round(obs['fret_score'] * .75, 4),
                     reasons=[*obs.get('reasons', ()), 'string disagrees with pitch'])
        c['score'] = c['string_score'] or c['fret_score']
        prior = selected.get(f)
        if not prior or (bool(c['string']), c['score']) > (bool(prior['string']), prior['score']):
            selected[f] = c
    return list(selected.values())


def resolve_contacts(events, capo):
    """Use an uncertain fingertip only when it identifies a single chord tone."""
    held = []
    for group in attacks(events):
        chord = {n['pitch'] for n in group}
        held = [n for n in held if n['end'] > group[0]['start']]
        exact = set()
        possible = defaultdict(set)
        for n in group:
            n['contacts'] = relevant_contacts(n, capo, chord)
            if any(c['string'] for c in n['contacts']):
                exact.add(n['pitch'])
            elif n.get('contact_details') and not n['contacts']:
                n['contact_status'] = 'Contacts did not match this pitch'

        # A finger already supporting a ringing note can still be visible
        # at the next pluck. Do not relabel it as a neighboring string.
        def occupied(n, c):
            return any(old['end'] > n['start'] and old['pitch'] != n['pitch']
                       and prior['fret'] == c['fret'] and prior['string']
                       and (prior['string'] == c.get('observed_string')
                            or (c.get('finger') and prior.get('finger') == c['finger']))
                       for old in held for prior in old['contacts'])

        for n in group:
            if n['pitch'] not in exact:
                for c in n['contacts']:
                    if not occupied(n, c):
                        possible[c.get('finger'), c['fret']].add(n['pitch'])
        for n in group:
            accepted = []
            for c in n['contacts']:
                if c['string']:
                    accepted.append(c)
                elif n['pitch'] in exact:
                    continue
                elif occupied(n, c):
                    n['contact_status'] = 'Finger already supports a ringing note'
                elif possible[c.get('finger'), c['fret']] == {n['pitch']}:
                    accepted.append(c)
                else:
                    n['contact_status'] = 'Fret alone cannot identify this chord tone'
                    n['ambiguous_contact'] = True
            n['contacts'] = accepted
            if accepted:
                n.pop('contact_status', None)
                n.pop('ambiguous_contact', None)
        held.extend(n for n in group if n['contacts'])


def _assign(events, capo, sustain, audio_reference):
    baseline, dropped = _solve(events, capo, False)
    if audio_reference is not None:
        # Reuse this pass, including the original release times, without
        # allowing fingertip evidence to affect audio-only techniques.
        audio_reference.extend({k: v for k, v in n.items() if k not in (
            'position', 'hand_range', 'contacts', 'contact_details', 'contact_status',
            '_index', 'inferred_range'
        )} for n in baseline)
    # Keep the audio pass independent. A constrained attack can free a
    # string for a pitch excluded by the original voicing.
    events = [dict(n) for n in events]
    constrain_strums(events)
    retained, excluded = [], []
    for original in baseline + dropped:
        event = dict(events[original['_index']], _audio_end=original['end'])
        bounds = event.get('physical_bounds')
        if 'reason' in original and not (bounds and original['reason'] == 'string or stretch conflict'):
            if bounds:
                original['physical_bounds'] = bounds
            excluded.append(original)
            continue
        retained.append(event)
    resolve_contacts(retained, capo)
    for original, event in zip(baseline, retained):
        if event.get('contact_status'):
            original['contact_status'] = event['contact_status']
        if event.get('ambiguous_contact'):
            original['ambiguous_contact'] = True
    constrained = any(n.get('physical_bounds') for n in retained)
    if not constrained and not any(n.get('hand_range') or n.get('contacts') or n.get('position') for n in retained):
        return baseline, dropped
    guided, missing = _solve(retained, capo, True, sustain, allow_review=constrained)
    if missing and not constrained:
        return baseline, dropped
    dropped = excluded + missing
    compare_placements(guided, baseline)
    for group in attacks(guided):
        # Two simultaneous unisons can share a pitch, not a string. A
        # contact used by one voice is not a conflict on the other.
        placed = {(n['pitch'], n['fret']) for n in group}
        for n in group:
            if not n['vision_used']:
                continue
            contacts = [c for c in n['contacts'] if c['fret'] == n['fret']
                        or (n['pitch'], c['fret']) not in placed]
            if n['contacts'] and not contacts:
                n['contact_status'] = 'Contact supports the other unison'
                n['vision_used'] = bool(n.get('physical_bounds') or n.get('hand_range') or n.get('position'))
            if contacts:
                n['vision_contacts'] = contacts
            if n.get('hand_range'):
                n['vision_range'] = n['hand_range']
            describe_placement(n)
    return guided, dropped


def _solve(events, capo, guided, sustain=None, *, allow_review=False):
    # Bounded dynamic programming. Track both release times and active frets
    # so simultaneous fingers are costed together. A speculative second-pass
    # voice can be left for review when it would distort the main voicing.
    # Ordinary detections take priority, then strength, then movement.
    states = {((None,) * 6, None): ((0, 0, 0), None)}
    indexed = [dict(n, _index=i) for i, n in enumerate(events)]
    for note in sorted(indexed, key=lambda n: (n['start'], n['pitch'])):
        options = allowed_choices(note, capo) if guided else choices(note['pitch'], capo)
        support = max((c['score'] for c in note['contacts']), default=0.) if allow_review else 0.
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
                skip = (lost + 1, strength + note['confidence'] + support, cost)
            if not guided or allow_review:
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
                contact = contact_weight(note, string, fret) if guided else 0.
                penalty = 0.
                if ringing and guided:
                    old = indexed[ringing.index]
                    penalty = release_cost(old, note, string, ringing.fret, fret, capo,
                                           contact, sustain)
                    if penalty is None:
                        continue
                elif ringing and ringing.fret != fret:
                    penalty = 12 * min(1, (ringing.end - t) / .3)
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
                                 continuity,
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
            evidence = note.get('physical_bounds') or note.get('hand_range') or note.get('contacts') or note.get('position')
            played.append(dict(note, string=string, fret=fret, end=end, vision_used=guided and bool(evidence)))
        else:
            if not choices(note['pitch'], capo):
                reason = 'out of range'
            elif guided and note.get('physical_bounds'):
                lo, hi = note['physical_bounds']
                why = 'no playable fit within' if allowed_choices(note, capo) else 'outside'
                reason = f'{why} physical frets {lo}–{hi}'
                note = dict(note, range_conflict=True)
            elif allow_review and not note.get('recovered'):
                reason = 'conflict with range-constrained fingering'
                note = dict(note, range_conflict=True)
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
        hint = n.get('hand_range', n.get('vision_range')) if n.get('vision_used') else None
        contacts = n.get('contacts', n.get('vision_contacts', ())) if n.get('vision_used') else ()
        options = [(s, f) for s, f in allowed_choices(n, capo)
                   if s not in busy and all(playable_shape(shape[:s-1] + (f,) + shape[s:])
                                            for shape in shapes)]
        position = n.get('position') if n.get('vision_used') else None
        scores = {pos: movement(*pos, prior, active, hint, capo, contacts, position=position)
                  for pos in options}
        ranked = sorted(options, key=lambda pos: (pos != choice, scores[pos]))
        n['candidates'] = [dict(string=s, fret=f) for s, f in ranked][:3]
        # Only compare locally playable alternatives within the chosen voicing.
        n.pop('placement_alternative', None)
        if (n.get('vision_used') and choice in scores and len(ranked) > 1
                and not n.get('technique')):
            alt = ranked[1]
            if abs(scores[choice] - scores[alt]) <= .8:
                n['placement_alternative'] = dict(string=alt[0], fret=alt[1])
        prior = choice
