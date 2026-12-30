"""Synthetic strings and calibrated finger traces for articulation regressions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.io.wavfile import write

from tabthat.fingering import assign
from tabthat.pipeline import file_checksum, transcribe
from tabthat.techniques import analyze


RATE = 22050


def tone(audio, start, duration, pitch, level=1., *, bend=0, vibrato=0, partials=(1., .32, .15)):
    t = np.arange(round(duration * RATE))/RATE
    midi = pitch + bend*np.clip((t-.13)/.22, 0, 1) + vibrato*np.sin(2*np.pi*5*t)
    phase = 2*np.pi*np.cumsum(440*2**((midi-69)/12))/RATE
    attack = .003 if level == 1 else .009
    env = np.exp(-2*t)*np.minimum(1, t/attack)*np.minimum(1, (duration-t)/.002)
    i = round(start*RATE)
    audio[i:i+len(t)] += level*env*sum(a*np.sin(k*phase) for k, a in enumerate(partials, 1))


def frames(start, stop, motion):
    # Real tracker convention. Frame coordinates are rectified between the
    # nut and wire 16, with the low E nearest the top edge.
    for i in range(round((stop-start)*30)):
        t = start+i/30
        fret, string = motion(t)
        u = (1-2**(-fret/12))/(1-2**(-16/12))
        v = .075+.17*(6-string)
        yield dict(time_s=t, mode='manual', hand_fret_range=dict(
            low=fret-1.5, high=fret+2, absolute=True, confidence=.9),
            wires=[dict(number=j, supported=True) for j in range(17)],
            strings=[dict(number=j) for j in range(6, 0, -1)],
            fingers=dict(ring=dict(visible=True, uv=[u, v])))


class TechniqueTests(unittest.TestCase):
    def setUp(self):
        self.wav = Path(self.enterContext(TemporaryDirectory())) / 'techniques.wav'

    def save(self, audio):
        write(self.wav, RATE, (22000*audio).astype('int16'))

    def test_moving_tip_can_confirm_a_bend_without_forcing_a_fret(self):
        from tabthat.fingering import physical_bounds
        from tabthat.hints import apply_hints
        from tabthat.techniques import _fingers, _gesture

        rows = list(frames(0, .6, lambda t: (6.55, 2 + np.clip((t-.2)*5, 0, 1))))
        for row in rows:
            row.update(source_checksum='abc', hand_fret_range=dict(
                method='fingertips', low=7, high=7, absolute=True, confidence=.5))
            row['fingers']['ring'].update(physical_fret=7, fret_position=6.55,
                                          range_supported=False, contact='unknown')
        path = self.wav.with_suffix('.jsonl')

        def gesture():
            path.write_text('\n'.join(map(json.dumps, rows)))
            notes = [dict(start=.2, end=.55, pitch=66, confidence=.9)]
            observations = []
            apply_hints(notes, path, 'abc', 1, observations=observations)
            self.assertIsNone(physical_bounds(notes[0]))
            self.assertFalse(notes[0].get('contacts'))
            return _gesture(_fingers(observations), 'bend', 7, 2, .2, .4)

        self.assertEqual(gesture(), 1)
        rows[9]['tracking_lost'] = True
        self.assertEqual(gesture(), 0)

    def test_audio_legato_and_harmonics_do_not_rewrite_supported_frets(self):
        for pitches, contacts, suggestion in [
            ((67, 69), ((2, 8), (1, 5)), 'hammer_on'),
            ((69, 67), ((1, 5), (2, 8)), 'pull_off'),
            ((76,), ((2, 17),), 'harmonic')
        ]:
            with self.subTest(suggestion=suggestion):
                audio = np.zeros(RATE)
                events = []
                for i, (pitch, (s, f)) in enumerate(zip(pitches, contacts)):
                    t = .25+.3*i
                    if len(pitches) == 1:
                        tone(audio, t, .6, pitch, partials=(1., .03, .01))
                    else:
                        tone(audio, t, .3, pitch, .53**i)
                    events.append(dict(start=t, end=.56 if i == 0 and len(pitches) == 2 else .85,
                                       pitch=pitch, confidence=.9, contacts=[(s, f, .89)]))
                self.save(audio)
                reference = []
                notes, _ = assign(events, audio_reference=reference)
                analyze(self.wav, notes, 0, [], audio_reference=reference)
                self.assertEqual(tuple((n['string'], n['fret']) for n in notes), contacts)
                self.assertNotIn('technique', notes[-1])
                self.assertEqual(notes[-1]['technique_suggestion'], suggestion)
                self.assertEqual(notes[-1]['vision_contact']['score'], .89)
                self.assertEqual([n['vision_changed'] for n in notes],
                                 [n['string'] != a['string'] for n, a in zip(notes, reference)])

    def test_confirmed_gesture_refreshes_contact_and_final_comparison(self):
        audio = np.zeros(RATE)
        tone(audio, .25, .6, 76, partials=(1., .03, .01))
        self.save(audio)
        reference = []
        notes, _ = assign([dict(start=.25, end=.85, pitch=76, confidence=.9,
                                contacts=[(2, 17, .89)])], audio_reference=reference)
        self.assertTrue(notes[0]['vision_changed'])
        trace = list(frames(0, 1, lambda t: (12, 1 if t <= .3 else 3)))
        analyze(self.wav, notes, 0, trace, audio_reference=reference)
        n = notes[0]
        self.assertEqual((n['string'], n['fret'], n['technique']), (1, 12, 'harmonic'))
        self.assertTrue(n['placement_conflict'])
        self.assertIn('string 2, fret 17', n['vision_evidence'])
        self.assertFalse(n['vision_changed'])
        self.assertNotIn('audio_position', n)

    def test_techniques_cannot_move_a_note_outside_the_observed_frets(self):
        for pitches, expected, bounds in [
            ((67, 69), [(2, 8), (1, 5)], (5, 8, .95)),
            ((76,), [(2, 17)], (16, 18, .95))
        ]:
            audio = np.zeros(RATE)
            events = []
            for i, pitch in enumerate(pitches):
                t = .25+.3*i
                if len(pitches) == 1:
                    tone(audio, t, .6, pitch, partials=(1., .03, .01))
                else:
                    tone(audio, t, .3, pitch, .53**i)
                events.append(dict(start=t, end=.56 if i == 0 and len(pitches) == 2 else .85,
                                   pitch=pitch, confidence=.9, hand_range=bounds))
            self.save(audio)
            notes, _ = assign(events)
            analyze(self.wav, notes, 0, [])
            self.assertEqual([(n['string'], n['fret']) for n in notes], expected)
            self.assertNotIn('technique', notes[-1])

    def test_real_decoder_with_articulations_and_picked_controls(self):
        audio = np.zeros(RATE*10)
        tone(audio, .25, .6, 69, bend=2)
        for i, pitch in enumerate((67, 69, 67)):
            tone(audio, 1.2+i*.3, .3, pitch, .53**i)
            tone(audio, 3.5+i*.3, .3, pitch)  # picked at full volume
        tone(audio, 2.5, .6, 76, partials=(1, .03, .01))
        tone(audio, 5, .6, 69, vibrato=.3)
        tone(audio, 6, .6, 69, bend=1)
        tone(audio, 8, .6, 69, bend=3)
        tone(audio, 9, .6, 69, bend=4)
        self.save(audio)
        result = transcribe(self.wav)
        notes = result['notes']
        found = [n for n in notes if 'technique' in n]
        self.assertEqual([n['technique'] for n in found], [
            'bend', 'hammer_on', 'pull_off', 'harmonic', 'bend', 'bend', 'bend'])
        for n, t in zip(found, (.25, 1.5, 1.8, 2.5, 6, 8, 9), strict=True):
            self.assertAlmostEqual(n['start'], t, delta=.06)
            self.assertEqual(n['technique_source'], 'audio')
        self.assertEqual([n['bend_semitones'] for n in found if n['technique']=='bend'], [2, 1, 3, 4])
        self.assertEqual(len([n for n in notes if n['start'] < 1]), 1)
        self.assertTrue(any(n['reason']=='merged bend target' for n in result['dropped']))
        self.assertIn('<12>', result['tab'])

    def test_transverse_bend_vs_slide_and_lost_tracking(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .6, 69, bend=1)
        self.save(audio)
        def classify(trace):
            n = dict(start=.2, end=.8, pitch=69, string=1, fret=5)
            analyze(self.wav, [n], 0, trace)
            return n
        transverse = list(frames(.2, .8, lambda t: (4.6, 1 if t < .44 else 2)))
        self.assertEqual(classify(transverse)['technique_source'], 'audio+video')
        self.assertEqual(classify(transverse[::2])['technique_source'], 'audio+video')
        slide = list(frames(.2, .8, lambda t: (4.6 if t < .44 else 5.6, 1)))
        self.assertNotIn('technique', classify(slide))
        for obs in transverse:
            if .4 < obs['time_s'] < .5:
                obs['fingers']['ring']['visible'] = False
        self.assertEqual(classify(transverse)['technique_source'], 'audio')

    def test_only_matching_tracking_can_confirm_a_bend(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .6, 69, bend=1)
        self.save(audio)
        trace = list(frames(.15, .8, lambda t: (4.6, 1 if t < .44 else 2)))
        path = self.wav.with_suffix('.jsonl')

        def run():
            path.write_text(''.join(json.dumps(f)+'\n' for f in trace))
            return transcribe(self.wav, vision_path=path)['notes'][0]

        self.assertEqual(run()['technique_source'], 'audio')
        trace[0]['source_checksum'] = file_checksum(self.wav)
        n = run()
        self.assertEqual((n['technique'], n['technique_source']), ('bend', 'audio+video'))
        self.assertEqual((n['pitch'], n['bend_semitones']), (69, 1))
        self.assertAlmostEqual(n['start'], .2, delta=.05)
        trace[-1]['source_checksum'] = '0' * 32
        with self.assertRaisesRegex(ValueError, 'different recording'):
            run()

    def test_weak_candidate_before_separate_pick_does_not_become_a_bend(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .29, 69)
        tone(audio, .5, .35, 70)
        self.save(audio)
        notes = [dict(start=.5, end=.85, pitch=70, string=1, fret=6)]
        candidates = [dict(start=.17, end=.35, pitch=69, confidence=.65)]
        self.assertFalse(analyze(self.wav, notes, 0, [], bend_candidates=candidates))
        self.assertEqual(notes[0]['pitch'], 70)
        self.assertNotIn('technique', notes[0])

    def test_visible_landing_and_release_with_a_capo(self):
        audio = np.zeros(RATE)
        for i, pitch in enumerate((67, 69, 67)):
            tone(audio, .05+i*.3, .3, pitch, .53**i)
        self.save(audio)
        notes = [dict(start=t, end=end, string=1, fret=p-66, pitch=p)
                 for t, end, p in [(.05, .35, 67), (.35, .65, 69), (.65, .95, 67)]]
        trace = list(frames(0, 1, lambda t: (4.6, 1 if .35 <= t < .65 else 2.5)))
        analyze(self.wav, notes, 2, trace)
        self.assertEqual([n['technique'] for n in notes[1:]], ['hammer_on', 'pull_off'])
        self.assertTrue(all(n['technique_source']=='audio+video' for n in notes[1:]))

    def test_ambiguous_node_needs_visible_touch_and_acoustic_evidence(self):
        trace = list(frames(0, 1, lambda t: (7, 5 if t <= .3 else 3)))
        for partials, video, expect in [((1, .12), [], False), ((1, .12), trace, True),
                                         ((1, .45), trace, False)]:
            audio = np.zeros(RATE)
            tone(audio, .25, .6, 64, partials=partials)
            self.save(audio)
            n = dict(start=.25, end=.85, pitch=64, string=1, fret=0)
            analyze(self.wav, [n], 0, video)
            self.assertEqual('technique' in n, expect)
            if expect:
                self.assertEqual((n['string'], n['fret'], n['pitch']), (5, 7, 64))
                self.assertEqual(n['technique_source'], 'audio+video')
                self.assertEqual(n['candidates'], [dict(string=5, fret=7)])

    def test_high_natural_harmonic_needs_both_modalities(self):
        audio = np.zeros(RATE)
        tone(audio, .25, .6, 88, partials=(1, .04))
        self.save(audio)
        notes, dropped = assign([dict(start=.25, end=.85, pitch=88, confidence=.65)])
        analyze(self.wav, notes, 0, [], out_of_range=dropped)
        self.assertFalse(notes)
        trace = list(frames(0, 1, lambda t: (5, 1 if t <= .3 else 3)))
        analyze(self.wav, notes, 0, trace, out_of_range=dropped)
        self.assertFalse(dropped)
        self.assertEqual((notes[0]['technique'], notes[0]['fret']), ('harmonic', 5))

    def test_overlap_never_absorbs_an_independent_voice(self):
        audio = np.zeros(RATE)
        tone(audio, .2, .6, 69, bend=2)
        self.save(audio)
        notes = [dict(start=.2, end=.8, pitch=69, string=1, fret=5),
                 dict(start=.5, end=.75, pitch=71, string=2, fret=12)]
        self.assertEqual(analyze(self.wav, notes, 0, []), [])
        self.assertTrue(all('technique' not in n for n in notes))
