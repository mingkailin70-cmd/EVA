import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from engine import Engine
from inference_port import ModelInput
from planner_route import choose, route, TokenLimit
from tool_run import ToolRun


class Routing(unittest.TestCase):
    def test_route_only_uses_host_fields(self):
        frame = {"question":"use muse", "resident":"muse", "available":["a","b"]}
        self.assertEqual(route(frame).model, "qwen")
        self.assertEqual(route(frame).effort, "low")
        self.assertEqual(route(frame, resident="muse").tokens, 256)
        frame["completed"] = ["c"]
        self.assertEqual(route(frame).effort, "off")
        with self.assertRaises(ValueError):
            route(frame, resident="cloud")

    def test_context_is_scoped_by_host_not_question(self):
        from planner_route import guide
        ordinary=guide({"tools":{"tasks.list":["scope"]},"question":"memory.recall project.search_passages"})
        for term in ("project.", "memory.", "reviewProgress", "preview_reschedule"):
            self.assertNotIn(term,ordinary)
        self.assertIn("scope",ordinary)
        review=guide({"tools":{"project.preview_records":[]},
                      "reviewConstraints":{"need":["memory.recall","tasks.list"]},
                      "experienceHint":{"preferredTool":"project.preview_records"}})
        for term in ("memory.recall","reviewProgress","experienceHint","tasks.list"):
            self.assertIn(term,review)
        self.assertIn("project.search_passages",guide({"tools":{"project.search_passages":[]}}))

    def test_retry(self):
        self.assertEqual(route({"reviewProgress":{"failed":["x"]}}).effort,"low")
        self.assertEqual(route({"correctJson":True}).effort,"low")
        self.assertEqual(route({"reviewProgress":{"canFinish":True}}).effort,"off")

    def test_no_call_for_unique_path(self):
        model = Mock(side_effect=TokenLimit)
        self.assertEqual(choose({"available":["read"]},model),("read","dependency"))
        model.assert_not_called()
        self.assertEqual(choose({"available":["a","b"]},model),("a","budget"))
        model.side_effect=PermissionError
        with self.assertRaises(PermissionError):
            choose({"available":["a","b"]},model)

    def test_budget(self):
        for limit in (True,0,-1,3073):
            with self.assertRaises(ValueError):
                ModelInput("off","",(),"",limit)
        e=Engine.__new__(Engine)
        e.proc=SimpleNamespace(stdin=BytesIO(),kill=Mock())
        e.tok=Mock()
        e.tok.encode.return_value.ids=[1]
        e.tok.decode.return_value="ok"
        e.line=Mock(side_effect=[b"T 2",b"DONE",b"T 3",b"DONE"])
        with self.assertRaises(TokenLimit):
            list(e.stream("off","",[],"",max_tokens=1))
        self.assertEqual(list(e.stream("off","",[],"")),["ok"])
        self.assertEqual(e.proc.stdin.getvalue(),b"GEN 1 1\nGEN 3072 1\n")
        e.proc.kill.assert_not_called()

    def test_minimal_dependencies(self):
        calls=[]
        steps={n:(deps,lambda *a,n=n:calls.append(n) or n)
               for n,deps in {"other":[],"read":[],"a":["read"],"b":["read"],"end":["a","b"]}.items()}
        run=ToolRun(steps,steps,lambda:None)
        with self.assertRaises(ValueError):
            run.plan(["other","write"])
        self.assertFalse(calls)
        run.dispatch(["read"])
        run.dispatch(run.plan(["end"]))
        self.assertEqual(calls,["read","a","b","end"])
        self.assertEqual(run.plan(["end"]),[])

    def test_resident_switch(self):
        from planner_route import StepRouter
        from eva_queue import Busy
        qwen, muse = Mock(), Mock()
        chooser = StepRouter(qwen, muse=muse)
        raw = '{"available":["x","y"],"completed":[]}'
        qwen.ready.return_value, muse.ready.return_value = True, False
        chooser("choose",raw)
        self.assertEqual(qwen.complete_step.call_args.args[0].effort,"low")
        muse.complete_step.assert_not_called()
        muse.ready.return_value=True
        with self.assertRaises(Busy):
            chooser("choose",raw)
        qwen.ready.return_value=False
        chooser("choose",raw)
        self.assertEqual(muse.complete_step.call_args.args[0].model,"muse")
        muse.ready.return_value=False
        with self.assertRaises(Busy):
            chooser("choose",raw)
        with self.assertRaises(ValueError):
            chooser("choose",'{"available":["x"],"completed":[],"model":"muse"}')
        qwen.complete_step.assert_called_once()
        muse.complete_step.assert_called_once()

    def test_research_choices_reject_extra_tokens(self):
        frame = {"completed":["web.search"], "available":["desktop.inspect","web.read"]}
        for invalid in (", web.read", "web.search", "web.read()", "web.read, desktop.inspect"):
            with self.subTest(reply=invalid):
                self.assertEqual(choose(frame, lambda _, invalid=invalid: invalid), ("desktop.inspect","fallback"))
        self.assertEqual(choose(frame, lambda _: "web.read"), ("web.read","model"))
