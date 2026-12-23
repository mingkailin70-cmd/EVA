"""桌面只控制 EVA 自己的计划卡片，绝不按窗口标题查找其他应用。"""
import json
import subprocess
import sys
from pathlib import Path
from threading import Lock

_lock = Lock()
_card = None
_owner = None


def close(owner=None):
    global _card, _owner
    with _lock:
        if owner is not None and _owner != owner:
            return
        if _card and _card.poll() is None:
            _card.terminate()
            _card.wait(timeout=3)
        _card = _owner = None


def control(owner, action, lines=None):
    global _card, _owner
    with _lock:
        if _card and _card.poll() is None:
            if owner != _owner:
                raise ValueError("请先关闭另一个会话的桌面卡片。")
            if action not in ("close", "open"):
                raise ValueError("无效操作。")
            _card.terminate()
            _card.wait(timeout=3)
        if action == "close":
            _card = _owner = None
            return {"state":"closed"}
        if action != "open" or not lines:
            raise ValueError("没有可展示的计划。")
        # 只传显示文本，子进程无日程库和模型接口。
        _card = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        _owner = owner
        try:
            _card.stdin.write(json.dumps(lines,ensure_ascii=False).encode())
            _card.stdin.close()
            import msvcrt, ctypes, time
            handle = ctypes.c_void_p(msvcrt.get_osfhandle(_card.stdout.fileno()))
            available = ctypes.c_ulong()
            end = time.monotonic()+6
            while time.monotonic()<end and _card.poll() is None:
                if ctypes.windll.kernel32.PeekNamedPipe(handle,None,0,None,ctypes.byref(available),None) and available.value:
                    if _card.stdout.readline().strip()==b"ready":
                        return {"state":"opened"}
                    break
                time.sleep(.05)
            raise OSError("card unavailable")
        except Exception:
            _card.kill()
            _card.wait(timeout=3)
            raise


def display():
    import tkinter as tk
    rows = json.load(sys.stdin)
    window = tk.Tk()
    window.title("EVA · 计划卡片")
    window.configure(bg="#f6f8f6",padx=22,pady=14)
    window.geometry("420x400")
    tk.Label(window,text="EVA   /   只读计划快照",fg="#126454",bg="#f6f8f6",
             font=("Microsoft YaHei UI",12,"bold")).pack(anchor="w")
    body=tk.Text(window,wrap="word",width=32,height=10,relief="flat",bg="#f6f8f6",
                 fg="#142823",font=("Microsoft YaHei UI",11),spacing3=8)
    body.insert("1.0","\n".join(rows))
    body.configure(state="disabled")
    body.pack(fill="both",expand=True,pady=10)
    pinned=tk.BooleanVar()
    tk.Checkbutton(window,text="置顶",variable=pinned,bg="#f6f8f6",
                   command=lambda:window.attributes("-topmost",pinned.get())).pack(side="left")
    tk.Button(window,text="关闭卡片",command=window.destroy).pack(side="right")
    window.after(200,lambda:print("ready",flush=True) if window.winfo_viewable() else None)
    window.mainloop()


if __name__=="__main__":
    display()
