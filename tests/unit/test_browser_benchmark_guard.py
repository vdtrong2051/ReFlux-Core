import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from c4b_benchmark_guard import hidden_overlaps, classify, retry_allowed, exact_page


def event(t, state, focused=False):
    return dict(at_ms=t, state=state, focused=focused)


class EnvironmentPolicyTests(unittest.TestCase):
    def test_hidden_overlap(self):
        self.assertEqual(
            hidden_overlaps(
                [event(0, "visible"), event(200, "hidden"), event(350, "visible")], 100, 400
            ),
            [dict(start_ms=200, end_ms=350, duration_ms=150)],
        )

    def test_focus_not_hidden(self):
        self.assertEqual(
            hidden_overlaps([event(0, "visible", True), event(200, "visible")], 100, 400), []
        )

    def test_hidden_before_or_after(self):
        self.assertEqual(
            hidden_overlaps(
                [event(0, "hidden"), event(99, "visible"), event(651, "hidden")], 100, 400
            ),
            [],
        )

    def test_hidden_spans_final_draw(self):
        self.assertEqual(
            hidden_overlaps([event(0, "visible"), event(450, "hidden")], 100, 400),
            [dict(start_ms=450, end_ms=650, duration_ms=200)],
        )

    def test_missing_or_bad_trace(self):
        for rows in (
            [],
            [event(200, "visible")],
            [event(0, "visible"), event(-1, "hidden")],
            [event(0, "unknown")],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                hidden_overlaps(rows, 100, 400)

    def test_classification(self):
        self.assertEqual(classify({"receipt": True}, {"draw": True}, []), "PASS")
        self.assertEqual(classify({"receipt": True}, {"draw": False}, []), "FAIL")
        self.assertEqual(classify({"receipt": True}, {"draw": False}, [1]), "INVALID")
        self.assertEqual(classify({"receipt": True}, {"draw": True}, [1]), "INVALID")
        self.assertEqual(classify({"receipt": False}, {"draw": False}, [1]), "FAIL")

    def test_retry_bounded(self):
        self.assertEqual(
            [retry_allowed("INVALID", i) for i in range(1, 5)], [True, True, False, False]
        )
        self.assertFalse(retry_allowed("FAIL", 1))
        self.assertFalse(retry_allowed("PASS", 1))

    def test_exact_target(self):
        url = "http://127.0.0.1:8767/?acceptance=1"
        wanted = {"type": "page", "url": url, "id": "wanted"}
        self.assertEqual(
            exact_page(
                [{"type": "page", "url": "https://example.com", "id": "wrong"}, wanted], url
            ),
            wanted,
        )
        self.assertIsNone(exact_page([], url))
        with self.assertRaises(ValueError):
            exact_page([wanted, wanted], url)
