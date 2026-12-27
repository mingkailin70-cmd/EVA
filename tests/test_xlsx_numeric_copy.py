
import hashlib,io,os,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from file_copy_picker import NativeFilePicker
from xlsx_numeric_copy import NumericXlsxCopy
from project_documents import ParseRefused
import project_xlsx as x
M=x.S[1:-1];R=x.R[1:-1];REL=x.REL[1:-1];CT=x.CT[1:-1]
def fixture(*,formula=False,protected=False,hidden=False,external=False,styled=False,format_id=0):
    parts={
      '[Content_Types].xml':f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{x.TYPES["xl/workbook.xml"]}"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="{x.SHEET_TYPE}"/><Override PartName="/xl/styles.xml" ContentType="{x.TYPES["xl/styles.xml"]}"/></Types>',
      '_rels/.rels':f'<Relationships xmlns="{REL}"><Relationship Id="r0" Type="{x.OFFICE_R}officeDocument" Target="xl/workbook.xml"/></Relationships>',
      'xl/workbook.xml':f'<workbook xmlns="{M}" xmlns:r="{R}"><sheets><sheet name="Budget" sheetId="1" r:id="r1" state="{"hidden" if hidden else "visible"}"/></sheets></workbook>',
      'xl/_rels/workbook.xml.rels':f'<Relationships xmlns="{REL}"><Relationship Id="r1" Type="{x.OFFICE_R}worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="r2" Type="{x.OFFICE_R}styles" Target="styles.xml"/>{"<Relationship Id=&quot;x&quot;/>" if False else ""}</Relationships>',
      'xl/styles.xml':f'<styleSheet xmlns="{M}"><fonts count="1"><font><b/></font></fonts><cellXfs count="1"><xf numFmtId="{format_id}" fontId="0"/></cellXfs></styleSheet>',
      'xl/worksheets/sheet1.xml':f'<worksheet xmlns="{M}"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>unchanged</t></is></c><c r="B1" s="{1 if styled else 0}"><v>12.5</v></c><c r="C1">{"<f>1+1</f>" if formula else ""}<v>2</v></c></row></sheetData>{"<sheetProtection/>" if protected else ""}</worksheet>'}
    if external:parts['xl/_rels/workbook.xml.rels']=parts['xl/_rels/workbook.xml.rels'].replace('</Relationships>',f'<Relationship Id="r3" Type="{x.OFFICE_R}externalLink" Target="https://example.invalid/a" TargetMode="External"/></Relationships>')
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as z:
        for n,b in parts.items():z.writestr(n,b)
    return output.getvalue()
class NumericEdit(unittest.TestCase):
    def test_native_picker_one_scoped_cell_ntfs(self):
        with tempfile.TemporaryDirectory() as t,patch.dict(os.environ,{'EVA_XLSX_NUMERIC_COPY':'1'}):
            root=Path(t);source=root/'source.xlsx';original=fixture();source.write_bytes(original)
            picker=NativeFilePicker()
            try:
                task=picker.offer_file('alice',lambda *a:True,lambda *a:True,lambda *_:None)
                preview=picker.choose_local(task,source,'new.xlsx',numeric=('Budget','B1','-38.25'))
                self.assertEqual((preview['sheet'],preview['cell'],preview['old'],preview['new']),('Budget','B1','12.5','-38.25'))
                self.assertEqual(list(root.iterdir()),[source]);self.assertNotIn('token',preview)
                result=picker.confirm_local(task);target=root/'new.xlsx'
                self.assertEqual(source.read_bytes(),original)
                self.assertEqual(result['source_sha256'],hashlib.sha256(original).hexdigest())
                self.assertEqual(result['sha256'],hashlib.sha256(target.read_bytes()).hexdigest())
                with zipfile.ZipFile(source) as a,zipfile.ZipFile(target) as b:
                    self.assertEqual(a.namelist(),b.namelist())
                    for n in a.namelist():
                        if n!='xl/worksheets/sheet1.xml':self.assertEqual(a.read(n),b.read(n))
                    self.assertEqual(b.read('xl/worksheets/sheet1.xml'),a.read('xl/worksheets/sheet1.xml').replace(b'<v>12.5</v>',b'<v>-38.25</v>'))
                parsed=x.read(target.read_bytes(),{'name':target.name,'sheet':'Budget'})
                self.assertEqual([(c['cell'],c['quote']) for c in parsed['cells']],[('A1','unchanged'),('B1','-38.25'),('C1','2')])
                with self.assertRaises(PermissionError):picker.confirm_local(task)
                print('NTFS source SHA',result['source_sha256'],'output SHA',result['sha256'])
            finally:picker.shutdown()
    def test_denials(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source=root/'source.xlsx';raw=fixture();source.write_bytes(raw);target=root/'new.xlsx'
            def op(sheet='Budget',cell='B1',new='8'):return NumericXlsxCopy('alice',root,source.name,target.name,lambda _:True,sheet,cell,new)
            with patch.dict(os.environ,{'EVA_XLSX_NUMERIC_COPY':''}):
                with self.assertRaises(PermissionError):op()
            with patch.dict(os.environ,{'EVA_XLSX_NUMERIC_COPY':'1'}):
                for cell,new in [('A1','8'),('B1','=1+1'),('B1','8'*16),('B1','12.5')]:
                    with self.assertRaises(ValueError):op(cell=cell,new=new)
                for bad in (fixture(formula=True),fixture(protected=True),fixture(hidden=True),fixture(external=True),fixture(styled=True),fixture(format_id=14)):
                    source.write_bytes(bad)
                    with self.assertRaises(ParseRefused):op()
                source.write_bytes(raw);c=op();ticket=c.preview('alice')
                for owner,token in [('bob',ticket['token']),('alice','bad')]:
                    with self.assertRaises(PermissionError):c.confirm(owner,token)
                target.write_bytes(b'protected')
                with self.assertRaises(OSError):c.confirm('alice',ticket['token'])
                self.assertEqual(target.read_bytes(),b'protected');target.unlink()
                c=op();ticket=c.preview('alice');source.write_bytes(raw+b'changed')
                with self.assertRaises(PermissionError):c.confirm('alice',ticket['token'])
                self.assertFalse(target.exists())
