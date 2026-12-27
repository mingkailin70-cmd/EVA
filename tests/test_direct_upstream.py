from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from source_receipt import event,digest

URL1="https://www.example.org/republished"
URL2="https://www.iana.org/original"
BASE=["Quantity","Period","Unit"]
COND={"quantity":"CO2","period":"2024-05","unit":"ppm"}

def table(head,row):
    return "<title>Public measurement fixture</title><table><tr>"+"".join("<th>"+x+"</th>" for x in head)+"</tr><tr>"+"".join("<td>"+x+"</td>" for x in row)+"</tr></table>"
DATA={
    URL1:table(BASE+["Republished from","Value"],["CO2","2024-05","ppm",URL2,"426.70"]),
    URL2:table(BASE+["Value"],["CO2","2024-05","ppm","426.70"]),
}
def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0)
    return body,r

class DirectUpstream(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}))
        self.enterContext(patch.object(web,"network",return_value=1))
    def pair(self,left):
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        with patch.dict(DATA,{URL1:left}),patch.object(origin_reader,"_read",side_effect=read) as transport:
            a=p.choose_local(key,URL1,"table:CO2");p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:CO2");p.confirm_local(key,b)
            result=p.request("owner",dict(action="compare_data",id=key,selection=[dict(index=0,column=5),dict(index=0,column=4)],conditions=COND))
            self.assertEqual(transport.call_count,2)
        self.assertEqual(result["sources"],[]);self.assertFalse(result["publisher_independence_verified"]);self.assertFalse(result["claim_proven"])
        return result
    def test_exact_declared_upstream_points_to_other_receipt(self):
        r=self.pair(DATA[URL1]);self.assertEqual(r["relation"],"possible_shared_source")
        self.assertFalse(r["shared_upstream_observed"])
        self.assertEqual(r["literal_relation"],"literal_equal")
        self.assertEqual(r["context_status"],"metadata_labels_agree")
        ref=r["direct_upstream_observed"][0]
        self.assertEqual((ref["direction"],ref["source_url"],ref["target_url"]),("A→B",URL1,URL2))
        self.assertEqual((ref["table"],ref["row"],ref["column"],ref["header"]),(1,2,4,"Republished from"))
        self.assertEqual(ref["body_sha256"],digest(DATA[URL1].encode()))
        self.assertEqual(ref["target_body_sha256"],digest(DATA[URL2].encode()))
        self.assertEqual(ref["passage_sha256"],r["observations"][0]["passage_sha256"])
        self.assertEqual(ref["header_sha256"],r["observations"][0]["header_sha256"])
    def test_no_guess_on_url_variant_or_non_upstream_field(self):
        for value in (URL2+"/","www.iana.org","IANA"):
            r=self.pair(DATA[URL1].replace(URL2,value))
            self.assertEqual((r["relation"],r["direct_upstream_observed"]),("unknown",[]))
        r=self.pair(DATA[URL1].replace("Republished from","Notes"))
        self.assertEqual((r["relation"],r["direct_upstream_observed"]),("unknown",[]))

    def test_reverse_and_mutual_references_do_not_count_as_independent(self):
        right=table(BASE+["Value","上游来源"],["CO2","2024-05","ppm","426.70",URL1])
        with patch.dict(DATA,{URL2:right}):
            for left,expected in ((DATA[URL1].replace("Republished from","Notes"),["B→A"]),
                                  (DATA[URL1],["A→B","B→A"])):
                result=self.pair(left)
                self.assertEqual(result["relation"],"possible_shared_source")
                self.assertEqual([r["direction"] for r in result["direct_upstream_observed"]],expected)
