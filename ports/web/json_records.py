"""Bounded, literal JSON scalar observations. Nothing is executable."""
from dataclasses import dataclass
import json,re
from source_receipt import digest


@dataclass(frozen=True)
class Number:
    raw:str


def number(raw):
    if len(raw)>100:raise ValueError("json_number_bound")
    return Number(raw)


def unique(pairs):
    out={}
    if len(pairs)>256:raise ValueError("json_object_bound")
    for key,value in pairs:
        if key in out:raise ValueError("json_duplicate_key")
        out[key]=value
    return out


def reject_constant(_):
    raise ValueError("json_not_finite")


def pointer_selector(term):
    # RFC6901 结构位置：单一、大小写敏感，不作通配、数组追加或链接跟踪。
    if type(term) is not str or not term.startswith("ptr:"):return None
    path=term[4:]
    if (not path.startswith("/") or term!=term.strip() or len(term)>60
            or re.search(r"~(?![01])|[\x00-\x1f\x7f-\x9f*]",path) or "-" in path.split("/")):
        raise ValueError("json_pointer_selector")
    return path


def observations(raw,term,guard):
    # JSON Pointer is a structural position, not an original-byte offset.
    guard()
    try:
        target=pointer_selector(term)
        if not isinstance(raw,str) or len(raw.encode("utf8"))>262144:raise ValueError()
        data=json.loads(raw,object_pairs_hook=unique,parse_int=number,parse_float=number,parse_constant=reject_constant)
        if type(data) not in (dict,list) or (type(data) is dict and any(k.casefold() in ("error","errors") for k in data)):
            raise ValueError("json_root")
        hits=[];nodes=0
        def walk(value,pointer,depth):
            nonlocal nodes
            nodes+=1
            if nodes%128==0:guard()
            if nodes>10000 or depth>12 or len(pointer)>512:raise ValueError("json_structure_bound")
            if type(value) is dict:
                for key,item in value.items():
                    if (len(key)>128 or re.search(r"[\x00-\x1f\x7f-\x9f]",key)
                            or re.search(r"token|credential|password|api[_-]?key|authorization|cookie|secret|captcha|challenge",key,re.I)):
                        raise ValueError("json_key_bound")
                    key.encode("utf8")
                    walk(item,pointer+"/"+key.replace("~","~0").replace("/","~1"),depth+1)
            elif type(value) is list:
                if len(value)>1000:raise ValueError("json_array_bound")
                for i,item in enumerate(value):walk(item,pointer+"/"+str(i),depth+1)
            else:
                if type(value) is str:
                    if len(value)>4096:raise ValueError("json_string_bound")
                    value.encode("utf8")
                    kind="string";text=json.dumps(value,ensure_ascii=False)
                elif type(value) is Number:kind="number";text=value.raw
                elif type(value) is bool:kind="boolean";text="true" if value else "false"
                elif value is None:kind="null";text="null"
                else:raise ValueError("json_type")
                # Display representation is bounded, and long fields retain their own digest.
                match=re.search(re.escape(term),text,re.I) if target is None else None
                if (pointer==target if target is not None else bool(match)) and len(hits)<4:
                    start=0 if target is not None else max(0,match.start()-180)
                    piece=text[start:start+590]
                    hit=dict(json_pointer=pointer,json_type=kind,text=piece,sha256=digest(piece.encode("utf8")))
                    if piece!=text:hit.update(start=start+1,end=start+len(piece),value_sha256=digest(text.encode("utf8")))
                    hits.append(hit)
        walk(data,"",0)
    except (ValueError,RecursionError,UnicodeError) as exc:
        raise OSError("new_host_json_unavailable") from exc
    guard()
    return hits
