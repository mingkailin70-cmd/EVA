"""未知公开原页只在已有可信本机选择器明确输入与确认。"""
from threading import RLock
from secrets import token_urlsafe
import time
import public_web as web
import origin_reader
from ports.web.unknown_reader import UnknownRead
from ports.web import data_compare,table_records,embedded_records,visible_links,section_records,unknown_text_compare


class NativeUnknownPicker:
    def __init__(self):
        self.jobs={}
        self.lock=RLock()
        self.closed=False

    def _live(self,j):
        now=time.monotonic()
        return not self.closed and now<j["end"] and now<j["lease"]

    def _check_route(self,key,j):
        # 网络检查也会耗时，交付或续租必须使用检查结束后的时刻。
        route=web.network()
        now=time.monotonic()
        if self.closed or route!=j["route"] or now>=min(j["end"],j["lease"]):
            self._discard(key,j)
            raise PermissionError()
        return now

    def pending(self):
        with self.lock:
            return tuple(k for k,j in self.jobs.items() if self._live(j) and j["state"]=="await_native")

    def request(self,owner,data):
        # HTTP只接受短时任务ID，绝不接收URL、关键词、确认或记录。
        if data=={"action":"offer"} or (set(data)=={"action","id","index"} and data["action"]=="offer_navigation"):
            followup= data["action"]=="offer_navigation"
            if followup and (type(data["id"]) is not str or type(data["index"]) is not int):
                raise ValueError()

            route=web.network()
            with self.lock:
                self.jobs={k:j for k,j in self.jobs.items() if self._live(j)}
                target=None;parent_link=None
                if followup:
                    # 只接受本次已经观察到的候选序号，不允许浏览器传入地址。
                    old=self.jobs.get(data["id"])
                    if (not old or old["owner"]!=owner or old["state"]!="observed"
                            or old["route"]!=route):
                        raise PermissionError()
                    candidates=old["result"].get("navigation",[])
                    if not 0<=data["index"]<len(candidates):
                        raise PermissionError()
                    target=candidates[data["index"]]
                    if old["result"].get("navigation_scope")=="static_anchor_text":
                        details=old["result"].get("navigation_details",[])
                        if not visible_links.enabled() or len(details)!=len(candidates):raise PermissionError()
                        detail=details[data["index"]]
                        if (detail["url"]!=target or detail["parent_url"]!=old["result"]["url"]
                                or detail["parent_body_sha256"]!=old["result"]["receipt"]["digest"]):raise PermissionError()
                        parent_link=dict(detail)
                    self._discard(data["id"],old)
                if self.closed or len(self.jobs)>=16 or any(j["owner"]==owner for j in self.jobs.values()):
                    raise PermissionError()
                key=token_urlsafe(24);now=time.monotonic()
                self.jobs[key]=dict(owner=owner,state="await_native",end=now+60,lease=now+12,route=route,reader=None,navigation_url=target)
                if parent_link is not None:self.jobs[key]["navigation_parent"]=parent_link
                return dict(id=key,state="await_native")
        action=data.get("action")
        allowed={"action","id","selection","conditions"} if action=="compare_data" else {"action","id"}
        if set(data)!=allowed or action not in ("status","cancel","offer_data_second","compare_data","offer_text_second","compare_text") or type(data["id"]) is not str:
            raise ValueError()
        key=data["id"]
        with self.lock:
            j=self.jobs.get(key)
            if not j or j["owner"]!=owner:raise PermissionError()
            if data["action"]=="cancel":
                self._discard(key,j)
                return dict(id=key,state="cancelled")
            now=self._check_route(key,j)
            if action in ("offer_text_second","compare_text"):
                if not unknown_text_compare.enabled() or j["state"]!="observed" or j.get("text_evidence") is None:
                    raise PermissionError()
                if action=="offer_text_second":
                    if "first_text_evidence" in j or "first_result" in j:raise PermissionError()
                    j["first_text_evidence"]=j.pop("text_evidence")
                    j.pop("result")
                    j.pop("navigation_parent",None)
                    j.update(state="await_native",reader=None,navigation_url=None)
                    return dict(id=key,state="await_native")
                if "first_text_evidence" not in j:raise PermissionError()
                result=unknown_text_compare.compare(j["first_text_evidence"],j["text_evidence"],(owner,owner,key))
                self._check_route(key,j)
                return result
            if action in ("offer_data_second","compare_data"):
                if not data_compare.enabled() or j["state"]!="observed" or not data_compare.is_data(j["result"]):
                    raise PermissionError()
                if action=="offer_data_second":
                    if "first_result" in j:raise PermissionError()
                    j["first_result"]=j.pop("result")
                    j.update(state="await_native",reader=None,navigation_url=None)
                    return dict(id=key,state="await_native")
                if "first_result" not in j:raise PermissionError()
                result=data_compare.compare(j["first_result"],j["result"],data["selection"],data["conditions"])
                self._check_route(key,j)
                return result
            j["lease"]=now+12
            result=dict(id=key,state=j["state"])
            if j["state"]=="observed":
                result["result"]=j["result"]
                if unknown_text_compare.enabled():
                    if "first_text_evidence" in j:
                        result["text_comparison_ready"]=j.get("text_evidence") is not None
                    elif j.get("text_evidence") is not None:
                        result["text_comparison_available"]=True
                if data_compare.enabled() and data_compare.is_data(j["result"]):
                    if "first_result" in j:result["first_result"]=j["first_result"]
                    else:result["comparison_available"]=True
            return result

    def _discard(self,key,j):
        # 持锁移除任务后取消，guard不能再使用已授权的旧结果。
        self.jobs.pop(key,None)
        if j.get("reader"):j["reader"].cancel(j["owner"])

    def discard_local(self,key):
        with self.lock:
            j=self.jobs.get(key)
            if j:self._discard(key,j)

    def selected_url(self,key):
        with self.lock:
            j=self.jobs.get(key)
            if not j or not self._live(j) or j["state"]!="await_native":
                raise PermissionError()
            return j.get("navigation_url")

    def selected_link(self,key):
        with self.lock:
            j=self.jobs.get(key)
            if not j or not self._live(j) or j["state"]!="await_native":raise PermissionError()
            return dict(j["navigation_parent"]) if "navigation_parent" in j else None

    def choose_local(self,key,url,term,*,visual=False,json_records=False):
        with self.lock:
            j=self.jobs.get(key)
            if not j or not self._live(j) or j["state"]!="await_native" or j["reader"]:
                raise PermissionError()
            first_text=j.get("first_text_evidence")
            if first_text is not None and (not unknown_text_compare.enabled()
                    or type(term) is not str or term.strip()!=first_text.term or url==first_text.url
                    or visual or json_records or origin_reader.explicit_data_url(url)
                    or term.strip().startswith(("ptr:","embed:","table:","section:","ym:"))):
                raise PermissionError()
            if "first_result" in j and (not data_compare.enabled() or
                    not (json_records or origin_reader.explicit_data_url(url) or table_records.enabled() and table_records.selector(term))):
                raise PermissionError()
            if j.get("navigation_url") is not None and url!=j["navigation_url"]:
                raise PermissionError()
            if "navigation_parent" in j and (not visible_links.enabled() or json_records
                    or origin_reader.explicit_data_url(url) or term.strip().startswith(("ptr:","embed:","table:","section:"))):
                raise PermissionError()
            self._check_route(key,j)
            def current(owner,session,task):
                with self.lock:
                    return (owner==session==j["owner"] and task==key and self.jobs.get(key) is j
                            and self._live(j) and j["state"] in ("await_native","reading")
                            and ("navigation_parent" not in j or visible_links.enabled()))
            reader=UnknownRead(j["owner"],j["owner"],key,current,url,term,visual=visual,json_records=json_records)
            if reader.route!=j["route"] or not self._live(j):
                self._discard(key,j);raise PermissionError()
            j["reader"]=reader
            return reader.proposal

    def confirm_local(self,key,proposal):
        with self.lock:
            j=self.jobs.get(key)
            if (not j or not self._live(j) or j["state"]!="await_native" or not j["reader"]
                    or proposal is not j["reader"].proposal):
                raise PermissionError()
            self._check_route(key,j)
            j["state"]="reading"
            reader=j["reader"]
        try:
            result=reader.confirm(j["owner"],proposal)
            with self.lock:
                if self.jobs.get(key) is not j:
                    raise PermissionError()
                self._check_route(key,j)
                if "navigation_parent" in j:
                    if not visible_links.enabled():raise PermissionError()
                    result["navigation_parent"]=dict(j["navigation_parent"])
                j.update(state="observed",result=result,text_evidence=getattr(reader,"text_evidence",None))
                return result
        except Exception:
            with self.lock:
                if self.jobs.get(key) is j:j["state"]="stopped"
            raise

    def shutdown(self):
        with self.lock:
            self.closed=True
            for key,j in tuple(self.jobs.items()):self._discard(key,j)


