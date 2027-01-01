import unittest

from experiments.timing_evaluation import (
    auc_matched_faster, build_plan, expected_hit, summarize, valid_observation,
)
from workloads.generator import token_ids


class WordTokenizer:
    def apply_chat_template(self, messages, **kwargs):
        return ["template"] + messages[0]["content"].split() + ["generation"]


class TimingEvaluationTests(unittest.TestCase):
    config = {"seed": 42, "block_size": 64, "context_limit": 4096,
              "max_output_tokens": 8, "warmup_requests": 2}

    def test_paired_plan_is_balanced_and_reproducible(self):
        tok = WordTokenizer()
        plan = build_plan(self.config, tok, 0, 10)
        self.assertEqual(plan, build_plan(self.config, tok, 0, 10))
        self.assertNotEqual(plan, build_plan(self.config, tok, 1, 10))
        blocks = set()
        requests = list(plan["warmups"])
        self.assertEqual(len(plan["trials"]), 20)
        self.assertEqual(sum(t["matched"] for t in plan["trials"] if t["position"] == 0), 5)
        for i in range(10):
            self.assertEqual({t["matched"] for t in plan["trials"] if t["pair"] == i}, {True, False})
        for t in plan["trials"]:
            requests.append(t["prime"])
            if t["matched"]:
                self.assertEqual(t["prime"]["messages"], t["probe"]["messages"])
            else:
                requests.append(t["probe"])
        for r in requests:
            ids = token_ids(tok, r["messages"])
            self.assertEqual(len(ids), plan["input_tokens"])
            first_block = tuple(ids[:64])
            self.assertNotIn(first_block, blocks)
            blocks.add(first_block)

    def test_control_expectations_and_observation_validation(self):
        for policy in ("A", "B", "C"):
            for match in (False, True):
                for role in ("prime", "probe"):
                    hit = policy == "B" and match and role == "probe"
                    self.assertEqual(expected_hit(policy, match, role), hit)
                    row = {"status": "ok", "input_tokens": 830, "ttft_ms": 50., "latency_ms": 150.}
                    counts = {"backend_completed": 1, "backend_aborted_or_error": 0,
                              "cached_tokens": 768 if hit else 0}
                    self.assertTrue(valid_observation(row, {"input_tokens": 830}, counts,
                                                      policy, match, role))
                    counts["cached_tokens"] = 0 if hit else 768
                    self.assertFalse(valid_observation(row, {"input_tokens": 830}, counts,
                                                       policy, match, role))

    def test_auc_ties_and_direction(self):
        self.assertEqual(auc_matched_faster([1, 2], [3, 4]), 1)
        self.assertEqual(auc_matched_faster([3, 4], [1, 2]), 0)
        self.assertEqual(auc_matched_faster([1, 2], [1, 2]), .5)
        with self.assertRaises(ValueError):
            auc_matched_faster([], [1])

    def test_summary_pair_effect_and_auc(self):
        rows = [{"policy": "B", "repeat": 0, "pair": i, "role": "probe",
                 "matched": matched, "ttft_ms": value}
                for i, (m, u) in enumerate([(10, 30), (20, 40)])
                for matched, value in [(True, m), (False, u)]]
        summary = summarize(rows)[0]
        self.assertEqual(summary["paired_ttft_difference_median_ms"], 20)
        self.assertEqual(summary["auc_matched_faster"], 1)
        with self.assertRaises(ValueError):
            summarize(rows[:-1])


if __name__ == "__main__":
    unittest.main()
