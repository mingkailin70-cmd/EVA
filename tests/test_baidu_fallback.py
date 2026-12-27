from dataclasses import replace
from threading import RLock
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from ports.web.baidu_fallback import prepare, confirm
from source_receipt import event
from public_web import BaiduSearchStopped


class BaiduFallbackTests(TestCase):
    def setUp(self):
        self.s = SimpleNamespace(owner="alice", queries=("测试",), searches={"测试": {}},
                                 parsed_by_query={"测试": []}, proposal=None, lock=RLock(), route=(9,))
        self.cancelled = False
        self.s.guard = self.guard

    def guard(self):
        if self.cancelled:
            raise PermissionError("cancelled")

    def fake_fetch(self, url, route, guard, events):
        guard()
        self.assertTrue(url.startswith("https://www.baidu.com/s?wd="))
        self.assertEqual(route, self.s.route)
        events.append(event(url, b"fixture", "TLSv1.3", b"cert", 2))
        return ('<title>百度搜索</title><div class="result" mu="https://docs.python.org/3/">'
                '<h3><a href="https://www.baidu.com/link?x=1">Python</a></h3></div>'
                '<h3><a href="https://www.baidu.com/link?x=2">opaque</a></h3>')

    def test_confirm_discovery_only(self):
        with patch("public_web.fetch", side_effect=self.fake_fetch) as fetch:
            p = prepare(self.s, "alice", "测试")
            fetch.assert_not_called()
            with self.assertRaises(PermissionError):
                confirm(self.s, "alice", replace(p))
            with self.assertRaises(PermissionError):
                confirm(self.s, "bob", p)
            result = confirm(self.s, "alice", p)
            self.assertEqual(result["sources"], [])
            self.assertEqual(result["trust"], "unverified_proxy")
            self.assertEqual(result["hits"], [dict(url="https://docs.python.org/3/", title="Python",
                host="docs.python.org", eligible=False, separately_readable=True)])
            with self.assertRaises(PermissionError):
                confirm(self.s, "alice", p)
            with self.assertRaises(PermissionError):
                prepare(self.s, "alice", "测试")
            fetch.assert_called_once()

    def test_bing_sufficient_or_incomplete(self):
        self.s.parsed_by_query["测试"] = [{"eligible": True}]
        with self.assertRaises(PermissionError):
            prepare(self.s, "alice", "测试")
        self.s.parsed_by_query["测试"] = []
        self.s.searches.clear()
        with self.assertRaises(PermissionError):
            prepare(self.s, "alice", "测试")

    def test_unknown_consumes(self):
        p = prepare(self.s, "alice", "测试")
        with patch("public_web.fetch", side_effect=TimeoutError) as fetch:
            with self.assertRaises(TimeoutError):
                confirm(self.s, "alice", p)
            with self.assertRaises(PermissionError):
                confirm(self.s, "alice", p)
            fetch.assert_called_once()

    def test_challenge_stop(self):
        p = prepare(self.s, "alice", "测试")
        def challenge(url, route, guard, events):
            self.fake_fetch(url, route, guard, events)
            return "<title>百度安全验证</title>"
        with patch("public_web.fetch", side_effect=challenge):
            with self.assertRaisesRegex(BaiduSearchStopped, "challenge_or_unreadable"):
                confirm(self.s, "alice", p)

    def test_challenge_markup_and_title_do_not_discover_or_retry(self):
        markers = (
            "<title>验证码</title>",
            "<title>Search</title><form><input name='g-re&#99;aptcha-response'></form>",
            "<title>Search</title><input type='pass&#119;ord'>",
            "<title>Search</title><iframe class='challenge-form'></iframe>",
        )
        for markup in markers:
            with self.subTest(markup=markup):
                self.setUp()
                p=prepare(self.s,"alice","测试")
                def challenged(url,route,guard,events, *, markup=markup):
                    self.fake_fetch(url,route,guard,events)
                    return markup+'<h3><a href="https://docs.python.org/3/">Valid-looking candidate</a></h3>'
                with patch("public_web.fetch",side_effect=challenged) as fetch:
                    with self.assertRaisesRegex(BaiduSearchStopped,"challenge_or_unreadable"):
                        confirm(self.s,"alice",p)
                    with self.assertRaises(PermissionError):confirm(self.s,"alice",p)
                    fetch.assert_called_once()

    def test_revoked(self):
        p = prepare(self.s, "alice", "测试")
        def revoked(url, route, guard, events):
            response = self.fake_fetch(url, route, guard, events)
            self.cancelled = True
            return response
        with patch("public_web.fetch", side_effect=revoked):
            with self.assertRaises(PermissionError):
                confirm(self.s, "alice", p)
