"""本机文件选择入口：仅本地手动弹窗可以提供路径，浏览器只有任务 ID。"""
from pathlib import Path
from contextlib import ExitStack, contextmanager
import secrets
import sqlite3
import os
import time

from file_copy_port import FileCopy, CopyNameConflict
from ports.desktop.native_picker import NativePicker
from project_files import approved_root, open_checked, Close, info, identity, Refused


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
        self.copy_receipts = {}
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
            for receipts in (self.rename_receipts,self.copy_receipts):
                old=receipts.get(owner)
                if old and (old[0]!=rename_scope or time.monotonic()>=old[3]):
                    receipts.pop(owner,None)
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

    @staticmethod
    def _listed_identity(handle):
        # 列表只保存所见普通文件身份和元数据，不读取正文。
        i=info(handle)
        if i.attrs & (0x2 | 0x4 | 0x400 | 0x10) or i.links!=1:
            raise PermissionError("file_find_hidden_or_nonregular")
        return (identity(handle),(i.highSize<<32)|i.lowSize,i.write.dwHighDateTime,i.write.dwLowDateTime,i.attrs)

    def _check_listed(self,handle,listed):
        if self._listed_identity(handle)!=listed[3]:
            raise PermissionError("file_find_choice_changed")

    @contextmanager
    def _hold_listed(self,task,path,listed):
        if listed is None:
            yield
            return
        # 精确本地列表项，不能用同名替换文件。持有原生读句柄直到预览完成。
        if listed[:3]!=(task,path.parent,path.name):
            raise PermissionError("file_find_choice_scope")
        handle=open_checked(path)
        try:
            self._check_listed(handle,listed)
            yield
            self._check_listed(handle,listed)
        finally:
            Close(handle)

    def choose_local(self, task, path, new_name, *, numeric=None, append=None, rename_mode=None, pptx=None, xlsx_text=None, listed=None, native_append=None, native_numeric=None, native_pptx=None, text_line=None):
        """仅可信本机 UI 调用。路径不接受 HTTP 或模型输入。"""
        with self.lock, ExitStack() as stack:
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
            stack.enter_context(self._hold_listed(task,p,listed))
            def live(who):
                ok=(who==owner and current(owner,task) and root_allowed(owner,root) and task in self.pending())
                if ok and listed is not None and rename_mode is None:
                    # 新副本在最终确认前也必须是同一可见列表项。
                    with self._hold_listed(task,p,listed):
                        pass
                return ok
            if listed is not None:
                live.source_check=lambda h:self._check_listed(h,listed)
            if sum(v is not None for v in (numeric,append,rename_mode,pptx,xlsx_text,native_append,native_numeric,native_pptx,text_line))>1:
                raise ValueError("exclusive_file_operation")
            if rename_mode is not None:
                from file_rename_port import FileRename
                scope=self.rename_scopes.get(task)
                if rename_mode not in ("rename","undo","copy_undo") or scope is None:
                    raise PermissionError("rename_scope_required")
                undo=None
                if rename_mode=="undo":
                    receipt=self.rename_receipts.get(owner)
                    if (not receipt or receipt[0]!=scope or receipt[1]!=root or time.monotonic()>=receipt[3]):
                        raise PermissionError("rename_undo_scope")
                    undo=receipt[2]
                    # Reuse the original undo deadline through final confirmation.
                    live_before=live
                    def live(who):
                        return time.monotonic()<receipt[3] and live_before(who)
                    if listed is not None:live.source_check=live_before.source_check
                if rename_mode=="copy_undo":
                    from file_rename_port import FileCopyUndo
                    receipt=self.copy_receipts.get(owner)
                    if not receipt or receipt[0]!=scope or receipt[1]!=root or time.monotonic()>=receipt[3]:
                        raise PermissionError("copy_undo_scope")
                    # 旧回执到期后，已打开的预览也不得提交。
                    live_before=live
                    def live(who):
                        return time.monotonic()<receipt[3] and live_before(who)
                    if listed is not None:live.source_check=live_before.source_check
                    copying=FileCopyUndo(owner,root,p.name,new_name,live,receipt[2])
                else:
                    copying=FileRename(owner,root,p.name,new_name,live,undo=undo)
            elif text_line is not None:
                from text_line_copy import TextLineCopy
                copying=TextLineCopy(owner,root,p.name,new_name,live,*text_line)
            elif native_pptx is not None:
                from pptx_native_text_copy import NativePptxTextCopy
                copying=NativePptxTextCopy(owner,root,p.name,new_name,live,*native_pptx)
            elif pptx is not None:
                from pptx_text_copy import PptxTextCopy
                copying = PptxTextCopy(owner,root,p.name,new_name,live,*pptx)
            elif native_append is not None:
                from word_native_append import NativeWordAppend
                copying = NativeWordAppend(owner, root, p.name, new_name, live, native_append)
            elif append is not None:
                from word_openxml_append import OpenXmlWordAppend
                copying = OpenXmlWordAppend(owner, root, p.name, new_name, live, append)
            elif xlsx_text is not None:
                from xlsx_numeric_copy import TextXlsxCopy
                copying=TextXlsxCopy(owner,root,p.name,new_name,live,*xlsx_text)
            elif native_numeric is not None:
                from xlsx_native_numeric_copy import NativeExcelNumericCopy
                copying=NativeExcelNumericCopy(owner,root,p.name,new_name,live,*native_numeric)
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
        from registered_file_list import find_snapshot, directory_stamp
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
            result,stamp=find_snapshot(root,instance,query.strip().casefold())
            matches=[]
            for item in result["files"]:
                if item["kind"]!="file" or query.strip().casefold() not in item["name"].casefold():continue
                try:filename(item["name"])
                except ValueError:continue
                handle=open_checked(root/item["name"])
                try:witness=self._listed_identity(handle)
                finally:Close(handle)
                if witness[1]!=item["bytes"]:raise PermissionError("file_find_choice_changed")
                # 凭据仅保留在本地选择框，不进入浏览器。
                matches.append(dict(item,_listed=(task,root,item["name"],witness)))
            if directory_stamp(root,instance)!=stamp:raise PermissionError("file_find_choice_changed")
            self._active(task)
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("file_find_scope")
            return root,matches

    def pptx_choices_local(self,task,path,slide,listed=None,*,native=False):
        # 列表仅本机选择窗；复核当前任务及所选文件所在登记根，不经网页。
        import hashlib
        from file_copy_port import read_pinned
        from pptx_text_copy import package,slide_number
        with self.lock:
            self._active(task)
            if os.environ.get("EVA_PPTX_NATIVE_TEXT_COPY" if native else "EVA_PPTX_TEXT_COPY")!="1" or task in self.selected or task in self.directory_roots:
                raise PermissionError("pptx_choice_scope")
            owner,current,root_allowed=self.scopes[task]
            p=Path(path)
            if not p.is_absolute() or p.suffix.casefold()!=".pptx":raise ValueError("pptx_choice_source")
            root=approved_root(p.parent)
            if not current(owner,task) or not root_allowed(owner,root):raise PermissionError("pptx_choice_scope")
            with self._hold_listed(task,p,listed):
                if listed is None:_,raw=read_pinned(root,p.name)
                else:_,raw=read_pinned(root,p.name,source_check=lambda h:self._check_listed(h,listed))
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

    def confirm_local(self, task, *, comparison_commit=None):
        # 本机二次确认后消费；已经提交的副本不自动撤回或重试。
        with self.lock:
            self._active(task)
            owner = self.scopes[task][0]
            if not self.selected.get(task):
                raise PermissionError("file_picker_no_preview")
            copying, token = self.selected[task]
            comparison_scope = self.rename_scopes[task]
            self.selected[task] = None  # 确认已消费，取消仍能使发布前的 guard 失败。
            publish = self.jobs[task][0]
            if getattr(copying, "rename_operation", False):
                self.rename_receipts.pop(owner, None)
            # 任意提交尝试消耗该会话的最近普通复制回执。
            self.copy_receipts.pop(owner,None)
        try:
            # 转换和文件操作不持选择器锁，撤权无需等待复制结束。
            from contextlib import nullcontext
            if comparison_commit is not None:
                from comparison_copy_dependency import ComparisonWriteCommit
                if type(comparison_commit) is not ComparisonWriteCommit:
                    raise PermissionError("comparison_commit_scope")
            with (comparison_commit.hold(copying, owner, task, comparison_scope) if comparison_commit is not None else nullcontext()):
                result = copying.confirm(owner, token)
                with self.lock:
                    self._active(task)
                    copying.guard()
                    internal = result.pop("local_receipt", None)
                    copied = result.pop("local_copy_receipt", None)
                    if getattr(publish,"accept_artifact",False):
                        publish(result,artifact=getattr(copying,"artifact_receipt",None))
                    else:publish(result)
                    self.settled.pop(task, None)
                    if internal is not None:
                        if len(self.rename_receipts) >= 16:
                            self.rename_receipts.pop(next(iter(self.rename_receipts)))
                        self.rename_receipts[owner] = (self.rename_scopes[task], copying.root, internal, time.monotonic()+60)
                    if copied is not None and self.rename_scopes[task] is not None:
                        if len(self.copy_receipts)>=16:
                            self.copy_receipts.pop(next(iter(self.copy_receipts)))
                        self.copy_receipts[owner]=(self.rename_scopes[task],copying.root,copied,time.monotonic()+60)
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
            self.copy_receipts.clear()
            for task in tuple(self.scopes):
                self.discard(task)
        super().shutdown()


