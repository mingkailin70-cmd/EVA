"""EVA isolated search preview. No formal service or database dependency."""
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from secrets import token_urlsafe
from time import monotonic
from urllib.parse import parse_qs

from agent_loop import AgentLoop
from p3_web import normalize_query, _public_url
from browser_fallback import manual_links

def make_handler(provider=None, *, prefix=""):
    if prefix not in ("", "/research"):
        raise ValueError("unsupported preview mount")
    home = prefix + "/"
    pending = {}
    def blocked(*a, **kw):
        raise RuntimeError("the preview cannot call the model or database")
    agent = AgentLoop(blocked, blocked)

    class UI(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def send_page(self, markup, status=200):
            page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width"><title>EVA 联网候选</title>'
                    '<main><h1>EVA 联网候选</h1>'+markup+'</main></html>').encode()
            self.send_response(status)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Security-Policy","default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Length",str(len(page)))
            self.end_headers()
            self.wfile.write(page)
        def host_ok(self):
            return self.headers.get("Host")==f"127.0.0.1:{self.server.server_port}"
        def do_GET(self):
            if self.path!=home or not self.host_ok():
                return self.send_page("<p>仅限本机预览。</p>",403)
            self.send_page(f'<p>只发送你确认的搜索词；搜索服务未配置时不会联网。</p>'
                           f'<form method="post" action="{prefix}/review"><label>公开搜索词 '
                           '<input name="query" required maxlength="240"></label><button>预览</button></form>')
        def do_POST(self):
            if not self.host_ok() or self.headers.get("Origin")!="http://"+self.headers["Host"]:
                return self.send_page("<p>必须在本机预览页面提交。</p>",403)
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not (0<size<=4096) or self.headers.get_content_type()!="application/x-www-form-urlencoded":
                    raise ValueError()
                params=parse_qs(self.rfile.read(size).decode(),strict_parsing=True,max_num_fields=2)
            except (UnicodeError,ValueError):
                return self.send_page("<p>请求无效。</p>",400)
            if self.path==prefix+"/review" and set(params)=={"query"} and len(params["query"])==1:
                q=normalize_query(params["query"][0])
                if not q: return self.send_page("<p>搜索词无效。</p>",400)
                now=monotonic()
                for token in list(pending):
                    if pending[token][1]<=now: pending.pop(token)
                if len(pending)>=16: return self.send_page("<p>确认请求过多，稍后再试。</p>",429)
                token=token_urlsafe(24)
                pending[token]=(q,now+(300 if provider is None else 90))
                return self.send_page(f'<p>即将发送：{escape(q)}</p>'+
                    ((f'<form method="post" action="{prefix}/search">'
                    f'<input type="hidden" name="ticket" value="{token}"><button>确认搜索</button></form>') if provider is not None else '')
                    + (manual_links(q)+f'<form method="post" action="{prefix}/attach"><input type="hidden" name="ticket" value="{token}">'
                       '<label>公开链接 <input name="url" type="url" required maxlength="2048"></label><button>带回链接（不验证正文）</button></form>' if provider is None else '')
                    + f'<p><a href="{home}">返回</a></p>')
            if provider is None and self.path==prefix+"/attach" and set(params)=={"ticket","url"} and all(len(v)==1 for v in params.values()):
                token=params["ticket"][0]
                record=pending.get(token)
                if not record or record[1]<=monotonic():
                    pending.pop(token,None)
                    return self.send_page(f'<p>链接提交已过期或已使用。 <a href="{home}">重新开始</a></p>',403)
                q=record[0]
                url=params["url"][0].strip()
                if len(url)>2048 or any(ord(c)<33 or c=="\\" for c in url) or not _public_url(url):
                    return self.send_page("<p>请输入公开 HTTPS 链接。返回原页可重填。</p>",400)
                if pending.pop(token,None) is not record:
                    return self.send_page("<p>该链接已提交。</p>",403)
                return self.send_page(f'<h2>手动附加：未读取正文，不作引用</h2><p>{escape(q)}</p>'
                                      f'<a rel="noreferrer" href="{escape(url,quote=True)}">{escape(url)}</a>'
                                      f'<p><a href="{home}">新查询</a></p>')
            if provider is not None and self.path==prefix+"/search" and set(params)=={"ticket"} and len(params["ticket"])==1:
                token=params["ticket"][0]
                record=pending.pop(token,None)
                if not record or record[1]<=monotonic():
                    return self.send_page(f'<p>确认已过期或使用，请<a href="{home}">重新输入</a>。</p>',403)
                q=record[0]
                result=agent.run_web_research("local-p3-preview",token,q,q,provider=provider)[0]
                data=result["observations"][0]["data"]
                status={"unavailable":"暂无授权的搜索通道","discovery_only":"找到链接，未核实可引用正文",
                        "single_source_reference":"单源参考，未经交叉核验"}.get(result["state"],"没有足够证据")
                rows=''.join(f'<li><a href="{escape(r["url"])}">{escape(r["title"])}</a></li>' for r in data["results"])
                cites=''.join(f'<blockquote>{escape(r["passage"])}</blockquote><a href="{escape(r["url"])}">{escape(r["title"])}</a>' for r in data["sources"])
                fallback=manual_links(q) if not data['results'] else ''
                return self.send_page(f'{fallback}<h2>{status}</h2><p>{escape(data["reason"])}</p><ul>{rows}</ul>{cites}'
                                      f'<p>用时（毫秒）：{escape(json.dumps(data["stage_ms"]))}</p><p><a href="{home}">新搜索</a></p>')
            return self.send_page("<p>请求无效。</p>",400)
    return UI

def make_server(provider=None, port=0, *, prefix=""):
    return HTTPServer(("127.0.0.1",port),make_handler(provider, prefix=prefix))

if __name__=="__main__":
    srv=make_server()
    print(f"http://127.0.0.1:{srv.server_port}/",flush=True)
    srv.serve_forever()
