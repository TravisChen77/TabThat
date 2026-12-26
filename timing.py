"""Onset grouping shared by the solver, rendering, detection and evaluation."""
from math import floor

STRUM_US = 55_000


def onset_us(t):
    # Same rounding as Math.round in the editor. Do not quantize audio durations.
    return floor(t * 1_000_000 + .5)


def same_attack(start, other):
    return abs(onset_us(start) - onset_us(other)) <= STRUM_US


def attacks(notes):
    """Group detections by the first onset without chaining nearby strums."""
    groups = []
    for n in sorted(notes, key=lambda x: x['start']):
        if not groups or not same_attack(groups[-1][0]['start'], n['start']):
            groups.append([])
        groups[-1].append(n)
    return groups


def columns(ordered, time_key='start'):
    """Yield groups anchored at the first attack, splitting repeated strings."""
    group = []
    strings = set()
    for note in ordered:
        if group and (not same_attack(group[0][time_key], note[time_key])
                      or note['string'] in strings):
            yield group
            group = []
            strings.clear()
        group.append(note)
        strings.add(note['string'])
    if group:
        yield group
