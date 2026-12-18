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
        notes, dropped = assign([note(46), note(45, .3)])
        self.assertFalse(dropped)
        self.assertEqual(len({n['string'] for n in notes}), 2)
