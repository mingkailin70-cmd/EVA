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
from qa.model_window import TREE, exclusive, execute, require, powershell
from qa.native_chat_batch import batch, process_stats
from qa.window_metrics import resource_window

LAB = Path("D:/codex/EVA/p7-model-lab")
MATRIX = LAB / "results/frozen-30.json"
DIGEST = "059d5371f6b491449cf60aee83e192b54f1bcc2b666a1d91c657106c0e95d87e"


def fermion_command():
    """只核对本地候选，不加载模型，不写入正式环境。"""
    runtime = LAB / "runtime/fermion"
    home = LAB / "runtime/fermion-home"
    env = dict(os.environ, FERMION_HOME=str(home), HF_HOME=str(home/"hf"),
               HF_HUB_OFFLINE="1", FERMION_BACKEND="cuda", PYTHONNOUSERSITE="1")
    weights = LAB / "weights/FermionResearch/Neutrino-2/1c3d929300a9c4629a469b33ca6c247f81939990/neutrino-2-server.weights"
    require(weights.resolve()==weights and weights.stat().st_size==4795427584, "invalid weights")
    return [str(runtime/"Scripts/python.exe"),"-I","-B","-m","fermion.cli","serve","--effort","none","--model",str(weights),
            "--backend","cuda","--kv","compact","--ctx","8192","--parallel","1",
            "--no-spec","--host","127.0.0.1"],env


def fermion_config():
    argv,env=fermion_command()
    runtime=LAB/"runtime/fermion"
    weights=Path(argv[argv.index("--model")+1])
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


def hardware_idle():
    import ctypes as c
    last = (c.c_uint32 * 2)(8, 0)
    require(c.windll.user32.GetLastInputInfo(c.byref(last)) and
            (c.windll.kernel32.GetTickCount() - last[1]) % 2**32 >= 120000, "desktop active")
    powershell("""
    if(Get-Process -Name 'llama-server','fermion','ollama' -ErrorAction SilentlyContinue){throw 'busy'}
    if(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
       Where-Object CommandLine -Match 'fermion.*serve|llama_cpp.server'){throw 'other inference'}
    """)
    gpu=subprocess.check_output(["nvidia-smi","--query-gpu=utilization.gpu",
                                 "--format=csv,noheader,nounits"],timeout=4,text=True)
    require(int(gpu)<15,"GPU active")


LLAMA_MODELS = ("ornith-q4", "muse-iq3", "muse-iq2")
RUNTIME = LAB/"runtime/llama-b13718-cuda12.4-x64"


def llama_command(name, *, verify=False):
    def manifest(path, expected):
        raw=path.read_bytes()
        require(hashlib.sha256(raw).hexdigest()==expected,"manifest changed")
        return json.loads(raw)

    def check(path, row):
        require(path.resolve()==path and path.stat().st_size==row["bytes"],"invalid local asset")
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream,"sha256").hexdigest()==row["sha256"].lower(),
                    "asset digest mismatch")

    weights=manifest(LAB/"manifest-dot.json",
        "bfd3b268f385cc2a136fe092dfa939e3fb6dc06b07a8830c6703cf2b6dc6c82e")["models"]
    row=weights[LLAMA_MODELS.index(name)]
    model=Path(row["file"])
    if verify:
        entries=manifest(Path(str(RUNTIME)+".inventory.json"),
            "f949b590c5faba61a0901970bfcbde45d37bb32d74765ca1ae285be5c4fc2c36")["entries"]
        require({p.name for p in RUNTIME.iterdir()}=={e["name"] for e in entries},"runtime drift")
        for entry in entries:
            check(RUNTIME/entry["name"],entry)
        check(model,row)
    args=["--fit","off","-ngl","999","-b","256","--reasoning-format","auto"] if name=="ornith-q4" else [
        "--fit","on","--fit-target","1536","--fit-ctx","8192","-b","512","-tb","16",
        "--reasoning-effort","low","--spec-type","none"]
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("LLAMA_","GGML_"))}
    if name=="ornith-q4":
        # 内嵌模板默认开启思考；与 Neutrino effort none 对齐，独立账本保留默认档失败。
        args.extend(["--chat-template-kwargs",'{"enable_thinking":false}'])
    return [str(RUNTIME/"llama-server.exe"),"-m",str(model),"--host","127.0.0.1","--alias",name,
            "-c","8192","-np","1","-ub","128","-t","8","-fa","on","--jinja","--no-mmproj",
            "--no-webui","--offline",*args],env


