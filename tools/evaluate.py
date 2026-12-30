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

from tabthat.exports import Position
from tabthat.fingering import MAX_FRET
from tabthat.timing import columns
from tabthat.pipeline import transcribe

ONSET_S = .050


def chord_indices(reference):
    """Reference voices in close-onset groups, anchored at the first attack."""
    ordered = sorted((dict(n, index=i) for i, n in enumerate(reference)),
                     key=lambda n: (n['start_s'], Position.model_validate(n).sounding_pitch(0)))
    return {n['index'] for group in columns(ordered, 'start_s') if len(group) > 1
            for n in group}


def technique_matches(guess, label):
    technique = label.get('technique')
    if not technique or guess.get('technique') != technique:
        return False
    if technique != 'bend':
        return True
    amount = guess.get('bend_semitones')
    return amount is not None and abs(label['bend_semitones'] - amount) <= .25


def match_notes(predicted, reference, capo):
    """One-to-one pitch and onset matches, including repeated notes and unisons."""
    refs = defaultdict(list)
    preds = defaultdict(list)
    for i, n in enumerate(reference):
        pitch = Position.model_validate(n).sounding_pitch(capo)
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


def compare_placements(baseline, reference, capo, guided_hits):
    # A gesture can recover a harmonic or absorb a bend target. Compare
    # placements only where both finished passes matched the same attack.
    audio_hits = match_notes(baseline, reference, capo)
    shared = audio_hits.keys() & guided_hits.keys()
    audio = exact_positions(audio_hits, reference) & shared
    guided = exact_positions(guided_hits, reference) & shared
    cuts = [audio_hits[i]['end'] - guided_hits[i]['end'] for i in shared
            if audio_hits[i]['end'] > guided_hits[i]['end']]

    def release_error(hits):
        if not shared:
            return None
        return 1000 * sum(abs(hits[i]['end'] - reference[i]['end_s']) for i in shared) / len(shared)

    return dict(hits=len(shared), audio=len(audio), guided=len(guided),
                audio_hits=len(audio_hits), guided_hits=len(guided_hits),
                helped=len(guided - audio), hurt=len(audio - guided),
                cuts=len(cuts), lost_s=sum(cuts),
                audio_end_ms=release_error(audio_hits), guided_end_ms=release_error(guided_hits))


def score(predicted, reference, duration_s, capo=0, *, compare=False, baseline=None):
    if compare and baseline is None:
        # Support callers scoring just the two fingering passes, before
        # techniques. The batch evaluator supplies a full audio-only run.
        baseline = [dict(n, end=n.get('audio_end', n['end'])) | n.get('audio_position', {})
                    for n in predicted]
    hits = match_notes(predicted, reference, capo)
    placed = len(exact_positions(hits, reference))
    matched = len(hits)
    chord = chord_indices(reference)
    total = len(reference)
    # Legacy references have no technique labels. Their absence cannot
    # establish whether a predicted articulation was incorrect.
    technique_hits = sum(technique_matches(n, reference[i]) for i, n in hits.items())
    labeled = sum(bool(n.get('technique')) for n in reference)
    suggested = sum(bool(n.get('technique')) for n in predicted)
    return dict(pitch_pct=100 * matched / total if total else None,
                chord_pitch_pct=100 * len(hits.keys() & chord) / len(chord) if chord else None,
                placement_pct=100 * placed / total if total else None,
                technique_recall_pct=100 * technique_hits / labeled if labeled else None,
                technique_precision_pct=100 * technique_hits / suggested if suggested and labeled else None,
                spurious_per_min=(len(predicted) - matched) * 60 / duration_s,
                missed=total - matched,
                precision_pct=100 * matched / len(predicted) if predicted else None,
                paired=compare_placements(baseline, reference, capo, hits) if baseline is not None else None)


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
        previous = {}
        for n in sorted(notes, key=lambda n: n['start_s']):
            start, end = n['start_s'], n['end_s']
            position = Position.model_validate(n)
            last, released = previous.get(position.string, (None, 0.))
            if not (type(start) in (float, int) and type(end) in (float, int)
                    and position.fret <= MAX_FRET - metadata['capo']
                    and released <= start < end <= duration + .001):
                return None, 'invalid notes'
            position.check_transition(last)
            previous[position.string] = position, end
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
    baseline = None
    if reference is not None and hints and not result.get('vision_fallback'):
        baseline = transcribe(source, capo=capo)['notes']
    columns = Counter(n['column'] for n in notes)
    dropped = len(draft['dropped'])
    return dict(sample=sample, capo=capo, duration=duration, elapsed=elapsed,
                detected=len(notes)+dropped, played=len(notes), dropped=dropped,
                low=sum(n['confidence'] < .5 for n in notes),
                chords=sum(count >= 2 for count in columns.values()),
                vision=sum(bool(n.get('vision_used')) for n in notes),
                status=status, metrics=score(notes, reference, duration, capo, baseline=baseline)
                if reference is not None else None)


def report(rows):
    lines = [
        '# TabThat recording evaluation', '',
        f'{len(rows)} clips, {sum(r["duration"] for r in rows):.1f} s of audio. '
        f'{sum(r["elapsed"] for r in rows):.2f} s total transcription time.',
        '', '## Draft diagnostics', '',
        'The Low column counts played notes with scores below 0.5, including pitches '
        'estimated from the waveform alone. Only verified references can establish false positives. '
        'The Chords column counts tab columns containing two or more notes. Vision counts '
        'played notes that used a visual hint. Runtime includes extraction and '
        'transcription, excluding checksums, vision file generation and the paired audio-only rerun.',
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
        labeled = [r for r in verified if r['metrics'].get('technique_recall_pct') is not None]
        if labeled:
            lines.extend([
                '', '## Technique labels', '',
                'Only clips with verified technique labels are included. A pitch/onset match '
                'must also have the same technique and, for a bend, an amount within 0.25 '
                'semitone. Recall uses labeled techniques, precision uses all suggestions. '
                'Placement is scored separately. A dash means there were no suggestions.', '',
                '| Sample | Recall | Precision |', '|---|---:|---:|',
            ])
            for row in labeled:
                recall = row['metrics']['technique_recall_pct']
                precision = row['metrics']['technique_precision_pct']
                value = '—' if precision is None else f'{precision:.1f}%'
                lines.append(f"| {row['sample']} | {recall:.1f}% | {value} |")
    paired = [r for r in verified if r['metrics']['paired'] is not None]
    if paired:
        lines.extend([
            '', '## Audio-only and vision-guided fingering', '',
            'Both runs include technique detection. Placement, cuts and mean absolute end '
            'error use only reference notes matched by both runs. Helped and hurt count '
            'placements correct only with guidance or only with audio, respectively.',
            '', '| Sample | Audio hits | Guided hits | Shared | Audio exact | Guided exact | Helped | Hurt | Cuts | Lost s | Audio end ms | Guided end ms |',
            '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
        ])
        for row in paired:
            pair = row['metrics']['paired']
            count = pair['hits']
            rates = [f'{100 * pair[k] / count:.1f}%' if count else '—'
                     for k in ('audio', 'guided')]
            errors = [f'{pair[k]:.1f}' if count else '—'
                      for k in ('audio_end_ms', 'guided_end_ms')]
            lines.append(f"| {row['sample']} | {pair['audio_hits']} | {pair['guided_hits']} | "
                         f"{count} | {rates[0]} | {rates[1]} | "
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
    parser.add_argument('--report', type=Path, default=Path('docs/EVAL.md'))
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
