"""Synthetic legal OOXML XLSX package, actual NTFS/SQLite/GoalHost regression."""
import hashlib,io,json,sqlite3,tempfile,unittest,zipfile
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

import project_xlsx as x
import project_documents as docs
import project_port as pp
from local_projects import LocalProjects
from project_files import Refused,PinnedFiles
from goal_host import GoalHost,Denied
from agent_loop import AgentLoop
from tests.test_project_kb_cross_doc import digest

MAIN=x.S[1:-1];R=x.R[1:-1];REL=x.REL[1:-1];CT=x.CT[1:-1]
GRANT={"name":"budget.xlsx","sheet":"预算"}

def fixture(path=None,*,value="预算条目",visible=True,selected_name="预算",sheet=None,extra=None,external=False,macro=False):
    p1="xl/worksheets/sheet1.xml";p2="xl/worksheets/sheet2.xml"
    mime=dict(x.TYPES);mime={k:v for k,v in mime.items() if k in ("xl/workbook.xml","xl/styles.xml","xl/sharedStrings.xml")}
    if macro:mime["xl/workbook.xml"]="application/vnd.ms-excel.sheet.macroEnabled.main+xml"
    mime[p1]=mime[p2]=x.SHEET_TYPE
    types='<Types xmlns="'+CT+'"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
    types+=''.join('<Override PartName="/'+n+'" ContentType="'+v+'"/>' for n,v in mime.items())+'</Types>'
    root='<Relationships xmlns="'+REL+'"><Relationship Id="rId1" Type="'+x.OFFICE_R+'officeDocument" Target="xl/workbook.xml"/></Relationships>'
    rel='<Relationships xmlns="'+REL+'">' + ''.join('<Relationship Id="'+rid+'" Type="'+type+'" Target="'+target+'"/>' for rid,type,target in [
       ("rId1",x.OFFICE_R+"worksheet","/xl/worksheets/sheet1.xml"),("rId2",x.OFFICE_R+"worksheet","worksheets/sheet2.xml"),
       ("rId3",x.OFFICE_R+"styles","styles.xml"),("rId4",x.OFFICE_R+"sharedStrings","sharedStrings.xml")])
    if external:rel+='<Relationship Id="rIdX" Type="'+x.OFFICE_R+'externalLink" Target="https://example.invalid/external" TargetMode="External"/>'
    rel+='</Relationships>'
    wb='<workbook xmlns="'+MAIN+'" xmlns:r="'+R+'"><sheets><sheet name="'+selected_name+'" sheetId="1" r:id="rId1" state="'+('visible' if visible else 'hidden')+'"/><sheet name="未授权工作表" sheetId="2" r:id="rId2" state="hidden"/></sheets><calcPr calcId="191029"/></workbook>'
    # The second worksheet uses a shared string not referenced by the chosen sheet.
    shared='<sst xmlns="'+MAIN+'" count="2" uniqueCount="2"><si><t>'+value+'</t></si><si><t>隐藏源秘密词</t></si></sst>'
    styles='<styleSheet xmlns="'+MAIN+'"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
    if sheet is None:sheet='<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" s="1"><v>45292</v></c><c r="C1"><f>SUM(B1,1)</f><v>999998</v></c></row><row r="2"><c r="A2" t="inlineStr"><is><r><t>风险 </t></r><r><t>清单</t></r></is></c><c r="B2" t="b"><v>1</v></c><c r="C2" t="e"><v>#DIV/0!</v></c></row></sheetData>'
    files={"[Content_Types].xml":types,"_rels/.rels":root,"xl/workbook.xml":wb,"xl/_rels/workbook.xml.rels":rel,"xl/styles.xml":styles,
           "xl/sharedStrings.xml":shared,p1:'<worksheet xmlns="'+MAIN+'">'+sheet+'</worksheet>',
           p2:'<worksheet xmlns="'+MAIN+'"><sheetData><row r="1"><c r="A1" t="s"><v>1</v></c></row></sheetData></worksheet>'}
    if extra:files.update(extra)
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for name,text in files.items():z.writestr(name,text)
    raw=out.getvalue()
    if path is not None:path.write_bytes(raw)
    return raw

