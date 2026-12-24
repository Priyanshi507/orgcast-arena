import asyncio
import unittest

from software_futures.taskset import (
    SPLIT_AT,
    split_of,
    SoftwareFuturesConfig,
    SoftwareFuturesTaskset,
    brier_reward,
    build_prompt,
    load_rows,
    parse_probability,
)


class ParseAndRewardTest(unittest.TestCase):
    def test_last_tag_wins_and_out_of_range_is_rejected(self):
        self.assertEqual(parse_probability("<probability>0.2</probability> then <probability>.65</probability>"), 0.65)
        self.assertIsNone(parse_probability("<probability>1.5</probability>"))
        self.assertIsNone(parse_probability("I think 70%"))

    def test_reward_is_one_minus_brier_and_zero_without_an_answer(self):
        self.assertAlmostEqual(brier_reward(0.8, True), 0.96)
        self.assertAlmostEqual(brier_reward(0.8, False), 0.36)
        self.assertEqual(brier_reward(None, True), 0.0)
        self.assertEqual(brier_reward(1.0, True), 1.0)


class DataTest(unittest.TestCase):
    rows = load_rows()

    def test_splits_are_disjoint_by_date(self):
        train = list(SoftwareFuturesTaskset(SoftwareFuturesConfig(split="train")).load())
        test = list(SoftwareFuturesTaskset(SoftwareFuturesConfig(split="test")).load())
        self.assertEqual(len(train) + len(test), sum(split_of(r) is not None for r in self.rows))
        self.assertFalse({t.data.id for t in train} & {t.data.id for t in test})

    def test_no_training_label_is_settled_inside_the_test_period(self):
        train = [r for r in self.rows if split_of(r) == "train"]
        self.assertTrue(train)
        self.assertTrue(all(r["resolve_at"] <= SPLIT_AT for r in train))
        self.assertTrue(all(r["asked_at"] >= SPLIT_AT for r in self.rows if split_of(r) == "test"))

    def test_prompt_never_contains_the_outcome_and_anchor_can_be_hidden(self):
        row = self.rows[0]
        shown, hidden = build_prompt(row, True), build_prompt(row, False)
        self.assertIn("statistical estimate", shown)
        self.assertNotIn("statistical estimate", hidden)
        for text in (shown, hidden):
            self.assertNotIn("outcome", text)
            self.assertNotIn("merged_at", text)

    def test_every_row_resolves_fourteen_days_after_it_was_asked(self):
        from datetime import datetime, timedelta
        for r in self.rows[:500]:
            asked = datetime.fromisoformat(r["asked_at"].replace("Z", "+00:00"))
            resolved = datetime.fromisoformat(r["resolve_at"].replace("Z", "+00:00"))
            self.assertEqual(resolved - asked, timedelta(days=14))


class ValidateTest(unittest.TestCase):
    def test_gold_answer_scores_full_marks(self):
        task = next(iter(SoftwareFuturesTaskset(SoftwareFuturesConfig(split="test")).load()))
        self.assertTrue(asyncio.run(task.validate(None)))


if __name__ == "__main__":
    unittest.main()


class DataPathTest(unittest.TestCase):
    def test_a_benchmark_month_loads_as_test_questions(self):
        import gzip, json, os, tempfile
        row = dict(load_rows()[0])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "2027-01.jsonl.gz")
            with gzip.open(path, "wt") as f:
                f.write(json.dumps(row) + "\n")
            tasks = list(SoftwareFuturesTaskset(SoftwareFuturesConfig(split="test", data_path=path)).load())
            self.assertEqual([t.data.id for t in tasks], [row["id"]])