def identify(port, root, key, name):
    import http.client
    from contextlib import closing
    # 不向抢占端口的无关进程发送令牌。
    pid=int(powershell(f"""
    $l=@(Get-NetTCPConnection -LocalPort {port} -State Listen)
    if($l.Count -ne 1 -or $l[0].LocalAddress -ne '127.0.0.1'){{throw 'binding'}}
    $owner=$l[0].OwningProcess
    for($i=0;$i -lt 5 -and $owner -ne {root};$i++){{
        $owner=(Get-CimInstance Win32_Process -Filter "ProcessId=$owner").ParentProcessId
    }}
    if($owner -ne {root}){{throw 'wrong tree'}}
    $l[0].OwningProcess
    """))
    def get(route, headers):
        with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=3)) as conn:
            conn.request("GET",route,headers=headers)
            with conn.getresponse() as response:
                require(response.status==200,"backend unavailable")
                return json.loads(response.read(65536))
    if name in LLAMA_MODELS:
        require(pid==root,"unexpected llama listener")
        with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=3)) as conn:
            conn.request("POST","/v1/chat/completions",b"{}",{"Content-Type":"application/json"})
            with conn.getresponse() as response:
                require(response.status==401,"authentication disabled")
        models=get("/v1/models",{"Authorization":"Bearer "+key})
        require([m["id"] for m in models["data"]]==[name],"wrong llama alias")
        return
    status=get("/health",{})
    require(status["pid"]==pid and status["model"]==name and status["status"]=="ok"
            and status["backend"]=="cuda" and status["max_seq"]==8192 and status["slots"]==1
            and status["auth_required"] and not status["spec_enabled"],"backend mismatch")
    models=get("/v1/models",{"Authorization":"Bearer "+key})
    require([m["id"] for m in models["data"]]==[name],"unexpected model")


def matrix_path(model):
    # 不同执行器版本隔离；恢复时只接续同配置、同组的可见回复。
    files = ("p7_dialog.py", "sse_telemetry.py", "p7_window.py")
    if model=="qwen":
        files += ("p7_qwen.py","decode_metrics.py","../engine.py")
    digest = hashlib.sha256(DIGEST.encode())
    for file in files:
        digest.update((TREE/"qa"/file).read_bytes())
    return LAB/"results"/f"{model}-512-{digest.hexdigest()}.jsonl"


def pending(groups, path):
    previous = path.read_text("utf8").splitlines() if path.exists() else []
    cursor = iter(previous)
    for group in groups:
        replies = []
        for turn in range(len(group["turns"])):
            line = next(cursor, None)
            if line is None:
                yield group, replies
                break
            row = json.loads(line)
            require((row["id"],row["turn"],row["matrix"])==(group["id"],turn,DIGEST),
                    "checkpoint mismatch")
            if not row["metrics"]["usable"]:
                break
            replies.append(row["reply"])
    require(next(cursor, None) is None, "unexpected checkpoint data")


def screen(output, model, port, key, deadline, *, native=None):
    from qa.p7_dialog import messages, scope
    from qa.sse_telemetry import local_completion
    path = matrix_path(model)
    queue = list(pending(frozen(), path))
    count = 0
    with path.open("a", encoding="utf8") as stream:
        for group, replies in queue:
            while len(replies) < len(group["turns"]):
                remaining = deadline-time.monotonic()
                if remaining < 16:
                    return dict(attempted=count, ledger=path.name)
                try:
                    if native is not None:
                        from qa.p7_qwen import native_completion
                        require(model=="qwen", "wrong native engine")
                        answer, metrics = native_completion(native,messages(group,replies),seconds=remaining)
                    else:
                        require(model!="qwen","native engine missing")
                        answer, metrics = local_completion(port,model,messages(group,replies),
                            key=key,tokens=512,seconds=remaining,llama_b13718=model in LLAMA_MODELS)
                except TimeoutError:
                    answer, metrics = "", dict(usable=False,timeout=True)
                row = dict(id=group["id"], turn=len(replies), matrix=DIGEST,
                           window=output.name, model=model, tokens=512, **scope(group),
                           reply=answer, metrics=metrics)
                stream.write(json.dumps(row,ensure_ascii=False)+"\n")
                stream.flush()
                count += 1
                if metrics.get("timeout"):
                    return dict(attempted=count, ledger=path.name, timed_out=True)
                if not metrics["usable"]:
                    break
                replies.append(answer)
    return dict(attempted=count, ledger=path.name, complete=True)