def choose_unknown_dialog(picker,task,parent):
    """已有本机窗口手动按钮：URL/词不来自网页或模型。"""
    from tkinter import simpledialog,messagebox
    success=False
    try:
        if task not in picker.pending():raise PermissionError()
        import origin_reader
        selected=picker.selected_url(task)
        if selected: url=selected
        elif origin_reader.explicit_json_enabled():
            url=simpledialog.askstring("EVA \u516c\u5f00\u5730\u5740", "\u8bf7\u8f93\u5165\u5b8c\u6574 HTTPS \u516c\u5f00\u539f\u9875\u6216 JSON \u6570\u636e URL\uff0cJSON \u9700\u5355\u72ec\u786e\u8ba4\u3002",parent=parent)
        else: url=simpledialog.askstring("EVA 新公开网址","请输入完整 HTTPS 公开原页地址（未知发布方）",parent=parent)
        if not url:return
        prompt="输入要匹配的关键词；确定CSV/TXT首两字段为年、月时可用 ym:2024-05"
        if origin_reader.explicit_json_enabled():prompt+="；已明确选择JSON时可输入 ptr:/a/0/value 精确取单一字段"
        if embedded_records.enabled():prompt+="；已知公开HTML嵌入JSON数据ID和路径时可输入 embed:ID:/pointer"
        if table_records.enabled():prompt+="；明确读取普通HTML表格可输入 table:关键词（仅完整单层或明确两层表头表格）"
        if section_records.enabled():prompt+="; section:\u7cbe\u786e\u7ae0\u8282\u6807\u9898 (\u6700\u591a52\u5b57)"
        term=simpledialog.askstring("EVA 关键词",prompt,parent=parent)
        if not term:return
        embedded_mode=embedded_records.enabled() and embedded_records.selector(term)
        table_mode=table_records.enabled() and table_records.selector(term)
        section_mode=section_records.enabled() and section_records.selector(term)
        json_records=(not embedded_mode and not table_mode and not section_mode and origin_reader.explicit_json_enabled() and origin_reader.explicit_json_url(url) and
                      messagebox.askyesno("EVA \u516c\u5f00 JSON", "\u662f\u5426\u4ec5\u8bfb\u53d6\u516c\u5f00 API JSON \u5b57\u6bb5\u503c\uff1f\u4e0d\u767b\u5f55\u3001\u4e0d\u4ee3\u66ff\u4f60\u626b\u63cf\u6216\u8bbf\u95ee\u5b57\u6bb5\u5185\u7684\u94fe\u63a5\u3002",parent=parent))
        proposal=picker.choose_local(task,url,term,visual=not json_records and not table_mode and not embedded_mode and not section_mode,json_records=json_records)
        text=(f"网址：{proposal.url}\n域名：{proposal.host}\n关键词：{proposal.term}\n"
              "路径：现有代理向 Google Public DNS 查询该域名，再直接 TLS 连接固定公网 IPv4。\n"
              "仅提供公开数据地址，勿填令牌或个人信息；CSV/TXT只在内存中读取匹配物理行，不下载到文件、不执行。\n"
              f"{proposal.notice}\n文字未命中时允许同一原页离线无脚本后台截图和本机OCR，不会发出新的网络请求，不作为可信引用。\n仅此页一次，确定发送？")
        if proposal.json_records:
            text=(f"\u5730\u5740\uff1a{proposal.url}\n\u57df\u540d\uff1a{proposal.host}\n\u5173\u952e\u8bcd\uff1a{proposal.term}\n"
                  "\u8def\u5f84\uff1aGoogle Public DNS + \u56fa\u5b9a\u516c\u7f51 IPv4 \u7684 TLS\u3002\n"
                  "\u4ec5\u8bfb\u53d6\u4e00\u6b21\u516c\u5f00 JSON\u3002256KiB\u4e0a\u9650\uff0c\u4ec5\u663e\u793a\u5339\u914d\u5b57\u6bb5\u503c\u3001\u8def\u5f84\u548cSHA-256\u3002\n"
                  "\u4e0d\u63d0\u4f9b\u51ed\u636e\u3001\u8ddf\u8e2a\u94fe\u63a5\u3001\u6267\u884c\u5185\u5bb9\u6216\u8d4b\u4e88\u6765\u6e90\u4fe1\u4efb\uff1b\u7ad9\u70b9\u5c06\u770b\u5230\u8bf7\u6c42 IP\u3002")
        if table_mode:
            text=(f"网址：{proposal.url}\n域名：{proposal.host}\n表格行匹配词：{table_mode}\n"
                  "路径：现有代理 Google Public DNS + 固定公网 IPv4 TLS。\n"
                  "只读本页静态HTML普通表格，核对正文摘要；复杂合并、缺表头不推断。"
                  "仅内存原值观察，不执行内容、不访问链接、不赋予来源信任。站点会看到请求出口。")
        if embedded_mode:
            ident,pointer=embedded_mode
            text=(f"网址：{proposal.url}\n域名：{proposal.host}\n明确数据ID：{ident}\nJSON Pointer：{pointer}\n"
                  "路径：现有代理 Google Public DNS + 固定公网 IPv4 TLS。\n"
                  "仅本页明确公开的唯一静态 application/json 数据，下载至内存；"
                  "不执行脚本、不访问链接、不列举其他数据、不提供凭据或来源信任。站点会看到出口。")
        if section_mode:
            text=(f"\u5730\u5740\uff1a{proposal.url}\n\u7cbe\u786e\u6807\u9898\uff1a{section_mode}\n"
                  "\u4ec5\u4e00\u6b21\u8bfb\u53d6\u516c\u5f00HTML (Google Public DNS + \u56fa\u5b9a\u516c\u7f51 IPv4 TLS)\u3002"
                  "\u53ea\u53d6\u8be5\u9759\u6001\u6807\u9898\u81f3\u4e0b\u4e00\u4e2a\u6807\u9898\u6216\u7ed3\u6784\u7ed3\u675f\u524d\u7684\u6bb5\u843d (\u6700\u591a12\u6761)\u3002"
                  "\u4e0d\u8bfb\u9690\u85cf\u6bb5\u843d\u3001\u4e0d\u6267\u884c\u811a\u672c\u3001\u4e0d\u8ddf\u8e2a\u94fe\u63a5\u6216\u63d0\u5347\u6765\u6e90\u4fe1\u4efb\u3002\u7ad9\u70b9\u5c06\u770b\u5230\u8bf7\u6c42IP\u3002")
        if visible_links.enabled() and not json_records and not table_mode and not embedded_mode and not section_mode and not origin_reader.explicit_data_url(url):
            text += "\n\u4ec5\u5c55\u793a\u539fHTML\u4e2d\u672a\u663e\u5f0f\u9690\u85cf\u7684\u666e\u901a\u540c\u6e90HTTPS\u94fe\u63a5\u6807\u9898\u53ca\u5730\u5740\uff0c\u4e0d\u4fdd\u8bc1\u771f\u5b9e\u6d4f\u89c8\u5668\u53ef\u89c1\u6027\uff0c\u4e0d\u6267\u884c\u811a\u672c\u6216\u81ea\u52a8\u8bbf\u95ee\u3002"
            parent_link=picker.selected_link(task) if selected else None
            if parent_link:
                text += (f"\n\u6765\u81ea\uff1a{parent_link['parent_url']}\n\u539f\u9875 SHA-256: {parent_link['parent_body_sha256']}"
                         f"\n\u539f\u94fe\u63a5\u6807\u9898\uff1a{parent_link['title']}\n\u6807\u9898 SHA-256: {parent_link['title_sha256']}")
        if messagebox.askyesno("EVA 本机单次新域确认",text,parent=parent):
            picker.confirm_local(task,proposal)
            success=True
            messagebox.showinfo("EVA","读取完成，未知发布方；请回工作台查看观察结果。",parent=parent)
    except (OSError, ValueError, PermissionError, KeyError):
        messagebox.showwarning("EVA","新域读取未完成或已失效，不自动重试。",parent=parent)
    finally:
        if not success:picker.discard_local(task)
