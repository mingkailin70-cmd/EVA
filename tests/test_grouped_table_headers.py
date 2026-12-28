"""Limited two-row thead mapping; physical body rows and provenance retained."""
from unittest import TestCase
from ports.web.table_records import observations,serial
from source_receipt import digest,event

URL="https://www.example.org/grouped-stat"
GOOD='<table><thead><tr><th rowspan="2">Station</th><th colspan="2" scope="colgroup">Air quality (ppm)</th></tr><tr><th scope="col">CO2</th><th scope="col">CH4</th></tr></thead><tbody><tr><td>MLO</td><td>426.70</td><td>1.92</td></tr></tbody></table>'
BAD=GOOD.replace('<td>426.70</td><td>1.92</td>','<td colspan="2">MERGED_DECOY</td>')
DATA="<title>Public grouped fixture</title>"+BAD+GOOD
HEADERS=["Station","Air quality (ppm) / CO2","Air quality (ppm) / CH4"]
VALUES=["MLO","426.70","1.92"]

def read(url,route,guard,**kw):
    guard();assert url==URL
    r=event(url,DATA.encode(),"TLSv1.3",b"fixture",1,"article")
    r.update(trust="origin_tls",redirects=0);return DATA,r

def check(part):
    assert (part["table"],part["row"],part["headers"],part["values"])==(2,3,HEADERS,VALUES)
    assert part["header_sha256"]==digest(serial(HEADERS).encode()) and part["sha256"]==digest(serial(VALUES).encode())
    assert part["text"]==serial(VALUES) and part["header_structure_sha256"]==digest(serial(part["header_paths"]).encode())
    p=part["header_paths"]
    assert p[0]==[dict(row=1,cell=1,text="Station",colspan=1,rowspan=2)]
    assert p[1]==[dict(row=1,cell=2,text="Air quality (ppm)",colspan=2,rowspan=1),dict(row=2,cell=1,text="CO2",colspan=1,rowspan=1)]
    assert p[2][1]==dict(row=2,cell=2,text="CH4",colspan=1,rowspan=1)

class GroupedTable(TestCase):
    def test_two_layer_physical_mapping_and_refuse_ambiguous_groups(self):
        hit,=observations(DATA,"MLO",lambda:None);check(hit)
        for invalid in (BAD,GOOD.replace("CH4","CO2"),GOOD.replace('rowspan="2"','rowspan="3"'),
             GOOD.replace('<th scope="col">CH4</th>',''),GOOD.replace('<thead>','').replace('</thead>',''),
             GOOD.replace('<tr><th scope="col">CO2','<tr hidden><th scope="col">CO2'),
             GOOD.replace('</thead>','<tr><th>Third level</th></tr></thead>'),
             GOOD.replace('Air quality (ppm)','Air / quality')):
            self.assertEqual(observations(invalid,"MLO",lambda:None),[],invalid)

    def test_comparison_retains_selected_header_and_rejects_changed_position(self):
        import os
        from unittest.mock import patch
        from ports.web.data_compare import value
        hit,=observations(DATA,"MLO",lambda:None)
        _,receipt=read(URL,None,lambda:None)
        result=dict(url=URL,receipt=receipt,sources=[],passages=[hit],data_observation="html_table_rows")
        with patch.dict(os.environ,{"EVA_EXPLICIT_PUBLIC_TABLE":"1"}):
            pick=dict(index=0,column=2)
            row=value(result,pick)
            self.assertEqual(row["header_path"],hit["header_paths"][1])
            self.assertEqual(row["header_structure_sha256"],hit["header_structure_sha256"])
            hit["header_paths"][1][1]["cell"]=3
            self.assertIsNone(value(result,pick))