def candidate_window(output, name="neutrino-2", *, matrix=False, host=False):
    import socket
    from qa.sse_telemetry import local_completion
    llama=name in LLAMA_MODELS
    argv,env=llama_command(name) if llama else fermion_command()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    key=secrets.token_hex(32)
    with resource_window() as stats, (output/"backend.log").open("xb") as log:
        begin=time.monotonic()
        proc=subprocess.Popen([*argv,"--port",str(port),"--api-key",key,*([] if llama else ["--served-model-name",name])],
                              env=env,cwd=RUNTIME if llama else output,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            while True:
                require(proc.poll() is None and time.monotonic()-begin<55,"startup failed")
                try:
                    with socket.create_connection(("127.0.0.1",port),timeout=.3):
                        if llama:
                            import http.client
                            from contextlib import closing
                            with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=2)) as conn:
                                conn.request("GET","/health")
                                with conn.getresponse() as response:
                                    if response.status==503:
                                        time.sleep(.25)
                                        continue
                                    require(response.status==200,"unhealthy backend")
                        break
                except OSError:
                    time.sleep(.25)
            ready=time.monotonic()
            identify(port,proc.pid,key,name)
            if host:
                from qa.p7_host_trial import worker as host_worker
                metrics=host_worker(output,name,begin+83,port=port,key=key,proc=proc)
            elif matrix:
                metrics=screen(output,name,port,key,begin+83)
            else:
                budget=min(40,83-(time.monotonic()-begin))
                _,metrics=local_completion(port,name,[{"role":"user","content":"用一句中文解释为什么天空是蓝色的。"}],
                                           key=key,tokens=512,seconds=budget)
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill","/F","/T","/PID",str(proc.pid)],timeout=4,
                               check=True,stdout=subprocess.DEVNULL)
            proc.wait(timeout=3)
            powershell(f"if(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue){{throw 'still listening'}}")
    info=dict(model=name,scored=False,setup_seconds=round(ready-begin,3),resources=stats,decode=metrics)
    (output/"summary.json").write_text(json.dumps(info,indent=2),"utf8")


def worker(output):
    import ctypes
    # 只在控制器建立的 Windows Job 中运行，不接受外部问题或任意数据路径。
    inside=ctypes.c_int()
    require(ctypes.windll.kernel32.IsProcessInJob(ctypes.c_void_p(-1),None,ctypes.byref(inside))
            and inside.value and output.parent==LAB/"results" and output.name.startswith("pilot-")
            and (output/"permit").is_file(), "missing controller")
    model=(output/"permit").read_text("ascii")
    (output/"permit").unlink()
    if model=="host-neutrino-2":
        return candidate_window(output,host=True)
    if model=="host-qwen":
        from qa.p7_host_trial import worker as host_worker
        with resource_window() as stats:
            begin=time.monotonic()
            metrics=host_worker(output,"qwen",begin+83)
        result=dict(model="qwen",scored=False,resources=stats,setup_seconds=metrics["ready"]-begin,decode=metrics)
        (output/"summary.json").write_text(json.dumps(result,indent=2),"utf8")
        return
    if model in ("neutrino-2","screen-neutrino"):
        return candidate_window(output, matrix=model=="screen-neutrino")
    if model in LLAMA_MODELS:
        return candidate_window(output,model,matrix=True)
    if model=="screen-qwen":
        # A fresh Job worker only. Fixed assets, no server, personal DB or production log.
        from qa.model_window import ROOT
        require("engine" not in sys.modules and not any(k.startswith("EVA_") for k in os.environ),
                "native worker environment")
        os.environ.update(EVA_ENGINE_ASSETS=str(ROOT),EVA_CONTEXT="16384")
        import engine
        with tempfile.TemporaryDirectory() as tmp, resource_window() as stats:
            engine.ROOT=Path(tmp)
            (engine.ROOT/"state").mkdir()
            native=engine.Engine()
            begin=time.monotonic()
            try:
                native.start()
                require(native.ready(),"native model unavailable")
                setup=time.monotonic()-begin
                decode=screen(output,"qwen",None,None,begin+83,native=native)
            finally:
                native.shutdown()
        result=dict(model="qwen",scored=False,setup_seconds=round(setup,3),resources=stats,
                    decode=decode,allocated_context=16384,input_plus_output_cap=8192,
                    warmup=True,effort="off",temperature=None)
        (output/"summary.json").write_text(json.dumps(result,indent=2),"utf8")
        return
    require(model=="qwen","unknown candidate")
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


