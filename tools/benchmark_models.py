"""Compare local onset and pitch detectors on identical mono WAVs, before fingering."""
import argparse
import csv
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter
import wave

from tabthat.detect import detect
from tools.evaluate import ONSET_S, load_reference
from tabthat.exports import Position
from tabthat.pipeline import extract, file_checksum
from tools import synth


def matches(left, right):
    """Maximum one-to-one hits of (time, pitch) pairs at a fixed tolerance."""
    # For the same pitch, pair the earliest compatible events. An event too
    # early for the first remaining counterpart cannot match a later one.
    a = sorted((p, t) for t, p in left)
    b = sorted((p, t) for t, p in right)
    i = j = hits = 0
    while i < len(a) and j < len(b):
        if a[i][0] == b[j][0] and abs(a[i][1] - b[j][1]) <= ONSET_S + 1e-9:
            hits += 1
            i += 1
            j += 1
        elif a[i] < b[j]:
            i += 1
        else:
            j += 1
    return hits


def cases(folder, args):
    for name, pitches in synth.CASES.items():
        wav = folder / f'{name}.wav'
        synth.generate(wav, pitches)
        yield name, wav, 0, [(.3 + .5*i, p) for i, p in enumerate(pitches)]
    for name, spread, length in [('strum', .006, .52), ('block', 0, .50),
                                  ('short', .003, .19), ('bright', .008, .40)]:
        wav = folder / f'{name}.wav'
        chords = synth.CHORDS
        if name == 'bright':
            synth.generate_bright_chords(wav)
            chords = synth.BRIGHT_CHORDS
        else:
            synth.generate_chords(wav, spread, length)
        yield name, wav, 0, [(.3 + i + spread*j, p) for i, chord in enumerate(chords)
                             for j, p in enumerate(chord)]

    wav = folder / 'texture.wav'
    synth.generate_texture(wav)
    yield 'texture', wav, 0, synth.TEXTURE

    if args.synthetic_only:
        return
    with args.manifest.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    seen = set()
    for row in rows:
        sid, filename = row['Sample ID'], row['Original filename']
        if not re.fullmatch(r'TT-[0-9]{4}', sid) or sid in seen or Path(filename).name != filename:
            raise ValueError('Invalid sample ID, duplicate or invalid filename')
        seen.add(sid)
        source = args.raw / filename
        if file_checksum(source) != row['Checksum'].lower() or row['Tuning'].lower() != 'standard':
            raise ValueError(f'{sid} checksum or tuning mismatch')
        capo = 0 if row['Capo position'].lower() == 'none' else int(row['Capo position'])
        metadata = dict(schema_version='1.0', sample_id=sid, source_filename=filename,
                        source_checksum=row['Checksum'].lower(), tuning='standard', capo=capo)
        wav = folder / f'{sid}.wav'
        extract(source, wav)
        with wave.open(str(wav)) as f:
            seconds = f.getnframes() / f.getframerate()
        reference, status = load_reference(args.verified / f'{sid}.json', metadata, seconds)
        if status not in ('verified', 'missing'):
            print(sid, 'reference excluded:', status)
        yield sid, wav, capo, None if reference is None else [
            (n['start_s'], Position.model_validate(n).sounding_pitch(capo)) for n in reference]


def compare(wav, reference, models):
    result = {'expected': len(reference) if reference is not None else None}
    events = {}
    for name, model in models.items():
        start = perf_counter()
        events[name] = model(wav)
        elapsed = perf_counter() - start
        hits = matches(reference, events[name]) if reference is not None else None
        result[name] = dict(count=len(events[name]), hits=hits, seconds=round(elapsed, 5))
    result['shared'] = matches(events['tabthat'], events['nano'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    downloads = Path.home() / 'Downloads'
    parser.add_argument('--raw', type=Path, default=downloads/'guitar sample videos')
    parser.add_argument('--manifest', type=Path, default=downloads/'manifest.csv')
    parser.add_argument('--verified', type=Path, default=Path('02-annotations/verified'))
    parser.add_argument('--synthetic-only', action='store_true')
    args = parser.parse_args()

    # Keep the optional torch dependency out of the app and unit test process.
    import torch
    from nano_guitar_pitch import Transcriber
    torch.set_num_threads(2)
    nano = Transcriber(device='cpu')
    models = {
        'basic': lambda wav: [(n['start'], n['pitch']) for n in detect(wav, refine=False)],
        'nano': lambda wav: [(n.start_ms / 1000, n.pitch) for n in nano.transcribe(wav)]
    }
    results = {}
    with TemporaryDirectory() as tmp:
        for sid, wav, capo, reference in cases(Path(tmp), args):
            models['tabthat'] = lambda wav, capo=capo: [
                (n['start'], n['pitch']) for n in detect(wav, capo=capo) if 'reason' not in n]
            results[sid] = compare(wav, reference, models)
    output = Path('out/benchmark') / ('synthetic.json' if args.synthetic_only else 'comparison.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2) + '\n')
    print(output)
    recordings = [v for k, v in results.items() if k.startswith('TT-')]
    if recordings:
        print('Shared TabThat and Nano detections across recordings:',
              sum(v['shared'] for v in recordings))
    for name in models:
        for kind, real in [('synthetic', False), ('recordings', True)]:
            rows = [v for k, v in results.items() if k.startswith('TT-') == real]
            if not rows:
                continue
            print(name, kind, len(rows), 'clips,', sum(r[name]['count'] for r in rows),
                  'events,', round(sum(r[name]['seconds'] for r in rows), 2), 's')
            scored = [r for r in rows if r['expected'] is not None]
            if scored:
                hits = sum(r[name]['hits'] for r in scored)
                print('  verified' if real else '  generated', len(scored), 'clips,',
                      hits, 'hits,', sum(r['expected'] for r in scored)-hits, 'missed,',
                      sum(r[name]['count'] for r in scored)-hits, 'extras')


if __name__ == '__main__':
    main()
