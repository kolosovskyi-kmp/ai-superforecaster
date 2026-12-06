import unittest
from types import SimpleNamespace

from binary_evidence import evidence_arm


def q(qid, **kwargs):
    return SimpleNamespace(**{
        "question_type": "binary", "tournament_slugs": ["minibench"],
        "id_of_question": qid, "open_time": "2026-12-07T00:00:00Z", **kwargs,
    })


class BinaryEvidenceTests(unittest.TestCase):
    def test_assignment_is_per_question_not_project_alias_or_retry(self):
        for i in range(20):
            self.assertEqual(evidence_arm(q(i)), evidence_arm(
                q(i, tournament_slugs=["minibench-2026-12-14", "fall-futureeval-2026"])))
        self.assertEqual({evidence_arm(q(i)) for i in range(20)}, {"matched", "control"})

    def test_only_future_in_window_binary_competition_questions(self):
        for changes in [
            {"open_time": "2026-12-07T00:30:00+02:00"}, {"open_time": None},
            {"open_time": "2027-01-07T00:00:00Z"}, {"question_type": "discrete"},
            {"tournament_slugs": ["bot-testing-area"]}, {"tournament_slugs": []},
            {"id_of_question": None},
        ]:
            with self.subTest(changes=changes):
                self.assertIsNone(evidence_arm(q(5, **changes)))
