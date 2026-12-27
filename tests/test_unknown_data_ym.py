from unittest import TestCase
from unittest.mock import patch
from ports.web.unknown_reader import UnknownRead
from tests.test_unknown_data import URL
from source_receipt import event,digest
import origin_reader as origin
import public_web as web

class ExplicitYearMonthTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(web,"network",return_value=(123,)))
    def confirm(self,url,body,term,mime):
        x=UnknownRead("alice","s","job",lambda *_:True,url,term,visual=True)
        r=event(url,body.encode(),"TLSv1.3",b"fixture",1,"article")
        r.update(trust="origin_tls",redirects=0,content_type=mime)
        with patch.object(origin,"_read",return_value=(body,r)) as read:
            result=x.confirm("alice",x.proposal)
            read.assert_called_once()
            with self.assertRaises(PermissionError):x.confirm("alice",x.proposal)
        return result
    def test_csv_exact_first_two_fields_and_literal_formula(self):
        lines=["year,month,value", "2024,4,0", "2024,  5,=2+2", '"2024",05,426.72',
               "2024,15,426", "other,2024,5", "2024,5.0,426", '2024,"5,426',
               "2023,5,426", "2024,50,426"]
        r=self.confirm(URL,"\r\n".join(lines)+"\r\n","ym:2024-05","text/csv")
        self.assertEqual([x["line"] for x in r["passages"]],[3,4])
        for obj,n in zip(r["passages"],(3,4)):
            self.assertEqual(obj["text"],lines[n-1])
            self.assertEqual(obj["sha256"],digest(lines[n-1].encode()))
        self.assertEqual(r["data_selector"],"first_two_fields_year_month")
        self.assertEqual(r["sources"],[])
        self.assertFalse(r["claim_proven"])
        self.assertNotIn("visual",r)
    def test_txt_whitespace_fields_not_other_columns(self):
        url="https://www.example.org/monthly.txt"
        lines=["year month value","2024  04 425", "2024\t5 426.9", "0 2024 5", "2024 5.0 425",'2024 "5" 426']
        r=self.confirm(url,"\n".join(lines),"ym:2024-05","text/plain")
        self.assertEqual(r["passages"],[dict(text=lines[2],sha256=digest(lines[2].encode()),line=3)])
        self.assertEqual(r["sources"],[])
    def test_invalid_reserved_selector_and_ordinary_match_unchanged(self):
        with patch.object(origin,"_read") as read:
            for term in ("ym:2024-13","ym:2024-5","ym:0000-01","ym:2024-00"):
                with self.assertRaises(ValueError):
                    UnknownRead("alice","s","job",lambda *_:True,URL,term)
            read.assert_not_called()
        r=self.confirm(URL,"2024-05-01,426.1\n2024,5,426.9\n","2024-05","text/csv")
        self.assertEqual([x["line"] for x in r["passages"]],[1])
        self.assertNotIn("data_selector",r)
    def test_long_row_source_range_preserved(self):
        row="2024,05,"+"X"*700
        r=self.confirm(URL,row,"ym:2024-05","text/csv")
        part=r["passages"][0]
        self.assertEqual((part["line"],part["start"],part["end"]),(1,1,590))
        self.assertEqual(part["text"],row[:590])
        self.assertEqual(part["line_sha256"],digest(row.encode()))
        self.assertEqual(part["sha256"],digest(row[:590].encode()))
