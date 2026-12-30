import unittest
from tabthat.fingering import allowed_choices, assign, TUNING


def note(pitch, start=0, end=1):
    return dict(pitch=pitch, start=start, end=end, confidence=.9)


class FingeringTests(unittest.TestCase):
    def test_duration_edits_preserve_measured_choices_and_capo_exception(self):
        for end in (.50, .60):
            event = dict(note(69, .20, end), hand_range=(5, 7, .9), confidence=.35)
            played, dropped = assign([event])
            self.assertFalse(dropped)
            self.assertEqual(played[0]['physical_bounds'], (5, 7))
            self.assertEqual(allowed_choices(played[0], 0), [(1, 5)])
            # With capo 2 the open first string and physical fret 7 are legal.
            self.assertEqual(allowed_choices(dict(played[0], pitch=66), 2), [(1, 0), (2, 5)])

    def test_dropped_only_attack_retains_bounds_for_correction(self):
        played, dropped = assign([dict(note(66, 1, 1.2), hand_range=(5, 6, .9))])
        self.assertFalse(played)
        self.assertEqual(len(dropped), 1)
        self.assertTrue(dropped[0]['range_conflict'])
        self.assertEqual(dropped[0]['physical_bounds'], (5, 6))
        self.assertEqual(allowed_choices(dropped[0], 0), [])
        self.assertEqual(allowed_choices(dict(dropped[0], pitch=69), 0), [(1, 5)])

    def test_adjacent_attacks_keep_separate_bounds_after_millisecond_shift(self):
        for start in (.200, .201):
            events = [dict(note(69, start, .25), hand_range=(5, 7, .9)),
                      dict(note(69, .26, .40), hand_range=(10, 12, .9))]
            played, dropped = assign(events)
            self.assertFalse(dropped)
            self.assertEqual([(n['physical_bounds'], n['string'], n['fret']) for n in played],
                             [((5, 7), 1, 5), ((10, 12), 2, 10)])

    def test_visual_run_survives_small_duration_and_score_changes(self):
        for tail, weight in ((.150, .798), (.300, .798), (.301, .798), (.301, .801)):
            for string, base in enumerate(TUNING, 1):
                for a in range(4, 8):
                    for b in range(4, 8):
                        if a == b:
                            continue
                        events = [dict(note(base+a, 0, .25+tail), contacts=[(string, a, .89)]),
                                  dict(note(base+b, .25), contacts=[(string, b, weight)])]
                        for n in events:
                            n['hand_range'] = (4, 7.5, .84 if tail == .150 else .90)
                        played, dropped = assign(events)
                        self.assertFalse(dropped)
                        self.assertEqual([(n['string'], n['fret']) for n in played],
                                         [(string, a), (string, b)])
                        self.assertEqual(played[0]['end'], .25)

    def test_independent_ringing_voice_survives_conflicting_contacts(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from scipy.io.wavfile import write
        import numpy as np
        from tabthat.detect import sustain_probe

        events = [dict(note(60, 0, .60), contacts=[(3, 5, .89)]),
                  dict(note(62, .25, .85), contacts=[(3, 7, .89)])]
        with TemporaryDirectory() as folder:
            wav = Path(folder) / 'notes.wav'
            t = np.arange(22050) / 22050
            for end in (.25, .60):
                samples = (np.sin(2*np.pi*261.63*t) * (t < end)
                           + np.sin(2*np.pi*293.66*t) * (t >= .25))
                write(wav, 22050, (samples * 15000).astype('int16'))
                probe = sustain_probe(wav)
                self.assertAlmostEqual(probe(60, 62, .25), float(end == .60), delta=.05)
                played, _ = assign(events, sustain=probe)
                self.assertEqual(played[0]['end'], end)
                self.assertEqual(played[0]['string'] == played[1]['string'], end == .25)

    def test_open(self):
        notes, _ = assign([note(64)])
        self.assertEqual((notes[0]['string'], notes[0]['fret']), (1, 0))
        self.assertEqual(len(notes[0]['candidates']), 3)

    def test_continuity(self):
        notes, _ = assign([note(83), note(64, 1, 2)])
        self.assertEqual(notes[1]['fret'], 19)

    def test_overlap(self):
        notes, _ = assign([note(40), note(45, .2)])
        self.assertEqual([n['string'] for n in notes], [6, 5])
        notes, dropped = assign([note(40), note(42, .2)])
        self.assertFalse(dropped)
        self.assertEqual([n['end'] for n in notes], [.2, 1])

    def test_replays_and_pause(self):
        for t in (.249, .25):
            notes, dropped = assign([note(40), note(42, t)])
            self.assertFalse(dropped)
            self.assertEqual(notes[0]['end'], t)
        notes, _ = assign([note(83), note(64, 10, 11)])
        self.assertEqual(notes[1]['fret'], 0)

    def test_extreme_chord(self):
        notes, dropped = assign([note(41), note(83)])
        self.assertEqual((len(notes), len(dropped)), (1, 1))

    def test_inferred_position_preserves_recovered_voice_and_measured_span_limits_chord(self):
        events = [note(40), note(46), dict(note(63), recovered=True, confidence=.3)]
        guided, _ = assign([dict(n, hand_range=(7, 10.5, .65), inferred_range=True) for n in events])
        self.assertEqual([n['pitch'] for n in guided], [40, 46, 63])
        for score in (.5, .65, .95):
            guided, review = assign([dict(n, hand_range=(7, 10.5, score)) for n in events])
            self.assertEqual([n['pitch'] for n in guided], [40, 63])
            self.assertEqual([n['pitch'] for n in review], [46])
            self.assertIn('outside physical frets 7–10', review[0]['reason'])

    def test_physical_frets_6_to_8_constrain_every_voice_without_audio_fallback(self):
        # In high-to-low tab order these pitches previously gave 2 2 2 4 5 X.
        pitches = (66, 61, 57, 54, 50)
        for contacts in ([], [(2, 7, .89), (3, 6, .89), (4, 7, .89)]):
            events = [dict(note(p), hand_range=(6, 8, .95), contacts=contacts) for p in pitches]
            reference = []
            played, review = assign(events, audio_reference=reference)
            self.assertEqual(sorted((n['string'], n['fret']) for n in reference),
                             [(1, 2), (2, 2), (3, 2), (4, 4), (5, 5)])
            self.assertEqual(sorted((n['string'], n['fret']) for n in played),
                             [(2, 7), (3, 6), (4, 7)])
            self.assertEqual(sorted(n['pitch'] for n in review), [50, 54])
            self.assertTrue(all(n['range_conflict'] for n in review))
            self.assertTrue(all(n['physical_bounds'] == (6, 8) for n in played + review))
            self.assertTrue(all(c['fret'] in (0, 6, 7, 8) for n in played for c in n['candidates']))

    def test_range_beats_conflicting_contact_and_uses_physical_capo_coordinates(self):
        # F#4 at capo 2 can be open, B fret 5 (physical 7) or G fret 9 (physical 11).
        event = dict(note(66), hand_range=(6, 8, .95), contacts=[(3, 11, .99)])
        played, dropped = assign([event], capo=2)
        self.assertFalse(dropped)
        self.assertEqual((played[0]['string'], played[0]['fret']), (2, 5))
        self.assertEqual({c['fret'] for c in played[0]['candidates']}, {0, 5})
        self.assertNotIn('vision_contact', played[0])

    def test_impossible_fret_does_not_discard_valid_neighbors_or_invent_a_pitch(self):
        events = [dict(note(p, i, i+.5), hand_range=(6, 8, .9))
                  for i, p in enumerate([61, 54, 66])]
        played, review = assign(events)
        self.assertEqual([(n['pitch'], n['fret']) for n in played], [(61, 6), (66, 7)])
        self.assertEqual([n['pitch'] for n in review], [54])
        alone, review = assign([events[1]])
        self.assertFalse(alone)
        self.assertTrue(review[0]['range_conflict'])

    def test_unconfirmed_position_cannot_block_notes(self):
        for kwargs in (dict(hand_range=(7, 7, .65)),
                       dict(hand_range=(6, 8, .65), inferred_range=True),
                       dict(hand_range=(6, 8, .95), inferred_range=True,
                            position=dict(center=7, held=True, bounds=(6, 8), contacts=[]))):
            played, dropped = assign([dict(note(54), **kwargs)])
            self.assertFalse(dropped)
            self.assertNotIn('physical_bounds', played[0])

    def test_span_applies_to_every_voice_of_this_strum_only(self):
        events = [note(54, 0, .2), dict(note(61, .03, .2), hand_range=(6, 8, .65)),
                  note(66, .055, .2), note(54, .056, .3)]
        baseline = []
        played, review = assign(events, audio_reference=baseline)
        self.assertEqual([(n['pitch'], n['start']) for n in review], [(54, 0)])
        self.assertEqual(review[0]['physical_bounds'], (6, 8))
        self.assertEqual([n['fret'] for n in played[:2]], [6, 7])
        self.assertTrue(all(n['physical_bounds'] == (6, 8) and n['vision_used'] for n in played[:2]))
        self.assertNotIn('physical_bounds', played[2])
        self.assertTrue(all('physical_bounds' not in n for n in baseline + events))

    def test_simultaneous_bounds_agree_without_bridging_disjoint_positions(self):
        for second, expected in [((6, 9), [(6, 8), (6, 8)]), ((10, 12), [(6, 8), (10, 12)])]:
            events = [dict(note(61), hand_range=(6, 8, .65)),
                      dict(note(66, .03), hand_range=(*second, .9))]
            played, review = assign(events)
            self.assertEqual([n['physical_bounds'] for n in sorted(played + review, key=lambda n:n['start'])],
                             expected)

    def test_contact_and_capo(self):
        notes, _ = assign([dict(note(66), contacts=[(2, 7, .9)])], capo=2)
        self.assertEqual((notes[0]['string'], notes[0]['fret']), (2, 5))
        self.assertTrue(notes[0]['vision_changed'])

    def test_repeated_pitch_and_simultaneous_unison(self):
        events = [dict(note(64, .2*i, .2*i+.5), contacts=[(2, 5, .9)]) for i in range(5)]
        played, dropped = assign(events)
        self.assertFalse(dropped)
        self.assertEqual([(n['string'], n['fret']) for n in played], [(2, 5)] * 5)
        self.assertEqual([n['end'] for n in played[:-1]], [n['start'] for n in played[1:]])
        unison, dropped = assign([note(64), note(64)])
        self.assertFalse(dropped)
        self.assertEqual(len({n['string'] for n in unison}), 2)

    def test_sustained_scale_in_one_hand_position(self):
        pitches = [64, 65, 67, 69, 71, 72]
        events = [dict(note(p, .2*i, .2*i+.5), hand_range=(5, 8.5, .95))
                  for i, p in enumerate(pitches)]
        played, dropped = assign(events)
        self.assertFalse(dropped)
        self.assertEqual([(n['string'], n['fret']) for n in played],
                         [(2, 5), (2, 6), (2, 8), (1, 5), (1, 7), (1, 8)])

    def test_ignore_contacts_for_other_pitches(self):
        played, _ = assign([dict(note(64), contacts=[(2, 6, .9)])])
        self.assertFalse(played[0]['vision_used'])

    def test_do_not_borrow_a_neighboring_strings_contact_from_another_chord_tone(self):
        chord = [dict(note(p), contacts=[(1, 5, .89)]) for p in (64, 69)]
        played, _ = assign(chord)
        self.assertNotIn('vision_contact', played[0])
        self.assertEqual(played[1]['vision_contact']['string'], 1)

    def test_fret_only_evidence_cannot_assign_one_finger_to_an_entire_chord(self):
        pitches = (55, 60, 64, 69)
        events = [dict(note(p), contacts=[(None, 5, .89)]) for p in pitches]
        played, dropped = assign(events)
        self.assertFalse(dropped)
        self.assertTrue(all('vision_contact' not in n for n in played))
        self.assertTrue(all('chord tone' in n['contact_status'] for n in played))
        self.assertTrue(all(n['ambiguous_contact'] for n in played))
        # An independent measurement can resolve the remaining candidate.
        pair = [dict(note(p), contacts=[(3, 5, .89), (None, 5, .86)]) for p in (60, 64)]
        played, _ = assign(pair)
        self.assertEqual([(n['string'], n['fret']) for n in played], [(3, 5), (2, 5)])
        self.assertEqual([n['vision_contact']['string'] for n in played], [3, None])

    def test_held_contact_cannot_be_reused_on_a_neighboring_string_until_release(self):
        for end in (.2, .8):
            events = [dict(note(60, 0, end), contacts=[(3, 5, .89)]),
                      dict(note(64, .2), contacts=[(3, 5, .89)])]
            played, _ = assign(events)
            self.assertEqual(played[0]['vision_contact']['string'], 3)
            if end == .2:
                self.assertIsNone(played[1]['vision_contact']['string'])
            else:
                self.assertNotIn('vision_contact', played[1])
                self.assertIn('ringing note', played[1]['contact_status'])

    def test_one_unison_contact_is_counted_only_on_the_matching_voice(self):
        played, dropped = assign([dict(note(64), contacts=[(2, 5, .89)]) for _ in range(2)])
        self.assertFalse(dropped)
        self.assertEqual([n['string'] for n in played if n.get('vision_contact')], [2])
        self.assertFalse(any(n.get('placement_conflict') for n in played))
        self.assertEqual(sum(n['vision_used'] for n in played), 1)


    def test_low(self):
        notes, dropped = assign([note(39)])
        self.assertFalse(notes)
        self.assertEqual(dropped[0]['pitch'], 39)

    def test_reassign_for_sustained_note(self):
        notes, dropped = assign([note(46), note(45, .24)])
        self.assertFalse(dropped)
        self.assertEqual(len({n['string'] for n in notes}), 2)

    def test_ring_out_ends_only_when_the_same_string_is_replayed(self):
        events = [note(40), note(45, .02), note(42, .25), note(43, .65)]
        notes, dropped = assign(events)
        self.assertFalse(dropped)
        self.assertEqual([(n['string'], n['end']) for n in notes],
                         [(6, .25), (5, 1), (6, .65), (6, 1)])
        for n in notes:
            self.assertEqual(n['candidates'][0], dict(string=n['string'], fret=n['fret']))

    def test_capo_uses_relative_frets(self):
        notes, dropped = assign([note(44), note(45), note(83), note(84)], capo=5)
        self.assertEqual([n['pitch'] for n in dropped], [44, 84])
        self.assertEqual([(n['string'], n['fret']) for n in notes], [(6, 0), (1, 14)])

    def test_stronger_note_wins_unplayable_collision(self):
        soft = dict(note(40), confidence=.2)
        notes, dropped = assign([soft, note(41, .02)])
        self.assertEqual([n['pitch'] for n in notes], [41])
        self.assertEqual(dropped[0]['pitch'], 40)

    def test_dense_chord(self):
        chord = [note(p, .005*i) for i, p in enumerate([40, 47, 52, 56, 59, 64])]
        notes, dropped = assign(chord)
        self.assertFalse(dropped)
        self.assertEqual([n['fret'] for n in notes], [0, 2, 2, 1, 0, 0])
        for n in notes:
            self.assertEqual(len(n['candidates']), 1)  # Other strings in use.

    def test_physical_range_preserves_sound_and_open_option(self):
        notes, _ = assign([dict(note(64), hand_range=(8, 10, .95))])
        self.assertEqual((notes[0]['string'], notes[0]['fret']), (3, 9))
        self.assertTrue(notes[0]['vision_used'])
        self.assertIn({'string': 1, 'fret': 0}, notes[0]['candidates'])
        self.assertEqual(notes[0]['placement_alternative'], {'string': 1, 'fret': 0})
        self.assertNotIn('vision_contact', notes[0])

    def test_uncertain_string_alone_cannot_end_an_independent_voice(self):
        events = [dict(note(60), contacts=[(None, 5, .9)]),
                  dict(note(62, .25), contacts=[(None, 7, .9)])]
        played, _ = assign(events)
        self.assertEqual(played[0]['end'], 1)
        self.assertNotEqual(played[0]['string'], played[1]['string'])
        self.assertTrue(any(n.get('placement_conflict') for n in played))

    def test_long_sustain_survives_when_another_string_is_available(self):
        for p, q in [(46, 45), (52, 54), (64, 65), (60, 62)]:
            notes, dropped = assign([note(p), note(q, .3)])
            self.assertFalse(dropped)
            self.assertEqual(notes[0]['end'], 1)
            self.assertNotEqual(notes[0]['string'], notes[1]['string'])

    def test_optional_voice_cannot_cut_a_long_sustain(self):
        notes, dropped = assign([note(40), dict(note(42, .3), recovered=True, confidence=.3)])
        self.assertEqual(notes[0]['end'], 1)
        self.assertEqual(dropped[0]['pitch'], 42)

    def test_sustains_constrain_the_shape_until_release(self):
        for t in (.056, .5):
            played, dropped = assign([note(41), note(83, t)])
            self.assertFalse(dropped)
            self.assertEqual(played[0]['end'], t)
            self.assertTrue(played[0]['damped'])
            self.assertEqual(played[0]['detected_end'], 1)
        played, dropped = assign([note(41), dict(note(83, .3), recovered=True)])
        self.assertEqual(played[0]['end'], 1)
        self.assertEqual(dropped[0]['pitch'], 83)

    def test_barres_and_independent_fingers(self):
        from tabthat.fingering import playable_shape
        self.assertTrue(playable_shape((1, 1, 2, 3, 3, 1)))
        self.assertTrue(playable_shape((1, 2, None, 3, 4, 1)))
        self.assertFalse(playable_shape((1, 2, 0, 3, 4, 1)))
        played, dropped = assign([note(p) for p in (41, 47, 53, 59, 64, 70)])
        self.assertEqual(len(played), 5)
        self.assertEqual(len(dropped), 1)

    def test_one_hand_range_cannot_truncate_sustained_bass(self):
        for t in (.056, .3):
            for confidence in (.8, .98):
                played, dropped = assign([note(47), dict(note(48, t), hand_range=(1, 4.5, confidence))])
                self.assertFalse(dropped)
                self.assertTrue(played[1]['vision_used'])
                self.assertEqual([n['end'] for n in played], [1, 1])

    def test_guided_release_requires_support_on_both_attacks(self):
        second = dict(note(48, .3), contacts=[(5, 3, .98)])
        played, _ = assign([note(47), second])
        self.assertEqual(played[0]['end'], 1)
        played, _ = assign([dict(note(47), contacts=[(5, 2, .97)]), second])
        self.assertEqual(played[0]['end'], .3)
        self.assertEqual(played[0]['audio_end'], 1)
        self.assertEqual(played[0]['audio_position'], dict(string=6, fret=7))

    def test_contact_after_rest_and_conflicting_chord(self):
        contact = dict(contacts=[(2, 5, .98)], hand_range=(4, 7.5, .97))
        played, _ = assign([note(83, 0, .5), dict(note(64, 1.5, 2), **contact)])
        self.assertEqual((played[1]['string'], played[1]['fret']), (2, 5))
        chord, review = assign([note(83), dict(note(64), **contact)])
        self.assertEqual([(n['string'], n['fret']) for n in chord], [(2, 5)])
        self.assertEqual([n['pitch'] for n in review], [83])
        chord, review = assign([note(83), dict(note(64), **dict(contact, hand_range=(4, 7.5, .65)))])
        self.assertEqual([n['pitch'] for n in review], [83])
        self.assertEqual(chord[0]['fret'], 5)
        chord, _ = assign([note(83), dict(note(64), **dict(contact, inferred_range=True))])
        self.assertTrue(chord[0]['placement_conflict'])
        self.assertIn('string 2, fret 5', chord[0]['vision_evidence'])

    def test_shift_invariant_strum_window_and_chained_attacks(self):
        from tools.evaluate import chord_indices
        from tabthat.pipeline import render
        for offset in (0, .5, 12.34):
            for dt in (.054, .055, .056):
                together = dt <= .055
                first = note(40, offset, offset+1)
                second = note(41, offset+dt, offset+1)
                _, dropped = assign([first, second])
                self.assertEqual(len(dropped), int(together))
                pair, _ = assign([first, dict(second, pitch=45)])
                self.assertEqual(render(pair, [])['notes'][1]['column'], int(not together))
                indices = chord_indices([dict(n, start_s=n['start']) for n in pair])
                self.assertEqual(bool(indices), together)
        played, dropped = assign([note(40), note(45, .04), note(41, .08)])
        self.assertFalse(dropped)
        self.assertEqual([n['column'] for n in render(played, [])['notes']], [0, 0, 1])
