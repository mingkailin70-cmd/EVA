"""本机文件选择入口：仅本地手动弹窗可以提供路径，浏览器只有任务 ID。"""
from pathlib import Path
import secrets

from file_copy_port import FileCopy
from ports.desktop.native_picker import NativePicker
from project_files import approved_root


class NativeFilePicker(NativePicker):
    def __init__(self):
        super().__init__()
        self.scopes = {}
        self.selected = {}
        self.settled = {}
        self.directory_roots = {}

    def offer_file(self, owner, current, root_allowed, publish, *, settle=None, directory_root=None):
        # 宿主保存权限回调；HTTP 不得传文件名、路径或这些回调。
        if not all(callable(x) for x in (current, root_allowed, publish)) or (settle is not None and not callable(settle)):
            raise ValueError("host_callbacks_required")
        with self.lock:
            for key in tuple(self.scopes):
                if key not in self.pending():
                    self.discard(key)
            if len(self.scopes) >= 16:
                raise PermissionError("file_picker_busy")
            self_key = secrets.token_urlsafe(24)
            self.offer(self_key, publish)
            self.scopes[self_key] = (owner, current, root_allowed)
            self.settled[self_key] = settle
            if directory_root is not None:
                self.directory_roots[self_key] = directory_root
            return self_key

    def discard(self, task):
        with self.lock:
            self.selected.pop(task, None)
            self.directory_roots.pop(task, None)
            self.scopes.pop(task, None)
            super().discard(task)
            settle = self.settled.pop(task, None)
            if settle is not None:
                settle("cancelled")

    def cancel_owner(self, owner, task):
        with self.lock:
            if task not in self.scopes or self.scopes[task][0] != owner:
                raise PermissionError("file_picker_owner")
            self.discard(task)

    def status_owner(self, owner, task):
        # 此接口只读待选择状态，不包含路径、文件名或授权凭据。
        with self.lock:
            if task not in self.scopes or self.scopes[task][0] != owner:
                raise PermissionError("file_picker_owner")
            self._active(task)
            return {"id": task, "state": "await_native"}

    def choose_local(self, task, path, new_name):
        """仅可信本机 UI 调用。路径不接受 HTTP 或模型输入。"""
        with self.lock:
            self._active(task)
            if task in self.selected or task in self.directory_roots:
                raise PermissionError("file_picker_already_selected")
            owner, current, root_allowed = self.scopes[task]
            p = Path(path)
            if not p.is_absolute():
                raise ValueError("absolute_source_required")
            root = approved_root(p.parent)
            if not root_allowed(owner, root):
                raise PermissionError("file_picker_unregistered_root")
            def live(who):
                return (who == owner and task in self.pending() and current(owner, task)
                        and root_allowed(owner, root))
            copying = FileCopy(owner, root, p.name, new_name, live)
            preview = copying.preview(owner)
            self.selected[task] = (copying, preview["token"])
            return {k: v for k, v in preview.items() if k != "token"}

    def directory_local(self,task):
        with self.lock:
            self._active(task)
            return self.directory_roots.get(task)

    def choose_directory_local(self,task,name):
        from directory_create import DirectoryCreate
        with self.lock:
            self._active(task)
            if task in self.selected or task not in self.directory_roots:
                raise PermissionError("directory_picker_scope")
            owner,current,root_allowed=self.scopes[task]
            root=approved_root(self.directory_roots[task])
            def live(who):
                return (who==owner and task in self.pending() and current(owner,task)
                        and root_allowed(owner,root))
            operation=DirectoryCreate(owner,root,name,live)
            preview=operation.preview(owner)
            self.selected[task]=(operation,preview["token"])
            return {"target":preview["target"]}

    def confirm_local(self, task):
        # 本机二次确认后消费；已经提交的副本不自动撤回或重试。
        with self.lock:
            self._active(task)
            owner = self.scopes[task][0]
            if task not in self.selected:
                raise PermissionError("file_picker_no_preview")
            copying, token = self.selected.pop(task)
            publish = self.jobs[task][0]
            settle = self.settled.pop(task, None)
            try:
                result = copying.confirm(owner, token)
                publish(result)
            except Exception:
                # 已提交请求失败时，可能已创建副本，不能虚报取消。
                if settle is not None:
                    settle("unverified")
                raise
            finally:
                self.discard(task)
        return result

    def shutdown(self):
        with self.lock:
            self.closed = True
            for task in tuple(self.scopes):
                self.discard(task)
        super().shutdown()


def choose_file_dialog(picker, task, parent):
    """由现有本机 Tk 窗口的手动按钮调用；offer 不打开或激活窗口。"""
    from tkinter import filedialog, simpledialog, messagebox
    try:
        if task not in picker.pending():
            raise PermissionError("file_picker_expired")
        root=picker.directory_local(task)
        if root is not None:
            name=simpledialog.askstring("EVA 新建空目录",f"在以下登记根内输入单层新目录名称：\n{root}",parent=parent)
            if not name:
                return
            preview=picker.choose_directory_local(task,name)
            if messagebox.askyesno("EVA 单次新建确认",f"登记根：{root}\n新目录：{preview['target']}\n仅新建空目录，不覆盖已有项。确认？",parent=parent):
                picker.confirm_local(task)
                messagebox.showinfo("EVA","新空目录已创建并核对。",parent=parent)
            return
        path = filedialog.askopenfilename(parent=parent, title="选择要复制的已授权文件")
        if not path:
            return
        name = simpledialog.askstring("EVA 新副本", "输入同目录的新文件名（含原扩展名）", parent=parent)
        if not name:
            return
        preview = picker.choose_local(task, path, name)
        text = (f"源文件：{path}\n新文件名：{preview['target']}\n大小：{preview['bytes']} 字节\n"
                f"SHA-256：{preview['sha256']}\n不会覆盖原件或已有文件。确认创建？")
        if messagebox.askyesno("EVA 单次副本确认", text, parent=parent):
            result = picker.confirm_local(task)
            messagebox.showinfo("EVA", "新副本已核对 SHA-256：" + result["sha256"], parent=parent)
    except (OSError, ValueError, PermissionError, KeyError):
        messagebox.showwarning("EVA", "选择或复制未核实，请检查目录；不自动重试。", parent=parent)
    finally:
        picker.discard(task)
