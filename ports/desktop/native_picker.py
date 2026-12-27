"""Opt-in, local-only window picker; HTTP only offers a task, never a native grant."""
from pathlib import Path
from threading import RLock, Event, Thread
import time
from .selected_host import InstallPin, verify_native, _sha
from . import desktop_port as native


class NativePicker:
    def __init__(self):
        self.lock = RLock()
        self.jobs = {}
        self.closed = False

    def offer(self, task, callback, cancel=None):
        with self.lock:
            if self.closed or task in self.jobs or not callable(callback) or (cancel is not None and not callable(cancel)):
                raise PermissionError("picker_unavailable")
            self.jobs[task] = (callback, time.monotonic() + 60, cancel)

    def discard(self, task):
        with self.lock:
            self.jobs.pop(task, None)

    def cancel_pending(self, task):
        # Local rejection removes the offer first; host callback revokes the same ticket.
        with self.lock:
            entry = self.jobs.pop(task, None)
        if entry is None:
            return False
        if entry[2] is not None:
            entry[2]()
        return True

    def pending(self):
        with self.lock:
            return tuple(t for t, (_, end, _) in self.jobs.items() if time.monotonic() < end)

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

    def confirm(self, task, pin, identity, control, proposal):
        # 必须回到同一窗口（PID、创建时间、程序指纹均匹配），且不可重复。
        self._active(task)
        if native.window_identity(identity["hwnd"]) != identity:
            raise PermissionError("foreground_identity_changed")
        pin.check(identity["image"])
        if type(proposal) is not str or len(proposal) > 1024 or "\0" in proposal:
            raise ValueError("invalid_owned_draft")
        with self.lock:
            self._active(task)
            callback, _, _ = self.jobs.pop(task)
        callback(identity["hwnd"], pin, control, proposal, identity)

    def shutdown(self):
        with self.lock:
            self.closed = True
            jobs = tuple(self.jobs.values())
            self.jobs.clear()
        for _, _, cancel in jobs:
            if cancel is not None:
                cancel()
        from threading import current_thread
        thread = getattr(self, "thread", None)
        if thread and thread is not current_thread():
            thread.join(timeout=3)


def start_picker(*,file_picker=None,url_picker=None):
    """Only explicit local launch may create this window. No offer brings it to foreground."""
    picker, ready = NativePicker(), Event()
    result = []
    def run():
        import tkinter as tk
        from tkinter import ttk, filedialog
        root = tk.Tk()
        root.title("EVA 本机窗口授权（仅预览）")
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
        ttk.Checkbutton(root, text="这是我自己的临时草稿，允许仅预览", variable=owned).pack()

        # 切换任务或重新选窗时，作废旧倒计时和草稿确认。
        pending = None
        def reset(*_):
            nonlocal pending
            if pending is not None:
                root.after_cancel(pending)
                pending = None
            draft.set("")
            owned.set(False)
            state.clear()
            controls.delete(0, "end")

        trace = task.trace_add("write", reset)

        def fail():
            reset()
            message.set("未完成：已失焦、权限失效或窗口不可用；请重新明确选择。")

        def capture():
            nonlocal pending
            reset()
            if task.get() not in picker.pending():
                return fail()
            path = filedialog.askopenfilename(title="选择已安装的记事本或本机测试程序", filetypes=[("程序","*.exe")])
            if not path:
                return
            try:
                pin = picker.pin(path)
            except Exception:
                return fail()
            selected_task = task.get()
            state.clear()
            controls.delete(0, "end")
            message.set("请在 5 秒内自行切到刚选的程序，只登记可写控件。")
            def done():
                nonlocal pending
                pending = None
                try:
                    identity, items = picker.capture(selected_task, pin)
                    state.update(task=selected_task, pin=pin, identity=identity, items=items)
                    for i, x in enumerate(items):
                        controls.insert("end", f"{i+1}: {x.get('name','')} / {x.get('id','')}")
                    message.set("自行回到这里，选择控件并输入自有草稿。")
                except Exception:
                    fail()
            pending = root.after(5000, done)

        def preview():
            nonlocal pending
            chosen = controls.curselection()
            if not owned.get() or len(chosen) != 1 or state.get("task") != task.get():
                return fail()
            snap = dict(state)
            control = snap["items"][chosen[0]]["id"]
            proposal = draft.get()
            reset()
            message.set("请在 5 秒内自行切回原目标窗口；只预览，不写入。")
            def done():
                nonlocal pending
                pending = None
                try:
                    picker.confirm(snap["task"], snap["pin"], snap["identity"], control, proposal)
                    message.set("预览完成，请回浏览器查看状态（没有写入）。")
                except Exception:
                    fail()
            pending = root.after(5000, done)

        if file_picker is not None:
            from file_copy_picker import choose_file_dialog
            root.geometry("590x470")
            ttk.Label(root,text="已登记目录的新文件副本（手动选择）").pack()
            file_task=tk.StringVar()
            file_tasks=ttk.Combobox(root,textvariable=file_task,state="readonly",width=55)
            file_tasks.pack()
            ttk.Button(root,text="选择文件并核对副本",command=lambda:choose_file_dialog(file_picker,file_task.get(),root)).pack(pady=3)
        if url_picker is not None:
            from ports.web.unknown_native import choose_unknown_dialog
            root.geometry("590x570")
            ttk.Label(root,text="单次未知公开原页（本机输入及确认）").pack()
            url_task=tk.StringVar()
            url_tasks=ttk.Combobox(root,textvariable=url_task,state="readonly",width=55)
            url_tasks.pack()
            ttk.Button(root,text="输入网址并核对访问路径",command=lambda:choose_unknown_dialog(url_picker,url_task.get(),root)).pack(pady=3)
        ttk.Button(root, text="选择程序并登记控件", command=capture).pack(pady=3)
        ttk.Button(root, text="明确确认并切回目标", command=preview).pack(pady=3)
        def reject():
            chosen = task.get()
            reset()
            if picker.cancel_pending(chosen):
                message.set("本次待选择授权已撤回。")
            else:
                message.set("当前没有待选择授权；已开始请求请在工作台取消。")

        ttk.Button(root, text="撤回本次待选择授权", command=reject).pack(pady=3)
        def refresh():
            if picker.closed:
                close()
                return
            tasks.configure(values=picker.pending())
            if file_picker is not None:
                file_tasks.configure(values=file_picker.pending())
            if url_picker is not None:
                url_tasks.configure(values=url_picker.pending())
            if state and state["task"] not in picker.pending():
                fail()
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
