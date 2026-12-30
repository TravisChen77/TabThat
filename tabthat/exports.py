"""Validate the reviewed performance once for all editor downloads."""
from io import BytesIO
from typing import Literal

from mido import Message, MidiFile, MidiTrack, MetaMessage
from pydantic import BaseModel, Field, FiniteFloat, StrictBool, StrictInt, model_validator

from tabthat.fingering import playable_shape, HARMONIC_INTERVALS, MAX_FRET, TUNING


SLIDES = ('slide_up', 'slide_down')
LEGATO = ('hammer_on', 'pull_off', *SLIDES)
BEND_RANGE = 4


class Position(BaseModel):
    """Shared by edited notes and verified annotations."""
    string: StrictInt = Field(ge=1, le=6)
    fret: StrictInt = Field(ge=0, le=MAX_FRET)
    technique: Literal['slide_up', 'slide_down', 'hammer_on', 'pull_off', 'bend', 'harmonic'] | None = None
    bend_semitones: FiniteFloat | None = Field(default=None, strict=True, ge=.5, le=BEND_RANGE)

    @model_validator(mode='after')
    def articulation(self):
        if (self.technique == 'bend') != (self.bend_semitones is not None):
            raise ValueError('Specify a bend amount only for a bend.')
        if self.technique == 'harmonic' and self.fret not in HARMONIC_INTERVALS:
            raise ValueError('Choose harmonic touch fret 5, 7 or 12.')
        return self

    def sounding_pitch(self, capo):
        interval = HARMONIC_INTERVALS[self.fret] if self.technique == 'harmonic' else self.fret
        return TUNING[self.string-1] + capo + interval

    def check_transition(self, previous):
        if self.technique not in LEGATO:
            return
        if self.technique in SLIDES:
            if (not previous or previous.technique in ('harmonic', 'bend')
                    or not self.fret or not previous.fret or self.fret == previous.fret
                    or (self.fret > previous.fret) != (self.technique == 'slide_up')):
                raise ValueError('A slide needs two fretted notes in the chosen direction on one string.')
            return
        if previous is None or previous.technique == 'harmonic':
            raise ValueError('A hammer-on or pull-off needs a previous fretted or open note on this string.')
        if self.technique == 'hammer_on' and self.fret <= previous.fret:
            raise ValueError('A hammer-on must go to a higher fret on the same string.')
        if self.technique == 'pull_off' and self.fret >= previous.fret:
            raise ValueError('A pull-off must go to a lower fret on the same string.')


class Note(Position):
    pitch: StrictInt
    start: FiniteFloat = Field(ge=0)
    end: FiniteFloat = Field(gt=0)


class Performance(BaseModel):
    notes: list[Note]
    source_filename: str = Field(min_length=1)
    source_checksum: str = Field(pattern=r'^[a-f0-9]{32}$')
    sample_id: str | None = Field(default=None, pattern=r'^TT-[0-9]{4}$')
    duration_s: FiniteFloat = Field(gt=0, le=120)
    capo: StrictInt = Field(ge=0, le=MAX_FRET)
    verified: StrictBool = False

    @model_validator(mode='after')
    def playable(self):
        self.notes.sort(key=lambda n: (n.start, n.pitch))
        previous = {}
        for n in self.notes:
            last = previous.get(n.string)
            if (last and n.start < last.end) or not n.start < n.end <= self.duration_s:
                raise ValueError('Check duration and overlapping notes on the same string.')
            if n.fret + self.capo > MAX_FRET or n.pitch != n.sounding_pitch(self.capo):
                raise ValueError('Pitch or fret disagrees with string and capo.')
            n.check_transition(last)
            previous[n.string] = n
            shape = tuple(previous[s].fret if s in previous and previous[s].end > n.start
                          else None for s in range(1, 7))
            if not playable_shape(shape):
                raise ValueError('Simultaneous frets exceed the playable hand shape.')
        return self

    def annotation(self):
        if not self.sample_id:
            raise ValueError('Provide a TT-#### sample ID for annotation export.')
        return dict(self.model_dump(exclude={'notes'}), schema_version='1.0',
                    tuning='standard', notes=[
                        dict(start_s=n.start, end_s=n.end, **n.model_dump(
                            exclude={'start', 'end', 'pitch'}, exclude_none=True))
                        for n in self.notes])

    def midi(self):
        # 120 BPM, 500 ticks per beat => 1 ms ticks. Give each string its
        # own channel so unisons can release independently.
        performance = MidiFile(type=0, ticks_per_beat=500)
        track = MidiTrack()
        performance.tracks.append(track)
        track.append(MetaMessage('set_tempo', tempo=500000))
        # Use wider pitch wheels on channels with slides.
        ranges = {n.string-1: BEND_RANGE for n in self.notes if n.technique == 'bend'}
        previous = {}
        for n in self.notes:
            channel = n.string-1
            if n.technique in SLIDES:
                ranges[channel] = max(ranges.get(channel, BEND_RANGE), abs(previous[channel]-n.pitch))
            previous[channel] = n.pitch
        previous = {}
        # Select pitch-bend sensitivity (RPN 0), set the channel range
        # and deselect the RPN. Other strings keep their default settings.
        for channel in sorted(ranges):
            for control, value in [(101, 0), (100, 0), (6, ranges[channel]), (38, 0), (101, 127), (100, 127)]:
                track.append(Message('control_change', channel=channel, control=control, value=value))
        events = []
        released = [0] * 6
        for n in self.notes:
            channel = n.string-1
            start = max(released[channel], round(n.start * 1000))
            end = max(start+1, round(n.end * 1000))
            released[channel] = end
            velocity = 63 if n.technique in LEGATO else 90
            # At a shared boundary, release the old note and center its
            # wheel before starting the next note on that string.
            events.append((end, 0, Message('note_off', channel=channel, note=n.pitch, velocity=0)))
            events.append((start, 2, Message('note_on', channel=channel, note=n.pitch, velocity=velocity)))
            if n.technique in SLIDES and end-start >= 2:
                delta = previous[channel] - n.pitch
                ramp = min(150, round(.6 * (end-start)))
                steps = min(32, ramp)
                for i in range(steps+1):
                    tick = start + round(ramp * i / steps)
                    wheel = round(8191 * delta / ranges[channel] * (1-i/steps))
                    events.append((tick, 1, Message('pitchwheel', channel=channel, pitch=wheel)))
            previous[channel] = n.pitch
            if n.technique == 'bend' and end-start >= 2:
                ramp = round(.6 * (end-start))
                steps = min(32, ramp)
                for i in range(1, steps+1):
                    tick = start + round(ramp * i / steps)
                    wheel = round(8191 * n.bend_semitones / ranges[channel] * i / steps)
                    events.append((tick, 1, Message('pitchwheel', channel=channel, pitch=wheel)))
                events.append((end, 1, Message('pitchwheel', channel=channel, pitch=0)))
        previous = 0
        for tick, _, message in sorted(events, key=lambda e: (e[0], e[1], e[2].channel)):
            track.append(message.copy(time=tick-previous))
            previous = tick
        data = BytesIO()
        performance.save(file=data)
        return data.getvalue()
