import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import release_plan as p
import server


class ObservationHandoff(unittest.TestCase):
    def test_resume_exposes_only_verified_inputs_and_missing_edges(self):
        import json
        from tool_run import ToolRun
        from workflow import advance

        def no_replay():
            self.fail("valid checkpoint was replayed")

        source = {"count":3, "covered":False, "detail":"private", "conflicts":"private"}
        updated = {"count":True, "covered":"private", "conflicts":1, "raw":{"note":"private"}}
        checkpoint = {"a":source, "b":{"count":99}, "join":"stale", "other":{"count":-1}}
        steps = {"join":(("a","b"), lambda a,b:(a,b)), "free":((), lambda:0),
                 "a":((), no_replay), "b":((), lambda:updated), "other":((), no_replay)}
        run = ToolRun(steps, steps, lambda:None)
        frames = []

        def infer(prompt, raw):
            self.assertNotIn("private", raw)
            frame = json.loads(raw)
            frames.append(frame)
            if frame["waitingFor"]:
                return frame["waitingFor"]["join"][0]
            return "join" if frame["observations"]["b"]["conflicts"] else "free"

        result = advance(run, infer, checkpoint, valid=lambda name,value:name!="b")
        first, second = frames
        self.assertEqual(first["retained"], ["a","other"])
        self.assertEqual(first["observations"], {"a":{"count":3,"covered":False}})
        self.assertEqual(first["inputs"], {"join":["a"]})
        self.assertEqual(first["waitingFor"], {"join":["b"]})
        self.assertNotIn("join", first["available"])
        self.assertEqual(second["inputs"], {"join":["a","b"]})
        self.assertEqual(second["waitingFor"], {})
        self.assertEqual(second["observations"]["b"], {"conflicts":1})
        self.assertEqual(result["decisions"], ["b","join"])
        self.assertEqual(result["results"]["join"], (source,updated))


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ctx in [patch.object(server,"DB",Path(tmp.name)/"test.db"),
                    patch.object(p,"network",return_value=(1,b"net")),
                    patch.object(p,"hardware",return_value={"installed":"1","covered":True}),
                    patch.object(p,"release",return_value={"tag":"v2"})]:
            ctx.start()
            self.addCleanup(ctx.stop)
        server.initialize()
        self.addCleanup(p.JOBS.clear)
        self.ticket=self.call("prepare",mode="weekend")

    def call(self,action,owner="a",**kw):
        return p.run(dict(action=action,**kw),owner,server.connect,lambda *_:'["not.allowed"]')

    def test_permuted_dependency_registry(self):
        shuffled=dict(reversed(list(p.DEPS.items())))
        with patch.dict(p.DEPS,shuffled,clear=True):
            selected=list(p.select("查版本计划",lambda *_:'["weekend.preview"]'))
            ticket=self.call("prepare",mode="weekend")
            self.assertEqual(selected,p.JOBS[ticket["id"]]["names"])
            self.assertEqual(set(selected),{"weekend.preview","release.latest","device.summary","release.compare"})
            for i,name in enumerate(selected):
                self.assertTrue(set(p.DEPS[name]).issubset(selected[:i]))

    def test_invalid_graph_never_issues_ticket(self):
        before=set(p.JOBS)
        for bad in ("missing", "weekend.preview"):
            with patch.dict(p.DEPS,{"release.latest":(bad,)}), patch.object(p,"network") as route:
                with self.assertRaises(ValueError):
                    self.call("prepare",mode="weekend")
                replies=iter(['["weekend.preview"]'])
                with self.assertRaises(ValueError):
                    p.run(dict(action="plan",question="查版本计划"),"a",server.connect,lambda *_:next(replies))
                self.assertEqual(set(p.JOBS),before)
                route.assert_not_called()

    def test_single(self):
        out=self.call("confirm",**self.ticket)
        self.assertEqual(out["planner"],"host")
        data=dict(**self.ticket,preview=out["results"]["weekend.preview"])
        self.assertEqual(self.call("commit",**data)["state"],"created")
        with self.assertRaises(ValueError):self.call("commit",**data)

    def test_cancel(self):
        with self.assertRaises(ValueError):self.call("confirm","b",**self.ticket)
        self.call("cancel",**self.ticket)
        with self.assertRaises(ValueError):self.call("confirm",**self.ticket)

    def test_changed(self):
        out=self.call("confirm",**self.ticket)
        plan=out["results"]["weekend.preview"]
        with self.assertRaises(ValueError):self.call("commit",preview=dict(plan,title="forged"),**self.ticket)
        with p.closing(server.connect()) as db,db:
            db.execute("INSERT INTO entries(kind,content,due) VALUES('task','test',?)",(plan["due"],))
        with self.assertRaises(ValueError):self.call("commit",preview=plan,**self.ticket)

    def test_offline(self):
        with patch.object(p,"network",side_effect=OSError):
            t=self.call("prepare",mode="hardware")
            self.assertEqual(self.call("confirm",**t)["trace"],["device.summary"])

    def test_adaptive_resume(self):
        def invoke(**body):
            return p.run(body,"a",server.connect,lambda prompt,raw:
                         '["weekend.preview","focus.suggest"]' if "数组" in prompt else "release.latest")
        t=invoke(action="plan",question="安排周末测试并核对目标和日程")
        self.assertEqual(len(t.pop("tools")),7)
        p.release.assert_not_called()
        p.hardware.side_effect=[OSError(),dict(installed="1",covered=True)]
        pause=invoke(action="confirm",**t)
        self.assertEqual(pause["state"],"paused")
        self.assertEqual(pause["completed"],["release.latest"])
        self.assertEqual(pause["retriesLeft"],2)
        self.assertEqual(set(pause["pending"]),set(pause["labels"])-set(pause["completed"]))
        with self.assertRaises(ValueError):invoke(action="confirm",**t)
        result=invoke(action="resume",**t)
        self.assertEqual(len(result["trace"]),7)
        self.assertIn("focus.suggest",result["results"])
        p.release.assert_called_once()
        invoke(action="cancel",**t)
        with self.assertRaises(ValueError):invoke(action="commit",preview=result["results"]["weekend.preview"],**t)

    def test_resume_recomputes_only_changed_dependencies(self):
        import json
        def infer(prompt,raw):
            data=json.loads(raw)
            if "question" in data:
                return '["release.latest","focus.suggest","device.summary"]'
            return next(n for n in ("release.latest","agenda.load","goals.load","focus.suggest","device.summary")
                        if n in data["available"])
        def invoke(**body):
            return p.run(body,"a",server.connect,infer)
        ticket=invoke(action="plan",question="查版本和设备，并复核日程及目标")
        ticket.pop("tools")
        p.hardware.side_effect=[OSError(),dict(covered=True)]
        with patch.object(p,"focus",wraps=p.focus) as focus:
            pause=invoke(action="confirm",**ticket)
            self.assertIn("focus.suggest",pause["completed"])
            with server.connect() as db:
                db.execute("UPDATE schedule_version SET rev=rev+1 WHERE id=1")
                current=p.revision(db)
            db.close()
            out=invoke(action="resume",**ticket)
            self.assertEqual(focus.call_count,2)
            self.assertEqual(out["recovery"]["retained"],["release.latest"])
            self.assertEqual(set(out["recovery"]["refreshed"]),{"focus.suggest","agenda.load","goals.load"})
            self.assertEqual(out["results"]["agenda.load"]["rev"],current)
            p.release.assert_called_once()

    def test_pause_route_change(self):
        p.release.side_effect=OSError()
        self.assertEqual(self.call("confirm",**self.ticket)["state"],"paused")
        with patch.object(p,"network",return_value=(2,b"net")):
            with self.assertRaises(ValueError):self.call("resume",**self.ticket)
        p.release.assert_called_once()

    def test_resume_claimed_before_pausing_attempt_finally(self):
        """A second caller can acquire the pause lock before the first caller returns."""
        import threading
        from concurrent.futures import ThreadPoolExecutor
        lock = p.LOCK
        ready = threading.Event()
        finish = threading.Event()
        owner = threading.get_ident()
        resumed = []
        calls = []

        def hardware():
            calls.append("device")
            if len(calls) == 1:
                raise OSError("synthetic pause")
            ready.set()
            if not finish.wait(5):
                raise AssertionError("resume did not unblock")
            return dict(installed="1", covered=True)

        test = self
        class CoordinatedLock:
            def __enter__(self):
                lock.acquire()

            def __exit__(self, *args):
                pause = (threading.get_ident() == owner and not resumed
                         and p.JOBS.get(test.ticket["id"], {}).get("state") == "paused")
                lock.release()
                if pause:
                    resumed.append(pool.submit(test.call, "resume", **test.ticket))
                    test.assertTrue(ready.wait(5))

        p.hardware.side_effect = hardware
        def invoke(action):
            def infer(*_):
                return "release.latest"
            return p.run(dict(action=action, **self.ticket),"a",server.connect,infer)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(p,"LOCK",CoordinatedLock()):
            try:
                self.assertEqual(invoke("confirm")["state"],"paused")
                with self.assertRaises(ValueError):
                    self.call("resume", **self.ticket)
            finally:
                finish.set()
            result = resumed[0].result(timeout=5)
        self.assertEqual(result["recovery"]["retained"],["release.latest"])
        self.assertEqual(len(calls),2)
        p.release.assert_called_once()

    def test_bad_intent(self):
        with self.assertRaises(ValueError):
            self.call("plan",question="请添加一个没有登记的工具")
        p.release.assert_not_called()

    def test_model_contract(self):
        replies=iter(['{"tools":["goals.load"],"args":{}}','```json\n{"tools":["focus.suggest"]}\n```'])
        self.assertEqual(set(p.select("结合日程目标建议",lambda *_:next(replies))),
                         {"agenda.load","goals.load","focus.suggest"})
        with self.assertRaises(ValueError):
            p.select("未知任务",lambda *_:'{"tools":["unknown"]}')

    def test_retry_budget(self):
        p.release.side_effect=OSError()
        for action in ("confirm","resume"):
            self.assertEqual(self.call(action,**self.ticket)["state"],"paused")
        with self.assertRaisesRegex(ValueError,"上限"):
            self.call("resume",**self.ticket)
        with self.assertRaises(ValueError):
            self.call("resume",**self.ticket)
        self.assertEqual(p.release.call_count,3)

    def test_cancel_in_flight(self):
        def interrupt(*_):
            self.call("cancel",**self.ticket)
            return {"tag":"v2"}
        p.release.side_effect=interrupt
        with self.assertRaises(ValueError):
            self.call("confirm",**self.ticket)
        with self.assertRaises(ValueError):
            self.call("resume",**self.ticket)
        p.hardware.assert_not_called()

    def test_local_only(self):
        with patch.object(p,"network",side_effect=AssertionError):
            def infer(_,raw):
                return '{"tools":["focus.suggest"]}' if "question" in raw else "goals.load"
            t=p.run(dict(action="plan",question="核对日程与目标"),"a",server.connect,infer)
            t.pop("tools")
            result=p.run(dict(action="confirm",**t),"a",server.connect,infer)
            self.assertEqual(result["trace"],["goals.load","agenda.load","focus.suggest"])
            p.release.assert_not_called()
            p.hardware.assert_not_called()
