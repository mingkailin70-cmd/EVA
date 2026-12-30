"""Opt-in, local-only window picker; HTTP only offers a task, never a native grant."""
from pathlib import Path
from threading import RLock, Event, Thread
import time
from .selected_host import InstallPin, verify_native, _sha
from . import desktop_port as native
from .native_handoff import LocalWriteConsent, LocalReadObservation


def installed_notepad():
    """只核实记事本安装包，不打开窗口、不读取内容。"""
    import os, subprocess
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = """
    $ErrorActionPreference='Stop'
    $apps=@(Get-AppxPackage -Name Microsoft.WindowsNotepad | Where-Object {
        $_.PackageFamilyName -eq 'Microsoft.WindowsNotepad_8wekyb3d8bbwe' -and $_.Status -eq 'Ok'
    })
    if ($apps.Count -ne 1) {exit 2}
    $exe=Join-Path $apps[0].InstallLocation 'Notepad/Notepad.exe'
    if ((Get-AuthenticodeSignature -LiteralPath $exe).Status -ne 'Valid') {exit 3}
    [Console]::OutputEncoding=[Text.Encoding]::UTF8
    [Console]::WriteLine($exe)
    """
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
                            env=dict(os.environ, PSModulePath=str(shell.parent / "Modules")),
                            capture_output=True, timeout=10, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    path = Path(result.stdout.decode("utf-8-sig").strip())
    if not path.is_absolute() or not native.writable_local_app(str(path)) or path.name.lower() != "notepad.exe":
        raise PermissionError("notepad_unavailable")
    return path