class StrictWorksheet(unittest.TestCase):
    def test_real_selected_shared_inline_numeric_and_no_other_sheet_read(self):
        raw=fixture();opened=[];original=zipfile.ZipFile.open
        def observe(self,name,*a,**k):
            opened.append(name if isinstance(name,str) else name.filename)
            return original(self,name,*a,**k)
        with patch.object(zipfile.ZipFile,"open",observe):result=x.read(raw,GRANT)
        self.assertEqual(result["sheet"],"预算")
        self.assertNotIn("xl/worksheets/sheet2.xml",opened)
        self.assertIn("xl/sharedStrings.xml",opened)
        self.assertEqual(result["omittedFormulas"],1);self.assertEqual(result["omittedErrors"],1)
        cells={r["cell"]:r for r in result["cells"]}
        self.assertEqual(set(cells),{"A1","B1","A2","B2"})
        self.assertEqual(cells["A1"]["quote"],"预算条目")
        self.assertEqual(cells["A2"]["quote"],"风险 清单")
        self.assertEqual((cells["B1"]["quote"],cells["B1"]["valueType"]),("45292","number_raw"))
        self.assertEqual((cells["B2"]["quote"],cells["B2"]["valueType"]),("1","boolean_raw"))
        self.assertNotIn("隐藏源秘密词",str(result));self.assertNotIn("999998",str(result))
    def test_hidden_mismatched_scope_and_hidden_rows_refused(self):
        for raw,grant in ((fixture(visible=False),GRANT),(fixture(),{"name":"budget.xlsx","sheet":"未授权工作表"}),
                          (fixture(),{"name":"budget.xlsx","sheet":"不存在"}),(fixture(sheet='<sheetData><row r="1" hidden="1"><c r="A1"><v>5</v></c></row></sheetData>'),GRANT),
                          (fixture(sheet='<cols><col min="1" max="1" hidden="1"/></cols><sheetData><row r="1"><c r="A1"><v>5</v></c></row></sheetData>'),GRANT)):
            with self.subTest(grant=grant):self.assertRaises(docs.ParseRefused,x.read,raw,grant)
        for grant in (None,{"name":"../evil.xlsx","sheet":"预算"},{"name":"book.xlsm","sheet":"预算"},{"name":"budget.xlsx","sheet":"预算/合同"}):
            self.assertRaises(docs.ParseRefused,x.read,fixture(),grant)
    def test_unknown_macro_external_and_traversal_refused(self):
        for raw in (fixture(extra={"xl/vbaProject.bin":"macro"}),fixture(macro=True),fixture(external=True),
                    fixture(extra={"xl/externalLinks/externalLink1.xml":"external"}),fixture(extra={"xl/../secret.xml":"bad"}),
                    fixture(extra={"xl/worksheets/_rels/sheet1.xml.rels":"bad"}),
                    fixture(extra={"xl/styles.xml":"A"*200000})):
            self.assertRaises(docs.ParseRefused,x.read,raw,GRANT)
    def test_row_col_cell_text_and_formula_only_bounds(self):
        for sheet in ('<sheetData><row r="129"><c r="A129"><v>5</v></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="AG1"><v>5</v></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>'+'a'*321+'</t></is></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="A1"><f>1+1</f><v>2</v></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="A1" t="s"><v>999</v></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="A2"><v>5</v></c></row></sheetData>',
                      '<sheetData><row r="1"><c r="A1"><f>WEBSERVICE("https://example.invalid")</f><v>55</v></c><c r="B1"><v>1</v></c></row></sheetData>'):
            with self.subTest(sheet=sheet[:80]):self.assertRaises(docs.ParseRefused,x.read,fixture(sheet=sheet),GRANT)
        sheet='<sheetData>'+''.join('<row r="'+str(i)+'">'+''.join('<c r="'+chr(65+j)+str(i)+'"><v>7</v></c>' for j in range(16))+'</row>' for i in range(1,14))+'</sheetData>'
        self.assertRaises(docs.ParseRefused,x.read,fixture(sheet=sheet),GRANT)
    def test_array_and_data_table_cached_members_never_literal(self):
        for formula in ('<f t="array" ref="A1:B1">ROW(A1:B1)</f>',
                        '<f t="dataTable" ref="A1:B1" dt2D="1" r1="A2" r2="B2"/>'):
            sheet = ('<sheetData><row r="1"><c r="A1">'+formula+'<v>111111</v></c>'
                     '<c r="B1"><v>987654</v></c><c r="C1"><v>7</v></c></row></sheetData>')
            with self.subTest(formula=formula):
                with self.assertRaisesRegex(docs.ParseRefused,"xlsx_range_formula_refused"):
                    x.read(fixture(sheet=sheet),GRANT)

    def test_active_sheet_component_refused(self):
        sheet='<sheetData><row r="1"><c r="A1"><v>5</v></c></row></sheetData><hyperlinks><hyperlink ref="A1" location="external"/></hyperlinks>'
        self.assertRaises(docs.ParseRefused,x.read,fixture(sheet=sheet),GRANT)

