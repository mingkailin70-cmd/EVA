"""未知公开原页只在已有可信本机选择器明确输入与确认。"""
from threading import RLock
from secrets import token_urlsafe
import time
import public_web as web
from ports.web.unknown_reader import UnknownRead


class NativeUnknownPicker:
    def __init__(self):
        self.jobs={}
        self.lock=RLock()
        self.closed=False

    def _live(self,j):
        now=time.monotonic()
        return not self.closed and now<j["end"] and now<j["lease"]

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
                target=None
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
                    self._discard(data["id"],old)
                if self.closed or len(self.jobs)>=16 or any(j["owner"]==owner for j in self.jobs.values()):
                    raise PermissionError()
                key=token_urlsafe(24);now=time.monotonic()
                self.jobs[key]=dict(owner=owner,state="await_native",end=now+60,lease=now+12,route=route,reader=None,navigation_url=target)
                return dict(id=key,state="await_native")
        if set(data)!={"action","id"} or data["action"] not in ("status","cancel") or type(data["id"]) is not str:
            raise ValueError()
        key=data["id"]
        with self.lock:
            j=self.jobs.get(key)
            if not j or j["owner"]!=owner:raise PermissionError()
            if data["action"]=="cancel":
                self._discard(key,j)
                return dict(id=key,state="cancelled")
            if not self._live(j) or web.network()!=j["route"]:
                self._discard(key,j)
                raise PermissionError()
            j["lease"]=time.monotonic()+12
            result=dict(id=key,state=j["state"])
            if j["state"]=="observed":
                result["result"]=j["result"]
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

    def choose_local(self,key,url,term,*,visual=False):
        with self.lock:
            j=self.jobs.get(key)
            if not j or not self._live(j) or j["state"]!="await_native" or j["reader"]:
                raise PermissionError()
            if j.get("navigation_url") is not None and url!=j["navigation_url"]:
                raise PermissionError()
            if web.network()!=j["route"]:self._discard(key,j);raise PermissionError()
            def current(owner,session,task):
                with self.lock:
                    return (owner==session==j["owner"] and task==key and self.jobs.get(key) is j
                            and self._live(j) and j["state"] in ("await_native","reading"))
            reader=UnknownRead(j["owner"],j["owner"],key,current,url,term,visual=visual)
            if reader.route!=j["route"]:
                self._discard(key,j);raise PermissionError()
            j["reader"]=reader
            return reader.proposal

    def confirm_local(self,key,proposal):
        with self.lock:
            j=self.jobs.get(key)
            if (not j or not self._live(j) or j["state"]!="await_native" or not j["reader"]
                    or proposal is not j["reader"].proposal):
                raise PermissionError()
            if web.network()!=j["route"]:
                self._discard(key,j);raise PermissionError()
            j["state"]="reading"
            reader=j["reader"]
        try:
            result=reader.confirm(j["owner"],proposal)
            with self.lock:
                if self.jobs.get(key) is not j or not self._live(j) or web.network()!=j["route"]:
                    raise PermissionError()
                j.update(state="observed",result=result)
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
        url=picker.selected_url(task) or simpledialog.askstring("EVA 新公开网址","请输入完整 HTTPS 公开原页地址（未知发布方）",parent=parent)
        if not url:return
        term=simpledialog.askstring("EVA 关键词","输入要匹配的关键词；确定CSV/TXT首两字段为年、月时可用 ym:2024-05",parent=parent)
        if not term:return
        proposal=picker.choose_local(task,url,term,visual=True)
        text=(f"网址：{proposal.url}\n域名：{proposal.host}\n关键词：{proposal.term}\n"
              "路径：现有代理向 Google Public DNS 查询该域名，再直接 TLS 连接固定公网 IPv4。\n"
              "仅提供公开数据地址，勿填令牌或个人信息；CSV/TXT只在内存中读取匹配物理行，不下载到文件、不执行。\n"
              f"{proposal.notice}\n文字未命中时允许同一原页离线无脚本后台截图和本机OCR，不会发出新的网络请求，不作为可信引用。\n仅此页一次，确定发送？")
        if messagebox.askyesno("EVA 本机单次新域确认",text,parent=parent):
            picker.confirm_local(task,proposal)
            success=True
            messagebox.showinfo("EVA","读取完成，未知发布方；请回工作台查看观察结果。",parent=parent)
    except (OSError, ValueError, PermissionError, KeyError):
        messagebox.showwarning("EVA","新域读取未完成或已失效，不自动重试。",parent=parent)
    finally:
        if not success:picker.discard_local(task)
