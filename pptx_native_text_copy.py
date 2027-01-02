"""原生 PowerPoint 普通文本框新副本，全部已观察文本与页数读回。"""
import base64
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile
from file_copy_port import read_pinned
from office_preview import _lock
from pptx_text_copy import PptxTextCopy, package, ordinary_text
from project_documents import xml
from project_pptx import P,A,R,REL
from xlsx_native_numeric_copy import wait_owned_exit

_SCRIPT=r"""
$ErrorActionPreference='Stop'
if(Get-Process -Name POWERPNT -ErrorAction SilentlyContinue){exit 2}
$q=ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine())))
$launch=[DateTime]::UtcNow.Ticks
$app=New-Object -ComObject PowerPoint.Application
$doc=$null;$owned=0
try {
    $seen=@(Get-Process -Name POWERPNT -ErrorAction SilentlyContinue)
    if($seen.Count -ne 1 -or $seen[0].StartTime.ToUniversalTime().Ticks -lt $launch -or $app.Visible -ne 0 -or $app.Presentations.Count -ne 0 -or $app.Windows.Count -ne 0){exit 3}
    $owned=$seen[0].Id;$started=$seen[0].StartTime.ToUniversalTime().Ticks
    $app.AutomationSecurity=3
    function CheckOwner($n){
        $p=@(Get-Process -Name POWERPNT -ErrorAction SilentlyContinue)
        if($p.Count -ne 1 -or $p[0].Id -ne $owned -or $p[0].StartTime.ToUniversalTime().Ticks -ne $started -or $app.Visible -ne 0 -or $app.Presentations.Count -ne $n -or $app.Windows.Count -ne 0){throw 'powerpoint ownership changed'}
    }
    function CheckPresentation($readonly,$changed){
        CheckOwner 1
        if($doc.FullName -cne $q.path -or $doc.ReadOnly -ne $readonly -or $doc.Saved -ne -1 -or $doc.Windows.Count -ne 0 -or $doc.Slides.Count -ne $q.slides.Count){throw 'powerpoint presentation scope'}
        foreach($s in $q.slides){
            $slide=$doc.Slides.Item([int]$s.number)
            if($slide.SlideIndex -ne $s.number -or $slide.SlideShowTransition.Hidden -ne 0 -or $slide.Shapes.Count -ne $s.shapes.Count){throw 'powerpoint slide scope'}
            for($i=0;$i -lt $s.shapes.Count;$i++){
                $p=$s.shapes[$i];$shape=$slide.Shapes.Item($i+1)
                if($shape.Id -ne [int]$p.id -or $shape.Visible -ne -1 -or $shape.Type -ne 17 -or $shape.HasTextFrame -ne -1 -or $shape.TextFrame.HasText -ne -1){throw 'powerpoint shape identity'}
                $text=if($changed -and $s.number -eq $q.slide -and $p.id -eq $q.shape){$q.new}else{$p.text}
                if($shape.TextFrame.TextRange.Text -cne $text){throw 'powerpoint text mismatch'}
            }
        }
    }
    CheckOwner 0
    $read=if($q.write){0}else{-1}
    $doc=$app.Presentations.Open($q.path,$read,0,0)
    CheckPresentation $read $false
    'NATIVE_READ_OK'
    if($q.write){
        CheckOwner 1
        $shape=$doc.Slides.Item([int]$q.slide).Shapes.Item([int]$q.index+1)
        if($shape.Id -ne [int]$q.shape){throw 'powerpoint target changed'}
        $shape.TextFrame.TextRange.Text=[string]$q.new
        CheckOwner 1
        $doc.Save()
        $doc.Close();$doc=$null
        CheckOwner 0
        $doc=$app.Presentations.Open($q.path,-1,0,0)
        CheckPresentation -1 $true
        'NATIVE_WRITE_READBACK_OK'
    }
    function Digest($path){
        $h=[Security.Cryptography.SHA256]::Create()
        $f=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
        try { [BitConverter]::ToString($h.ComputeHash($f)).Replace('-','').ToLowerInvariant() }
        finally { $f.Dispose();$h.Dispose() }
    }
    $hash=Digest $q.path
    $doc.Close();$doc=$null
    CheckOwner 0
    if((Digest $q.path) -cne $hash){throw 'powerpoint file changed after readback'}
    "NATIVE_HASH:$hash"
    "PPT_PID:$owned"
    "PPT_STARTED:$started"
    "PPT_VERSION:$($app.Version)"
} finally {
    if($owned -and $doc -and $doc.FullName -ceq $q.path){$doc.Saved=-1;$doc.Close()}
    if($owned -and $app.Visible -eq 0 -and $app.Windows.Count -eq 0 -and $app.Presentations.Count -eq 0){$app.Quit()}
}
"""


