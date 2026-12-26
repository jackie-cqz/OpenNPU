import unittest

from reference import Beat, reference, vectors
from run_validation import check_trace


class ReferenceTests(unittest.TestCase):
    def test_wire_format(self):
        self.assertEqual(Beat(reset=True).word(), 0x08000000)
        self.assertEqual(Beat(-128, -1, 127, valid=True, first=True).word(), 0x037FFF80)
        self.assertEqual(Beat(1, 2, -2, valid=True, last=True).word(), 0x05FE0201)
        with self.assertRaises(ValueError):
            Beat(128).word()

    def test_known_dot_products(self):
        outputs = list(reference(vectors(1201)))
        # Two identical dots with and without a bubble, then signed extremes.
        self.assertEqual(outputs[:3], [(8, 1, -14), (12, 1, -14), (15, 128, -32512)])
        self.assertIn((4194304, -4161536), [(x, y) for _, x, y in outputs])

    def test_reset_cancels_pending_and_clears_accumulators(self):
        stream = [Beat(7, 7, 7, valid=True, first=True, last=True),
                  Beat(), Beat(), Beat(), Beat(reset=True),
                  Beat(-7, 3, -1, valid=True, last=True)] + [Beat()] * 4
        self.assertEqual(list(reference(stream)), [(9, -21, 7)])

    def test_missing_drain(self):
        with self.assertRaises(ValueError):
            list(reference([Beat(1, 1, 1, valid=True, first=True, last=True)]))

    def test_trace_faults(self):
        expected = ["8 1 -14", "END 13"]
        check_trace(expected.copy(), expected)
        for bad in (["8 0 -14", "END 13"], ["8 1 -13", "END 13"],
                    ["9 1 -14", "END 13"], ["END 13"], [expected[0], *expected],
                    expected[:-1], [*expected, "13 0 0"]):
            with self.subTest(trace=bad), self.assertRaises(ValueError):
                check_trace(bad, expected)


if __name__ == "__main__":
    unittest.main()
