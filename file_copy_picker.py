"""本机文件选择入口：仅本地手动弹窗可以提供路径，浏览器只有任务 ID。"""
from pathlib import Path
import secrets
import sqlite3
import os
import time

from file_copy_port import FileCopy, CopyNameConflict
from ports.desktop.native_picker import NativePicker
from project_files import approved_root


class NativeFilePicker(NativePicker):
    def __init__(self):
        super().__init__()
        self.scopes = {}
        self.selected = {}
        self.settled = {}
        self.directory_roots = {}
        self.file_roots = {}
        self.rename_scopes = {}
        self.rename_receipts = {}
        self.observer = None

    def registry_version(self, path):
        # 同一只读连接跨线程串行观察，任何登记库提交都使旧票及改名撤销失效。
        with self.lock:
            if self.closed:
                raise PermissionError("file_picker_closed")
            try:
                if self.observer is None:
                    self.observer = sqlite3.connect(path.resolve().as_uri()+"?mode=ro",
                        uri=True, timeout=0, check_same_thread=False)
                return self.observer.execute("PRAGMA data_version").fetchone()[0]
            except sqlite3.Error as exc:
                raise PermissionError("registry_version_unavailable") from exc

    def offer_file(self, owner, current, root_allowed, publish, *, settle=None, directory_root=None, rename_scope=None, file_root=None):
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
            self.rename_scopes[self_key]=rename_scope
            old=self.rename_receipts.get(owner)
            if old and (old[0]!=rename_scope or time.monotonic()>=old[3]):
                self.rename_receipts.pop(owner,None)
            self.settled[self_key] = settle
            if directory_root is not None:
                self.directory_roots[self_key] = directory_root
            elif file_root is not None:
                self.file_roots[self_key] = file_root
            return self_key

    def discard(self, task):
        with self.lock:
            running = self.selected.pop(task, False) is None
            self.directory_roots.pop(task, None)
            self.file_roots.pop(task,None)
            self.rename_scopes.pop(task,None)
            self.scopes.pop(task, None)
            super().discard(task)
            settle = self.settled.pop(task, None)
            if settle is not None:
                settle("unverified" if running else "cancelled")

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

    def choose_local(self, task, path, new_name, *, numeric=None, append=None, rename_mode=None, pptx=None, xlsx_text=None):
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
                return (who == owner and current(owner, task)
                        and root_allowed(owner, root) and task in self.pending())
            if sum(v is not None for v in (numeric,append,rename_mode,pptx,xlsx_text))>1:
                raise ValueError("exclusive_file_operation")
            if rename_mode is not None:
                from file_rename_port import FileRename
                scope=self.rename_scopes.get(task)
                if rename_mode not in ("rename","undo") or scope is None:
                    raise PermissionError("rename_scope_required")
                undo=None
                if rename_mode=="undo":
                    receipt=self.rename_receipts.get(owner)
                    if (not receipt or receipt[0]!=scope or receipt[1]!=root or time.monotonic()>=receipt[3]):
                        raise PermissionError("rename_undo_scope")
                    undo=receipt[2]
                copying=FileRename(owner,root,p.name,new_name,live,undo=undo)
            elif pptx is not None:
                from pptx_text_copy import PptxTextCopy
                copying = PptxTextCopy(owner,root,p.name,new_name,live,*pptx)
            elif append is not None:
                from word_openxml_append import OpenXmlWordAppend
                copying = OpenXmlWordAppend(owner, root, p.name, new_name, live, append)
            elif xlsx_text is not None:
                from xlsx_numeric_copy import TextXlsxCopy
                copying=TextXlsxCopy(owner,root,p.name,new_name,live,*xlsx_text)
            elif numeric is not None:
                from xlsx_numeric_copy import NumericXlsxCopy
                copying = NumericXlsxCopy(owner, root, p.name, new_name, live, *numeric)
            else:
                copying = FileCopy(owner, root, p.name, new_name, live)
            preview = copying.preview(owner)
            self.selected[task] = (copying, preview["token"])
            return {k: v for k, v in preview.items() if k != "token"}

    def find_files_local(self,task,query):
        # 仅本机明确选择的登记根顶层元数据；不读取文件内容、不收网页路径。
        from registered_file_list import snapshot
        from file_copy_port import filename
        if os.environ.get("EVA_FILE_FIND")!="1":raise PermissionError("file_find_disabled")
        if type(query) is not str or not 1<=len(query.strip())<=80 or any(ord(c)<32 or c in "/\\:" for c in query):
            raise ValueError("file_find_query")
        with self.lock:
            self._active(task)
            if task in self.selected or task not in self.file_roots:raise PermissionError("file_find_scope")
            owner,current,root_allowed=self.scopes[task]
            root,instance=self.file_roots[task]
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("file_find_scope")
            result,_=snapshot(root,instance)
            matches=[]
            for item in result["files"]:
                if item["kind"]!="file" or query.strip().casefold() not in item["name"].casefold():continue
                try:filename(item["name"])
                except ValueError:continue
                matches.append(item)
            self._active(task)
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("file_find_scope")
            return root,matches

    def pptx_choices_local(self,task,path,slide):
        # 列表仅本机选择窗；复核当前任务及所选文件所在登记根，不经网页。
        import hashlib
        from file_copy_port import read_pinned
        from pptx_text_copy import package,slide_number
        with self.lock:
            self._active(task)
            if os.environ.get("EVA_PPTX_TEXT_COPY")!="1" or task in self.selected or task in self.directory_roots:
                raise PermissionError("pptx_choice_scope")
            owner,current,root_allowed=self.scopes[task]
            p=Path(path)
            if not p.is_absolute() or p.suffix.casefold()!=".pptx":raise ValueError("pptx_choice_source")
            root=approved_root(p.parent)
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("pptx_choice_scope")
            _,raw=read_pinned(root,p.name)
            choices=package(raw,slide_number(slide),None)
            self._active(task)
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("pptx_choice_scope")
            return choices,hashlib.sha256(raw).hexdigest()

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
                return (who==owner and current(owner,task)
                        and root_allowed(owner,root) and task in self.pending())
            operation=DirectoryCreate(owner,root,name,live)
            preview=operation.preview(owner)
            self.selected[task]=(operation,preview["token"])
            return {"target":preview["target"]}

    def confirm_local(self, task):
        # 本机二次确认后消费；已经提交的副本不自动撤回或重试。
        with self.lock:
            self._active(task)
            owner = self.scopes[task][0]
            if not self.selected.get(task):
                raise PermissionError("file_picker_no_preview")
            copying, token = self.selected[task]
            self.selected[task] = None  # 确认已消费，取消仍能使发布前的 guard 失败。
            publish = self.jobs[task][0]
            if getattr(copying, "rename_operation", False):
                self.rename_receipts.pop(owner, None)
        try:
            # 转换和文件操作不持选择器锁，撤权无需等待复制结束。
            result = copying.confirm(owner, token)
            with self.lock:
                self._active(task)
                copying.guard()
                internal = result.pop("local_receipt", None)
                publish(result)
                self.settled.pop(task, None)
                if internal is not None:
                    if len(self.rename_receipts) >= 16:
                        self.rename_receipts.pop(next(iter(self.rename_receipts)))
                    self.rename_receipts[owner] = (self.rename_scopes[task], copying.root, internal, time.monotonic()+60)
                return result
        finally:
            self.discard(task)

    def shutdown(self):
        with self.lock:
            self.closed = True
            if self.observer is not None:
                self.observer.close()
                self.observer = None
            self.rename_receipts.clear()
            for task in tuple(self.scopes):
                self.discard(task)
        super().shutdown()


