"""Two real UnknownRead parser/NativePicker workflows on synthetic transport, no network."""
import os
import unittest
from unittest.mock import patch

import origin_reader
import public_web as web
from source_receipt import event,digest
from ports.web.unknown_native import NativeUnknownPicker

URL1="https://www.example.org/guide"
URL2="https://www.iana.org/guide"
SHARED="Almanac reference reports readings from the same calibration archive and published summary."


def html(title,body,canonical=None,links=()):
    tag=f'<link rel="canonical" href="{canonical}">' if canonical else ""
    refs="".join(f'<a href="{u}">reference</a>' for u in links)
    return f'<html><head><title>{title}</title>{tag}</head><body><main><p>{body}</p><p hidden>Almanac hidden marker</p>{refs}</main></body></html>'


class UnknownTextComparisonTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PUBLIC_TEXT_COMPARE":"1"}))
        self.route=1
        self.enterContext(patch.object(web,"network",lambda:self.route))
        self.pages={}
        self.calls=[]
        self.enterContext(patch.object(origin_reader,"_read",side_effect=self.fetch))
        self.p=NativeUnknownPicker();self.addCleanup(self.p.shutdown)
        self.job=self.p.request("alice",{"action":"offer"})["id"]

    def fetch(self,url,route,guard,*,explicit_host):
        guard()
        self.assertEqual(route,self.route)
        self.assertEqual(web.normalized(url),url)
        self.calls.append(url)
        raw=self.pages[url]
        result=event(url,raw.encode(),"TLSv1.3",b"synthetic-cert",1,"article")
        # Full shaped receipt solely for validation; transport itself is a test double.
        result.update(trust="origin_tls",redirects=0,peer="8.8.8.8",
                      addresses=["8.8.8.8"],resolver="dns.google")
        guard();return raw,result

    def request(self,action,**kwargs):
        return self.p.request("alice",dict(action=action,id=self.job,**kwargs))

    def first(self):
        a=self.p.choose_local(self.job,URL1,"Almanac")
        self.assertFalse(self.calls)
        self.p.confirm_local(self.job,a)
        return a

    def second(self,old):
        self.assertEqual(self.request("offer_text_second")["state"],"await_native")
        with self.assertRaises(PermissionError):
            self.p.choose_local(self.job,URL2,"other term")
        with self.assertRaises(PermissionError):
            self.p.choose_local(self.job,URL1,"Almanac")
        b=self.p.choose_local(self.job,URL2,"Almanac")
        self.assertEqual(self.calls,[URL1])
        with self.assertRaises(PermissionError):self.p.confirm_local(self.job,old)
        self.p.confirm_local(self.job,b)
        return b

    def test_same_excerpt_canonical_and_cross_reference_with_actual_locations(self):
        self.pages={URL1:html("Guide A",SHARED,URL1),
                    URL2:html("Mirror B",SHARED,URL1,[URL1])}
        old=self.first()
        self.assertTrue(self.request("status")["text_comparison_available"])
        with patch.dict(os.environ,{"EVA_PUBLIC_TEXT_COMPARE":"0"}):
            self.assertNotIn("text_comparison_available",self.request("status"))
            with self.assertRaises(PermissionError):self.request("offer_text_second")
        end=self.p.jobs[self.job]["end"]
        self.second(old)
        self.assertEqual(self.p.jobs[self.job]["end"],end)
        self.assertTrue(self.request("status")["text_comparison_ready"])
        result=self.request("compare_text")
        self.assertEqual(result["comparison"],"overlap_observed")
        self.assertEqual(result["relation"],"possible_shared_source")
        self.assertTrue({"same_excerpt","shared_passage","declared_same_canonical","cross_reference"}<=set(result["overlap"]))
        self.assertNotIn("same_body",result["overlap"])
        self.assertEqual(result["origin_check"]["status"],"cross_reference")
        for row in result["observations"]:
            p=row["passages"][0]
            self.assertEqual(p["text"],SHARED)
            self.assertEqual(p["sha256"],digest(SHARED.encode()))
            self.assertEqual((p["text_block"],p["start"],p["end"]),(1,1,len(SHARED)))
            self.assertEqual(row["body_sha256"],digest(self.pages[row["url"]].encode()))
        self.assertNotIn("hidden marker",str(result))
        self.assertEqual(result["sources"],[])
        self.assertFalse(result["publisher_independence_verified"])
        self.assertFalse(result["factual_independence_verified"])
        self.assertFalse(result["claim_proven"])
        self.assertEqual(self.calls,[URL1,URL2])
        with self.assertRaises(PermissionError):
            self.p.request("other",{"action":"compare_text","id":self.job})
        with self.assertRaises(ValueError):self.request("compare_text",url=URL1)
        with self.assertRaises(PermissionError):self.request("offer_text_second")

    def test_distinct_text_is_not_independence_and_route_change_fails(self):
        self.pages={URL1:html("Guide A","Almanac documents meteorological observations for winter precipitation."),
                    URL2:html("Guide B","A newly compiled Almanac provides an annotated biographical directory.")}
        self.second(self.first())
        result=self.request("compare_text")
        self.assertEqual(result["comparison"],"distinct_text_observed")
        self.assertEqual(result["relation"],"unknown")
        self.assertEqual(result["overlap"],[])
        self.assertFalse(result["factual_independence_verified"])
        self.assertFalse(result["publisher_independence_verified"])
        self.assertEqual(result["sources"],[])
        self.route=2
        with self.assertRaises(PermissionError):self.request("compare_text")
        self.assertEqual(self.calls,[URL1,URL2])

    def test_one_missing_match_is_insufficient(self):
        self.pages={URL1:html("Guide A",SHARED),
                    URL2:html("Guide B","There is no selected subject in this ordinary paragraph.")}
        self.second(self.first())
        result=self.request("compare_text")
        self.assertEqual(result["comparison"],"insufficient")
        self.assertEqual(result["observations"][1]["passages"],[])
        self.assertEqual(result["sources"],[])
        self.assertEqual(self.calls,[URL1,URL2])


if __name__=="__main__":
    unittest.main()
