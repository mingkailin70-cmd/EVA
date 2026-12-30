import json
import unittest
from contextlib import nullcontext
from unittest.mock import patch
import project_port as pp
from agent_loop import AgentLoop


class ReviewRecovery(unittest.TestCase):
    def run_review(self, sequence, goal=pp.REVIEW_GOAL):
        binding = pp.Binding(None, None, "g", goal, "核对项目与待办", "今天")
        frames = []
        def plan(frame, stop):
            frames.append(frame)
            tool = sequence[len(frames)-1]
            return json.dumps({"tool":tool, "args":{"scope":"今天"} if tool.startswith("tasks.") else {}}
                              if tool else {"finish":True})
        loop = AgentLoop(None, plan, goal_grant=lambda *_: lambda: nullcontext(binding))
        with patch.object(pp, "ProjectPort") as port, patch.object(loop._tools, "call", return_value=({}, {})) as read:
            port.return_value.call.return_value = ({}, {"conflicts":[], "summaries":[]})
            result, code = loop.run("a","review_retry_01",binding.question,"inspect","今天",goal)
        return result, code, frames, read.call_count, port.return_value.call.call_count

    def test_correct_early_finish_without_replaying_project(self):
        result, code, frames, reads, project = self.run_review([pp.SUMMARY,pp.PREVIEW,"","tasks.list",""])
        self.assertEqual((code,reads,project,result["writes"]),(200,1,2,0))
        self.assertEqual(set(frames[3]["tools"]),{"tasks.list","tasks.conflicts"})
        self.assertEqual(frames[3]["reviewProgress"]["correction"]["code"],"missing_evidence")

    def test_report_conflicts_cannot_substitute_for_list(self):
        result, code, frames, reads, project = self.run_review(
            ["tasks.conflicts",pp.SUMMARY,pp.PREVIEW,"","tasks.list"],pp.REPORT_GOAL)
        self.assertEqual((code,reads,project),(200,2,2))
        self.assertTrue(frames[3]["reviewProgress"]["missingOneOf"])
        self.assertEqual(set(frames[4]["tools"]),{"tasks.list"})

    def test_second_premature_finish_rejects_without_reads(self):
        result, code, frames, reads, project = self.run_review(["",""])
        self.assertEqual((code,len(frames),reads,project),(422,2,0,0))
        self.assertEqual(result["reason"],"review_evidence_missing")
        self.assertNotIn(pp.PREVIEW,frames[1]["tools"])

    def test_correction_cannot_skip_dependency_or_repeat_a_read(self):
        for sequence, reads in [(["",pp.PREVIEW],0),([pp.SUMMARY,"",pp.SUMMARY],1)]:
            with self.subTest(sequence=sequence):
                result, code, frames, agenda, project = self.run_review(sequence)
                self.assertEqual((code,agenda,project,result["writes"]),(422,0,reads,0))
                self.assertEqual(result["observations"],[])
