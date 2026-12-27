import unittest
from unittest.mock import patch
import public_web as web
from research_desk import ResearchDesk


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.desk = ResearchDesk()
        self.calls = []
        self.network = 1
        self.enterContext(patch.object(web, "network", lambda: self.network))
        self.enterContext(patch.object(web, "fetch", self.fetch))
        self.key = self.desk.request("owner", dict(action="prepare",query="Python"))["id"]

    def fetch(self,url,route,guard,events):
        self.calls.append(url)
        if len(self.calls)==1:
            text=''.join(f'<h2><a href="https://{host}/test">Python reference</a></h2>'
                         for host in ("docs.python.org","developer.mozilla.org"))
        else:
            topic="reading files with pathlib" if "python.org" in url else "browser integration examples"
            text=f"<title>Reference</title><p>Python reference on {topic} for the public page at {url}.</p>"
        events.append(web.provenance.event(url,text.encode(),"TLSv1.3",b"test",1))
        return text

    def call(self,action,**kw):
        return self.desk.request("owner",dict(id=self.key,action=action,**kw))

    def select(self):
        hits=self.call("search",query="Python")["hits"]
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(hits),2)
        return self.call("select",ids=[h["id"] for h in hits],term="Python")

    def test_two_publishers(self):
        proposal=self.select()
        self.assertEqual(len(self.calls),1)
        data=self.call("read",nonce=proposal["nonce"])
        self.assertEqual(data["status"],"two_distinct_publisher_observations")
        self.assertFalse(data["overlapping_passage_content"])
        self.assertEqual(data["sources"],[])
        with self.assertRaises(PermissionError):
            self.call("read",nonce=proposal["nonce"])
        self.assertEqual(len(self.calls),3)

    def test_two_distinct_bodies_reprinting_same_matching_sentence_not_two_observations(self):
        proposal=self.select()
        def reprinted(url,route,guard,events):
            self.calls.append(url)
            text=f"<title>Reference</title><p>Python documentation states this sentence.</p><p>Other content {url}.</p>"
            events.append(web.provenance.event(url,text.encode(),"TLSv1.3",b"test",1))
            return text
        with patch.object(web,"fetch",reprinted):
            data=self.call("read",nonce=proposal["nonce"])
        self.assertEqual(data["status"],"insufficient_distinct_observations")
        self.assertTrue(data["overlapping_passage_content"])
        self.assertEqual(len({p["evidence"]["body_sha256"] for p in data["pages"]}),2)
        self.assertEqual(len({p["evidence"]["excerpt_sha256"][0] for p in data["pages"]}),2)
        self.assertEqual(data["sources"],[])
        self.assertEqual(len(self.calls),3)

    def test_reprinted_passage_with_unique_prefix_and_suffix(self):
        proposal=self.select()
        def fetch(url,route,guard,events):
            guard()
            label="Editorial" if "python.org" in url else "News"
            text=f"<title>{label}</title><p>{label} Python documentation lists the exact steps to install this package on {label}.</p>"
            events.append(web.provenance.event(url,text.encode(),"TLSv1.3",b"test",1))
            return text
        with patch.object(web,"fetch",fetch):
            result=self.call("read",nonce=proposal["nonce"])
        self.assertTrue(result["overlapping_passage_content"])
        self.assertEqual(result["status"],"insufficient_distinct_observations")
        self.assertEqual(result["sources"],[])

    def test_cancelled(self):
        self.call("cancel")
        with self.assertRaises(PermissionError):
            self.call("search",query="Python")
        self.assertFalse(self.calls)

    def test_changed_route(self):
        proposal=self.select()
        self.network+=1
        with self.assertRaises(OSError):
            self.call("read",nonce=proposal["nonce"])
        self.assertEqual(len(self.calls),1)

    def test_mismatch(self):
        with self.assertRaises(PermissionError):
            self.desk.request("other",dict(id=self.key,action="search",query="Python"))
        with self.assertRaises(PermissionError):
            self.call("search",query="private")
        self.assertFalse(self.calls)

    def test_cancel_in_flight(self):
        def cancel(*args):
            self.call("cancel")
            return self.fetch(*args)
        with patch.object(web,"fetch",cancel), self.assertRaises(PermissionError):
            self.call("search",query="Python")
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.desk.jobs)

    def test_exclude_boilerplate(self):
        from ports.web.web_session import TextBlocks
        parser=TextBlocks()
        parser.feed("<head><title>Python</title></head><div role='navigation'><div><p>Python</p></div></div>"
                    "<aside><p>Python menu</p></aside><p>Real <code>Python</code> documentation.</p>")
        self.assertEqual(parser.lines,["Real Python documentation."])

    def draft(self):
        proposal=self.select()
        return self.call("read",nonce=proposal["nonce"])

    def test_office_consumes_host_draft_once(self):
        data=self.draft()
        self.assertIn("未核验",data["draft"])
        args=dict(application="Word",nonce=data["nonce"])
        with patch("office_preview.deliver") as deliver:
            with self.assertRaises(ValueError):
                self.call("office",text="untrusted",**args)
            with self.assertRaises(PermissionError):
                self.call("office",application="Word",nonce="expired")
            self.call("office",**args)
            with self.assertRaises(PermissionError):
                self.call("office",**args)
            deliver.assert_called_once()
            self.assertEqual(deliver.call_args.args,("Word",data["draft"]))
            self.assertIs(deliver.call_args.kwargs["keep"],False)

    def test_network_change_stops_office(self):
        data=self.draft()
        self.network+=1
        with patch("office_preview.subprocess.run") as launch:
            with self.assertRaises(PermissionError):
                self.call("office",application="Excel",nonce=data["nonce"])
            launch.assert_not_called()

    def test_office_cancelled(self):
        data=self.draft()
        self.call("cancel")
        with patch("office_preview.deliver") as deliver:
            with self.assertRaises(PermissionError):
                self.call("office",application="Excel",nonce=data["nonce"])
            deliver.assert_not_called()

    def test_recovery_requires_new_search(self):
        proposal=self.select()
        self.network+=1
        with self.assertRaises(OSError):
            self.call("read",nonce=proposal["nonce"])
        self.network-=1
        with self.assertRaises(PermissionError):
            self.call("read",nonce=proposal["nonce"])
        self.assertEqual(len(self.calls),1)
        old=self.key
        self.key=self.desk.request("owner",dict(action="prepare",query="Python"))["id"]
        self.assertNotEqual(self.key,old)
        self.assertEqual(len(self.calls),1)
        self.calls.clear()
        self.assertEqual(len(self.draft()["pages"]),2)

    def test_save_requires_separate_consent_and_no_retry(self):
        import tempfile
        from office_preview import PreviewUnavailable
        self.desk.copy_dir = self.enterContext(tempfile.TemporaryDirectory())
        data = self.draft()
        nonce = data["copies"]["Excel"]
        with patch("office_preview.save_copy", side_effect=PreviewUnavailable) as save:
            for app, token in [("Word",nonce), ("Excel",data["nonce"])]:
                with self.assertRaises(PermissionError):
                    self.call("save",application=app,nonce=token)
            with self.assertRaises(ValueError):
                self.call("save",application="Excel",nonce=nonce,path="other.xlsx")
            with self.assertRaises(PreviewUnavailable):
                self.call("save",application="Excel",nonce=nonce)
            with self.assertRaises(PermissionError):
                self.call("save",application="Excel",nonce=nonce)
            save.assert_called_once()

    def test_cancel_blocks_save(self):
        import tempfile
        self.desk.copy_dir = self.enterContext(tempfile.TemporaryDirectory())
        nonce = self.draft()["copies"]["Excel"]
        self.call("cancel")
        with patch("office_preview.save_copy") as save:
            with self.assertRaises(PermissionError):
                self.call("save",application="Excel",nonce=nonce)
            save.assert_not_called()

