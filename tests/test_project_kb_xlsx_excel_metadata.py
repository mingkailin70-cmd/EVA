"""Regression for the narrowly allowed native Excel metadata, no Office invocation."""
import io,unittest,zipfile
import xml.etree.ElementTree as E
import project_xlsx as x
import project_documents as docs
from tests.test_project_kb_xlsx import fixture,GRANT

def rewrite(data,edits):
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src,zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            dst.writestr(name,edits.get(name,src.read(name)))
        for name,value in edits.items():
            if name not in src.namelist():dst.writestr(name,value)
    return out.getvalue()

def foreign_metadata(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        workbook=E.fromstring(z.read("xl/workbook.xml"))
        box=E.SubElement(workbook,x.MC+"AlternateContent")
        c=E.SubElement(box,x.MC+"Choice",{"Requires":"x15"})
        E.SubElement(c,x.X15AC+"absPath",{"url":"C:\\SyntheticFixture\\"})
        E.SubElement(workbook,x.XR+"revisionPtr",{"revIDLastSave":"0","documentId":"8_{00000000-0000-0000-0000-000000000001}",
                      x.XR6+"coauthVersionLast":"47",x.XR6+"coauthVersionMax":"47",x.XR10+"uidLastSave":"{00000000-0000-0000-0000-000000000000}"})
        extlist=E.SubElement(workbook,x.S+"extLst")
        e=E.SubElement(extlist,x.S+"ext",{"uri":"{140A7094-0E35-4892-8432-C4D2E57EDEB5}"})
        E.SubElement(e,x.X15+"workbookPr",{"chartTrackingRefBase":"1"})
        e=E.SubElement(extlist,x.S+"ext",{"uri":"{B58B0392-4F1F-4190-BB64-5DF3571DCE5F}"})
        c=E.SubElement(e,x.XCF+"calcFeatures")
        for n in sorted(x.CALC_FEATURES):E.SubElement(c,x.XCF+"feature",{"name":n})
        e=E.SubElement(extlist,x.S+"ext",{"uri":"{D14903EA-33C4-47F7-8F05-3474C54BE107}"})
        E.SubElement(e,x.XWCV+"version",{"setVersion":"2"})
        sheet=E.fromstring(z.read("xl/worksheets/sheet1.xml"));E.SubElement(sheet,x.S+"phoneticPr",{"fontId":"1","type":"noConversion"})
        types=E.fromstring(z.read("[Content_Types].xml"))
        E.SubElement(types,x.CT+"Override",{"PartName":"/xl/calcChain.xml","ContentType":"application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml"})
        rel=E.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        E.SubElement(rel,x.REL+"Relationship",{"Id":"rId5","Type":x.OFFICE_R+"calcChain","Target":"calcChain.xml"})
        chain=E.Element(x.S+"calcChain");E.SubElement(chain,x.S+"c",{"r":"C1","i":"1","l":"1"})
    return rewrite(data,{"xl/workbook.xml":E.tostring(workbook),"xl/worksheets/sheet1.xml":E.tostring(sheet),
                         "[Content_Types].xml":E.tostring(types),"xl/_rels/workbook.xml.rels":E.tostring(rel),"xl/calcChain.xml":E.tostring(chain)})

def mutate(data,name,fn):
    with zipfile.ZipFile(io.BytesIO(data)) as z:tree=E.fromstring(z.read(name))
    fn(tree);return rewrite(data,{name:E.tostring(tree)})

class NativeExcelMetadata(unittest.TestCase):
    def setUp(self):self.data=foreign_metadata(fixture())
    def test_exact_inert_metadata_preserves_literal_selection(self):
        result=x.read(self.data,GRANT)
        self.assertEqual(result,x.read(fixture(),GRANT))
        self.assertEqual(result["omittedFormulas"],1)
        self.assertNotIn("SyntheticFixture",str(result))
    def test_native_ncr_revision_id_preserves_literal_selection(self):
        doc="13_ncr:1_{00000000-0000-0000-0000-000000000001}"
        raw=mutate(self.data,"xl/workbook.xml",lambda r, doc=doc:r.find(x.XR+"revisionPtr").set("documentId",doc))
        self.assertEqual(x.read(raw,GRANT),x.read(fixture(),GRANT))

    def test_unknown_ncr_revision_variants_refused(self):
        guid="{00000000-0000-0000-0000-000000000001}"
        for doc in ("13_ncr:2_"+guid,"13_ncr:1_extra_"+guid,"13_ncr:1_ncr:1_"+guid):
            with self.subTest(doc=doc):
                raw=mutate(self.data,"xl/workbook.xml",lambda r, doc=doc:r.find(x.XR+"revisionPtr").set("documentId",doc))
                self.assertRaises(docs.ParseRefused,x.read,raw,GRANT)

    def test_unknown_guid_feature_or_revision_attribute_refused(self):
        for fn in (
           lambda root:root.find(x.S+"extLst")[0].set("uri","{00000000-0000-0000-0000-000000000000}"),
           lambda root:root.find(".//"+x.XCF+"feature").set("name","microsoft.com:Unknown"),
           lambda root:root.find(x.XR+"revisionPtr").set("externalLink","https://example.invalid"),
           lambda root:E.SubElement(root.find(x.MC+"AlternateContent")[0],x.X15AC+"unknown")):
            with self.subTest(fn=fn):self.assertRaises(docs.ParseRefused,x.read,mutate(self.data,"xl/workbook.xml",fn),GRANT)
    def test_external_saved_path_or_wrong_calc_relation_refused(self):
        external=mutate(self.data,"xl/workbook.xml",lambda r:r.find(".//"+x.X15AC+"absPath").set("url","https://example.invalid/path"))
        self.assertRaises(docs.ParseRefused,x.read,external,GRANT)
        rel_external=mutate(self.data,"xl/_rels/workbook.xml.rels",lambda r:r[-1].set("TargetMode","External"))
        self.assertRaises(docs.ParseRefused,x.read,rel_external,GRANT)
        wrong_mime=mutate(self.data,"[Content_Types].xml",lambda r:r[-1].set("ContentType","application/xml"))
        self.assertRaises(docs.ParseRefused,x.read,wrong_mime,GRANT)
    def test_unknown_calc_chain_and_phonetic_shapes_refused(self):
        bad=[mutate(self.data,"xl/calcChain.xml",lambda r:r[0].set("r","A9999")),
             mutate(self.data,"xl/calcChain.xml",lambda r:E.SubElement(r,x.S+"f")),
             mutate(self.data,"xl/worksheets/sheet1.xml",lambda r:r.find(x.S+"phoneticPr").set("type","unknown"))]
        for raw in bad:self.assertRaises(docs.ParseRefused,x.read,raw,GRANT)
