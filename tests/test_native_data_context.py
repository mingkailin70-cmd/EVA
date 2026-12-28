from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from source_receipt import event,digest
from ports.web.data_compare import context_state

URL1="https://www.example.org/measurements"
URL2="https://www.iana.org/measurements"
HEAD=["Quantity","Period","Station Name","Station ID","Unit","Republished from","Value"]
L=["CO2","2024-05","Station A","STA01","ppm","Original publisher","426.70"]
R=["CO2","2024-06","Station A","STA02","ppb","Original publisher","426.70"]
COND={"quantity":"CO2","period":"2024-05","unit":"ppm"}

def table(row,headers=HEAD):
    return "<title>Official style fixture</title><table><tr>"+"".join("<th>"+x+"</th>" for x in headers)+"</tr><tr>"+"".join("<td>"+x+"</td>" for x in row)+"</tr></table>"
DATA={URL1:table(L),URL2:table(R)}
def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0)
    return body,r

class ContextData(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}))
        self.enterContext(patch.object(web,"network",return_value=1))
    def pair(self,first,second,column=7,conditions=COND,term="CO2"):
        p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
        with patch.dict(DATA,{URL1:first,URL2:second}),patch.object(origin_reader,"_read",side_effect=read) as transport:
            a=p.choose_local(key,URL1,"table:"+term);p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:"+term);p.confirm_local(key,b)
            r=p.request("owner",dict(action="compare_data",id=key,selection=[dict(index=0,column=column)]*2,conditions=conditions))
            self.assertEqual(transport.call_count,2)
        self.assertEqual(r["sources"],[]);self.assertFalse(r["claim_proven"])
        return r
    def test_conflicting_unit_period_same_name_distinct_id_shared_upstream(self):
        r=self.pair(table(L),table(R))
        self.assertEqual(r["comparison"],"insufficient")
        self.assertEqual(r["literal_relation"],"literal_equal")
        self.assertEqual(r["context_status"],"explicit_metadata_difference")
        self.assertEqual(set(r["context_differences"]),{"unit","period","station_id"})
        self.assertEqual(r["relation"],"possible_shared_source")
        self.assertTrue(r["shared_upstream_observed"])
        self.assertEqual(r["observations"][1]["body_sha256"],digest(table(R).encode()))
        self.assertEqual(r["observations"][1]["context"][3],dict(kind="station_id",header="Station ID",column=4,value="STA02"))
        self.assertEqual(r["observations"][1]["value"],"426.70")
    def test_missing_metadata_or_header_and_user_claim_conflict(self):
        r=self.pair(table(["CO2","426.70"],["Species","Value"]),table(["CO2","426.71"],["Species","Value"]),column=2)
        self.assertEqual(r["context_status"],"metadata_pending")
        self.assertEqual(r["relation"],"unknown")
        r=self.pair(table(L),table(R).replace("<th>Quantity</th>","<td>Quantity</td>"))
        self.assertIsNone(r["observations"][1])
        self.assertEqual(r["literal_relation"],"insufficient")
        self.assertEqual(r["context_status"],"metadata_pending")
        r=self.pair(table(L),table(L),conditions=dict(COND,unit="ppb",period="2024-06"))
        self.assertEqual(set(r["context_differences"]),{"unit","period"})
        self.assertEqual(r["comparison"],"insufficient")

    def test_metadata_cannot_substitute_for_observation(self):
        other=table(L[:-1]+["400"])
        for column in range(1,7):
            with self.subTest(column=column):
                r=self.pair(table(L),other,column=column)
                self.assertEqual(r["metadata_columns"],["A","B"])
                self.assertEqual(r["comparison"],"insufficient")
                self.assertEqual(r["observations"][0]["value"],L[column-1])
        self.assertEqual(self.pair(table(L),other)["comparison"],"literal_different")

    def test_explicit_labels_agree_without_independence(self):
        right=L.copy();right[-2]="Another explicit upstream";right[-1]="426.71"
        r=self.pair(table(L),table(right))
        self.assertEqual(r["context_status"],"metadata_labels_agree")
        self.assertEqual(r["literal_relation"],"literal_different")
        self.assertEqual(r["relation"],"unknown")
        self.assertFalse(r["publisher_independence_verified"])
        self.assertEqual(context_state({"value":"426.70","line":1},{"value":"426.70","json_pointer":"/value"},COND),
                         ("metadata_pending",[],False))

    def test_same_row_under_different_pages_is_not_independent(self):
        row = ["CO2","MLO","426.70"]
        headers = ["Quantity","Station ID","Value"]
        page = table(row,headers)
        other = page.replace("Official style fixture","Another publisher")
        result = self.pair(page,other,column=3)
        self.assertEqual(result["overlap"],["same_table_row"])
        self.assertEqual(result["relation"],"possible_shared_source")
        self.assertFalse(result["publisher_independence_verified"])
        self.assertEqual(self.pair(page,page,column=3)["overlap"],["same_body","same_table_row"])
        for changed in (other.replace("Station ID","Series"),other.replace("MLO","Other")):
            result = self.pair(page,changed,column=3)
            self.assertEqual(result["literal_relation"],"literal_equal")
            self.assertEqual(result["overlap"],[])
            self.assertEqual(result["relation"],"unknown")

    def test_shared_placeholder_is_not_a_shared_publisher(self):
        for label in ("N/A","unknown","未知","—"):
            with self.subTest(label=label):
                a,b=L.copy(),R.copy()
                a[5]=b[5]=label
                r=self.pair(table(a),table(b))
                self.assertFalse(r["shared_upstream_observed"])
                self.assertEqual(r["relation"],"unknown")
                self.assertEqual([(w["side"],w["status"]) for w in r["upstream_warnings"]],
                                 [("A","placeholder"),("B","placeholder")])
                self.assertEqual(r["upstream_warnings"][0]["columns"][0]["value"],label)

    def test_upstream_document_overlap_keeps_original_anchors(self):
        a,b=L.copy(),R.copy()
        a[5]="https://EXAMPLE.org:443/Report?year=2024#table1"
        b[5]="https://example.org/Report?year=2024#table2"
        r=self.pair(table(a),table(b))
        self.assertEqual(r["overlap"],["same_upstream_document"])
        self.assertFalse(r["shared_upstream_observed"])
        self.assertEqual(r["direct_upstream_observed"],[])
        self.assertEqual(r["relation"],"possible_shared_source")
        self.assertEqual([next(i["value"] for i in row["context"] if i["kind"]=="upstream")
                          for row in r["observations"]],[a[5],b[5]])
        for change in ("Report?year=2025","report?year=2024","Report/?year=2024"):
            b[5]="https://example.org/"+change
            self.assertEqual(self.pair(table(a),table(b))["relation"],"unknown")

    def test_empty_station_ids_cannot_establish_matching_labels(self):
        a=L.copy()
        a[3]=""
        r=self.pair(table(a),table(a))
        self.assertEqual(r["context_status"],"metadata_pending")
        self.assertEqual(r["context_missing"],[dict(side=s,kind="station_id",status="empty") for s in "AB"])

    def test_missing_unit_and_time_keep_location_and_side(self):
        a,b=L.copy(),L.copy()
        a[4]=""
        b[1]=""
        r=self.pair(table(a),table(b))
        self.assertEqual(r["context_status"],"metadata_pending")
        self.assertCountEqual(r["context_missing"],[dict(side="A",kind="unit",status="empty"),
                                                    dict(side="B",kind="period",status="empty")])
        for row,column in zip(r["observations"],(5,2)):
            self.assertTrue(any(i["column"]==column and i["value"]=="" for i in row["context"]))