def choose_file_dialog(picker, task, parent):
    """由现有本机 Tk 窗口的手动按钮调用；offer 不打开或激活窗口。"""
    from tkinter import filedialog, simpledialog, messagebox
    xlsx_text=None
    listed=None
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
            try:
                root,matches=picker.find_files_local(task,query)
            except Refused as exc:
                if str(exc) not in {"directory_find_scan_bound","directory_find_match_bound"}:raise
                detail=("目录过大，未完成搜索。" if str(exc)=="directory_find_scan_bound" else "匹配文件太多，请缩小关键词。")
                messagebox.showwarning("EVA",detail+"未执行操作。",parent=parent)
                return
            if not matches:
                messagebox.showwarning("EVA","没有匹配的普通可选文件。未读取正文，未执行操作。",parent=parent)
                return
            items="\n".join(f"{i}：{item['name']} · {item['bytes']} B" for i,item in enumerate(matches,1))
            index=simpledialog.askinteger("EVA 登记目录查找","请选择登记根内的文件编号：\n"+items,minvalue=1,maxvalue=len(matches),parent=parent)
            if index is None or not 1<=index<=len(matches):return
            path=str(root/matches[index-1]["name"])
            listed=matches[index-1]["_listed"]
        else:
            path = filedialog.askopenfilename(parent=parent, title="选择要复制的已授权文件")
        if not path:
            return
        name = simpledialog.askstring("EVA 新副本", "输入同目录的新文件名（含原扩展名）", parent=parent)
        if not name:
            return
        rename_mode=None
        if os.environ.get("EVA_FILE_RENAME")=="1":
            prompt="选择 copy（新副本）、rename（同目录改名）、undo（反向改名）"
            if os.environ.get("EVA_FILE_COPY_UNDO")=="1":
                from file_rename_port import recovery_name
                prompt+="、copy_undo（收回最近普通副本，不删除）；新名称须为 "+recovery_name(Path(path).name)
            mode=simpledialog.askstring("EVA file operation",prompt,parent=parent)
            if os.environ.get("EVA_FILE_COPY_UNDO")=="1":
                if mode not in ("copy","rename","undo","copy_undo"):return
            elif mode not in ("copy","rename","undo"):return
            rename_mode=None if mode=="copy" else mode
        text_line=None
        if rename_mode is None and os.environ.get("EVA_TEXT_LINE_COPY")=="1" and Path(path).suffix.casefold()==".txt":
            if messagebox.askyesno("EVA TXT 指定行", "在新副本中替换一行普通 UTF-8 文本？保留原BOM、换行及其他行，不打开应用或修改原件。",parent=parent):
                line=simpledialog.askinteger("EVA TXT 指定行","输入原行号（从1开始）",minvalue=1,maxvalue=1024,parent=parent)
                if line is None:return
                text=simpledialog.askstring("EVA TXT 指定行","输入新一行文字（留空可清空已终止行）",parent=parent)
                if text is None:return
                text_line=(line,text)
        native_numeric=None
        if rename_mode is None and os.environ.get("EVA_XLSX_NATIVE_NUMERIC_COPY")=="1" and Path(path).suffix.casefold()==".xlsx":
            if messagebox.askyesno("EVA 原生 Excel","隐藏独占 Excel 读取一个已有普通数值格，再预览确认更新新副本？不支持公式或复杂工作簿，不修改原件；Excel在用时停止。",parent=parent):
                values=[simpledialog.askstring("EVA 原生 Excel",label,parent=parent) for label in ("工作表名称","已有普通数值格（例如 B1）","新数值")]
                if not all(values):return
                native_numeric=tuple(values)
        numeric=None
        if rename_mode is None and native_numeric is None and os.environ.get("EVA_XLSX_NUMERIC_COPY")=="1" and Path(path).suffix.casefold()==".xlsx":
            if messagebox.askyesno("EVA XLSX", "\u662f\u5426\u5728\u65b0\u526f\u672c\u4e2d\u9759\u6001\u66ff\u6362\u4e00\u4e2a\u5df2\u6709\u6570\u503c\u5355\u5143\u683c\uff1f\u4e0d\u542f\u52a8 Excel\uff0c\u4e0d\u4fee\u6539\u539f\u4ef6\u3002",parent=parent):
                values=[simpledialog.askstring("EVA XLSX",label,parent=parent) for label in ("Worksheet name","Cell (e.g. B2)","New raw numeric value")]
                if not all(values):return
                numeric=tuple(values)
        if rename_mode is None and native_numeric is None and numeric is None and os.environ.get("EVA_XLSX_TEXT_COPY")=="1" and Path(path).suffix.casefold()==".xlsx":
            if messagebox.askyesno("EVA XLSX 文本","在新副本中静态替换已有普通文本格？支持单内联文本及计数完整、旧值仍被其他格引用的简单共享字符串；不支持富文本或公式，不启动 Excel，不修改原件。",parent=parent):
                values=[simpledialog.askstring("EVA XLSX 文本",label,parent=parent) for label in ("工作表名称","已有文本单元格（例如 A1）","新字面文本")]
                if not all(values):return
                xlsx_text=tuple(values)
        native_append=None
        if rename_mode is None and os.environ.get("EVA_WORD_NATIVE_APPEND_COPY")=="1" and Path(path).suffix.casefold()==".docx":
            if messagebox.askyesno("EVA 原生 Word", "使用隐藏独占 Word 读取普通文档的隔离副本，再预览确认追加文字？若 Word 正在使用则停止，不会修改原件。",parent=parent):
                native_append=simpledialog.askstring("EVA 原生 Word","填写要附加的一段纯文字",parent=parent)
                if not native_append:return
        append=None
        if rename_mode is None and native_append is None and os.environ.get("EVA_WORD_OPENXML_APPEND_COPY")=="1" and Path(path).suffix.casefold()==".docx":
            if messagebox.askyesno("EVA DOCX OpenXML", "是否选择静态附加一段业务说明到新副本？不启动 Word，不修改原件。",parent=parent):
                append=simpledialog.askstring("EVA DOCX OpenXML", "输入要附加的一个纯文字段落",parent=parent)
                if not append:return
        native_pptx=None
        if rename_mode is None and os.environ.get("EVA_PPTX_NATIVE_TEXT_COPY")=="1" and Path(path).suffix.casefold()==".pptx":
            if messagebox.askyesno("EVA 原生 PowerPoint","使用隐藏独占 PowerPoint 读取普通文本框，另确认后修改新副本？仅支持普通文本幻灯片，不修改原件，在用时拒绝。",parent=parent):
                slide=simpledialog.askstring("EVA 原生 PowerPoint","幻灯片顺序（从1开始）",parent=parent)
                if not slide:return
                choices,listed_sha=picker.pptx_choices_local(task,path,slide,listed=listed,native=True)
                shape=simpledialog.askstring("EVA 原生 PowerPoint","请选择支持的文本框编号：\n"+"\n".join(sid+"："+old for sid,old in choices),parent=parent)
                if shape not in {sid for sid,_ in choices}:return
                new=simpledialog.askstring("EVA 原生 PowerPoint","新的单段文字",parent=parent)
                if not new:return
                native_pptx=(slide,shape,new,listed_sha)
        pptx=None
        if rename_mode is None and native_pptx is None and os.environ.get("EVA_PPTX_TEXT_COPY")=="1" and Path(path).suffix.casefold()==".pptx":
            if messagebox.askyesno("EVA PPTX OpenXML", "静态替换新副本中一个普通文本框，不启动 PowerPoint、不修改原件？",parent=parent):
                slide=simpledialog.askstring("EVA PPTX OpenXML","幻灯片顺序（从1开始）",parent=parent)
                if not slide:return
                choices,listed_sha=picker.pptx_choices_local(task,path,slide,listed=listed)
                shape=simpledialog.askstring("EVA PPTX OpenXML","请选择以下支持的普通文本框编号（短旧文字仅供本机辨认）：\n"+"\n".join(sid+"："+old for sid,old in choices),parent=parent)
                if shape not in {sid for sid,_ in choices}:return
                new=simpledialog.askstring("EVA PPTX OpenXML","新的单段文字",parent=parent)
                if not new:return
                pptx=(slide,shape,new,listed_sha)
        options = dict(numeric=numeric, append=append, rename_mode=rename_mode, pptx=pptx, xlsx_text=xlsx_text, native_append=native_append, native_numeric=native_numeric, native_pptx=native_pptx, text_line=text_line)
        try:
            preview = picker.choose_local(task, path, name, listed=listed, **options)
        except CopyNameConflict as conflict:
            # Office 新副本也可重新选名，仍须重新预览并最终确认；重命名/撤销不能改名。
            if rename_mode is not None:
                raise
            if conflict.suggestion is None:
                messagebox.showwarning("EVA 副本名称冲突", "目标已存在，未找到空闲的建议名称。未执行。", parent=parent)
                return
            if not messagebox.askyesno("EVA 副本名称冲突",
                    f"目标已存在：{conflict.target}\n保留原有文件。\n建议新名：{conflict.suggestion}\n使用该名称重新预览？本步不写入。", parent=parent):
                return
            preview = picker.choose_local(task, path, conflict.suggestion, listed=listed, **options)
        text = (f"源文件：{path}\n新文件名：{preview['target']}\n大小：{preview['bytes']} 字节\n"
                f"SHA-256：{preview['sha256']}\n不会覆盖原件或已有文件。确认创建？")
        if rename_mode is not None:
            text=("同目录"+("撤销改名（另次授权）" if rename_mode=="undo" else "改名")+"\n旧名："+preview["source"]+"\n新名："+preview["target"]+"\nSHA-256："+preview["sha256"]+"\n原路径将消失、内容不变，不覆盖、不跨目录。明确确认？")
        if rename_mode=="copy_undo":
            text="收回最近普通副本（不删除，保留恢复名称）\n"+preview["source"]+" → "+preview["target"]+"\nSHA-256："+preview["sha256"]+"\n原件不变，副本内容不变，不覆盖现有文件。确认？"
        if text_line is not None:
            text += "\n普通文本指定行（"+preview["encoding"]+"），第 "+str(preview["line"])+" 行。\n旧文字：\n"+preview["old"]+"\n新文字：\n"+preview["new"]+"\n其他行、BOM和换行保持原样。"
        if native_numeric is not None:
            text += "\n已由隐藏 Excel 只读核对原值，确认后更新新副本并重开读回。\n工作表："+preview["sheet"]+" / "+preview["cell"]+"\n旧数值："+preview["old"]+"\n新数值："+preview["new"]
        if numeric is not None:
            text += "\nStatic XLSX, no Excel\nSheet: "+preview["sheet"]+" / "+preview["cell"]+"\nOld raw number: "+preview["old"]+"\nNew raw number: "+preview["new"]
        if xlsx_text is not None:
            text += "\n静态 XLSX 新副本，不启动 Excel，不改变文本单元格类型\n工作表："+preview["sheet"]+" / "+preview["cell"]+"\n旧字面文本："+preview["old"]+"\n新字面文本："+preview["new"]
        if native_append is not None:
            text += "\n已由隐藏 Word 读取原文的隔离副本，尚未写入业务文件。确认后原生追加，再关闭并重新打开读回。\n旧原文：\n"+preview["original"]+"\n新增：\n"+preview["append"]
        if append is not None:
            text += "\nOpenXML 静态新副本，不启动 Word\n旧原文：\n"+preview["original"]+"\n新增：\n"+preview["append"]
        if native_pptx is not None:
            text += "\n已由隐藏 PowerPoint 读取原文。确认后只修改此文本框的新副本，再打开核对全部页面及文字。\n页码："+str(preview["slide"])+" / 文本框 ID："+preview["shape"]+"\n旧文字："+preview["old"]+"\n新文字："+preview["new"]
        if pptx is not None:
            text += "\nOpenXML 静态新副本，不启动 PowerPoint\n页码："+str(preview["slide"])+" / 文本框 ID："+preview["shape"]+"\n旧文字："+preview["old"]+"\n新文字："+preview["new"]
        if messagebox.askyesno("EVA 单次副本确认", text, parent=parent):
            result = picker.confirm_local(task)
            messagebox.showinfo("EVA", ("改名已读回核对 SHA-256：" if rename_mode is not None else "新副本已核对 SHA-256：") + result["sha256"], parent=parent)
    except (OSError, ValueError, PermissionError, KeyError):
        messagebox.showwarning("EVA", ("未执行或未核实：只支持普通内联文本或计数完整且旧值仍有其他引用的简单共享字符串。富文本或复杂工作簿不支持。请核对目录和授权，不自动重试。" if xlsx_text is not None else "选择或复制未核实，请检查目录；不自动重试。"), parent=parent)
    finally:
        picker.discard(task)
