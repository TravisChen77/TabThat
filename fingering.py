"""Standard tuning. All intervals are half-open. String 1 is high E."""
TUNING = (64, 59, 55, 50, 45, 40)
STRUM_S = .055
# Detected ends include decay beyond finger occupancy. This window covers
# chord strums and lets later attacks replace ring-out.
OCCUPANCY_S = 0.25
MAX_FRET = 19
# Natural harmonic touch fret -> sounding semitones above the capoed open string.
HARMONIC_INTERVALS = {5: 24, 7: 19, 12: 12}


def choices(pitch, capo):
    return [(s, pitch - p - capo) for s, p in enumerate(TUNING, 1)
            if capo <= pitch - p <= MAX_FRET]


def movement(string, fret, previous, active, hint, capo, position=None):
    # Open strings may ring through changes of hand position.
    cost = .05 * fret
    if previous:
        last_string, last_fret = previous
        cost += .2 * abs(string - last_string)
        if fret and last_fret:
            cost += abs(fret - last_fret) * (.25 if position and position.get("shift") else 1)
        elif last_fret or fret:
            cost += 2.0  # A string change via an open note needs no long slide.
    if fret:
        for other_fret in active:
            if other_fret:
                span = abs(other_fret - fret)
                cost += .4 * span + 5 * max(0, span - 4)
    if hint:
        # Absolute wire numbers. A hand in a high position doesn't rule out
        # open strings. Even a bad prior can never change the sounding pitch.
        low, high, weight = hint
        distance = max(low - fret - capo, fret + capo - high, 0)
        # Strong, continuous evidence can outweigh a large hand shift.
        # Marginal observations retain the gentler Day 2 penalty.
        limit = 4 + 8 * max(0, (weight - .7) / .3)
        if not fret:
            # An open pitch may also be fretted under the visible hand.
            # Retain the open candidate for bass drones and occupied strings.
            nearby = any(low-.5 <= capo+TUNING[string-1]-base <= high+.5
                         for base in TUNING[string:])
            cost += weight * (5 if nearby and low >= capo+2.5 else 1.5)
        else:
            cost += weight * min(limit, 1.5 * distance**2)
    if position:
        # Favor a visible landing without forcing a particular pitch or string.
        if fret:
            cost += min(6, max(0, abs(fret+capo-position['center'])-2.5)) * (0.4 if position['held'] else 1.25)
            for physical, observed in position['contacts']:
                if physical == fret+capo and observed in (None, string):
                    cost -= 6 if observed else 3
                    break
    return cost


def assign(events, capo=0):
    if type(capo) is not int or not 0 <= capo <= MAX_FRET:
        raise ValueError('Capo must be an integer from 0 to 19.')
    # Bounded dynamic programming. Track both release times and active frets
    # so simultaneous fingers are costed together. A speculative second-pass
    # voice can be left for review when it would distort the main voicing.
    # Ordinary detections take priority, then strength, then movement.
    states = {((None,) * 6, None): ((0, 0, 0), None)}
    for note in sorted(events, key=lambda n: (n['start'], n['pitch'])):
        options = choices(note['pitch'], capo)
        release = min(note['end'], note['start'] + OCCUPANCY_S)
        following = {}

        def keep(key, cost, choice):
            if key not in following or cost < following[key][0]:
                following[key] = cost, (path, note, choice)

        for (occupied, prev), ((lost, strength, cost), path) in states.items():
            live = tuple(x if x and x[0] > note['start'] else None for x in occupied)
            active = [x[1] for x in live if x]
            if note.get('recovered'):
                # A weak extra voice is worth a short shift, never a large stretch.
                skip = (lost, strength, cost + 10 + 20 * note['confidence'])
            else:
                skip = (lost + 1, strength + note['confidence'], cost)
            keep((live, prev), skip, None)
            for string, fret in options:
                ringing = live[string-1]
                if ringing and (ringing[2] > note['start'] or note.get('recovered')):
                    continue
                # After 250 ms the string is reusable, but discarding a long
                # detected sustain should cost more than a small hand shift.
                held = active
                penalty = 0
                if ringing:
                    held = active.copy()
                    held.remove(ringing[1])
                    penalty = min(30, 75 * (ringing[0] - note['start']))
                delta = penalty + movement(string, fret, prev, held, note.get('hand_range'), capo, note.get('position'))
                updated = live[:string-1] + ((note['end'], fret, release),) + live[string:]
                keep((updated, (string, fret)), (lost, strength, cost + delta), (string, fret))
        states = dict(sorted(following.items(), key=lambda x: x[1][0])[:96])

    _, path = min(states.values(), key=lambda x: x[0])
    played, dropped = [], []
    next_onset = {}
    while path:
        path, note, choice = path
        if choice:
            # Backtracking visits later attacks first. Let each string ring
            # until its detected end or the next attack on that string.
            string, fret = choice
            end = min(note['end'], next_onset.get(string, note['end']))
            if end < note['end']:
                note = dict(note, detected_end=note['end'])
            next_onset[string] = note['start']
            played.append(dict(note, string=string, fret=fret, end=end,
                               vision_used=bool(note.get('hand_range'))))
        else:
            if not choices(note['pitch'], capo):
                reason = 'out of range'
            else:
                reason = 'uncertain chord tone' if note.get('recovered') else 'string conflict'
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
        active = [x['fret'] for x in others]
        choice = (n['string'], n['fret'])
        hint = n.pop('hand_range', None)
        ranked = sorted(choices(n['pitch'], capo), key=lambda pos: (
            pos != choice, movement(*pos, prior, active, hint, capo, n.get('position'))))
        n['candidates'] = [dict(string=s, fret=f) for s, f in ranked if s not in busy][:3]
        prior = choice
