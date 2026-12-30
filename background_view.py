"""在无网、无脚本的独立 Edge 渲染同次响应。禁止页面另取资源。"""
import subprocess
import sys
from pathlib import Path
import json
from urllib.parse import urlsplit

def _render_child(html, mode):
    python = Path(sys.base_prefix)/"python.exe"
    return subprocess.run([python,"-E","-P","-B",__file__,mode],input=html.encode(),
                          capture_output=True,timeout=21,creationflags=subprocess.CREATE_NO_WINDOW)

def observe_dom(html, terms, guard, *, url, receipt):
    """Host-approved bytes only, rendered candidate is not a source receipt."""
    import source_receipt as provenance
    def check():
        # Existing host guards raise on cancellation and return None on success.
        allowed = guard()
        if allowed is not None and allowed is not True:
            raise PermissionError("dom_scope")
    check()
    result = dict(channel="offline_background_dom", state="rendered_unavailable",
                  trust="rendered_unverified", lines=[], sources=[], url=None,
                  body_sha256=None)
    try:
        raw=html.encode("utf-8")
        if type(url) is not str or "\\" in url or any(ord(c)<=32 for c in url):
            return result
        u=urlsplit(url)
        if (u.scheme!="https" or not u.hostname or u.username is not None or u.password is not None
                or u.port == 0
                or not provenance.valid(receipt,url,"article") or len(raw)>1_048_576
                or receipt["bytes"] != len(raw) or receipt["digest"] != provenance.digest(raw)
                or type(terms) not in (tuple,list) or not 1<=len(terms)<=4
                or any(type(t) is not str or not 1<=len(t.strip())<=60
                       or any(ord(c)<32 for c in t) for t in terms)):
            return result
        result["body_sha256"]=receipt["digest"]
        proc=_render_child(html,"dom")
        if proc.returncode or len(proc.stdout)>32768:
            return result
        lines=json.loads(proc.stdout)
        if type(lines) is not list or len(lines)>32 or any(type(x) is not str or len(x)>512 for x in lines):
            return result
        normalize=lambda x:"".join(x.casefold().split())
        lines=[dict(text=line) for line in lines if all(normalize(t) in normalize(line) for t in terms)][:8]
        # Keep the exact request URL in the host receipt only. Query and fragment
        # data must not become part of the rendered candidate.
        return dict(result,state="rendered_observed" if lines else "rendered_no_match",lines=lines,
                    url=u._replace(query="",fragment="").geturl())
    except (AttributeError,TypeError,ValueError,OSError,subprocess.SubprocessError):
        return result
    finally:
        check()

# 仅从已渲染布局且完整在视口内的主区块文字节点取值；任何隐藏子节点都不拼接。
_DOM = r'''
() => {
  const blocked = /captcha|access denied|just a moment|sign[ -]?in|log[ -]?in|登录|验证|安全认证/i;
  if (blocked.test(document.title) || document.querySelector('input[type=password], [id*=captcha i], [class*=captcha i], [id*=challenge i], [class*=challenge i], dialog[open], [role=dialog]')) throw Error("blocked");
  const forbidden = 'form,input,textarea,select,button,a,nav,aside,footer,header,iframe,object,embed,script,style,noscript,template,dialog,[role=navigation],[role=dialog],[role=button],[hidden],[aria-hidden=true i],[inert],[contenteditable]';
  function visible(node) {
    for(let e=node;e;e=e.parentElement){
      if(e.matches(forbidden))return false;
      const s=getComputedStyle(e);
      if(s.display==="none"||s.visibility!=="visible"||Number(s.opacity)<1||s.contentVisibility==="hidden"||s.clipPath!=="none"||s.clip!=="auto"||s.filter!=="none"||s.transform!=="none"||s.maskImage!=="none"||s.pointerEvents==="none"||/^(rgba\(|transparent$)/i.test(s.color)||/^(rgba\(|transparent$)/i.test(s.webkitTextFillColor))return false;
    }
    return true;
  }
  const out=[];
  for(const block of document.querySelectorAll('main p,main h1,main h2,main h3,article p,article h1,article h2,article h3,[role=main] p,[role=main] h1,[role=main] h2')){
    if(out.length===32)break;
    if(!visible(block))continue;
    const walker=document.createTreeWalker(block,NodeFilter.SHOW_TEXT);
    let n,parts=[],bad=false;
    while((n=walker.nextNode())){
      if(!n.data.trim())continue;
      if(!visible(n.parentElement)){bad=true;break;}
      const range=document.createRange(); range.selectNodeContents(n);
      const rects=Array.from(range.getClientRects());
      if(!rects.length||rects.some(r=>{
         if(r.width<=0||r.height<=0||r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight)return true;
         const at=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
         return !at||!block.contains(at);
      })){bad=true;break;}
      parts.push(n.data);
      if(parts.join("").length>512){bad=true;break;}
    }
    const text=parts.join("").replace(/\s+/g," ").trim();
    if(!bad&&text&&!blocked.test(text))out.push(text);
  }
  return out;
}
'''


def screenshot(html):
    proc = _render_child(html,"png")
    if proc.returncode or not proc.stdout.startswith(b"\x89PNG"):
        raise OSError("后台 Edge 未能读取页面")
    return proc.stdout


def observe(html, terms, guard):
    """Render only the approved bytes; callers bind the body digest and scope."""
    import image_ocr
    from source_receipt import digest
    guard()
    result = dict(channel="offline_background_ocr", state="visual_unavailable",
                  trust="visual_unreviewed", lines=[], sources=[])
    try:
        png = screenshot(html)
        guard()
        observed = image_ocr.capture(png)
    except (OSError, ValueError, subprocess.SubprocessError):
        guard()
        return result
    guard()
    normalize = lambda text: "".join(text.casefold().split())
    lines = [dict(text=x["text"], box=x["box"]) for x in observed["lines"]
             if all(normalize(t) in normalize(x["text"]) for t in terms)][:8]
    return dict(result, state="visual_observed" if lines else "visual_no_match",
                lines=lines, width=observed["width"], height=observed["height"],
                screenshot_sha256=digest(png), confidence_available=False)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    html = sys.stdin.buffer.read().decode()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge",chromium_sandbox=True,timeout=10000)
        try:
            ctx = browser.new_context(offline=True,java_script_enabled=False,service_workers="block",
                                      viewport={"width":800,"height":540},accept_downloads=False)
            ctx.route("**/*",lambda route: route.abort())
            page = ctx.new_page()
            page.set_content("""<meta http-equiv="Content-Security-Policy"
                content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
                <style>nav,aside,footer,form,[role=navigation]{display:none!important}</style>"""+html,
                timeout=4500)
            block = page.locator('main h1,article h1,h1:visible').first
            if block.count():
                block.scroll_into_view_if_needed(timeout=1500)
            if sys.argv[1:] == ["dom"]:
                sys.stdout.buffer.write(json.dumps(page.evaluate(_DOM),ensure_ascii=False).encode("utf-8"))
            else:
                sys.stdout.buffer.write(page.screenshot(timeout=3000))
        finally:
            browser.close()

