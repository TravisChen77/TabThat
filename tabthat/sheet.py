"""One guitar staff for the practice view and MusicXML export."""
from importlib.resources import files
from threading import Lock
from xml.etree.ElementTree import Element, SubElement, tostring

from tabthat.timing import same_attack

# Ticks per quarter. Keep the normal grid at sixteenths, with 32nds for
# fast attacks. Playback and the editable notes retain their original times.
DIVISIONS = 8
VALUES = [(32, 'whole'), (24, 'half'), (16, 'half'), (12, 'quarter'),
          (8, 'quarter'), (6, 'eighth'), (4, 'eighth'), (3, '16th'),
          (2, '16th'), (1, '32nd')]
NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
_engraver = Lock()


def add(parent, name, text=None, **attrs):
    elem = SubElement(parent, name, attrs)
    if text is not None:
        elem.text = str(text)
    return elem


def rhythm(notes, bpm, bar, pickup):
    """Yield each attack, shared duration and any empty space between attacks."""
    groups = []
    for i, n in enumerate(notes):
        if not groups or not same_attack(n.start, start) or n.string in strings:
            groups.append([])
            start, strings = n.start, set()
        strings.add(n.string)
        groups[-1].append((i, n))
    if not groups:
        yield [], bar
        return
    rate = DIVISIONS * bpm / 60
    def quantize(seconds):
        raw = seconds*rate
        return 1 if raw < 1.35 else max(2, 2*round(raw/2))

    if pickup:
        yield [], pickup
    pos = pickup
    for i, group in enumerate(groups):
        start = group[0][1].start
        length = quantize(max(n.end for _, n in group)-start)
        space = 0
        if i+1 < len(groups):
            # Treat the picked chord as one rhythm. A little damping before
            # the next pick does not need a separate sixteenth rest.
            interval = quantize(groups[i+1][0][1].start-start)
            if interval-length <= 2:
                length = interval
            space = interval-length
        yield group, length
        if space:
            yield [], space
        pos += length+space
    if pos % bar:
        yield [], bar-pos%bar


def beam_notes(measure, beat):
    """Beam adjacent short notes within one beat. Chord voices share a stem."""
    pos = 0
    previous = None
    levels = {'eighth': 1, '16th': 2, '32nd': 3}
    for item in measure.findall('note'):
        if item.find('chord') is not None:
            continue
        count = levels.get(item.findtext('type'), 0)
        if item.find('rest') is not None:
            count = 0
        if previous and pos % beat:
            prev, prior = previous
            for level in range(1, min(prior, count)+1):
                number = str(level)
                end = prev.find(f"beam[@number='{number}']")
                if end is None:
                    prev.insert(list(prev).index(prev.find('notations')),
                                _beam('begin', number))
                else:
                    end.text = 'continue'
                item.insert(list(item).index(item.find('notations')), _beam('end', number))
        previous = (item, count)
        pos += int(item.findtext('duration'))


def _beam(kind, number):
    elem = Element('beam', number=number)
    elem.text = kind
    return elem


def articulation_links(notes):
    previous, links = {}, {}
    for i, n in enumerate(notes):
        if n.technique in ('hammer_on', 'pull_off', 'slide_up', 'slide_down'):
            tag = 'slide' if n.technique.startswith('slide_') else n.technique.replace('_', '-')
            links.setdefault(previous[n.string], []).append((tag, 'start'))
            links.setdefault(i, []).append((tag, 'stop'))
        previous[n.string] = i
    return links


def note_xml(measure, entry, chord, ticks, kind, part, continues, links, accidentals):
    attrs = {'id': f'tt{entry[0]}-{part}'} if entry else {}
    item = add(measure, 'note', **attrs)
    if chord:
        add(item, 'chord')
    if entry:
        i, n = entry
        pitch = add(item, 'pitch')
        spelling = NAMES[n.pitch % 12]
        octave = n.pitch//12-1
        sharp = len(spelling) == 2
        add(pitch, 'step', spelling[0])
        if sharp:
            add(pitch, 'alter', 1)
        add(pitch, 'octave', octave)
    else:
        add(item, 'rest')
    add(item, 'duration', ticks)
    ties = []
    if entry and part:
        ties.append('stop')
    if entry and continues:
        ties.append('start')
    for side in ties:
        add(item, 'tie', type=side)
    add(item, 'type', kind)
    if ticks in (3, 6, 12, 24):
        add(item, 'dot')
    if not entry:
        return
    key = spelling[0], octave
    if not part and sharp != accidentals.get(key, False):
        add(item, 'accidental', 'sharp' if sharp else 'natural')
        accidentals[key] = sharp
    marks = add(item, 'notations')
    for side in ties:
        add(marks, 'tied', type=side)
    tech = add(marks, 'technical')
    if not part:
        if n.technique == 'harmonic':
            add(add(tech, 'harmonic'), 'natural')
        if n.technique == 'bend':
            add(add(tech, 'bend'), 'bend-alter', f'{n.bend_semitones:g}')
        for tag, side in links.get(i, []):
            if tag == 'slide':
                add(marks, 'slide', type=side, number=str(n.string))
                continue
            add(tech, tag, tag[0].upper() if side == 'start' else '',
                type=side, number=str(n.string))
    add(tech, 'string', n.string)
    add(tech, 'fret', n.fret)


