"""Batch local predictions and evaluate only human-verified references."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
from time import perf_counter

from scipy.optimize import linear_sum_assignment

from fingering import MAX_FRET, TUNING
from timing import columns
from pipeline import transcribe

ONSET_S = .050


def chord_indices(reference):
    """Reference voices in close-onset groups, anchored at the first attack."""
    ordered = sorted((dict(n, index=i) for i, n in enumerate(reference)),
                     key=lambda n: (n['start_s'], TUNING[n['string']-1] + n['fret']))
    return {n['index'] for group in columns(ordered, 'start_s') if len(group) > 1
            for n in group}


def match_notes(predicted, reference, capo):
    """One-to-one pitch and onset matches, including repeated notes and unisons."""
    refs = defaultdict(list)
    preds = defaultdict(list)
    for i, n in enumerate(reference):
        pitch = TUNING[n['string']-1] + capo + n['fret']
        refs[pitch].append(i)
    for n in predicted:
        preds[n['pitch']].append(n)

    hits = {}
    for pitch, actual in refs.items():
        if pitch not in preds:
            continue
        guesses = preds[pitch]
        # Prioritize match count, then total timing error in microseconds.
        # Break timing ties by placement for simultaneous unisons.
        scale = min(len(guesses), len(actual)) + 1
        invalid = scale**2 * (round(ONSET_S * 1e6) + 1)
        costs = []
        for index in actual:
            a = reference[index]
            row = []
            for g in guesses:
                error = abs(g['start'] - a['start_s'])
                same = (g['string'], g['fret']) == (a['string'], a['fret'])
                penalty = round(error * 1e6) * scale + int(not same)
                row.append(penalty if error <= ONSET_S + 1e-9 else invalid)
            costs.append(row)
        for i, j in zip(*linear_sum_assignment(costs)):
            if costs[i][j] < invalid:
                hits[actual[i]] = guesses[j]
    return hits


def exact_positions(hits, reference):
    return {i for i, n in hits.items()
            if (n['string'], n['fret']) == (reference[i]['string'], reference[i]['fret'])}


def compare_placements(predicted, reference, capo, guided_hits):
    # The guided solver preserves every baseline attack. Only changed
    # positions and releases need to be restored to recover its audio pass.
    baseline = [dict(n, end=n.get('audio_end', n['end'])) | n.get('audio_position', {})
                for n in predicted]
    audio_hits = match_notes(baseline, reference, capo)
    audio = exact_positions(audio_hits, reference)
    guided = exact_positions(guided_hits, reference)
    cuts = [a['end'] - g['end'] for a, g in zip(baseline, predicted) if a['end'] > g['end']]

    def release_error(hits):
        if not hits:
            return None
        return 1000 * sum(abs(n['end'] - reference[i]['end_s'])
                          for i, n in hits.items()) / len(hits)

    return dict(hits=len(guided_hits), audio=len(audio), guided=len(guided),
                helped=len(guided - audio), hurt=len(audio - guided),
                cuts=len(cuts), lost_s=sum(cuts),
                audio_end_ms=release_error(audio_hits), guided_end_ms=release_error(guided_hits))


def score(predicted, reference, duration_s, capo=0, *, compare=False):
    hits = match_notes(predicted, reference, capo)
    placed = len(exact_positions(hits, reference))
    matched = len(hits)
    chord = chord_indices(reference)
    total = len(reference)
    return dict(pitch_pct=100 * matched / total if total else None,
                chord_pitch_pct=100 * len(hits.keys() & chord) / len(chord) if chord else None,
                placement_pct=100 * placed / total if total else None,
                spurious_per_min=(len(predicted) - matched) * 60 / duration_s,
                missed=total - matched,
                precision_pct=100 * matched / len(predicted) if predicted else None,
                paired=compare_placements(predicted, reference, capo, hits) if compare else None)


def load_reference(path, metadata, duration):
    if not path.is_file():
        return None, 'missing'
    try:
        data = json.loads(path.read_text())
        if data.get('verified') is not True:
            return None, 'unverified'
        if any(data[key] != value for key, value in metadata.items()):
            return None, 'metadata mismatch'
        notes = data['notes']
        if not isinstance(notes, list) or type(data['capo']) is not int:
            return None, 'invalid'
        released = [0.] * 6
        for n in sorted(notes, key=lambda n: n['start_s']):
            start, end, s, f = n['start_s'], n['end_s'], n['string'], n['fret']
            if not (type(start) in (float, int) and type(end) in (float, int)
                    and type(s) is int and 1 <= s <= 6
                    and type(f) is int and 0 <= f <= MAX_FRET - metadata['capo']
                    and released[s-1] <= start < end <= duration + .001):
                return None, 'invalid notes'
            released[s-1] = end
        return notes, 'verified'
    except (ValueError, KeyError, AttributeError, TypeError):
        return None, 'invalid'


def evaluate_clip(row, args):
    sample = row['Sample ID']
    filename = row['Original filename']
    if Path(filename).name != filename or row['Tuning'].lower() != 'standard':
        raise ValueError(f'{sample} requires a local filename and standard tuning')
    capo = 0 if row['Capo position'].lower() == 'none' else int(row['Capo position'])
    if not 0 <= capo <= MAX_FRET:
        raise ValueError(f'{sample} invalid capo')
    source = args.raw / filename
    with source.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'md5').hexdigest()
    if checksum != row['Checksum'].lower():
        raise ValueError(f'{sample} source checksum mismatch')
    meta = dict(sample_id=sample, schema_version='1.0', source_filename=filename,
                source_checksum=checksum, tuning='standard', capo=capo)
    hints = args.vision_dir / f'{sample}.jsonl' if args.vision_dir else None
    if hints and not hints.is_file():
        hints = None
    start = perf_counter()
    result = transcribe(source, capo=capo, vision_path=hints)
    elapsed = perf_counter() - start
    result.pop('audio_url', None)
    draft = result | meta | dict(verified=False, kind='prediction', runtime_s=elapsed)
    (args.output / f'{sample}.json').write_text(json.dumps(draft, indent=2) + '\n')

    duration = draft['duration_s']
    reference, status = load_reference(args.verified / f'{sample}.json', meta, duration)
    notes = draft['notes']
    columns = Counter(n['column'] for n in notes)
    dropped = len(draft['dropped'])
    return dict(sample=sample, capo=capo, duration=duration, elapsed=elapsed,
                detected=len(notes)+dropped, played=len(notes), dropped=dropped,
                low=sum(n['confidence'] < .5 for n in notes),
                chords=sum(count >= 2 for count in columns.values()),
                vision=sum(bool(n.get('vision_used')) for n in notes),
                status=status, metrics=score(notes, reference, duration, capo, compare=hints is not None)
                if reference is not None else None)


def report(rows):
    lines = [
        '# TabThat recording evaluation', '',
        f'{len(rows)} clips, {sum(r["duration"] for r in rows):.1f} s of audio. '
        f'{sum(r["elapsed"] for r in rows):.2f} s total transcription time.',
        '', '## Draft diagnostics', '',
        'The Low column counts played notes with activation below 0.5. These are review '
        'candidates. Only verified references can establish false positives. '
        'The Chords column counts tab columns containing two or more notes. Vision counts '
        'played notes that used a visual hint. Runtime includes extraction and '
        'transcription, excluding checksums and generation of any vision files.',
        '', '| Sample | Capo | Clip s | Detected | Played | Dropped | Low | Chords | Vision | Runtime s | Reference |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|',
    ]
    for row in rows:
        lines.append('| {sample} | {capo} | {duration:.2f} | {detected} | {played} | '
                     '{dropped} | {low} | {chords} | {vision} | {elapsed:.3f} | {status} |'.format(**row))
    lines.extend(['', '## Accuracy', ''])
    verified = [r for r in rows if r['metrics'] is not None]
    if not verified:
        lines.append('No verified references matched. Pitch and string/fret accuracy, '
                     'spurious notes per minute and missed notes remain unknown.')
    else:
        lines.extend([
            'Pitch and string/fret use all verified notes as the denominator. '
            'Precision uses all played predictions. Chord pitch is restricted to '
            'voices in annotated chords. Matching '
            'uses sounding pitch and onset within 50 ms, one to one. '
            'See [scoring details](EVALUATION.md).', '',
            '| Sample | Pitch | Precision | Chord pitch | String/fret | Spurious/min | Missed |',
            '|---|---:|---:|---:|---:|---:|---:|',
        ])
        for row in verified:
            m = row['metrics']
            pct = [m['pitch_pct'], m['precision_pct'], m['chord_pitch_pct'], m['placement_pct']]
            values = ' | '.join(f'{v:.1f}%' if v is not None else '—' for v in pct)
            lines.append(f"| {row['sample']} | {values} | "
                         f"{m['spurious_per_min']:.2f} | {m['missed']} |")
    paired = [r for r in verified if r['metrics']['paired'] is not None]
    if paired:
        lines.extend([
            '', '## Audio-only and vision-guided fingering', '',
            'Both passes use the same pitch detections. Exact string and fret rates use '
            'matched pitches only. Helped and hurt count reference placements correct '
            'in the guided or audio-only pass alone. Cuts and seconds lost include all '
            'shortened predictions. End error is mean absolute release error on pitch matches.',
            '', '| Sample | Hits | Audio exact | Guided exact | Helped | Hurt | Cuts | Lost s | Audio end ms | Guided end ms |',
            '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
        ])
        for row in paired:
            pair = row['metrics']['paired']
            count = pair['hits']
            rates = [f'{100 * pair[k] / count:.1f}%' if count else '—'
                     for k in ('audio', 'guided')]
            errors = [f'{pair[k]:.1f}' if count else '—'
                      for k in ('audio_end_ms', 'guided_end_ms')]
            lines.append(f"| {row['sample']} | {count} | {rates[0]} | {rates[1]} | "
                         f"{pair['helped']} | {pair['hurt']} | {pair['cuts']} | "
                         f"{pair['lost_s']:.3f} | {errors[0]} | {errors[1]} |")
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    downloads = Path.home() / 'Downloads'
    parser.add_argument('--manifest', type=Path, default=downloads/'manifest.csv')
    parser.add_argument('--raw', type=Path, default=downloads/'guitar sample videos')
    parser.add_argument('--output', type=Path, default=Path('out/day2'))
    parser.add_argument('--verified', type=Path, default=Path('02-annotations/verified'))
    parser.add_argument('--vision-dir', type=Path)
    parser.add_argument('--report', type=Path, default=Path('EVAL.md'))
    parser.add_argument('--ids', nargs='+', help='Only process these sample IDs')
    args = parser.parse_args(argv)
    for target in (args.output, args.report):
        if any(target.resolve().is_relative_to(p.resolve()) for p in (args.raw, args.verified)):
            raise ValueError('Keep outputs separate from raw and verified files')
    with args.manifest.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    ids = [row['Sample ID'] for row in rows]
    if (not ids or len(set(ids)) != len(ids)
            or not all(re.fullmatch(r'TT-[0-9]{4}', i) for i in ids)):
        raise ValueError('Manifest requires unique TT-#### sample IDs')
    if args.ids and not set(args.ids).issubset(ids):
        raise ValueError('Requested IDs missing from manifest')
    args.output.mkdir(parents=True, exist_ok=True)
    results = [evaluate_clip(r, args) for r in rows
               if not args.ids or r['Sample ID'] in args.ids]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report(results))


if __name__ == '__main__':
    main()
