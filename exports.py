"""Validate the reviewed performance once for all editor downloads."""
from io import BytesIO

from mido import Message, MidiFile, MidiTrack, MetaMessage
from pydantic import BaseModel, Field, FiniteFloat, StrictBool, StrictInt, model_validator

from fingering import MAX_FRET, TUNING


class Note(BaseModel):
    string: StrictInt = Field(ge=1, le=6)
    fret: StrictInt = Field(ge=0, le=MAX_FRET)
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
        release = [0.] * 6
        for n in self.notes:
            if not release[n.string-1] <= n.start < n.end <= self.duration_s:
                raise ValueError('Check duration and overlapping notes on the same string.')
            if n.fret + self.capo > MAX_FRET or n.pitch != TUNING[n.string-1] + self.capo + n.fret:
                raise ValueError('Pitch or fret disagrees with string and capo.')
            release[n.string-1] = n.end
        return self

    def annotation(self):
        if not self.sample_id:
            raise ValueError('Provide a TT-#### sample ID for annotation export.')
        return dict(self.model_dump(exclude={'notes'}), schema_version='1.0',
                    tuning='standard', notes=[
                        dict(start_s=n.start, end_s=n.end, string=n.string, fret=n.fret)
                        for n in self.notes])

    def midi(self):
        # 120 BPM, 500 ticks per beat => 1 ms ticks. Give each string its
        # own channel so unisons can release independently.
        performance = MidiFile(type=0, ticks_per_beat=500)
        track = MidiTrack()
        performance.tracks.append(track)
        track.append(MetaMessage('set_tempo', tempo=500000))
        events = []
        for n in self.notes:
            start = round(n.start * 1000)
            end = max(start+1, round(n.end * 1000))
            events.extend([(start, 1, n.string, n.pitch), (end, 0, n.string, n.pitch)])
        previous = 0
        for tick, attack, string, pitch in sorted(events):
            track.append(Message('note_on' if attack else 'note_off', channel=string-1,
                                 note=pitch, velocity=90*attack, time=tick-previous))
            previous = tick
        data = BytesIO()
        performance.save(file=data)
        return data.getvalue()
