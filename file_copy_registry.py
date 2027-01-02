"""文件副本工作台登记：只发送 ID，路径和确认留在本机选择器。"""
from contextlib import closing
import json
from pathlib import Path
from threading import Lock
from secrets import token_urlsafe
import time

from project_files import open_checked, Close, identity


class FileCopyRegistry:
    def __init__(self, picker, projects, acl):
        self.picker, self.projects, self.acl = picker, projects, acl
        self.jobs = {}
        self.lock = Lock()
        self.offer_lock = Lock()

    def request(self, owner, data):
        if data in ({"action":"offer"},{"action":"offer_directory"}):
            with self.offer_lock:
                return self._request(owner, data)
        return self._request(owner, data)

    def offer_chat(self, owner, current_chat):
        # 仅可信宿主调用。模型/HTTP不能传入权限回调。
        if not callable(current_chat) or current_chat() is not True:
            raise PermissionError("chat_scope_changed")
        with self.offer_lock:
            return self._request(owner, {"action":"offer"}, current_chat=current_chat)

    def _request(self, owner, data, *, current_chat=None):
        if data in ({"action":"offer"},{"action":"offer_directory"}):
            directory=data["action"]=="offer_directory"
            if current_chat is not None and current_chat() is not True:
                raise PermissionError("chat_scope_changed")
            epoch = self.acl(owner)
            if epoch is None:
                raise PermissionError()
            version = self.picker.registry_version(self.projects.path)
            with self.projects.lock, closing(self.projects.connect(True)) as db:
                project = self.projects.selected(owner)
                if project is None:
                    raise PermissionError()
                row = self.projects._row(db, owner, project)
                gen, root, instance = row["gen"], Path(row["root"]), json.loads(row["manifest"])["root_instance"]
            job = dict(owner=owner, end=time.monotonic()+60, state="await_native")
            def current(who, task):
                with self.lock:
                    ok = self.jobs.get(task) is job and job["state"] == "await_native" and time.monotonic() < job["end"]
                if (not ok or who != owner or self.acl(owner) != epoch
                        or (current_chat is not None and current_chat() is not True)):
                    return False
                with self.projects.lock:
                    active = self.projects.current(owner, project, gen)
                return active and self.picker.registry_version(self.projects.path) == version
            def root_allowed(who, selected):
                if who != owner or selected != root:
                    return False
                # 本机选择的目录必须仍然是登记时的 NTFS 实体。
                h = open_checked(selected, True)
                try:
                    return identity(h) == instance
                finally:
                    Close(h)
            def artifact_current(who, task):
                with self.lock:
                    ok=self.jobs.get(task) is job and job["state"]=="copied" and time.monotonic()<job["end"]
                if not ok or who!=owner or self.acl(owner)!=epoch or (current_chat is not None and current_chat() is not True):return False
                with self.projects.lock:
                    active=self.projects.current(owner,project,gen)
                return active and self.picker.registry_version(self.projects.path)==version
            def publish(result, *, artifact=None):
                with self.lock:
                    if self.jobs.get(task) is job:
                        if directory:
                            if result["state"]!="created":raise ValueError("directory_receipt")
                            job.update(state="created",writes=1)
                        else:
                            if result["state"] not in ("copied","renamed","rename_undone","copy_undone"):raise ValueError("file_receipt")
                            job.update(state=result["state"],sha256=result["sha256"],bytes=result["bytes"],writes=1)
                            if result.get("method") in ("native_word_copy","native_excel_numeric_copy","native_ppt_text_copy") and result.get("nativeReadback") is True:
                                job.update(method=result["method"],nativeReadback=True)
                            if result.get("method")=="text_line_copy" and result.get("readbackVerified") is True:
                                job.update(method="text_line_copy",readbackVerified=True)
                            if (current_chat is not None and result["state"]=="copied" and type(artifact) is dict and artifact.get("root_id")==instance
                                    and artifact.get("sha256")==result["sha256"] and artifact.get("size")==result["bytes"]):
                                job["artifact"]=dict(artifact)
            publish.accept_artifact=True
            with self.lock:
                self.jobs = {key: j for key, j in self.jobs.items() if time.monotonic() < j["end"]}
                if len(self.jobs) >= 16 or any(j["owner"] == owner and j["state"] == "await_native" for j in self.jobs.values()):
                    raise PermissionError()
            job['artifact_current']=artifact_current
            job['artifact_root']=root
            job['current'] = current
            job['chat_current'] = current_chat
            job['chat_acl_epoch'] = epoch
            def settle(state):
                # 只有本机选择器知道是未提交取消还是提交后结果未知。
                with self.lock:
                    if job["state"] == "await_native":
                        job["state"] = state
            extra={"directory_root":root} if directory else {"file_root":(root,instance)}
            task = self.picker.offer_file(owner, current, root_allowed, publish, settle=settle, rename_scope=(owner,project,gen,instance,epoch,version), **extra)
            with self.lock:
                self.jobs[task] = job
                return dict(id=task, state=job["state"], writes=0)
        if data.get("action") in ("artifact_report_prepare","artifact_report_decide"):
            return self.artifact_report_request(owner,data)
        if data.get("action") in ("artifact_prepare","artifact_decide"):
            return self.artifact_request(owner,data)
        if set(data) != {"action", "id"} or data["action"] not in ("status", "cancel") or type(data["id"]) is not str:
            raise ValueError()
        task = data["id"]
        with self.lock:
            job = self.jobs.get(task)
            if not job or job["owner"] != owner or time.monotonic() >= job["end"]:
                raise PermissionError()
            state = job["state"]
        # 已提交的回执不能泄露给已失效的聊天会话。
        chat_current = job.get("chat_current")
        if (state != "await_native" and chat_current is not None
                and (chat_current() is not True or self.acl(owner) != job["chat_acl_epoch"])):
            raise PermissionError("chat_scope_changed")
        if state == "created":
            if data["action"]=="cancel":raise PermissionError()
            return dict(id=task,state="created",writes=1)
        if state in ("copied","renamed","rename_undone","copy_undone"):
            if data["action"] == "cancel":
                raise PermissionError()
            response=dict(id=task, state=state, sha256=job["sha256"], bytes=job["bytes"], writes=1, **{k:job[k] for k in ("method","nativeReadback","readbackVerified") if k in job})
            if job.get("artifact") and not job.get("artifact_used") and job["artifact_current"](owner,task):response["artifactAvailable"]=True
            return response
        if state == "unverified":
            return dict(id=task, state=state)
        if state != "await_native":
            return dict(id=task, state=state, writes=0)
        try:
            if data["action"]=="cancel" or not job["current"](owner, task):
                self.picker.cancel_owner(owner, task)
                with self.lock:
                    if job["state"] == "cancelled":
                        return dict(id=task, state="cancelled", writes=0)
                    return dict(id=task, state="unverified")
            return dict(self.picker.status_owner(owner, task), writes=0)
        except PermissionError:
            if data["action"] == "cancel":
                raise
            # 可能刚提交，不虚报撤销；先核独立保存的确认回执。
            with self.lock:
                outcome = job.copy()
            if (chat_current is not None and
                    (chat_current() is not True or self.acl(owner) != outcome["chat_acl_epoch"])):
                raise PermissionError("chat_scope_changed")
            if outcome["state"]=="created":
                return dict(id=task,state="created",writes=1)
            if outcome["state"] in ("copied","renamed","rename_undone","copy_undone"):
                return dict(id=task, state=outcome["state"], sha256=outcome["sha256"], bytes=outcome["bytes"], writes=1, **{k:outcome[k] for k in ("method","nativeReadback","readbackVerified") if k in outcome})
            return dict(id=task, state="unverified")

    def artifact_request(self,owner,data):
        """只允许从真实已交付副本另预览明确页段/行范围，不自动读取或登记。"""
        from copy_artifact_read import read_copy
        prepare=data.get("action")=="artifact_prepare"
        fields={"action","id","first","count"} if prepare else {"action","id","nonce","confirmed"}
        if set(data)!=fields or type(data["id"]) is not str:raise ValueError()
        task=data["id"]
        with self.lock:
            job=self.jobs.get(task)
            if not job or job["owner"]!=owner or not job.get("artifact") or job.get("artifact_used"):
                raise PermissionError()
            witness=dict(job["artifact"]);root=job["artifact_root"]
        def guard():
            if not job["artifact_current"](owner,task):raise PermissionError("copy_artifact_scope")
        guard()
        if prepare:
            first,count=data["first"],data["count"]
            if type(first) is not int or type(count) is not int or not 1<=first<=1024 or not 1<=count<=8:raise ValueError()
            # 预览只核对文件实体、展示旧提交摘要，不读取正文。
            for path,expected in ((root,witness["root_id"]),(root/witness["source"],witness["source_id"]),(root/witness["target"],witness["target_id"])):
                h=open_checked(path,path==root)
                try:
                    if identity(h)!=expected:raise PermissionError("copy_artifact_changed")
                finally:Close(h)
            guard()
            nonce=token_urlsafe(24)
            with self.lock:
                if job.get("artifact_offer") or job.get("artifact_used") or self.jobs.get(task) is not job:raise PermissionError()
                job["artifact_offer"]=(nonce,first,count)
            return dict(state="await_confirmation",nonce=nonce,file=witness["target"],sha256=witness["sha256"],sourceSha256=witness["source_sha256"],first=first,count=count,writes=0,registered=False)
        if type(data["confirmed"]) is not bool:raise ValueError()
        with self.lock:
            offer=job.get("artifact_offer")
            if not offer or offer[0]!=data["nonce"] or job.get("artifact_used"):raise PermissionError()
            del job["artifact_offer"]
            job["artifact_used"]=True
        if not data["confirmed"]:return dict(state="cancelled",writes=0,registered=False)
        from copy import deepcopy
        result=read_copy(root,witness,offer[1],offer[2],guard)
        guard()
        with self.lock:
            if self.jobs.get(task) is not job:raise PermissionError()
            job["artifact_readback"]=deepcopy(result)
        return result

    def artifact_report_request(self,owner,data):
        """同一次可信读取的明确选段，另行预览与确认Word保存。"""
        from copy_artifact_report import report_preview, report_save
        from copy_artifact_read import read_copy
        prepare=data.get("action")=="artifact_report_prepare"
        fields={"action","id"} if prepare else {"action","id","nonce","confirmed"}
        if set(data)!=fields or type(data["id"]) is not str:raise ValueError()
        task=data["id"]
        with self.lock:
            job=self.jobs.get(task)
            if not job or job["owner"]!=owner or not job.get("artifact_readback") or job.get("artifact_report_used"):
                raise PermissionError()
            witness=dict(job["artifact"]);root=job["artifact_root"];prior=job["artifact_readback"]
        def guard():
            if not job["artifact_current"](owner,task):raise PermissionError("copy_report_scope")
        guard()
        def checked(current):
            if current!=prior:raise PermissionError("copy_report_readback_changed")
        if prepare:
            def build(current):
                checked(current)
                return report_preview(current,guard)
            preview=read_copy(root,witness,prior["first"],prior["count"],guard,continuation=build)
            nonce=token_urlsafe(24)
            with self.lock:
                if self.jobs.get(task) is not job or job.get("artifact_report_offer") or job.get("artifact_report_used"):raise PermissionError()
                job["artifact_report_offer"]=(nonce,preview)
            return dict(preview,nonce=nonce)
        if type(data["confirmed"]) is not bool:raise ValueError()
        with self.lock:
            offer=job.get("artifact_report_offer")
            if not offer or offer[0]!=data["nonce"] or job.get("artifact_report_used"):raise PermissionError()
            del job["artifact_report_offer"]
            job["artifact_report_used"]=True
        if not data["confirmed"]:return dict(state="cancelled",writes=0,registered=False)
        def save(current):
            checked(current)
            return report_save(root,current,offer[1],guard)
        with self.projects.lock:
            return read_copy(root,witness,prior["first"],prior["count"],guard,continuation=save)
