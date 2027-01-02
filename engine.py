import os
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = Path(os.environ["EVA_ENGINE_ASSETS"]) if "EVA_ENGINE_ASSETS" in os.environ else ROOT
MODEL = ASSETS / "models/IQ4_XS"
CONTEXT=int(os.getenv("EVA_CONTEXT","32768"))
if CONTEXT not in (16384,32768,65536):raise ValueError("Unsupported EVA_CONTEXT")
NAME = f"Qwen4-35B-A3B · IQ4_XS {CONTEXT//1024}K"


def route(text, choice="auto"):
    if choice != "auto":
        if choice not in ("off", "low", "high"):
            raise ValueError()
        return choice
    # Auto starts with direct streaming. Only the host can grant a second reasoning pass.
    return "off"


def clean(text):
    return text.replace("<|", "＜|").replace("<think>", "＜think＞").replace("</think>", "＜/think＞")


class Engine:
    supports_answer_style = True
    def __init__(self):
        self.proc = None
        self.status = "offline"
        self._closing = threading.Event()
        self._process_lock = threading.Lock()

    def shutdown(self):
        self._closing.set()
        self.close()

    def ready(self):
        return self.status == "ready" and self.proc is not None and self.proc.poll() is None

    def close(self):
        with self._process_lock:
            self.status = "offline"
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
                self.proc.wait(timeout=5)

    def start(self):
        self.status = "loading"
        try:
            from tokenizers import Tokenizer
            self.tok = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
            self.end = self.tok.token_to_id("</think>")
            if self.end != 248069:
                raise ValueError("Unexpected tokenizer")
            args = [str(ASSETS / "runtime/PolyStrata/strata-poly.exe"), "--serve", "--model",
                    str(next(MODEL.glob("*00001-of-00002.gguf"))), "--threads", "8",
                    "--max-context", str(CONTEXT), "--vram-reserve-mib", "1536",
                    "--vram-pool", "--ram-experts-mib", "10240", "--kv", "q8_0"]
            # 停止期间不得再启动模型子进程。
            with self._process_lock:
                if self._closing.is_set():
                    return
                with (ROOT / "state/poly.log").open("wb") as log:
                    self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            timer = threading.Timer(180, self.proc.kill)
            timer.start()
            try:
                while not self.line().startswith(b"READY"):
                    pass
            finally:
                timer.cancel()
            for _ in self.stream("off", "你是 EVA。", [], "只回复好"):
                pass
            if not self._closing.is_set():
                self.status = "ready"
        except Exception:
            self.close()
            raise

    def line(self):
        line = self.proc.stdout.readline()
        if not line or line.startswith(b"ERR"):
            raise OSError("PolyStrata protocol error")
        return line

    def stream(self, effort, profile, history, user, *, image=None, max_tokens=3072, answer_style=None):
        from planner_route import TokenLimit
        if type(max_tokens) is not int or not 1 <= max_tokens <= 3072:
            raise ValueError("invalid token budget")
        def turn(role, body):
            return f"<|im_start|>{role}\n{body}<|im_end|>\n"
        head = turn("system", f"Reasoning effort is set to {effort}.") + turn("system", clean(profile))
        prefix = f"GEN {max_tokens} "
        visual = ""
        if image is not None:
            vector, count = image
            if not 1 <= count <= 512 or any(c.isspace() for c in str(vector)):
                raise ValueError("无效的视觉输入")
            pad = self.tok.token_to_id("<|image_pad|>")
            if pad != 248056:
                raise ValueError("模型缺少匹配的图像标记")
            visual = "<|vision_start|>" + "<|image_pad|>" * count + "<|vision_end|>"
            prefix = f"GENI {max_tokens} image_pad={pad} {vector} "
        tail = turn("user", visual + clean(user)) + "<|im_start|>assistant\n<think>"
        # Keep host format separate from verbatim history, user text and tool frames.
        if answer_style in ("default", "requested"):
            rule = ("以上轮最新更正为准，保留关键数字和否定。" if answer_style=="requested" else "")
            tail = turn("system", "普通直答只写一段，合计最多120字。第一句给结论，第二句只写不可省的条件。"
                        + rule + "安全优先，风险条件不明先提问。调用工具时仍输出完整协议。") + tail
        if effort == "off":
            tail += "</think>"
        old = [turn(m["role"], ("<think></think>" if m["role"] == "assistant" else "") + clean(m["content"])) for m in history]
        while True:
            ids = self.tok.encode(head + "".join(old) + tail).ids
            if len(ids) <= CONTEXT - 3072:
                break
            if not old:
                raise ValueError()
            del old[:2]
        timer = threading.Timer(360, self.proc.kill)
        timer.start()
        complete = False
        try:
            self.proc.stdin.write((prefix + ",".join(map(str, ids)) + "\n").encode())
            self.proc.stdin.flush()
            # Optional benchmark hook receives only the encoded size.
            submitted = getattr(self, "on_prompt_submitted", None)
            if submitted is not None:
                submitted(len(ids))
            visible = effort == "off"
            pending = []
            count = 0
            while True:
                line = self.line()
                if line.startswith(b"DONE"):
                    complete = True
                    if count >= max_tokens:
                        raise TokenLimit()
                    if not visible:
                        raise ValueError()
                    break
                if not line.startswith(b"T "):
                    continue
                token = int(line.split()[1])
                count += 1
                if not visible:
                    visible = token == self.end
                    continue
                pending.append(token)
                chunk = self.tok.decode(pending)
                if not chunk.endswith("\ufffd"):
                    pending.clear()
                    if chunk:
                        yield chunk
        finally:
            timer.cancel()
            if not complete:
                self.close()