class ExcerptCopyTests(unittest.TestCase):
    def test_copy_bound_to_owner_route_and_single_use(self):
        desk=ResearchDesk()
        page=dict(url="https://docs.python.org/demo",passages=["public"])
        self.assertIsNone(desk.offer_excerpt("a","query",page,1))
        desk.copy_dir="fixture"
        with patch("office_preview.save_copy",side_effect=TimeoutError) as save, patch.object(web,"network",return_value=1):
            ticket=desk.offer_excerpt("a","query",page,1)
            req=dict(action="save",application="Excel",id=ticket["id"],nonce=ticket["nonce"])
            with self.assertRaises(PermissionError):
                desk.request("b",req)
            with self.assertRaises(ValueError):
                desk.request("a",dict(req,draft="injected"))
            with self.assertRaises(TimeoutError):
                desk.request("a",req)
            self.assertEqual(save.call_args.args[1],ticket["draft"])
            with self.assertRaises(PermissionError):
                desk.request("a",req)
            save.assert_called_once()

    def test_cancel_drops_export(self):
        desk=ResearchDesk()
        desk.copy_dir="fixture"
        ticket=desk.offer_excerpt("a","query",dict(url="https://docs.python.org/demo",passages=["public"]),1)
        desk.request("a",dict(action="cancel",id=ticket["id"]))
        with self.assertRaises(PermissionError):
            desk.request("a",dict(action="save",id=ticket["id"],nonce=ticket["nonce"],application="Excel"))

    def test_route_change_stops_before_open(self):
        desk=ResearchDesk()
        desk.copy_dir="fixture"
        ticket=desk.offer_excerpt("a","query",dict(url="https://docs.python.org/demo",passages=["public"]),1)
        with patch.object(web,"network",return_value=2), patch("office_preview.save_copy") as save:
            with self.assertRaises(PermissionError):
                desk.request("a",dict(action="save",id=ticket["id"],nonce=ticket["nonce"],application="Excel"))
            save.assert_not_called()
