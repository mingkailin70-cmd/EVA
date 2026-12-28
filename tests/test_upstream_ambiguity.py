from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.data_compare import context_state
from source_receipt import event,digest

URL1="https://www.example.org/republished"
URL2="https://www.iana.org/original"
OTHER="https://www.example.com/other"
HEAD=["Quantity","Period","Unit","Upstream","Republished from","Value"]
COND={"quantity":"CO2","period":"2024-05","unit":"ppm"}
ROWS=[
    ["CO2","2024-05","ppm",URL2,OTHER,"426.70"],
    ["CO2","2024-05","ppm",URL2,URL2,"426.70"],
    ["CO2","2024-05","ppm","",URL2,"426.70"],
]
def table(head,rows):
    return "<title>Public fixture</title><table><tr>"+"".join("<th>"+x+"</th>" for x in head)+"</tr>"+"".join("<tr>"+"".join("<td>"+x+"</td>" for x in row)+"</tr>" for row in rows)+"</table>"
DATA={URL1:table(HEAD,ROWS),URL2:table(["Quantity","Period","Unit","Value"],[["CO2","2024-05","ppm","426.70"]])}
def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0);return body,r

class UpstreamAmbiguity(TestCase):
    def test_three_rows_same_two_receipts(self):
        with patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}),patch.object(web,"network",return_value=1),patch.object(origin_reader,"_read",side_effect=read) as transport:
            p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
            a=p.choose_local(key,URL1,"table:CO2");p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:CO2");p.confirm_local(key,b)
            for i,(status,relation_columns) in enumerate((("conflicting",[4]),("repeated",[4,5]),("partial",[5]))):
                r=p.request("owner",dict(action="compare_data",id=key,selection=[dict(index=i,column=6),dict(index=0,column=4)],conditions=COND))
                self.assertEqual(r["comparison"],"literal_equal")
                self.assertEqual(r["context_status"],"metadata_labels_agree")
                self.assertEqual(r["relation"],"possible_shared_source")
                self.assertFalse(r["shared_upstream_observed"])
                self.assertEqual(r["sources"],[]);self.assertFalse(r["publisher_independence_verified"]);self.assertFalse(r["claim_proven"])
                self.assertEqual(len(r["direct_upstream_observed"]),1)
                link=r["direct_upstream_observed"][0]
                self.assertEqual(link["direction"],"A→B")
                self.assertEqual([c["column"] for c in link["locations"]],relation_columns)
                self.assertEqual(link["target_body_sha256"],digest(DATA[URL2].encode()))
                self.assertEqual(len(r["upstream_warnings"]),1)
                warning=r["upstream_warnings"][0]
                self.assertEqual((warning["status"],warning["table"],warning["row"]),(status,1,i+2))
                self.assertEqual([(c["column"],c["value"]) for c in warning["columns"]],[(4,ROWS[i][3]),(5,ROWS[i][4])])
                self.assertEqual(warning["body_sha256"],digest(DATA[URL1].encode()))
                self.assertEqual(warning["header_sha256"],r["observations"][0]["header_sha256"])
                self.assertEqual(warning["passage_sha256"],r["observations"][0]["passage_sha256"])
                self.assertEqual(transport.call_count,2)
        empty={"context":[{"kind":"upstream","value":""}]}
        self.assertEqual(context_state(empty,empty,COND),("metadata_pending",[],False))
