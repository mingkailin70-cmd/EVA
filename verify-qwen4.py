import json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
root = Path(__file__).resolve().parent
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def call(path, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request("http://127.0.0.1:38119/api/"+path,data,{"Content-Type":"application/json"})
    with client.open(req,timeout=380) as res:
        return [json.loads(line) for line in res]
with tempfile.TemporaryDirectory() as tmp:
    for offline in [True,False]:
        env = dict(os.environ,EVA_PORT="38119",EVA_DB=str(Path(tmp)/"test.db"),EVA_NO_MODEL="1" if offline else "")
        p = subprocess.Popen([sys.executable,"server.py"],env=env,cwd=root)
        try:
            for i in range(200):
                time.sleep(1)
                assert p.poll() is None
                h = call("health")[0]["models"]["deep"]
                if offline or h["ready"]: break
            print(h,flush=True)
            if offline:
                assert "已添加" in call("chat",{"text":"提醒：2099-01-01 10:00 测试"})[0]["text"]
                try: call("chat",{"text":"你好"})
                except urllib.error.HTTPError as e: assert e.code == 503
                else: raise AssertionError()
                continue
            assert h["ready"]
            for text,effort in [("红烧肉怎么做？简述","off"),("提取为JSON，姓名小李，年龄20，仅输出对象","low"),("计算17×23，只输出数字","high")]:
                rows=call("chat",{"text":text})
                ans="".join(x.get("text","") for x in rows)
                print(rows[0],rows[-1],ans[:180],flush=True)
                assert rows[0]["reasoning"]==effort and rows[-1]["done"] and ans and "<think>" not in ans
                if effort=="high": assert "391" in ans
        finally:
            (root/"state/stop-38119").touch()
            p.wait(timeout=15)
