import hashlib,json
from pathlib import Path
import tempfile
from unittest.mock import patch
import zipfile
import xml.etree.ElementTree as ET
from research_desk import ResearchDesk
from office_preview import PreviewUnavailable
import public_web as web

with tempfile.TemporaryDirectory() as t, patch.object(web,"network",return_value=1):
    root=Path(t)
    desk=ResearchDesk(root)
    offer=desk.offer_excerpt("alice","示例",dict(url="https://docs.python.org/demo",passages=["Word 摘录测试 ABC", "第二行\n中文及 Unicode 𠀀"]),1)
    req=dict(id=offer["id"],action="save",application="Word",nonce=offer["wordNonce"])
    for bad in (dict(req,nonce=offer["nonce"]),dict(req,draft="private injected")):
        try:desk.request("alice",bad)
        except (PermissionError,ValueError):pass
        else:raise AssertionError("bad request accepted")
    try:desk.request("bob",req)
    except PermissionError:pass
    else:raise AssertionError("wrong owner")
    assert not list(root.iterdir())
    result=desk.request("alice",req)
    assert result["state"]=="saved" and result["application"]=="Word"
    files=list(root.iterdir());assert len(files)==1
    f=files[0];assert f.suffix==".docx" and hashlib.sha256(f.read_bytes()).hexdigest()==result["sha256"]
    with zipfile.ZipFile(f) as z:
        ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        xml=ET.fromstring(z.read("word/document.xml"))
        paragraphs=["".join(n.text or "" for n in p.findall(".//w:t",ns)) for p in xml.findall(".//w:p",ns)]
        assert "\n".join(paragraphs)==offer["draft"],(paragraphs,offer["draft"])
    for app,nonce in (("Word",offer["wordNonce"]),("Excel",offer["nonce"]),("PowerPoint",offer["pptNonce"])):
        try:desk.request("alice",dict(req,application=app,nonce=nonce))
        except PermissionError:pass
        else:raise AssertionError("replay accepted")
    assert list(root.iterdir())==files
    print(json.dumps({"state":result["state"],"application":result["application"],"sha256":result["sha256"],"original_sha256":result["original_sha256"],"one_file":True,"replay_denied":True,"docx_text_exact":True},ensure_ascii=False))
