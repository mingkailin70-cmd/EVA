"""Persist only trusted evidence identifiers; reopening never reads document bytes."""
from dataclasses import dataclass
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import msvcrt
from pathlib import Path
import re

from local_projects import h
from project_files import api, info, identity, approved_root, open_checked, Close, Refused


class BasicInfo(c.Structure):
    _fields_ = [(n,c.c_longlong) for n in ("creation","access","write","change")] + [("attrs",w.DWORD)]


BasicOf = api("GetFileInformationByHandleEx",w.BOOL,w.HANDLE,c.c_int,w.LPVOID,w.DWORD)


def _stamp(handle):
    # NTFS ChangeTime detects edits even if LastWriteTime is restored. Access time is ignored.
    b = BasicInfo()
    if not BasicOf(handle,0,c.byref(b),c.sizeof(b)):
        raise Refused("metadata_unavailable")
    i = info(handle)
    return _digest([identity(handle),b.creation,b.write,b.change,b.attrs,i.highSize,i.lowSize])


def _raw(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def _digest(value):return hashlib.sha256(_raw(value).encode()).hexdigest()
def _hex(value,n):return type(value) is str and re.fullmatch("[0-9a-f]{"+str(n)+"}",value) is not None


LOCATION = {"locator","number","start","end","row","column","sheet","cell","page","slide","table","shape","paragraph"}
def citation_location(row):
    # 位置字段取原引用，不保存quote、OCR识别全文或模型解读。
    return {k:v for k,v in row.items() if k in LOCATION
            and (type(v) is int or type(v) is str and len(v)<=128)}


def _capture(project, sources, kind, selection):
    p=project.files.pin
    project.guard(project.ticket)
    if not p or not sources or len(sources)>3:raise Refused("goal_evidence_source")
    rows={}
    for src in sources:
        name, fid, sha = src["file"],src["fileId"],src["sha256"]
        pinned=p.sources.get(name)
        if (not pinned or h(project.key+"\0"+name)[:24]!=fid or pinned["sha256"]!=sha
                or name not in p.handles):
            raise Refused("goal_evidence_source_changed")
        handle=msvcrt.get_osfhandle(p.handles[name].fileno())
        if identity(handle)!=pinned["instance"]:raise Refused("goal_evidence_source_changed")
        rows[fid]=dict(fileId=fid,sha256=sha,instance=pinned["instance"],stamp=_stamp(handle))
    record=dict(schema=1,kind=kind,project=project.key,generation=project.generation,
                rootInstance=p.root_identity,sources=list(rows.values()),selection=selection)
    record["binding"]=_digest(record)
    project.guard(project.ticket)
    return GoalSourceBinding(_raw(record))


def bind_citations(project,sources):
    return _capture(project,sources,"citation",
                    [dict(fileId=s["fileId"],ref=s["ref"],location=citation_location(s["location"]))
                     for s in sources])


def bind_comparison(project,evidence):
    # #41 可直接使用同一已交付比较回执；不持久化键文本、金额、单位或差额。
    if evidence.get("alignment") not in ("explicit_key_sum","explicit_text_key"):
        raise Refused("goal_evidence_comparison")
    return _capture(project,evidence["sources"],"comparison",dict(
        alignment=evidence["alignment"],
        scopes=[{k:s[k] for k in ("fileId","sheet","keyColumn","valueColumn","firstRow","lastRow")}
                for s in evidence["sources"]],
        items=[{k:p[k] for k in ("index","state","leftRows","rightRows")}
               for p in evidence["pairs"]]))


def _decode(text):
    if type(text) is not str or len(text)>16384:raise Refused("goal_evidence_record")
    try:
        d=json.loads(text)
        if set(d)!={"schema","kind","project","generation","rootInstance","sources","selection","binding"}:
            raise ValueError()
        if type(d["schema"]) is not int or d["schema"]!=1 or d["kind"] not in ("citation","comparison"):
            raise ValueError()
        if not (_hex(d["project"],32) and _hex(d["generation"],32) and _hex(d["rootInstance"],64)):
            raise ValueError()
        if d["binding"]!=_digest({k:v for k,v in d.items() if k!="binding"}):raise ValueError()
        src=d["sources"]
        if type(src) is not list or not 1<=len(src)<=3:raise ValueError()
        for x in src:
            if set(x)!={"fileId","sha256","instance","stamp"} or not _hex(x["fileId"],24) or not all(
                    _hex(x[k],64) for k in ("sha256","instance","stamp")):raise ValueError()
        ids={x["fileId"] for x in src}
        if len(ids)!=len(src):raise ValueError()
        sel=d["selection"]
        if d["kind"]=="citation":
            if type(sel) is not list or not 1<=len(sel)<=3:raise ValueError()
            for x in sel:
                if (set(x)!={"fileId","ref","location"} or x["fileId"] not in ids
                        or not _hex(x["ref"],64) or type(x["location"]) is not dict
                        or citation_location(x["location"])!=x["location"]):raise ValueError()
        else:
            if set(sel)!={"alignment","scopes","items"} or sel["alignment"] not in ("explicit_key_sum","explicit_text_key"):
                raise ValueError()
            if len(src)!=2 or type(sel["scopes"]) is not list or len(sel["scopes"])!=2:raise ValueError()
            for s in sel["scopes"]:
                if not (set(s)=={"fileId","sheet","keyColumn","valueColumn","firstRow","lastRow"}
                        and s["fileId"] in ids and (s["sheet"] is None or type(s["sheet"]) is str and len(s["sheet"])<=128)
                        and all(type(s[k]) is int and s[k]>0 for k in ("keyColumn","valueColumn","firstRow","lastRow"))):
                    raise ValueError()
            if {s["fileId"] for s in sel["scopes"]}!=ids:raise ValueError()
            if type(sel["items"]) is not list or not 1<=len(sel["items"])<=3:raise ValueError()
            for x in sel["items"]:
                if (set(x)!={"index","state","leftRows","rightRows"}
                        or type(x["index"]) is not int or x["index"]<1
                        or x["state"] not in ("different","not_comparable","unmatched_key","ambiguous_key","missing_or_nontext_key")
                        or any(type(x[k]) is not list or any(type(v) is not int or v<1 for v in x[k])
                               for k in ("leftRows","rightRows"))):raise ValueError()
        return d
    except (ValueError,KeyError,TypeError,AttributeError) as exc:
        raise Refused("goal_evidence_record") from exc


@dataclass(frozen=True)
class GoalSourceBinding:
    text:str

    def encode_for(self,project,generation,files):
        d=_decode(self.text)
        if (d["project"],d["generation"])!=(project,generation):raise Refused("goal_evidence_scope")
        actual={(f["fileId"],f["sha256"]) for f in files}
        if any((x["fileId"],x["sha256"]) not in actual for x in d["sources"]):
            raise Refused("goal_evidence_scope")
        return self.text


def status(text,project,generation,root,manifest,*,original):
    d=_decode(text)
    if (d["project"],d["generation"])!=(project,original):raise Refused("goal_evidence_scope")
    catalog={h(project+"\0"+name)[:24]:(name,instance,sha) for name,instance,sha in manifest["files"]}
    # 仅核准已登记根目录及文件属性；不会通过旧引用读取当前私有字节。
    p=None
    root_handle=None
    try:
        path=approved_root(root)
        root_handle=open_checked(path,True)
        if identity(root_handle)==d["rootInstance"]==manifest["root_instance"]:p=path
    except (OSError,Refused):pass
    results=[]
    try:
        for source in d["sources"]:
            fid=source["fileId"];row=catalog.get(fid)
            state="stale"
            if not row:state="missing"
            elif p is not None:
                name,instance,sha=row
                try:
                    if Path(name).name!=name or name in (".",".."):
                        raise Refused("goal_evidence_path")
                    file=p/name
                    file.lstat()
                    handle=open_checked(file,metadata_only=True)
                    try:
                        if (generation==d["generation"] and instance==source["instance"]
                                and sha==source["sha256"] and identity(handle)==instance
                                and _stamp(handle)==source["stamp"]):
                            state="current"
                    finally:Close(handle)
                except FileNotFoundError:state="missing"
                except (OSError,Refused):pass
            result=dict(fileId=fid,sha256=source["sha256"],state=state)
            if row is not None:result["file"]=row[0]
            results.append(result)
    finally:
        if root_handle is not None:Close(root_handle)

    states={s["state"] for s in results}
    state="missing" if "missing" in states else "stale" if "stale" in states else "current"
    return dict(state=state,kind=d["kind"],binding=d["binding"],generation=d["generation"],
                sources=results,selection=d["selection"],verification="registered_version_and_ntfs_metadata",
                contentRehashed=False)