def presentation_manifest(raw, slide, shape, *, native_generated=False):
    """先复用严格PPTX包白名单，再限定整个文件只包含普通可见文本框。"""
    _,index,old=package(raw,slide,shape,native_generated=native_generated)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        rel=xml(z.read('ppt/_rels/presentation.xml.rels'))
        mapping={e.get('Id'):(e.get('Target')[1:] if e.get('Target').startswith('/') else 'ppt/'+e.get('Target')) for e in rel if e.get('Type','').endswith('/slide')}
        pres=xml(z.read('ppt/presentation.xml'))
        result=[]
        for n,el in enumerate(pres.find(P+'sldIdLst'),1):
            root=xml(z.read(mapping[el.get(R+'id')]))
            if root.get('show','1') not in ('1','true'):raise ValueError('native_ppt_hidden_slide')
            tree=root.find(P+'cSld/'+P+'spTree')
            if any(e.tag not in (P+'nvGrpSpPr',P+'grpSpPr',P+'sp') for e in tree):raise ValueError('native_ppt_shapes')
            shapes=[];seen=set()
            for sp in tree.findall(P+'sp'):
                nv=sp.find(P+'nvSpPr/'+P+'cNvPr');sid=nv.get('id')
                if not sid or not sid.isascii() or not sid.isdigit() or int(sid)<1 or len(sid)>9 or sid in seen:raise ValueError('native_ppt_shape_id')
                seen.add(sid);shapes.append(dict(id=sid,text=ordinary_text(sp,nv,native_generated=native_generated)))
            if not 1<=len(shapes)<=16:raise ValueError('native_ppt_plain_shapes')
            result.append(dict(number=n,shapes=shapes))
    return result,index,old


def verify_same_parts(raw, result):
    # 原生保存允许内部关系根ID重排；所有实际关系类型、目标、模式及非根ID必须完全一致。
    with zipfile.ZipFile(io.BytesIO(raw)) as a, zipfile.ZipFile(io.BytesIO(result)) as b:
        if set(a.namelist())!=set(b.namelist()):raise ValueError("native_ppt_package_parts_changed")
        for name in a.namelist():
            if not name.endswith(".rels"):continue
            def rels(z):
                return sorted((e.get("Type"),e.get("Target"),e.get("TargetMode","Internal"),"" if name=="_rels/.rels" else e.get("Id")) for e in xml(z.read(name)))
            if rels(a)!=rels(b):raise ValueError("native_ppt_relationships_changed")


def native_roundtrip(raw, slide, shape, old, new, guard):
    guard()
    manifest,index,actual=presentation_manifest(raw,slide,shape)
    if actual!=old:raise PermissionError('native_ppt_source_changed')
    with tempfile.TemporaryDirectory(prefix='eva-ppt-native-') as stage:
        path=Path(stage)/'copy.pptx';path.write_bytes(raw)
        payload=dict(path=str(path),slides=manifest,slide=slide,shape=shape,index=index,new=new or '',write=new is not None)
        with _lock:
            guard()
            proc=subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'),
                '-NoProfile','-NonInteractive','-STA','-Command',_SCRIPT],input=base64.b64encode(json.dumps(payload,ensure_ascii=False).encode())+b'\n',
                capture_output=True,timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
            guard()
            lines=proc.stdout.decode('ascii','ignore').splitlines()
            if proc.returncode or 'NATIVE_READ_OK' not in lines or (new is not None and 'NATIVE_WRITE_READBACK_OK' not in lines):raise ValueError('native_ppt_unverified')
            receipt={s.split(':',1)[0]:s.split(':',1)[1] for s in lines if ':' in s}
            if not receipt.get('PPT_PID','').isdigit() or not receipt.get('PPT_STARTED','').isdigit() or not receipt.get('PPT_VERSION'):raise ValueError('native_ppt_exit_identity')
            try:wait_owned_exit(int(receipt['PPT_PID']),int(receipt['PPT_STARTED']))
            except ValueError:raise ValueError('native_ppt_exit_unverified') from None
        guard()
        _,result=read_pinned(path.parent,path.name)
        if hashlib.sha256(result).hexdigest()!=receipt.get('NATIVE_HASH'):raise ValueError('native_ppt_artifact_hash')
        if new is None:
            if result!=raw:raise ValueError('native_ppt_read_modified')
        else:
            expected=deepcopy(manifest);expected[slide-1]['shapes'][index]['text']=new
            after,post_index,post_value=presentation_manifest(result,slide,shape,native_generated=True)
            verify_same_parts(raw,result)
            if after!=expected or post_index!=index or post_value!=new:raise ValueError('native_ppt_other_shapes_changed')
        guard()
        return result,receipt


class NativePptxTextCopy(PptxTextCopy):
    enable_flag='EVA_PPTX_NATIVE_TEXT_COPY'
    def __init__(self,owner,root,source,target,current,slide,shape,new,listed_sha=None):
        super().__init__(owner,root,source,target,current,slide,shape,new,listed_sha)
        instance,raw=self.read_source()
        if instance!=self.source_id or hashlib.sha256(raw).hexdigest()!=self.sha:raise PermissionError('source_changed')
        _,self.native_preview=native_roundtrip(raw,self.slide,self.shape,self.old,None,self.guard)
    def preview(self,owner):return dict(super().preview(owner),method='native_ppt_text_copy',nativeReadback=True)
    def output_bytes(self,raw):
        result,self.native_commit=native_roundtrip(raw,self.slide,self.shape,self.old,self.new,self.guard)
        return result
    def confirm(self,owner,token):return dict(super().confirm(owner,token),method='native_ppt_text_copy',nativeReadback=True)
