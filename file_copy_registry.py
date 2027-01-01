"""文件副本工作台登记：只发送 ID，路径和确认留在本机选择器。"""
from contextlib import closing
import json
from pathlib import Path
from threading import Lock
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
            def publish(result):
                with self.lock:
                    if self.jobs.get(task) is job:
                        if directory:
                            if result["state"]!="created":raise ValueError("directory_receipt")
                            job.update(state="created",writes=1)
                        else:
                            if result["state"] not in ("copied","renamed","rename_undone","copy_undone"):raise ValueError("file_receipt")
                            job.update(state=result["state"],sha256=result["sha256"],bytes=result["bytes"],writes=1)
            with self.lock:
                self.jobs = {key: j for key, j in self.jobs.items() if time.monotonic() < j["end"]}
                if len(self.jobs) >= 16 or any(j["owner"] == owner and j["state"] == "await_native" for j in self.jobs.values()):
                    raise PermissionError()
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
            return dict(id=task, state=state, sha256=job["sha256"], bytes=job["bytes"], writes=1)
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
                return dict(id=task, state=outcome["state"], sha256=outcome["sha256"], bytes=outcome["bytes"], writes=1)
            return dict(id=task, state="unverified")
