import unittest

from tools.benchmark_models import compare, matches


class BenchmarkTests(unittest.TestCase):
    def test_repeated_pitch_matches_once_inclusive_at_fifty_ms(self):
        left = [(.10, 50), (.05, 50), (.01, 60)]
        right = [(.07, 50), (0., 50), (.01, 61)]
        self.assertEqual(matches(left, right), 2)
        self.assertEqual(matches(left, right[:1]), 1)
        self.assertEqual(matches([(.0501, 50)], [(0., 50)]), 0)

    def test_no_annotation_means_agreement_only(self):
        models = {'tabthat': lambda _: [(0, 50)], 'nano': lambda _: [(0, 50)]}
        result = compare(None, None, models)
        self.assertEqual(result['shared'], 1)
        self.assertIsNone(result['nano']['hits'])
        self.assertIsNone(result['expected'])
        self.assertEqual(compare(None, [], models)['nano']['hits'], 0)
