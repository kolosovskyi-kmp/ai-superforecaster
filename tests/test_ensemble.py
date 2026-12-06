import math
import unittest

from superforecaster import calibrate_probability, weighted_log_odds


class EnsembleMathTests(unittest.TestCase):
    def test_equal_probabilities_are_unchanged(self):
        self.assertAlmostEqual(weighted_log_odds([0.7, 0.7], [1, 2]), 0.7)

    def test_opposite_probabilities_cancel_in_log_odds(self):
        self.assertAlmostEqual(weighted_log_odds([0.2, 0.8], [1, 1]), 0.5)

    def test_higher_weight_moves_pool_toward_that_forecast(self):
        pooled = weighted_log_odds([0.2, 0.8], [1, 3])
        self.assertTrue(0.5 < pooled < 0.8)

    def test_calibration_shrinks_extremes_but_preserves_direction(self):
        self.assertTrue(0.5 < calibrate_probability(0.8) < 0.8)
        self.assertTrue(0.2 < calibrate_probability(0.2) < 0.5)
        self.assertTrue(math.isclose(calibrate_probability(0.5), 0.5))

    def test_invalid_input_rejected(self):
        with self.assertRaises(ValueError):
            weighted_log_odds([], [])



class EvidencePromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_trial_changes_only_matched_research_and_base_rate_with_same_call_count(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from binary_evidence import RESEARCH_NOTE, ROLE_NOTE
        from superforecaster import EnsembleFutureEvalBot, ROLES

        for qid, matched in ((1, True), (3, False)):
            with self.subTest(qid=qid):
                model = SimpleNamespace(invoke=AsyncMock(return_value="Probability: 60%"))
                bot = SimpleNamespace(
                    _concurrency_limiter=asyncio.Semaphore(1),
                    get_llm=lambda name, *args: "research-model" if name == "researcher" else model,
                )
                question = SimpleNamespace(
                    id_of_question=qid, question_type="binary", tournament_slugs=["minibench"],
                    open_time="2026-12-08T12:00:00Z", question_text="Synthetic question?",
                    page_url="https://example.org/question", background_info="", fine_print="",
                    resolution_criteria="Published by the deadline",
                )
                with patch("superforecaster.search_web", new_callable=AsyncMock,
                           return_value="archived evidence") as search:
                    brief = await EnsembleFutureEvalBot.run_research(bot, question)
                search.assert_awaited_once()
                self.assertEqual(RESEARCH_NOTE in search.await_args.args[0], matched)
                for role in ROLES:
                    _, p, _ = await EnsembleFutureEvalBot._role_forecast(bot, question, brief, role)
                    self.assertEqual(ROLE_NOTE in model.invoke.await_args.args[0],
                                     matched and role.name == "base-rate")
                    self.assertAlmostEqual(p, 0.6)
                self.assertEqual(model.invoke.await_count, 4)


if __name__ == "__main__":
    unittest.main()