class ActualXlsxKB(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="xlsx-kb-",dir=Path(__file__).resolve().parents[1]);self.addCleanup(self.temp.cleanup)
        p=Path(self.temp.name);self.root=p/"synthetic";self.root.mkdir();self.main=p/"main.sqlite";self.registry=p/"project.sqlite"
        self.workbook=self.root/"budget.xlsx";fixture(self.workbook)
        self.txt=self.root/"contract.txt";self.txt.write_text("合同已经签署，供合成验证。",encoding="utf-8")
        self.other=self.root/"unapproved.xlsx";fixture(self.other,value="另一工作簿不授权")
        self.store=LocalProjects(self.registry);self.project=self.store.register("alice","synthetic",str(self.root),xlsx_grant=GRANT);self.store.select("alice",self.project)
        with closing(self.connect()) as db,db:
            db.execute("CREATE TABLE memory_access(session TEXT PRIMARY KEY)");db.executemany("INSERT INTO memory_access VALUES(?)",[("alice",),("bob",)])
        self.host=GoalHost(self.connect);self.frames=[]
        def planner(frame,stop):self.frames.append(frame);return json.dumps(dict(tool=pp.KB_SEARCH,args={}))
        self.loop=AgentLoop(self.connect,planner,goal_grant=self.host.grant)
    def tearDown(self):self.host.bind_project("alice",None)
    def connect(self):
        db=sqlite3.connect(self.main);db.row_factory=sqlite3.Row;return db
    def prepare(self,query):
        self.host.bind_project("alice",self.store.open_selected("alice"))
        return self.host.prepare("alice",goal=pp.KB_GOAL,question=query,scope=pp.SCOPE)["requestId"]
    def confirm(self,rid,owner="alice",before=None):
        def emit(raw,code,commit):
            if before:before()
            if commit:commit(lambda:1);raw=json.loads(raw)
            return raw,code
        return self.host.confirm(self.loop,owner,rid,20,emit)
    def query(self,q):
        body,code=self.confirm(self.prepare(q));self.assertEqual(code,200,body);self.assertEqual(body["writes"],0)
        return body["observations"][0]["data"]
    def test_actual_xlsx_txt_cross_source_sha_sheet_cell(self):
        result=self.query("预算，合同")
        self.assertEqual(result["method"],"lexical_cross_document_evidence")
        by={p["file"]:p for p in result["items"]};self.assertEqual(set(by),{"budget.xlsx","contract.txt"})
        a=by["budget.xlsx"];self.assertEqual((a["locator"],a["sheet"],a["cell"],a["number"]),("xlsx_cell","预算","A1",1))
        self.assertEqual(a["content_sha256"],digest(self.workbook));self.assertEqual(by["contract.txt"]["content_sha256"],digest(self.txt))
        self.assertEqual(a["quote"],"预算条目")
        self.assertEqual(result["xlsxSources"],[dict(file=self.workbook.name,sheet="预算",literalCells=4,omittedFormulas=1,omittedErrors=1)])
        self.assertNotIn(str(self.root),json.dumps(result,ensure_ascii=False))
        self.assertNotIn("预算条目",json.dumps(self.frames,ensure_ascii=False))
    def test_numeric_formula_hidden_and_other_no_leak(self):
        result=self.query("45292");p=result["items"][0]
        self.assertEqual((p["sheet"],p["cell"],p["valueType"],p["quote"]),("预算","B1","number_raw","45292"))
        self.assertEqual(self.query('“风险 清单”')["items"][0]["cell"],"A2")
        for q in ("999998","SUM","隐藏源秘密词","另一工作簿不授权"):
            with self.subTest(q=q):self.assertEqual(self.query(q)["items"],[])
    def test_legacy_unapproved_project_remains_text_only_without_reading_xlsx(self):
        with patch("project_xlsx.read",side_effect=AssertionError("must not parse unapproved XLSX")):
            other=self.store.register("alice","legacy",str(self.root));self.store.select("alice",other)
            result=self.query("合同")
            self.assertEqual([x["file"] for x in result["items"]],["contract.txt"])
            self.assertNotIn("xlsxSources",result);self.assertEqual(self.query("预算")["items"],[])
    def test_reindex_updated_sha_and_old_refs_invalid(self):
        old=self.query("预算")["items"][0];rid=self.prepare("预算")
        fixture(self.workbook,value="预算更新条目")
        self.store.refresh("alice",self.project)
        with self.assertRaises(Denied):self.confirm(rid)
        new=self.query("预算更新")["items"][0]
        self.assertEqual(new["cell"],"A1");self.assertEqual(new["sheet"],old["sheet"])
        self.assertNotEqual(new["ref"],old["ref"]);self.assertNotEqual(new["content_sha256"],old["content_sha256"])
        self.assertEqual(new["content_sha256"],digest(self.workbook))
    def test_ntfs_array_cache_update_refuses_refresh_and_stale_receipt(self):
        rid=self.prepare("45292")
        sheet=('<sheetData><row r="1"><c r="A1"><f t="array" ref="A1:B1">ROW(A1:B1)</f><v>1</v></c>'
               '<c r="B1"><v>987654</v></c><c r="C1"><v>7</v></c></row></sheetData>')
        fixture(self.workbook,sheet=sheet)
        with self.assertRaises(Refused):self.store.refresh("alice",self.project)
        body,code=self.confirm(rid)
        self.assertNotEqual(code,200)
        self.assertEqual(body["observations"],[])

    def test_changed_sheet_fails_refresh_and_old_source_previews(self):
        rid=self.prepare("预算");fixture(self.workbook,selected_name="重命名")
        with self.assertRaises(Refused):self.store.refresh("alice",self.project)
        body,code=self.confirm(rid);self.assertNotEqual(code,200);self.assertEqual(body["observations"],[])
    def test_revoke_before_first_byte_and_cross_owner(self):
        rid=self.prepare("预算")
        with self.assertRaises(Denied):self.confirm(rid,"bob")
        def revoke():
            with self.host.access_change("alice",False):
                with closing(self.connect()) as db,db:db.execute("DELETE FROM memory_access WHERE session='alice'")
        with self.assertRaises(Denied):self.confirm(rid,before=revoke)
        with self.assertRaises(Denied):self.confirm(rid)


