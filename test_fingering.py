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
        self.assertEqual((len(notes), len(dropped)), (1, 1))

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
