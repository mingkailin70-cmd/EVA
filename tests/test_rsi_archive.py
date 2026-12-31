import json
import unittest

from qa.rsi_archive import archive


def sample(revision="a", sources="1", matched=0, **extra):
    n = len(sources)
    return json.dumps(dict(
        revision=revision*64, source_sha256={f"PRIVATE-{k}.jsonl":k*64 for k in sources},
        routes=dict(planned=2, attempted=n, route_trials=n, route_matches=matched, executed=0, verified=0),
        passage_checks=dict(planned=1, attempted=1, exact_matches=1),
        length_controls=dict(planned=1, attempted=0, checks=[]), **extra)).encode()


class Archive(unittest.TestCase):
    def test_prefix_order_duplicates_and_redaction(self):
        first = sample(user="PRIVATE DATA")
        last = sample(sources="12", matched=1, prompt="PRIVATE DATA")
        result = archive([last, first, first])
        self.assertEqual(result, archive([first,last]))
        self.assertNotIn("PRIVATE",json.dumps(result))
        self.assertFalse(result["activation_allowed"])
        metric = result["issues"]["route_mismatch"]
        self.assertEqual((metric["affected_versions"],metric["observations"],metric["failed_observations"]),
                         (1,2,1))
        self.assertIsNone(metric["proposed_experiment"])

    def test_recurrence_and_missing_measurements(self):
        result = archive([sample(),sample("b","2")])
        self.assertTrue(result["issues"]["route_mismatch"]["proposed_experiment"])
        for key in ("draft_context_missing","length_overrun"):
            self.assertEqual(result["issues"][key]["measured_versions"],0)

    def test_cannot_replace_failures_or_relabel_source(self):
        for bad in (sample("b"), sample(sources="23"), sample(sources="12",matched=2),
                    sample(matched=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                archive([sample(),bad])

    def test_reject_unsafe_and_inconsistent_input(self):
        for bad in (sample(entries_changed=1),sample(matched=True),sample(matched=2),
                    sample(conversation_checks=dict(missing_context_ids=[1,1],
                                                    draft_observed=2,draft_required=2))):
            with self.assertRaises(ValueError):
                archive([bad])
