"""Standard tuning, string 1 = high E. Times are half-open intervals."""
TUNING = (64, 59, 55, 50, 45, 40)


def assign(events):
    # State: string release times and previous fret/string. Minimize
    # dropped count first, then movement. Share linked paths across states.
    states = {((0,) * 6, None, None): ((0, 0), None)}
    for note in sorted(events, key=lambda n: n['start']):
        choices = [(s, note['pitch'] - p) for s, p in enumerate(TUNING)
                   if 0 <= note['pitch'] - p <= 19]
        following = {}

        def keep(key, cost, row):
            if key not in following or cost < following[key][0]:
                following[key] = cost, (path, row)

        for (ends, prev, last), ((lost, cost), path) in states.items():
            free = tuple(t if t > note['start'] else 0 for t in ends)
            ranked = sorted(((0 if prev is None else abs(f - prev))
                             + (0 if last is None else .2 * abs(s - last))
                             + .05 * f, s, f)
                            for s, f in choices if not free[s])
            keep((free, prev, last), (lost + 1, cost),
                 dict(note, reason='string conflict' if choices else 'out of range'))
            for delta, s, f in ranked:
                updated = free[:s] + (note['end'],) + free[s+1:]
                options = [(s, f)] + [(i, j) for _, i, j in ranked if i != s]
                row = dict(note, string=s+1, fret=f, candidates=[
                    dict(string=i+1, fret=j) for i, j in options[:3]])
                keep((updated, f, s), (lost, cost + delta), row)
        # Bound memory and work for dense polyphonic detections.
        states = dict(sorted(following.items(), key=lambda x: x[1][0])[:64])
    _, path = min(states.values(), key=lambda x: x[0])
    played, dropped = [], []
    while path:
        path, row = path
        (dropped if 'reason' in row else played).append(row)
    return played[::-1], dropped[::-1]
