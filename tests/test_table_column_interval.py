"""Reordered valid rows, duplicate-name rejection, and explicit interval mismatch."""
from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.table_records import serial
from tests.test_statistical_method_compare import URL1,URL2,COND,table
from source_receipt import event,digest

HEAD1=["Quantity","Period","Unit","Station ID","Statistical method","Statistical interval","Value"]
ROW1=["CO2","2024-05","ppm","MLO","monthly mean","2024-05-01/2024-05-15","426.70"]
HEAD2=["Value","Station ID","Statistical interval","Unit","Period","Quantity","Statistical method"]
ROW2=["426.70","MLO","2024-05-01/2024-05-31","ppm","2024-05","CO2","monthly mean"]
DUPLICATE=table(["Quantity","Value","value"],["CO2","111","999"])
DATA={URL1:DUPLICATE+table(HEAD1,ROW1),URL2:table(HEAD2,ROW2)+DUPLICATE}
PICKS=[dict(index=0,column=7),dict(index=0,column=1)]

def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0);return body,r

def check_result(r):
    assert r["comparison"]=="insufficient" and r["literal_relation"]=="literal_equal"
    assert r["context_status"]=="explicit_metadata_difference" and r["context_differences"]==["statistical_interval"],r
    assert r["context_missing"]==[] and r["metadata_columns"]==[]
    assert r["relation"]=="unknown" and r["overlap"]==[] and r["sources"]==[]
    assert not r["publisher_independence_verified"] and not r["claim_proven"]
    for o,head,row,url,pick,table_no in zip(r["observations"],(HEAD1,HEAD2),(ROW1,ROW2),(URL1,URL2),PICKS,(2,1)):
        assert o["value"]=="426.70"
        assert (o["table"],o["row"],o["column"],o["header"])==(table_no,2,pick["column"],"Value")
        assert o["body_sha256"]==digest(DATA[url].encode())
        assert o["header_sha256"]==digest(serial(head).encode())
        assert o["passage_sha256"]==digest(serial(row).encode()) and o["original"]==serial(row)
        col=head.index("Statistical interval")+1
        assert dict(kind="statistical_interval",header="Statistical interval",column=col,value=row[col-1]) in o["context"]

class TableColumnInterval(TestCase):
    def test_reordered_columns_reject_duplicates_and_mark_different_intervals(self):
        with patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}),patch.object(web,"network",return_value=1),patch.object(origin_reader,"_read",side_effect=read) as transport:
            p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
            a=p.choose_local(key,URL1,"table:CO2");first=p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:CO2");second=p.confirm_local(key,b)
            for result,table_no,head,row in ((first,2,HEAD1,ROW1),(second,1,HEAD2,ROW2)):
                hit,=result["passages"]
                self.assertEqual((hit["table"],hit["row"],hit["headers"],hit["values"]),(table_no,2,head,row))
            r=p.request("owner",dict(action="compare_data",id=key,selection=PICKS,conditions=COND))
            check_result(r)
            self.assertEqual(transport.call_count,2)
