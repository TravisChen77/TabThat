"""Standard tuning. All intervals are half-open. String 1 is high E."""
TUNING = (64, 59, 55, 50, 45, 40)
STRUM_S = .055
# Conservative upper bound for ordinary simultaneous fretted positions.
MAX_CHORD_SPAN = 7
MAX_FRET = 19


def choices(pitch, capo):
    return [(s, pitch - p - capo) for s, p in enumerate(TUNING, 1)
            if capo <= pitch - p <= MAX_FRET]


def reachable(fret, chord):
    return not fret or all(abs(fret - other) <= MAX_CHORD_SPAN for other in chord if other)


def movement(string, fret, previous, active, hint, capo, contacts=(), continuity=1):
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
        n.pop('_index', None)
        n.pop('hand_range', None)
        n.pop('contacts', None)
    return played, dropped


def _assign(events, capo):
    # Contacts elsewhere in the chord provide no evidence for this pitch.
    events = [dict(n, contacts=[(s, f, w) for s, f, w in n.get('contacts', ())
                               if any(pos == f - capo > 0 and s in (None, string)
                                      for string, pos in choices(n['pitch'], capo))])
              for n in events]
    baseline, dropped = _solve(events, capo, False)
    if not any(n.get('hand_range') or n.get('contacts') for n in baseline):
        return baseline, dropped
    # Keep the audio pass's exact events and original durations. A bounded
    # search can lose feasible paths, so fall back if any event is lost.
    retained = [events[n['_index']] for n in baseline]
    guided, missing = _solve(retained, capo, True)
    if missing:
        return baseline, dropped
    for n, original in zip(guided, baseline):
        n['vision_changed'] = n['string'] != original['string']
        if n['vision_changed']:
            n['audio_position'] = dict(string=original['string'], fret=original['fret'])
        if n['vision_used']:
            exact = any(s == n['string'] and f == capo + n['fret']
                        for s, f, _ in n.get('contacts', ()))
            fret_only = any(s is None and f == capo + n['fret']
                            for s, f, _ in n.get('contacts', ()))
            n['vision_evidence'] = ('Possible string and fret contact' if exact else
                                    'Possible fret contact' if fret_only else 'Hand range considered')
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
            live = tuple(x if x and x[0] > note['start'] else None for x in occupied)
            chord = [x[1] for x in live if x and t - x[2] <= STRUM_S and x[1]]
            gap = max(0, t - prev[3]) if prev else 0
            continuity = max(0, 1 - gap / 1.5)
            if prev and t - prev[2] <= STRUM_S:
                continuity = 0
            if note.get('recovered'):
                # A weak extra voice is worth a short shift, never a large stretch.
                skip = (lost, strength, cost + 10 + 20 * note['confidence'])
            else:
                skip = (lost + 1, strength + note['confidence'], cost)
            if not guided:
                keep((live, prev), skip, None)
            for string, fret in options:
                ringing = live[string-1]
                if ringing and (t - ringing[2] <= STRUM_S or note.get('recovered')):
                    continue
                if not reachable(fret, chord):
                    continue
                delta = movement(string, fret, prev[:2] if prev else None, chord,
                                 note.get('hand_range') if guided else None, capo,
                                 note.get('contacts', ()) if guided else (), continuity)
                if ringing and ringing[1] != fret:
                    # Replucking the same pitch naturally replaces its decay.
                    # A stable contact also supports a new attack on this string.
                    contact = guided and any(s == string and f == fret + capo
                                             for s, f, _ in note.get('contacts', ()))
                    if not contact:
                        penalty = 8 * min(1, (ringing[0] - t) / .3)
                        if guided and fret and ringing[1] and note.get('hand_range'):
                            low, high, confidence = note['hand_range']
                            if all(low <= f + capo <= high for f in (ringing[1], fret)):
                                penalty *= 1 - confidence
                        delta += penalty
                updated = live[:string-1] + ((note['end'], fret, t),) + live[string:]
                keep((updated, (string, fret, t, note['end'])), (lost, strength, cost + delta), (string, fret))
        if not following:
            return [], events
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
                               vision_used=guided and bool(note.get('hand_range') or note.get('contacts'))))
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
        active = [x['fret'] for x in others if abs(n['start'] - x['start']) <= STRUM_S]
        choice = (n['string'], n['fret'])
        hint = n.get('hand_range') if n['vision_used'] else None
        contacts = n.get('contacts', ()) if n['vision_used'] else ()
        options = [(s, f) for s, f in choices(n['pitch'], capo)
                   if s not in busy and reachable(f, active)]
        ranked = sorted(options, key=lambda pos: (
            pos != choice, movement(*pos, prior, active, hint, capo, contacts)))
        n['candidates'] = [dict(string=s, fret=f) for s, f in ranked][:3]
        prior = choice
