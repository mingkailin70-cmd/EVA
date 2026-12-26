from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import server
import workspace_loop
from tool_run import ToolRun


class DispatcherTests(TestCase):
    def test_cycle_before_side_effect(self):
        called=[]
        graph={"a":([],lambda:called.append(1)),"b":(["c"],str),"c":(["b"],str)}
        with self.assertRaises(ValueError):
            ToolRun(graph,graph,lambda:None)
        self.assertEqual(called,[])

    def test_batch_is_checked_before_execution(self):
        calls=[]
        graph={"a":([],lambda:calls.append("a") or 7),"b":(["a"],lambda x:x+1)}
        run=ToolRun(graph,graph,lambda:None)
        for batch in [["a","x"],["a","a"],["b","a"]]:
            with self.assertRaises(ValueError):
                run.dispatch(batch)
        self.assertEqual(calls,[])
        run.dispatch(["a"])
        run.dispatch(["b"])
        self.assertEqual(run.results["b"],8)
        with self.assertRaises(ValueError):
            run.dispatch(["a"])

    def test_cancel_discards_late_result(self):
        def guard():
            if stopped:
                raise ValueError()
        stopped=[]
        run=ToolRun({"a"},{"a":([],lambda:stopped.append(True))},guard)
        with self.assertRaises(ValueError):
            run.dispatch(["a"])
        self.assertEqual(run.results,{})

    def test_workspace_device_scope(self):
        with TemporaryDirectory() as folder,patch.object(server,"DB",Path(folder)/"db"),patch("release_plan.hardware") as hw:
            server.initialize()
            hw.return_value=dict(cpu="CPU",ramGiB=32,gpu="GPU",vram="8 GB",driver="1")
            for q in ("今天几号","不要查询本机硬件"):
                workspace_loop.run(server.connect,"test",q,lambda *_:'["device.summary"]')
            hw.assert_not_called()
            steps=iter(['["device.summary","tasks.list","tasks.conflicts"]','{"finish":true}'])
            r=workspace_loop.run(server.connect,"test","查看本机配置和明天的待办与冲突",lambda *_:next(steps))
            self.assertEqual(r["state"],"read_only",r)
            self.assertIn("GPU",r["text"])
            self.assertEqual(r["writes"],0)
            hw.assert_called_once()

    def test_correction_never_replays_completed_tool(self):
        with TemporaryDirectory() as folder,patch.object(server,"DB",Path(folder)/"db"):
            server.initialize()
            steps=iter(['["tasks.list"]','["tasks.list"]','["tasks.conflicts"]','{"finish":true}'])
            r=workspace_loop.run(server.connect,"test","明天的待办和冲突",lambda *_:next(steps))
            self.assertEqual(r["tools"],["tasks.list","tasks.conflicts"])
            self.assertEqual(r["state"],"read_only")
