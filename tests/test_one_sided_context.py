"""Two explicit static table observations with opposite one-sided metadata gaps."""
from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.table_records import serial
from tests.test_statistical_method_compare import URL1,URL2,COND,table
from source_receipt import event,digest

HEAD1=["Quantity","Period","Unit","Station ID","Statistical method","Value"]
ROW1=["CO2","2024-05","ppm","","monthly mean","426.70"]
HEAD2=["Quantity","Period","Unit","Station ID","Value"]
ROW2=["CO2","2024-05","ppm","MLO","426.70"]
DATA={URL1:table(HEAD1,ROW1),URL2:table(HEAD2,ROW2)}
PICKS=[dict(index=0,column=6),dict(index=0,column=5)]
MISSING=[dict(side="A",kind="station",status="empty"),dict(side="B",kind="statistical_method",status="absent")]

def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0);return body,r

def check_result(r):
    assert r["context_status"]=="metadata_pending" and r["context_differences"]==[],r
    assert r["comparison"]==r["literal_relation"]=="literal_equal"
    assert r["context_missing"]==MISSING
    assert r["sources"]==[] and not r["publisher_independence_verified"] and not r["claim_proven"]
    assert r["relation"]=="unknown" and not r["shared_upstream_observed"]
    for o,head,row,url,pick in zip(r["observations"],(HEAD1,HEAD2),(ROW1,ROW2),(URL1,URL2),PICKS):
        assert o["value"]=="426.70" and (o["table"],o["row"],o["column"],o["header"])==(1,2,pick["column"],"Value")
        assert o["body_sha256"]==digest(DATA[url].encode())
        assert o["header_sha256"]==digest(serial(head).encode())
        assert o["passage_sha256"]==digest(serial(row).encode()) and o["original"]==serial(row)
    a,b=r["observations"]
    assert dict(kind="station_id",header="Station ID",column=4,value="") in a["context"]
    assert dict(kind="statistical_method",header="Statistical method",column=5,value="monthly mean") in a["context"]
    assert dict(kind="station_id",header="Station ID",column=4,value="MLO") in b["context"]
    assert all(x["kind"]!="statistical_method" for x in b["context"])

class OneSidedContext(TestCase):
    def test_missing_station_and_method_only_label_the_actual_side(self):
        with patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}),patch.object(web,"network",return_value=1),patch.object(origin_reader,"_read",side_effect=read) as transport:
            p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
            a=p.choose_local(key,URL1,"table:CO2");p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:CO2");p.confirm_local(key,b)
            r=p.request("owner",dict(action="compare_data",id=key,selection=PICKS,conditions=COND))
            check_result(r)
            self.assertEqual(transport.call_count,2)


class StationIdentity(TestCase):
    def test_matching_names_do_not_hide_missing_station_ids(self):
        from ports.web.data_compare import one_sided_context_missing, table_context
        def row(headers, values):
            return dict(table=1, context=table_context(dict(headers=headers, values=values), 1))
        headers = ["Station Name", "Station ID"]
        full = row(headers, ["MLO","01"])
        blank = row(headers, ["MLO",""])
        absent = row(headers[:1], ["MLO"])
        self.assertEqual(one_sided_context_missing(full,blank), [dict(side="B",kind="station_id",status="empty")])
        self.assertEqual(one_sided_context_missing(absent,full), [dict(side="A",kind="station_id",status="absent")])
        self.assertEqual(one_sided_context_missing(full,full), [])