def choose_file_dialog(picker, task, parent):
    """由现有本机 Tk 窗口的手动按钮调用；offer 不打开或激活窗口。"""
    from tkinter import filedialog, simpledialog, messagebox
    xlsx_text=None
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
        if os.environ.get("EVA_FILE_FIND")=="1":
            query=simpledialog.askstring("EVA 登记目录查找","请输入已登记项目顶层文件名关键词（只查名称）",parent=parent)
            if not query:return
            root,matches=picker.find_files_local(task,query)
            if not matches:
                messagebox.showwarning("EVA","没有匹配的普通可选文件。未读取正文，未执行操作。",parent=parent)
                return
            items="\n".join(f"{i}：{item['name']} · {item['bytes']} B" for i,item in enumerate(matches,1))
            index=simpledialog.askinteger("EVA 登记目录查找","请选择登记根内的文件编号：\n"+items,minvalue=1,maxvalue=len(matches),parent=parent)
            if index is None or not 1<=index<=len(matches):return
            path=str(root/matches[index-1]["name"])
        else:
            path = filedialog.askopenfilename(parent=parent, title="选择要复制的已授权文件")
        if not path:
            return
        name = simpledialog.askstring("EVA 新副本", "输入同目录的新文件名（含原扩展名）", parent=parent)
        if not name:
            return
        rename_mode=None
        if os.environ.get("EVA_FILE_RENAME")=="1":
            mode=simpledialog.askstring("EVA file operation","选择 copy（新副本）、rename（同目录不覆盖改名）或 undo（单独授权撤销最近一次改名）",parent=parent)
            if mode not in ("copy","rename","undo"):return
            rename_mode=None if mode=="copy" else mode
        numeric=None
        if rename_mode is None and os.environ.get("EVA_XLSX_NUMERIC_COPY")=="1" and Path(path).suffix.casefold()==".xlsx":
            if messagebox.askyesno("EVA XLSX", "\u662f\u5426\u5728\u65b0\u526f\u672c\u4e2d\u9759\u6001\u66ff\u6362\u4e00\u4e2a\u5df2\u6709\u6570\u503c\u5355\u5143\u683c\uff1f\u4e0d\u542f\u52a8 Excel\uff0c\u4e0d\u4fee\u6539\u539f\u4ef6\u3002",parent=parent):
                values=[simpledialog.askstring("EVA XLSX",label,parent=parent) for label in ("Worksheet name","Cell (e.g. B2)","New raw numeric value")]
                if not all(values):return
                numeric=tuple(values)
        if rename_mode is None and numeric is None and os.environ.get("EVA_XLSX_TEXT_COPY")=="1" and Path(path).suffix.casefold()==".xlsx":
            if messagebox.askyesno("EVA XLSX 文本","在新副本中静态替换已有普通文本格？支持单内联文本及计数完整、旧值仍被其他格引用的简单共享字符串；不支持富文本或公式，不启动 Excel，不修改原件。",parent=parent):
                values=[simpledialog.askstring("EVA XLSX 文本",label,parent=parent) for label in ("工作表名称","已有文本单元格（例如 A1）","新字面文本")]
                if not all(values):return
                xlsx_text=tuple(values)
        append=None
        if rename_mode is None and os.environ.get("EVA_WORD_OPENXML_APPEND_COPY")=="1" and Path(path).suffix.casefold()==".docx":
            if messagebox.askyesno("EVA DOCX OpenXML", "是否选择静态附加一段业务说明到新副本？不启动 Word，不修改原件。",parent=parent):
                append=simpledialog.askstring("EVA DOCX OpenXML", "输入要附加的一个纯文字段落",parent=parent)
                if not append:return
        pptx=None
        if rename_mode is None and os.environ.get("EVA_PPTX_TEXT_COPY")=="1" and Path(path).suffix.casefold()==".pptx":
            if messagebox.askyesno("EVA PPTX OpenXML", "静态替换新副本中一个普通文本框，不启动 PowerPoint、不修改原件？",parent=parent):
                slide=simpledialog.askstring("EVA PPTX OpenXML","幻灯片顺序（从1开始）",parent=parent)
                if not slide:return
                choices,listed_sha=picker.pptx_choices_local(task,path,slide)
                shape=simpledialog.askstring("EVA PPTX OpenXML","请选择以下支持的普通文本框编号（短旧文字仅供本机辨认）：\n"+"\n".join(sid+"："+old for sid,old in choices),parent=parent)
                if shape not in {sid for sid,_ in choices}:return
                new=simpledialog.askstring("EVA PPTX OpenXML","新的单段文字",parent=parent)
                if not new:return
                pptx=(slide,shape,new,listed_sha)
        options = dict(numeric=numeric, append=append, rename_mode=rename_mode, pptx=pptx, xlsx_text=xlsx_text)
        try:
            preview = picker.choose_local(task, path, name, **options)
        except CopyNameConflict as conflict:
            if any(value is not None for value in options.values()):
                raise
            if conflict.suggestion is None:
                messagebox.showwarning("EVA 副本名称冲突", "目标已存在，未找到空闲的建议名称。未执行。", parent=parent)
                return
            if not messagebox.askyesno("EVA 副本名称冲突",
                    f"目标已存在：{conflict.target}\n保留原有文件。\n建议新名：{conflict.suggestion}\n使用该名称重新预览？本步不写入。", parent=parent):
                return
            preview = picker.choose_local(task, path, conflict.suggestion, **options)
        text = (f"源文件：{path}\n新文件名：{preview['target']}\n大小：{preview['bytes']} 字节\n"
                f"SHA-256：{preview['sha256']}\n不会覆盖原件或已有文件。确认创建？")
        if rename_mode is not None:
            text=("同目录"+("撤销改名（另次授权）" if rename_mode=="undo" else "改名")+"\n旧名："+preview["source"]+"\n新名："+preview["target"]+"\nSHA-256："+preview["sha256"]+"\n原路径将消失、内容不变，不覆盖、不跨目录。明确确认？")
        if numeric is not None:
            text += "\nStatic XLSX, no Excel\nSheet: "+preview["sheet"]+" / "+preview["cell"]+"\nOld raw number: "+preview["old"]+"\nNew raw number: "+preview["new"]
        if xlsx_text is not None:
            text += "\n静态 XLSX 新副本，不启动 Excel，不改变文本单元格类型\n工作表："+preview["sheet"]+" / "+preview["cell"]+"\n旧字面文本："+preview["old"]+"\n新字面文本："+preview["new"]
        if append is not None:
            text += "\nOpenXML 静态新副本，不启动 Word\n旧原文：\n"+preview["original"]+"\n新增：\n"+preview["append"]
        if pptx is not None:
            text += "\nOpenXML 静态新副本，不启动 PowerPoint\n页码："+str(preview["slide"])+" / 文本框 ID："+preview["shape"]+"\n旧文字："+preview["old"]+"\n新文字："+preview["new"]
        if messagebox.askyesno("EVA 单次副本确认", text, parent=parent):
            result = picker.confirm_local(task)
            messagebox.showinfo("EVA", ("改名已读回核对 SHA-256：" if rename_mode is not None else "新副本已核对 SHA-256：") + result["sha256"], parent=parent)
    except (OSError, ValueError, PermissionError, KeyError):
        messagebox.showwarning("EVA", ("未执行或未核实：只支持普通内联文本或计数完整且旧值仍有其他引用的简单共享字符串。富文本或复杂工作簿不支持。请核对目录和授权，不自动重试。" if xlsx_text is not None else "选择或复制未核实，请检查目录；不自动重试。"), parent=parent)
    finally:
        picker.discard(task)