def musicxml(performance, bpm=120, meter='4/4', pickup=0):
    notes = performance.notes
    beats, unit = map(int, meter.split('/'))
    bar = beats*4*DIVISIONS//unit
    if not 0 <= pickup < beats:
        raise ValueError('The starting beat must fit the chosen meter.')
    root = Element('score-partwise', version='4.0')
    part_info = add(add(root, 'part-list'), 'score-part', id='P1')
    add(part_info, 'part-name', 'Guitar')
    part = add(root, 'part', id='P1')
    links = articulation_links(notes)
    offset = number = 0
    for group, length in rhythm(notes, bpm, bar, pickup*4*DIVISIONS//unit):
        fragment = 0
        while length:
            if offset == 0:
                number += 1
                measure = add(part, 'measure', number=str(number))
                accidentals = {}
                if number == 1:
                    attrs = add(measure, 'attributes')
                    add(attrs, 'divisions', DIVISIONS)
                    time = add(attrs, 'time')
                    add(time, 'beats', beats)
                    add(time, 'beat-type', unit)
                    # The octave-down treble clef displays concert pitches
                    # one octave higher, as in standard guitar notation.
                    clef = add(attrs, 'clef')
                    add(clef, 'sign', 'G')
                    add(clef, 'line', 2)
                    add(clef, 'clef-octave-change', -1)
                    direction = add(measure, 'direction', placement='above')
                    tempo = add(add(direction, 'direction-type'), 'metronome')
                    add(tempo, 'beat-unit', 'quarter')
                    add(tempo, 'per-minute', bpm)
                    add(direction, 'sound', tempo=str(bpm))
            limit = min(length, bar-offset)
            ticks, kind = next(pair for pair in VALUES if pair[0] <= limit)
            if not fragment:
                marks = {'slide_up': 'slide up', 'slide_down': 'slide down', 'hammer_on': 'H', 'pull_off': 'P', 'harmonic': 'N.H.'}
                labels = [f'bend +{n.bend_semitones:g}' if n.technique == 'bend'
                          else marks[n.technique] for _, n in group if n.technique]
                if labels:
                    d = add(measure, 'direction', placement='above')
                    add(add(d, 'direction-type'), 'words', ' / '.join(labels))
            for j, entry in enumerate(group or [None]):
                note_xml(measure, entry, j > 0, ticks, kind, fragment, length > ticks,
                         links, accidentals)
            offset = (offset+ticks) % bar
            length -= ticks
            fragment += 1
    for measure in part.findall('measure'):
        beam_notes(measure, 12 if unit == 8 else DIVISIONS)
    return tostring(root, encoding='unicode')


def engrave(xml, width):
    """Render generated MusicXML only. Never parse a client-supplied score."""
    import verovio
    # A worker thread can start without the resource path configured at
    # import time. Initialize the bundled fonts on each rendering thread.
    with _engraver:
        toolkit = verovio.toolkit(False)
        if not toolkit.setResourcePath(str(files('verovio') / 'data')):
            raise ValueError('Could not load the bundled music fonts.')
        page = max(1000, round(width/0.46))
        toolkit.setOptions(dict(pageWidth=page, pageHeight=2600, scale=46,
                                adjustPageHeight=True, svgViewBox=True, header='none',
                                footer='none', pageMarginLeft=15, pageMarginRight=15,
                                pageMarginTop=20, pageMarginBottom=20, spacingSystem=10))
        if not toolkit.loadData(xml):
            raise ValueError('Could not engrave this score.')
        return [toolkit.renderToSVG(i+1) for i in range(toolkit.getPageCount())]
