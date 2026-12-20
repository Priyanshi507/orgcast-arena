import io
import tempfile
import urllib.error
import unittest
from unittest import mock
from pathlib import Path

from arena import modeltest


def rows(n):
    return [{"id": f"o/r#{i}@2026-11-25", "outcome": i % 2 == 0, "anchor": 0.6, "repo_rate": 0.5} for i in range(n)]


def parse(text):
    return float(text) if text not in ("", "none") else None


class ModelTestTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def go(self, post, budget=100, models=("a/m:free",)):
        return modeltest.run(rows(6), list(models), {"openrouter": "k", "groq": "g"}, self.dir, lambda r: r["id"], "sys",
                             parse, budget, 60, post=post, workers=2, per_minute=6000, log=lambda *_: None,
                             sleep=lambda s: None)

    def test_sample_is_stable_and_sized(self):
        rs = rows(50)
        self.assertEqual(modeltest.sample(rs, 10), modeltest.sample(list(reversed(rs)), 10))
        self.assertEqual(len(modeltest.sample(rs, 10)), 10)

    def test_resumes_without_asking_twice(self):
        asked = []
        post = lambda m, s, p, k: (asked.append(p), ("0.7", "stop"))[1]
        self.go(post, budget=4)
        self.assertEqual(len(asked), 4)
        self.go(post)
        self.assertEqual(len(asked), 6)
        self.assertEqual(len(modeltest.load_results(self.dir / "a-m-free.jsonl")), 6)

    def test_daily_cap_stops_and_failures_are_retried_later(self):
        def capped(m, s, p, k):
            raise modeltest.DailyCapReached("free-models-per-day")
        self.go(capped)
        self.assertFalse((self.dir / "a-m-free.jsonl").exists())

        def flaky(m, s, p, k):
            if p.endswith("#1@2026-11-25"):
                raise RuntimeError("HTTP 502")
            return "0.4", "stop"
        counts = self.go(flaky)
        self.assertEqual((counts["saved"], counts["failed"]), (5, 1))

    def test_daily_cap_stops_only_that_model(self):
        def post(m, s, p, k):
            if m.startswith("groq:"):
                raise modeltest.DailyCapReached("requests per day (RPD)")
            return "0.5", "stop"
        self.go(post, models=("groq:openai/gpt-oss-120b", "a/m:free"))
        self.assertEqual(len(modeltest.load_results(self.dir / "a-m-free.jsonl")), 6)
        self.assertFalse((self.dir / "groq-openai-gpt-oss-120b.jsonl").exists())

    def test_refusal_stops_the_model_after_one_call(self):
        calls = []
        def post(m, s, p, k):
            calls.append(p)
            raise modeltest.Refused("HTTP 403: error code: 1010")
        self.go(post, budget=6)
        self.assertLessEqual(len(calls), 2)

    def test_minute_limit_is_retried(self):
        calls = []
        def post(m, s, p, k):
            calls.append(p)
            if len(calls) == 1:
                raise modeltest.RateLimited("tokens per minute")
            return "0.5", "stop"
        counts = self.go(post)
        self.assertEqual((counts["saved"], counts["failed"]), (6, 0))

    def test_provider_prefix(self):
        self.assertEqual(modeltest.provider("groq:qwen/qwen3.8-27b"), ("groq", "qwen/qwen3.8-27b"))
        self.assertEqual(modeltest.provider("z-ai/glm-5.3:free"), ("openrouter", "z-ai/glm-5.3:free"))
        self.assertEqual(modeltest.keys_from({"GROQ_API_KEY": " x "})["groq"], "x")
        said = []
        self.assertEqual(modeltest.keys_from({"GROQ_API_KEY": "gsk_a\n-H x"}, log=said.append)["groq"], "")
        self.assertIn("gsk_", said[0])
        self.assertEqual(modeltest.provider("gemini:gemini-3.1-flash-lite"), ("gemini", "gemini-3.1-flash-lite"))

    def test_model_without_key_is_skipped(self):
        asked = []
        self.go(lambda m, *a: (asked.append(m), ("0.5", "stop"))[1], models=("a/m:free", "gemini:g"))
        self.assertEqual(set(asked), {"a/m:free"})

    def test_gemini_daily_quota_is_a_daily_cap(self):
        body = b'{"error": {"code": 429, "details": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}}'
        error = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(body))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(modeltest.DailyCapReached):
                modeltest.chat_post("gemini:g", "s", "p", {"gemini": "k"})

    def test_summary_scores_missing_probability_as_one(self):
        def post(m, s, p, k):
            i = int(p.split("#")[1].split("@")[0])
            return ("none" if i == 1 else "1.0" if i % 2 == 0 else "0.0"), "stop"
        self.go(post)
        t = modeltest.summarize(["a/m:free"], self.dir, 6)[0]
        self.assertEqual((t["asked"], t["no_probability"]), (6, 1))
        self.assertAlmostEqual(t["brier_answered"], 0.0)
        self.assertAlmostEqual(t["brier_env"], 1 / 6)

    def test_section_is_replaced_in_place(self):
        readme = self.dir / "README.md"
        readme.write_text("# x\n\n## License\n")
        modeltest.write_section(readme, "first")
        modeltest.write_section(readme, "second")
        text = readme.read_text()
        self.assertEqual(text.count(modeltest.START), 1)
        self.assertIn("second", text)
        self.assertNotIn("first", text)

    def test_limiter_spaces_requests(self):
        t = [0.0]
        slept = []
        lim = modeltest.Limiter(30, clock=lambda: t[0], sleep=slept.append)
        for _ in range(3):
            lim.wait()
        self.assertEqual(slept, [2.0, 4.0])


if __name__ == "__main__":
    unittest.main()
