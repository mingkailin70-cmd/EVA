from unittest import TestCase
from unittest.mock import patch
import os
import origin_reader,public_web as web
from ports.web.unknown_native import NativeUnknownPicker
from ports.web.data_compare import table_context,context_state
from source_receipt import event,digest

URL1="https://www.example.org/monthly"
URL2="https://www.iana.org/monthly"
HEAD=["Quantity","Period","Unit","Station ID"]
COND={"quantity":"CO2","period":"2024-05","unit":"ppm"}
def table(head,row):
    return "<title>Public fixture</title><table><tr>"+"".join("<th>"+x+"</th>" for x in head)+"</tr><tr>"+"".join("<td>"+x+"</td>" for x in row)+"</tr></table>"
DATA={URL1:table(HEAD+["月均"],["CO2","2024-05","ppm","MLO","426.70"]),
      URL2:table(HEAD+["月末"],["CO2","2024-05","ppm","MLO","426.70"])}
def read(url,route,guard,**kw):
    guard();body=DATA[url];r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0);return body,r

class StatisticalMethod(TestCase):
    def test_same_station_time_unit_but_distinct_selected_methods(self):
        with patch.dict(os.environ,{"EVA_PUBLIC_DATA_COMPARE":"1","EVA_EXPLICIT_PUBLIC_TABLE":"1"}),patch.object(web,"network",return_value=1),patch.object(origin_reader,"_read",side_effect=read) as transport:
            p=NativeUnknownPicker();key=p.request("owner",{"action":"offer"})["id"]
            a=p.choose_local(key,URL1,"table:CO2");p.confirm_local(key,a)
            p.request("owner",dict(action="offer_data_second",id=key))
            b=p.choose_local(key,URL2,"table:CO2");p.confirm_local(key,b)
            r=p.request("owner",dict(action="compare_data",id=key,selection=[dict(index=0,column=5)]*2,conditions=COND))
            self.assertEqual(r["literal_relation"],"literal_equal")
            self.assertEqual(r["comparison"],"insufficient")
            self.assertEqual(r["context_status"],"explicit_metadata_difference")
            self.assertEqual(r["context_differences"],["statistical_method"])
            self.assertEqual(r["metadata_columns"],[])
            for i,(obs,method,url) in enumerate(zip(r["observations"],("月均","月末"),(URL1,URL2))):
                self.assertEqual((obs["table"],obs["row"],obs["column"],obs["header"]),(1,2,5,method))
                self.assertEqual(obs["body_sha256"],digest(DATA[url].encode()))
                self.assertEqual(obs["context"][-1],dict(kind="statistical_method",header=method,column=5,value=method,origin="column_header"))
                self.assertEqual(obs["value"],"426.70")
            self.assertEqual(r["sources"],[]);self.assertFalse(r["publisher_independence_verified"]);self.assertFalse(r["claim_proven"])
            self.assertEqual(transport.call_count,2)
        # 统计方法是明确说明列时仅保留原文字，不从未选值列或自由文本推断。
        a={"headers":["统计方法","Value","月末"],"values":["月均","426.70","426.71"]}
        b={"headers":["statistical method","Value"],"values":["月末","426.70"]}
        left=table_context(a,2);right=table_context(b,2)
        self.assertEqual(left,[dict(kind="statistical_method",header="统计方法",column=1,value="月均")])
        self.assertEqual(context_state({"context":left},{"context":right},COND),("explicit_metadata_difference",["statistical_method"],False))
        self.assertEqual(table_context({"headers":["Notes","Value","月均"],"values":["月末","426.70","426.71"]},2),[])

        blank=dict(kind="statistical_method",header="统计方法",column=1,value="")
        self.assertEqual(table_context({"headers":["统计方法","Value"],"values":["","426.70"]},2),[blank])
        known=[dict(kind=k,value=v) for k,v in COND.items()]
        self.assertEqual(context_state({"context":known+[blank]},{"context":known+[blank]},COND),
                         ("metadata_pending",[],False))
