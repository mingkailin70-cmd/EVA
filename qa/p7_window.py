"""Frozen development matrix; only the host controller may open a model window."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from qa.blind_chat import Blind
from qa.decode_metrics import measure
from qa.model_window import TREE, exclusive, execute, require
from qa.native_chat_batch import batch, process_stats
from qa.window_metrics import resource_window

LAB = Path("D:/codex/EVA/p7-model-lab")
MATRIX = LAB / "results/frozen-30.json"
DIGEST = "059d5371f6b491449cf60aee83e192b54f1bcc2b666a1d91c657106c0e95d87e"


def fermion_config():
    """只核对本地候选，不加载模型，不写入正式环境。"""
    runtime = LAB / "runtime/fermion"
    home = LAB / "runtime/fermion-home"
    env = dict(os.environ, FERMION_HOME=str(home), HF_HOME=str(home/"hf"),
               HF_HUB_OFFLINE="1", FERMION_BACKEND="cuda", PYTHONNOUSERSITE="1")
    weights = LAB / "weights/FermionResearch/Neutrino-2/1c3d929300a9c4629a469b33ca6c247f81939990/neutrino-2-server.weights"
    require(weights.resolve()==weights and weights.stat().st_size==4795427584, "invalid weights")
    # 哈希核验在正式服务停机前完成。
    with weights.open("rb") as stream:
        require(hashlib.file_digest(stream,"sha256").hexdigest()==
                "6829da9862772172c0b299a882e1529d4fbdf615f32700a428912c63bdeac7be", "weights changed")
    check = """
from importlib.metadata import version
from pathlib import Path
import sys
from fermion._neutrino2.profiles import ensure_weights, resolve_effective_kv_and_ctx
from fermion._neutrino2.cuda_fetch import cublas_status
assert version("fermion-research")=="0.3.46"
assert cublas_status()[0]=="pip"
model,draft=ensure_weights(model_override=sys.argv[1],need_spec=False,auto_download=False)
assert model.resolve()==Path(sys.argv[1]) and draft is None
assert resolve_effective_kv_and_ctx(kv_arg="compact",kv_mode_hidden=None,ctx_arg="8192")==("4bit",8192)
"""
    subprocess.run([runtime/"Scripts/python.exe","-I","-B","-c",check,str(weights)],
                   env=env,cwd=runtime,timeout=30,check=True)
    return [str(runtime/"Scripts/fermion.exe"),"serve","--model",str(weights),
            "--backend","cuda","--kv","compact","--ctx","8192","--parallel","1",
            "--no-spec","--host","127.0.0.1"],env


def frozen():
    raw = MATRIX.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == DIGEST, "matrix changed")
    manifest = json.loads(raw)
    for name, expected in manifest["source_sha256"].items():
        # 题面与选择器保持原 SHA。执行器新增独占 P7 分支，单独锁定其版本。
        if name=="qa/model_window.py":
            expected="a720c7ebaf60a4948eea0bae95c10b60e351da72c89fc0bed9e3b556a2962943"
        require(hashlib.sha256((TREE/name).read_bytes()).hexdigest()==expected, "fixture changed")
    return manifest["groups"]


class Pilot(Blind):
    def run_isolated(self, server, client, tmp, deadline):
        self.engine = server.engine
        self.ready_at = time.monotonic()
        super().run_isolated(server, client, tmp, deadline)

    def group(self, client, base, deadline, key, turns, secret):
        if deadline-time.monotonic() < 36 * len(turns):
            return False
        with measure(self.engine, process_stats) as metrics:
            ok = super().group(client, base, deadline, key, turns, secret)
        print(json.dumps(dict(id=key, completed=bool(ok), decode=metrics)),file=self.metrics,flush=True)
        return ok


def worker(output):
    import ctypes
    # 只在控制器建立的 Windows Job 中运行，不接受外部问题或任意数据路径。
    inside=ctypes.c_int()
    require(ctypes.windll.kernel32.IsProcessInJob(ctypes.c_void_p(-1),None,ctypes.byref(inside))
            and inside.value and output.parent==LAB/"results" and output.name.startswith("pilot-")
            and (output/"permit").is_file(), "missing controller")
    (output/"permit").unlink()
    groups = frozen()[:8]
    require(all(g["runner"]=="qa.blind_chat" for g in groups),"wrong adapter")
    with tempfile.TemporaryDirectory() as folder, (output/"answers.jsonl").open("x",encoding="utf8") as answers, (output/"metrics.jsonl").open("x",encoding="utf8") as metrics:
        tmp=Path(folder)
        source=tmp/"groups.jsonl"
        source.write_text("".join(json.dumps({k:g[k] for k in ("id","turns")})+"\n" for g in groups),"utf8")
        pilot=Pilot(source,answers)
        pilot.metrics=metrics
        with resource_window() as stats:
            begin=time.monotonic()
            batch(tmp,isolated=pilot)
        info=dict(pilot.summary(),model="qwen",matrix=DIGEST,scored=False,
                  setup_seconds=round(pilot.ready_at-begin,3),resources=stats)
        (output/"summary.json").write_text(json.dumps(info,indent=2),"utf8")


def launch():
    frozen()
    require(not subprocess.check_output(["git","status","--porcelain"],cwd=TREE),"dirty tree")
    with exclusive(TREE/"state/qa-model-window.lock"):
        output=LAB/"results"/("pilot-"+secrets.token_hex(8))
        output.mkdir()
        (output/"permit").touch(exist_ok=False)
        print(output,flush=True)
        try:
            execute(TREE,None,output,p7=True)
        finally:
            (output/"permit").unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:]==["--check-fermion"]:
        fermion_config()
        print("Offline assets verified; no inference")
    elif sys.argv[1:]==["--pilot-qwen"]:
        launch()
    elif len(sys.argv)==3 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]))
    else:
        print(len(frozen()),"frozen groups; no inference")
