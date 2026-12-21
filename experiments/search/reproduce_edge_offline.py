"""Run from an authorized desktop shell: python -B reproduce_edge_offline.py."""
import asyncio
from importlib.metadata import version
import json
import platform
from time import monotonic

from edge_offline_host import offline_dom

async def main():
    start = monotonic()
    stages = {}
    status = "not_run"
    try:
        result = await offline_dom("desktop-offline", "desktop-offline", deadline=start+12,
            observe=lambda stage, _: stages.setdefault(stage, round((monotonic()-start)*1000)))
        status = "offline_dom_verified" if (result["url"] == "about:blank" and
            result["body"] == "EVA offline browser fixture") else "invalid_fixture"
    except Exception as exc:
        status = type(exc).__name__
        if status == "TargetClosedError":
            status = "browser_target_closed"
    print(json.dumps({"python":platform.python_version(),"playwright":version("playwright"),
        "sandbox":True,"status":status,"stage_ms":stages,"elapsed_ms":round((monotonic()-start)*1000)}))
    return 0 if status == "offline_dom_verified" else 1

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