class RegistrationCLI(unittest.TestCase):
    def test_explicit_filename_sheet_confirmation_only(self):
        import register_project,sys
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory(prefix="xlsx-cli-",dir=Path(__file__).resolve().parents[1]) as t:
            folder=Path(t)/"synthetic";folder.mkdir();fixture(folder/"budget.xlsx")
            db=Path(t)/"registry.sqlite"
            argv=["register_project","--index",str(db),"--session","alice","--name","synthetic",
                  "--directory",str(folder),"--xlsx-file","budget.xlsx","--xlsx-sheet","预算"]
            with patch.object(sys,"argv",argv),patch("builtins.input",side_effect=[str(folder),"wrong:sheet"]),redirect_stdout(io.StringIO()):
                register_project.main()
            self.assertFalse(db.exists())
            with patch.object(sys,"argv",argv),patch("builtins.input",side_effect=[str(folder),"budget.xlsx:预算"]),redirect_stdout(io.StringIO()):
                register_project.main()
            st=LocalProjects(db);self.assertEqual(len(st.list("alice")["projects"]),1)
            key=st.list("alice")["projects"][0]["id"];st.select("alice",key)
            p=st.open_selected("alice")
            try:self.assertEqual(p.knowledge(p.ticket,"预算")["items"][0]["cell"],"A1")
            finally:p.close()
