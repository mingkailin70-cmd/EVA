import unittest
from unittest.mock import patch

import public_web
import web_tools


class PublicTools(unittest.TestCase):
    def setUp(self):
        route = patch.object(public_web, "network", return_value=(7897, b"first"))
        self.net = route.start()
        self.addCleanup(route.stop)
        self.addCleanup(web_tools._jobs.clear)
        self.t = web_tools.run(dict(action="prepare", engine="Bing", query="example"), "owner", None)

    def test_one_shot(self):
        with self.assertRaises(ValueError):
            web_tools.run(dict(self.t, action="confirm", query="other"), "owner", None)
        with self.assertRaises(ValueError):
            web_tools.run(dict(self.t, action="cancel"), "other", None)
        web_tools.run(dict(self.t, action="cancel"), "owner", None)
        with self.assertRaises(ValueError):
            web_tools.run(dict(self.t, action="confirm"), "owner", None)

    def test_network(self):
        self.net.return_value = (7897, b"second")
        with patch("http.client.HTTPSConnection.connect") as connect:
            with self.assertRaises(OSError):
                web_tools.run(dict(self.t, action="confirm"), "owner", None)
            connect.assert_not_called()

    def test_links(self):
        for url in ["file:///x", "https://127.0.0.1/", "https://user@localhost/", "javascript:alert(1)"]:
            self.assertIsNone(public_web.destination(url))

    def test_untrusted_provider(self):
        html='<h2><a href="https://example.org/a">example</a></h2>'
        def reply(url,route,guard,events):
            events.append({"host":"cn.bing.com","status":200})
            return html
        with patch.object(public_web,"fetch",side_effect=reply) as request:
            result=web_tools.run(dict(self.t,action="confirm"),"owner",None)
        self.assertEqual(request.call_count,1)
        self.assertFalse(result["evidence"])

    def test_wrong_number(self):
        hits=[dict(id=1,url="https://docs.python.org/",title="example",host="docs.python.org",readable=True)]
        def find(q,e,r,g,events):
            events.append({})
            return hits
        with patch.object(public_web,"find",find):
            out=web_tools.run(dict(self.t,action="confirm"),"owner",lambda *_:'{"tool":"web.read","id":999}')
        self.assertIn("model.refused",out["trace"])
        self.assertEqual(out["evidence"],[])