class NativePicker:
    def __init__(self):
        self.lock = RLock()
        self.jobs = {}
        self.writes = {}
        self.reads = {}
        self.inflight = {}
        self.recovery = {}
        self.recovering = set()
        self.closed = False

    def offer(self, task, callback, cancel=None, recover=None):
        with self.lock:
            if self.closed or task in self.jobs or task in self.inflight or task in self.writes or task in self.reads or not callable(callback) or (cancel is not None and not callable(cancel)):
                raise PermissionError("picker_unavailable")
            self.jobs[task] = (callback, time.monotonic() + 60, cancel)
            if recover is not None:
                self.recovery[task] = recover

    def discard(self, task):
        with self.lock:
            self.jobs.pop(task, None)
            self.writes.pop(task, None)
            self.reads.pop(task, None)
            self.inflight.pop(task, None)
            self.recovery.pop(task, None)
            self.recovering.discard(task)

    def cancel_pending(self, task):
        # Local rejection removes the offer first; host callback revokes the same ticket.
        with self.lock:
            entry = self.jobs.pop(task, None)
            write = self.writes.pop(task, None)
            read = self.reads.pop(task, None)
            active = self.inflight.pop(task, None)
            self.recovery.pop(task, None)
            self.recovering.discard(task)
        if entry is None and write is None and read is None and active is None:
            return False
        cancel = entry[2] if entry is not None else (write[1] if write is not None else read[1] if read is not None else active[1])
        if cancel is not None:
            cancel()
        return True

    def pending(self):
        with self.lock:
            return tuple(t for t, (_, end, _) in self.jobs.items() if time.monotonic() < end)

    def is_readback(self, task):
        with self.lock:
            return task in self.recovering and task in self.pending()

    def _active(self, task):
        if task not in self.pending():
            raise PermissionError("picker_task_expired")

    def pin(self, path):
        p = Path(path).resolve(strict=True)
        if not native.writable_local_app(str(p)):
            raise PermissionError("unsupported_native_application")
        pin = InstallPin(str(p), _sha(p))
        pin.check(str(p))
        verify_native()
        return pin

    def capture(self, task, pin):
        # 用户先在本机明确选程序并自行切换前台；只登记对应程序的可写非密码控件。
        self._active(task)
        identity = native.window_identity(native.u.GetForegroundWindow())
        pin.check(identity["image"])
        with self.lock:
            self._active(task)
        port = native.DesktopPort("local-picker", task, identity, seconds=10)
        try:
            self._active(task)
            items = tuple(dict(x) for x in port.controls if x.get("writable"))
            if len(items) > 64:
                raise PermissionError("too_many_controls")
            port.guard()
            return identity, items
        finally:
            port.close()

    def confirm(self, task, pin, identity, control, proposal, *, readback=False):
        # 必须回到同一窗口（PID、创建时间、程序指纹均匹配），且不可重复。
        self._active(task)
        if native.window_identity(identity["hwnd"]) != identity:
            raise PermissionError("foreground_identity_changed")
        pin.check(identity["image"])
        if proposal is not None and (type(proposal) is not str or len(proposal) > 1024 or "\0" in proposal):
            raise ValueError("invalid_owned_draft")
        with self.lock:
            self._active(task)
            if (task in self.recovering) != (readback is True) or (readback is True and proposal is not None):
                raise PermissionError("explicit_readback_required")
            self.recovering.discard(task)
            callback, _, cancel = self.jobs.pop(task)
            # 回调运行期间仍保留撤权入口；不允许已取消预览产生新的写入令牌。
            token = (object(), cancel)
            self.inflight[task] = token
        try:
            result = callback(identity["hwnd"], pin, control, proposal, identity)
            try:
                with self.lock:
                    if self.closed or self.inflight.get(task) is not token:
                        raise PermissionError("picker_cancelled")
                    if readback is True:
                        if type(result) is not dict or result.get("state") != "current_value_verified" or result.get("match") not in ("original","expected","different") or result.get("writes") != 0 or result.get("originalWriteCount") is not None:
                            raise PermissionError("readback_unavailable")
                        return {"match":result["match"]}
                    if type(result) is LocalReadObservation:
                        result.valid()
                        # Keep only the bounded revoke callback; the content remains local UI.
                        del self.inflight[task]
                        self.reads[task] = token
                        return result
                    if type(result) is LocalWriteConsent:
                        result.valid()
                        del self.inflight[task]
                        self.writes[task] = (result, cancel)
                        return result
            except Exception:
                with self.lock:
                    owns = self.inflight.get(task) is token
                    if owns: del self.inflight[task]
                if owns and cancel is not None: cancel()
                raise
        finally:
            with self.lock:
                if self.inflight.get(task) is token:
                    del self.inflight[task]
                if task not in self.writes:
                    self.recovery.pop(task, None)

    def has_write(self, task, offer):
        with self.lock:
            entry = self.writes.get(task)
            return entry is not None and entry[0] is offer

    def commit(self, task, offer):
        with self.lock:
            entry = self.writes.get(task)
            if self.closed or entry is None or entry[0] is not offer:
                raise PermissionError("native_write_expired")
            del self.writes[task]
            token = (object(), entry[1])
            self.inflight[task] = token
        try:
            offer.valid()
            return offer.commit()
        except Exception:
            # Only the registry can establish an uncertain submitted write.
            with self.lock:
                recover = self.recovery.pop(task, None)
                if not self.closed and self.inflight.get(task) is token and recover is not None:
                    try:
                        retry = recover()
                    except PermissionError:
                        retry = None
                    if retry is not None:
                        callback, end = retry
                        self.jobs[task] = (callback, end, entry[1])
                        self.recovering.add(task)
            raise
        finally:
            with self.lock:
                if self.inflight.get(task) is token:
                    del self.inflight[task]
                self.recovery.pop(task, None)

    def shutdown(self):
        with self.lock:
            self.closed = True
            jobs = tuple(self.jobs.values())
            self.jobs.clear()
            writes = tuple(self.writes.values())
            self.writes.clear()
            reads = tuple(self.reads.values())
            self.reads.clear()
            active = tuple(self.inflight.values())
            self.inflight.clear()
            self.recovery.clear()
            self.recovering.clear()
        for _, cancel in (*writes, *reads, *active):
            if cancel is not None:
                cancel()
        for _, _, cancel in jobs:
            if cancel is not None:
                cancel()
        from threading import current_thread
        thread = getattr(self, "thread", None)
        if thread and thread is not current_thread():
            thread.join(timeout=3)


