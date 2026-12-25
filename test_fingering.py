import unittest
from fingering import assign


def note(pitch, start=0, end=1):
    return dict(pitch=pitch, start=start, end=end, confidence=.9)


class FingeringTests(unittest.TestCase):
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

    def test_hint_preserves_recovered_voice(self):
        events = [note(40), note(46), dict(note(63), recovered=True, confidence=.3)]
        guided, _ = assign([dict(n, hand_range=(7, 10.5, .95)) for n in events])
        self.assertEqual([n['pitch'] for n in guided], [40, 46, 63])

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

    def test_vision_soft_prior_preserves_sound_and_open_option(self):
        notes, _ = assign([dict(note(64), hand_range=(8, 10, .95))])
        self.assertEqual((notes[0]['string'], notes[0]['fret']), (3, 9))
        self.assertTrue(notes[0]['vision_used'])
        self.assertIn({'string': 1, 'fret': 0}, notes[0]['candidates'])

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
        from fingering import playable_shape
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
        chord, _ = assign([note(83), dict(note(64), **contact)])
        self.assertTrue(chord[0]['placement_conflict'])
        self.assertIn('string 2, fret 5', chord[0]['vision_evidence'])

    def test_shift_invariant_strum_window_and_chained_attacks(self):
        from evaluate import chord_indices
        from pipeline import render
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
