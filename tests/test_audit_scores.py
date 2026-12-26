import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import audit_scores


NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


def question(qid, days=1):
    return {"id": qid, "actual_resolve_time": (NOW - timedelta(days=days)).isoformat(),
            "my_forecasts": {"latest": {"forecast_values": [0.2, 0.8]},
                             "score_data": {"spot_peer_score": 4.0}}}


def post(pid, days=1):
    return {"id": pid, "question": question(pid * 10, days)}


def convert(post):
    return [SimpleNamespace(question_id=q["id"],
                            actual_resolve_time=datetime.fromisoformat(q["actual_resolve_time"]))
            for q in audit_scores.post_questions(post)]


class BulkReviewTests(unittest.TestCase):
    def run_review(self, *pages, progress=None, user_id=audit_scores.BOT_ID):
        read = Mock(side_effect=[{"id": user_id}, *pages])
        with patch.object(audit_scores, "PAGE_SIZE", 2):
            rows, meta = audit_scores.collect("fake", convert, now=NOW, read=read,
                                              pause=Mock(), progress=progress)
        return rows, meta, read

    def test_bulk_pagination_has_private_scores_and_actual_cutoff(self):
        group = {"id": 3, "group_of_questions": {"questions": [question(31), question(32)]}}
        conditional = {"id": 4, "conditional": {"question_yes": question(41),
                                                 "question_no": question(42, 31)}}
        progress = Mock()
        rows, meta, read = self.run_review(
            {"results": [post(1), post(2, 31)], "next": "ignored"},
            {"results": [group, conditional], "next": "ignored"},
            {"results": []}, progress=progress)
        self.assertTrue(meta["complete"])
        self.assertEqual([r.question_id for r in rows], [10, 31, 32, 41])
        self.assertEqual(meta["posts_read"], 4)
        self.assertEqual(read.call_count, 4)  # identity + 3 pages, no per-post requests
        self.assertEqual(progress.call_count, 2)
        params = parse_qs(urlparse(read.call_args_list[1].args[0]).query)
        self.assertEqual(params["with_cp"], ["true"])
        self.assertEqual(params["forecaster_id"], [str(audit_scores.BOT_ID)])
        self.assertEqual(params["statuses"], ["resolved"])

    def test_rate_limit_keeps_verified_first_page_and_is_incomplete(self):
        exc = RuntimeError("HTTP 429")
        exc.http_status = 429
        rows, meta, _ = self.run_review({"results": [post(1), post(2)]}, exc)
        self.assertFalse(meta["complete"])
        self.assertEqual(meta["http_status"], 429)
        self.assertEqual(len(rows), 2)

    def test_missing_private_score_fields_are_not_unscored(self):
        broken = post(2)
        del broken["question"]["my_forecasts"]["score_data"]
        rows, meta, _ = self.run_review({"results": [post(1), broken]})
        self.assertFalse(meta["complete"])
        self.assertEqual(len(rows), 1)
        self.assertIn("private forecast/score fields", meta["error"])

    def test_explicit_empty_scores_are_valid(self):
        unscored = post(1)
        unscored["question"]["my_forecasts"]["score_data"] = {}
        rows, meta, _ = self.run_review({"results": [unscored]}, {"results": []})
        self.assertTrue(meta["complete"])
        self.assertEqual(len(rows), 1)

    def test_duplicate_page_fails_instead_of_silently_skipping(self):
        rows, meta, _ = self.run_review({"results": [post(1), post(2)]},
                                       {"results": [post(2)]})
        self.assertFalse(meta["complete"])
        self.assertEqual(len(rows), 2)
        self.assertIn("Duplicate post", meta["error"])

    def test_wrong_identity_does_not_read_forecasts(self):
        rows, meta, read = self.run_review(user_id=123)
        self.assertFalse(meta["complete"])
        self.assertEqual(rows, [])
        read.assert_called_once()

    def test_time_budget_stops_before_another_page(self):
        read = Mock(side_effect=[{"id": audit_scores.BOT_ID}, {"results": [post(1), post(2)]}])
        with patch.object(audit_scores, "PAGE_SIZE", 2):
            rows, meta = audit_scores.collect("fake", convert, now=NOW, read=read,
                                              pause=Mock(), clock=Mock(side_effect=[0, 1, 361]))
        self.assertFalse(meta["complete"])
        self.assertEqual(len(rows), 2)
        self.assertIn("time budget", meta["error"])
        self.assertEqual(read.call_count, 2)