def start_picker(*,file_picker=None,url_picker=None,allow_write=False):
    """Only explicit local launch may create this window. No offer brings it to foreground."""
    picker, ready = NativePicker(), Event()
    result = []
    def run():
        import tkinter as tk
        from tkinter import ttk, filedialog
        root = tk.Tk()
        root.title("EVA 本机窗口授权（先预览、再明确确认）" if allow_write else "EVA 本机窗口授权（仅预览）")
        root.geometry("590x390")
        root.iconify()
        state = {}
        message = tk.StringVar(value="从浏览器确认任务后，手动打开本窗口。")
        task = tk.StringVar()
        draft = tk.StringVar()
        owned = tk.BooleanVar()
        ttk.Label(root, textvariable=message, wraplength=565).pack(pady=8)
        tasks = ttk.Combobox(root, textvariable=task, state="readonly", width=55)
        tasks.pack()
        controls = tk.Listbox(root, height=7, exportselection=False)
        controls.pack(fill="x", padx=12)
        ttk.Entry(root, textvariable=draft, width=65).pack(pady=4)
        ttk.Checkbutton(root, text="这是我自己的临时草稿，允许本机读取或预览", variable=owned).pack()

        # 切换任务或重新选窗时，作废旧倒计时和草稿确认。
        pending = None
        operation = None
        from concurrent.futures import Future
        def run_operation(chosen, action, finish):
            nonlocal operation
            if operation is not None:
                raise PermissionError("picker_busy")
            future = Future()
            operation = [chosen, future, finish]
            def work():
                try:
                    future.set_result(action())
                except Exception as exc:
                    future.set_exception(exc)
            Thread(target=work, name="eva-native-action", daemon=True).start()
            def poll():
                nonlocal operation
                if not future.done():
                    root.after(25, poll)
                    return
                _, _, complete = operation
                operation = None
                if complete is not None:
                    complete(future)
            root.after(25, poll)

        write_state = {}
        write_frame = None
        read_state={}
        read_frame=None
        def clear_write():
            if write_state:
                picker.cancel_pending(write_state.pop("task"))
                write_state.clear()
            if write_frame is not None:
                write_frame.pack_forget()
                for text in (old_text,new_text):
                    text.configure(state="normal");text.delete("1.0","end");text.configure(state="disabled")
        def clear_read():
            # Clear local text first, even if host revocation reports an error.
            read_task=read_state.pop("task",None)
            read_state.clear()
            if read_frame is not None:
                read_frame.pack_forget()
                read_text.configure(state="normal");read_text.delete("1.0","end");read_text.configure(state="disabled")
            if read_task is not None:picker.cancel_pending(read_task)
        def reset(*_):
            nonlocal pending
            if pending is not None:
                root.after_cancel(pending)
                pending = None
            if operation is not None:
                # 本机撤权时丢弃后台结果，不能复活旧预览或报告成功。
                operation[2] = None
                picker.cancel_pending(operation[0])
            clear_write()
            clear_read()
            draft.set("")
            owned.set(False)
            state.clear()
            controls.delete(0, "end")

        trace = task.trace_add("write", reset)

        def fail():
            reset()
            message.set("未完成：已失焦、权限失效或窗口不可用；请重新明确选择。")

        def capture(notepad=False):
            if operation is not None or pending is not None:
                return
            reset()
            chosen = task.get()
            if chosen not in picker.pending():
                return fail()
            path = None if notepad else filedialog.askopenfilename(
                title="选择已安装的记事本或本机测试程序", filetypes=[("程序","*.exe")])
            if not notepad and not path:
                return
            message.set("正在核对程序身份，核对完成后再切窗。")
            def resolved(future):
                nonlocal pending
                try:
                    pin = future.result()
                except Exception:
                    message.set("程序身份未通过校验，未读取窗口。Office 和浏览器请使用工作台专用工具。")
                    return
                if chosen != task.get() or chosen not in picker.pending():
                    return fail()
                message.set("请在 5 秒内自行切到所选程序的自有草稿，只登记可写控件。")
                pending = root.after(5000, register_controls, chosen, pin)
            run_operation(chosen, lambda:picker.pin(installed_notepad() if notepad else path), resolved)

        def register_controls(chosen, pin):
            nonlocal pending
            pending = None
            if chosen != task.get() or chosen not in picker.pending():
                return fail()

            def finish(result):
                try:
                    identity, items = result.result()
                except Exception:
                    return fail()
                if chosen != task.get() or chosen not in picker.pending():
                    return fail()
                state.update(task=chosen, pin=pin, identity=identity, items=items)
                for i, x in enumerate(items):
                    controls.insert("end", f"{i+1}: {x.get('name','')} / {x.get('id','')}")
                message.set("选中文本框并勾选自有草稿。仅读取可跳过输入；预览写入请填写完整新文字。" if items else "没有受支持的可写文本框，未写入。")

            run_operation(chosen, lambda:picker.capture(chosen, pin), finish)

        def preview(read_only=False, readback=False):
            nonlocal pending
            if operation is not None:
                return
            chosen = controls.curselection()
            if not owned.get() or len(chosen) != 1 or state.get("task") != task.get():
                return fail()
            if picker.is_readback(task.get()) != readback:
                message.set("\u8bf7\u4f7f\u7528\u5bf9\u5e94\u7684\u672c\u673a\u6838\u5bf9\u786e\u8ba4\u6309\u94ae\u3002")
                return
            snap = dict(state)
            control = snap["items"][chosen[0]]["id"]
            proposal = None if read_only or readback else draft.get()
            reset()
            action = "仅核对当前值（不重写）" if readback else "仅本机读取" if read_only else "仅预览新旧文字"
            message.set(f"请在 5 秒内切回同一草稿，{action}，不写入。")
            def done():
                nonlocal pending
                pending = None
                def finish(future):
                    try:
                        offer=future.result()
                    except Exception:
                        return fail()
                    if readback:
                        label={"original":"原值","expected":"预期值","different":"其他值"}[offer["match"]]
                        message.set(f"当前值匹配：{label}。原写入结果仍未知；未重写。")
                    elif type(offer) is LocalReadObservation:
                        try:offer.valid()
                        except PermissionError:return fail()
                        read_state.update(task=snap["task"],offer=offer)
                        read_text.configure(state="normal");read_text.delete("1.0","end");read_text.insert("1.0",offer.text);read_text.configure(state="disabled")
                        read_frame.pack(fill="both",padx=12,pady=3)
                        message.set("\u4ec5\u672c\u673a\u8bfb\u53d6\u5b8c\u6210\uff0c\u672a\u5199\u5165")
                    elif allow_write and type(offer) is LocalWriteConsent:
                        write_state.update(task=snap["task"], offer=offer)
                        for text,value in ((old_text,offer.old),(new_text,offer.new)):
                            text.configure(state="normal");text.delete("1.0","end");text.insert("1.0",value);text.configure(state="disabled")
                        write_frame.pack(fill="both",padx=12,pady=3)
                        write_button.configure(state="normal")
                        message.set("请自行回到本机授权窗，核对完整旧值和新值；未写入。")
                    else:
                        message.set("预览完成，请回浏览器查看状态（没有写入）。")
                run_operation(snap["task"], lambda:picker.confirm(snap["task"], snap["pin"], snap["identity"], control, proposal, readback=readback), finish)
            pending = root.after(5000, done)

        if file_picker is not None:
            from file_copy_picker import choose_file_dialog
            root.geometry("590x470")
            ttk.Label(root,text="已登记目录的副本或新建目录（手动选择）").pack()
            file_task=tk.StringVar()
            file_tasks=ttk.Combobox(root,textvariable=file_task,state="readonly",width=55)
            file_tasks.pack()
            ttk.Button(root,text="选择并核对文件操作",command=lambda:choose_file_dialog(file_picker,file_task.get(),root)).pack(pady=3)
        if url_picker is not None:
            from ports.web.unknown_native import choose_unknown_dialog
            root.geometry("590x570")
            ttk.Label(root,text="单次未知公开原页（本机输入及确认）").pack()
            url_task=tk.StringVar()
            url_tasks=ttk.Combobox(root,textvariable=url_task,state="readonly",width=55)
            url_tasks.pack()
            ttk.Button(root,text="输入网址并核对访问路径",command=lambda:choose_unknown_dialog(url_picker,url_task.get(),root)).pack(pady=3)
        app_row = ttk.Frame(root)
        app_row.pack(pady=3)
        ttk.Button(app_row, text="指定已安装的记事本", command=lambda:capture(True)).pack(side="left")
        ttk.Button(app_row, text="选择程序并登记控件", command=capture).pack(side="left", padx=5)
        ttk.Button(root, text="明确确认并切回目标", command=preview).pack(pady=3)
        ttk.Button(root,text="\u660e\u786e\u786e\u8ba4\u4ec5\u672c\u673a\u8bfb\u53d6",command=lambda:preview(True)).pack(pady=3)
        read_frame=ttk.Frame(root)
        ttk.Label(read_frame,text="\u672c\u673a\u8bfb\u53d6\u7ed3\u679c\uff08\u4e0d\u5199\u5165\uff0c\u4e0d\u4e0a\u4f20\uff09").pack()
        read_text=tk.Text(read_frame,height=5,wrap="char",state="disabled")
        read_text.pack(fill="x")
        def reject():
            chosen = task.get()
            running = operation is not None and operation[0] == chosen and operation[2] is not None
            read_done=read_state.get("task")==chosen
            reset()
            if read_done:
                message.set("\u672c\u673a\u8bfb\u53d6\u6388\u6743\u5df2\u64a4\u56de\uff0c\u5185\u5bb9\u5df2\u6e05\u9664\u3002")
            elif running:
                message.set("本次授权已撤回；若写入已开始，请核对目标，不自动重试。")
            elif picker.cancel_pending(chosen):
                message.set("本次待选择授权已撤回。")
            else:
                message.set("当前没有待选择授权；已开始请求请在工作台取消。")

        ttk.Button(root, text="撤回本次待选择授权", command=reject).pack(pady=3)
        if allow_write:
            # Existing minimized picker only; no new foreground window and no focus request.
            root.geometry("640x940")
            write_frame=ttk.Frame(root)
            ttk.Label(write_frame,text="旧值（完整，只读；仅本机显示）").pack()
            old_text=tk.Text(write_frame,height=5,wrap="char",state="disabled")
            old_text.pack(fill="x")
            ttk.Label(write_frame,text="新值（完整，只读；仅本机显示）").pack()
            new_text=tk.Text(write_frame,height=5,wrap="char",state="disabled")
            new_text.pack(fill="x")
            def commit():
                nonlocal pending
                if operation is not None:
                    return
                if not write_state or pending is not None:
                    return fail()
                snap=dict(write_state)
                write_button.configure(state="disabled")
                message.set("已明确确认一次写入；请在 5 秒内自行切回同一目标窗口。")
                def done():
                    nonlocal pending
                    pending=None
                    def finish(future):
                        try:
                            result=future.result()
                            reset()
                            message.set("已写入一次并读回核对。" if result.get("writes")==1 else "结果未知，请核对目标；不自动重试。")
                        except Exception:
                            if picker.is_readback(snap["task"]):
                                write_state.clear()  # 清除新旧值，但保留一次核对授权入口。
                                reset()
                                message.set("原写入结果未知。不自动重试。请重新选同一程序、窗口和控件，再明确确认核对。")
                            else:
                                reset()
                                message.set("未取得写回确认，请自行核对目标；不自动重试。")
                    run_operation(snap["task"], lambda:picker.commit(snap["task"],snap["offer"]), finish)
                pending=root.after(5000,done)
            write_button=ttk.Button(write_frame,text="确认把上方新值写入所选控件（一次）",command=commit)
            write_button.pack(pady=3)
            readback_button=ttk.Button(root,text="明确确认核对未知写入（仅匹配状态）",command=lambda:preview(True,True))
        def refresh():
            if picker.closed:
                close()
                return
            tasks.configure(values=picker.pending())
            if allow_write:
                if picker.is_readback(task.get()):
                    if not readback_button.winfo_manager():
                        readback_button.pack(pady=3)
                else:
                    readback_button.pack_forget()
            if file_picker is not None:
                file_tasks.configure(values=file_picker.pending())
            if url_picker is not None:
                url_tasks.configure(values=url_picker.pending())
            if operation is None and state and state["task"] not in picker.pending():
                fail()
            if operation is None and write_state and not picker.has_write(write_state["task"],write_state["offer"]):
                fail()
            if read_state:
                try:read_state["offer"].valid()
                except PermissionError:clear_read()
            root.after(300, refresh)
        def close():
            picker.shutdown()
            if file_picker is not None:
                file_picker.shutdown()
            if url_picker is not None:
                url_picker.shutdown()
            reset()
            task.trace_remove("write", trace)
            root.destroy()
        root.protocol("WM_DELETE_WINDOW", close)
        result.append(True)
        ready.set()
        refresh()
        root.mainloop()
    def launch():
        try:
            run()
        finally:
            # Tk 的回调可能形成循环引用，必须在创建解释器的线程内释放。
            import gc
            gc.collect()
            if file_picker is not None:
                file_picker.shutdown()
            if url_picker is not None:
                url_picker.shutdown()
            picker.shutdown()
            ready.set()
    thread = Thread(target=launch, name="eva-native-picker", daemon=True)
    picker.thread = thread
    thread.start()
    if not ready.wait(5) or not result or picker.closed:
        picker.shutdown()
        raise RuntimeError("local_picker_unavailable")
    return picker
