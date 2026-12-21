import subprocess, time, urllib.request, webbrowser, sys, json, os
from pathlib import Path

root = Path(__file__).resolve().parent
url = "http://127.0.0.1:38117/"
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def alive():
    try:
        with client.open(url+"api/health",timeout=1) as response:
            return "IQ4_XS" in json.load(response)["models"]["deep"]["name"]
    except Exception:
        return False

if not alive():
    (root/"state").mkdir(exist_ok=True)
    with (root/"state/server.err.log").open("wb") as log:
        p = subprocess.Popen([sys.executable,"-X","utf8","-u","server.py"],cwd=root,stderr=log,
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,
                             env={**os.environ, **({"EVA_MODEL_ON_DEMAND":"1"} if "--background-only" in sys.argv else {})})
    for _ in range(50):
        time.sleep(.2)
        if alive():
            break
        if p.poll() is not None:
            raise SystemExit("See state/server.err.log")
    else:
        raise SystemExit("EVA did not respond")
if "--no-browser" not in sys.argv and "--background-only" not in sys.argv:
    webbrowser.open(url)