def launch(model="qwen", *, admit=None):
    if model in ("host-neutrino-2","host-qwen"):
        from qa import p7_host_trial as trial
        from qa.evaluation_dispatch import quota
        quota()
        previous_admit=admit
        def admit():
            quota()
            require(trial.pending(LAB/"results",model[5:],trial.revision(),trial.groups()),"no host work")
            hardware_idle()
            if previous_admit is not None:
                previous_admit()
    else:
        frozen()
    require(not subprocess.check_output(["git","status","--porcelain"],cwd=TREE),"dirty tree")
    with exclusive(TREE/"state/qa-model-window.lock"):
        if model in LLAMA_MODELS or model=="screen-qwen":
            target="qwen" if model=="screen-qwen" else model
            path=matrix_path(target)
            prior=list((LAB/"results").glob(target+"-512-*.jsonl"))
            require(not prior or path in prior, "prior configuration exists; review before rerun")
            if target=="qwen":
                from qa.model_window import ROOT
                require((ROOT/"models/IQ4_XS/tokenizer.json").is_file() and
                        (ROOT/"runtime/PolyStrata/strata-poly.exe").is_file(),"missing native assets")
                if path.exists():
                    from qa.p7_report import summarize
                    summarize(path,frozen())
            require(list(pending(frozen(),path)),"matrix already finished")
        if model in LLAMA_MODELS:
            llama_command(model,verify=True)
        if model=="screen-neutrino":
            require(not list((LAB/"results").glob("neutrino-2-512-*.jsonl")), "prior screen exists")
            require(list(pending(frozen(), matrix_path("neutrino-2"))), "matrix already finished")
        if model in ("neutrino-2","screen-neutrino","host-neutrino-2"):
            fermion_config()
        hardware_idle()
        output=LAB/"results"/("pilot-"+secrets.token_hex(8))
        output.mkdir()
        (output/"permit").write_text(model,"ascii")
        print(output,flush=True)
        try:
            execute(TREE,None,output,p7=True,admit=admit)
        finally:
            (output/"permit").unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--host-trial" and sys.argv[2] in ("qwen","neutrino-2"):
        launch("host-"+sys.argv[2])
    elif sys.argv[1:]==["--check-fermion"]:
        fermion_config()
        print("Offline assets verified; no inference")
    elif len(sys.argv)==3 and sys.argv[1]=="--screen" and sys.argv[2] in LLAMA_MODELS:
        launch(sys.argv[2])
    elif sys.argv[1:]==["--screen-neutrino"]:
        launch("screen-neutrino")
    elif sys.argv[1:]==["--pilot-neutrino"]:
        launch("neutrino-2")
    elif sys.argv[1:]==["--screen-qwen"]:
        launch("screen-qwen")
    elif sys.argv[1:]==["--pilot-qwen"]:
        launch()
    elif len(sys.argv)==3 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]))
    else:
        print(len(frozen()),"frozen groups; no inference")
