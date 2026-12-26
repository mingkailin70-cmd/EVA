from unittest import TestCase
from unittest.mock import patch
import workbench as wb

class Combined(TestCase):
    def setUp(self):
        self.host=wb.Workbench()
        self.calls=[]
        self.route=1
        for p in (patch.object(wb.web,"network",lambda:self.route),
                  patch.object(wb.web,"fetch",self.fetch)):
            p.start()
            self.addCleanup(p.stop)
        self.scope=dict(action="prepare",query="Python pathlib documentation",
                        keyword="pathlib",domain="docs.python.org",desktop=False)
        self.key=self.run_action(self.scope)["id"]
        self.confirm=dict(action="confirm",id=self.key)

    def run_action(self,body,owner="a"):
        return self.host.request(owner,body,lambda *_:self.fail("single path"))

    def fetch(self,url,route,guard,events):
        self.calls.append(url)
        html=('<h2><a href="https://docs.python.org/3/library/pathlib.html">Pathlib</a></h2>'
              if len(self.calls)==1 else '<title>Pathlib</title><p>Pathlib is a module for working with file system paths.</p>')
        events.append(wb.web.provenance.event(url,html.encode(),"TLSv1.3",b"test",1))
        return html

    def test_read(self):
        self.assertFalse(self.calls)
        with self.assertRaises(PermissionError):
            self.run_action(self.confirm,"b")
        obs=self.run_action(self.confirm)["review"]["web.excerpt"]
        self.assertTrue(obs["passages"])
        self.assertFalse(obs["sources"])
        with self.assertRaises(PermissionError):
            self.run_action(self.confirm)
        self.assertEqual(len(self.calls),2)

    def test_cancel_during_search(self):
        def cancel(*args):
            self.run_action(dict(action="cancel",id=self.key))
            return self.fetch(*args)
        with patch.object(wb.web,"fetch",cancel), self.assertRaises(PermissionError):
            self.run_action(self.confirm)
        self.assertEqual(len(self.calls),1)

    def test_changed_route(self):
        self.route=2
        with self.assertRaises(PermissionError):
            self.run_action(self.confirm)
        self.assertFalse(self.calls)

    def test_no_injected_scope(self):
        with self.assertRaises(ValueError):
            self.run_action(dict(self.confirm,query="other"))
        with self.assertRaises(ValueError):
            self.run_action(dict(self.scope,desktop=True))
        self.assertFalse(self.calls)

    def test_other_domain(self):
        key=self.run_action(dict(self.scope,domain="www.fuzhou.gov.cn"))["id"]
        result=self.run_action(dict(action="confirm",id=key))
        self.assertEqual(result["review"]["web.excerpt"]["state"],"discovery_only")
        self.assertEqual(result["trace"],["web.search"])
        self.assertEqual(result["reason"],"no_matching_hit")
        self.assertEqual(result["skipped"],["web.read","web.excerpt"])
        self.assertEqual(len(self.calls),1)

    def test_wrong_article(self):
        def swapped(*args):
            html=self.fetch(*args)
            if len(self.calls)==2:
                args[-1][-1]["url"]="https://docs.python.org/other"
            return html
        with patch.object(wb.web,"fetch",swapped), self.assertRaises(ValueError):
            self.run_action(self.confirm)
        self.assertEqual(len(self.calls),2)

    def test_deadline(self):
        self.host.jobs[self.key]["end"]=0
        with self.assertRaises(PermissionError):
            self.run_action(self.confirm)
        self.assertFalse(self.calls)

    def test_model_cannot_add_action(self):
        from contextlib import nullcontext
        from test_host_run import Desktop
        self.host.desktop=lambda:nullcontext(Desktop())
        key=self.run_action(dict(self.scope,desktop=True))["id"]
        def planner(prompt,raw):
            self.assertNotIn("private",raw)
            self.assertNotIn("pathlib",raw)
            return "desktop.confirm"
        result=self.host.request("a",dict(action="confirm",id=key),planner)
        self.assertFalse(result["decisions"])
        self.assertEqual(len(result["trace"]),5)
        self.assertEqual(result["review"]["desktop.preview_value"]["writes"],0)
        self.assertEqual(result["steps"][0]["selectedBy"],"fallback")
        self.assertEqual([s["tool"] for s in result["steps"]],result["trace"])
        self.assertTrue(all(s["ms"]>=0 for s in result["steps"]))

    def test_failure_does_not_replay(self):
        with patch.object(wb.web,"fetch",side_effect=OSError("private")) as fetch:
            with self.assertRaises(wb.StepFailure) as error:
                self.run_action(self.confirm)
            self.assertEqual(str(error.exception),"web.search")
            with self.assertRaises(PermissionError):
                self.run_action(self.confirm)
            fetch.assert_called_once()

    def test_only_ready_choices_count(self):
        from contextlib import nullcontext
        from test_host_run import Desktop
        self.host.desktop=lambda:nullcontext(Desktop())
        key=self.run_action(dict(self.scope,desktop=True))["id"]
        result=self.host.request("a",dict(action="confirm",id=key),lambda *_:"web.search")
        self.assertEqual(result["decisions"],["web.search"])
        self.assertEqual(result["steps"][0]["selectedBy"],"model")
        self.assertEqual(result["steps"][-1]["selectedBy"],"dependency")

    def test_budget_falls_back_once(self):
        from contextlib import nullcontext
        from test_host_run import Desktop
        from planner_route import TokenLimit
        from unittest.mock import Mock
        self.host.desktop=lambda:nullcontext(Desktop())
        key=self.run_action(dict(self.scope,desktop=True))["id"]
        planner=Mock(side_effect=TokenLimit)
        result=self.host.request("a",dict(action="confirm",id=key),planner)
        planner.assert_called_once()
        self.assertEqual([s["selectedBy"] for s in result["steps"]],["budget"]+["dependency"]*4)
        self.assertEqual(result["review"]["desktop.preview_value"]["writes"],0)

    def test_model_selects_research_then_dependencies(self):
        from contextlib import nullcontext
        from test_host_run import Desktop
        import json
        self.host.desktop=lambda:nullcontext(Desktop())
        key=self.run_action(dict(self.scope,desktop=True))["id"]
        choices=["web.search","web.read","web.excerpt"]
        def planner(prompt,raw):
            frame=json.loads(raw)
            self.assertIn("completed",prompt)
            self.assertIn("available",prompt)
            step=choices[len(frame["completed"])]
            self.assertIn(step,frame["available"])
            self.assertNotIn(step,frame["completed"])
            return step
        result=self.host.request("a",dict(action="confirm",id=key),planner)
        self.assertEqual(result["decisions"],choices)
        self.assertEqual([s["selectedBy"] for s in result["steps"]],["model"]*3+["dependency"]*2)
        self.assertEqual(result["review"]["desktop.preview_value"]["writes"],0)

    def desktop_confirmation(self):
        from contextlib import nullcontext
        from test_host_run import Desktop
        self.host.desktop=lambda:nullcontext(Desktop())
        key=self.run_action(dict(self.scope,desktop=True))["id"]
        return dict(action="confirm",id=key)

    def test_search_timeout_keeps_desktop_only(self):
        ticket=self.desktop_confirmation()
        with patch.object(wb.web,"fetch",side_effect=TimeoutError("private")) as fetch:
            result=self.host.request("a",ticket,lambda *_:"web.search")
            self.assertEqual(result["state"],"partial")
            self.assertEqual(result["failed"],"web.search")
            self.assertEqual(result["skipped"],["web.read","web.excerpt"])
            self.assertEqual(result["trace"],["desktop.inspect","desktop.preview_value"])
            self.assertEqual(set(result["review"]),{"desktop.preview_value"})
            self.assertEqual(result["review"]["desktop.preview_value"]["writes"],0)
            self.assertNotIn("private",str(result))
            with self.assertRaises(PermissionError):
                self.run_action(ticket)
            fetch.assert_called_once()

    def test_read_timeout_preserves_prior_inspect(self):
        ticket=self.desktop_confirmation()
        choices=iter(["desktop.inspect","web.search","web.read"])
        with patch.object(wb.web,"inspect_hit",side_effect=TimeoutError) as read:
            result=self.host.request("a",ticket,lambda *_:next(choices))
            self.assertEqual(result["trace"],["desktop.inspect","web.search","desktop.preview_value"])
            self.assertEqual(result["failed"],"web.read")
            self.assertEqual(result["skipped"],["web.excerpt"])
            read.assert_called_once()

    def test_timeout_cannot_override_network_change(self):
        def change(*args):
            self.route+=1
            raise TimeoutError()
        ticket=self.desktop_confirmation()
        with patch.object(wb.web,"fetch",change), self.assertRaises(PermissionError):
            self.host.request("a",ticket,lambda *_:"web.search")

    def test_web_only_timeout_still_fails(self):
        with patch.object(wb.web,"fetch",side_effect=TimeoutError), self.assertRaises(wb.StepFailure):
            self.run_action(self.confirm)

    def test_irrelevant_title_prunes_only_web_branch(self):
        ticket=self.desktop_confirmation()
        from unittest.mock import Mock
        planner=Mock(return_value="web.search")
        def irrelevant(url,route,guard,events):
            self.calls.append(url)
            html='<h2><a href="https://docs.python.org/3/tutorial/">Python tutorial</a></h2>'
            events.append(wb.web.provenance.event(url,html.encode(),"TLSv1.3",b"test",1))
            return html
        with patch.object(wb.web,"fetch",irrelevant):
            result=self.host.request("a",ticket,planner)
        planner.assert_called_once()
        self.assertEqual(result["trace"],["web.search","desktop.inspect","desktop.preview_value"])
        self.assertEqual(result["review"]["desktop.preview_value"]["writes"],0)
        self.assertEqual(result["review"]["web.excerpt"]["sources"],[])
        self.assertEqual(result["reason"],"no_matching_hit")
        self.assertNotIn("failed",result)
        self.assertEqual(len(self.calls),1)
