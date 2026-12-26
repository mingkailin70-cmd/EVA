"""可选的本机 Muse 端口。由宿主持有专用子进程和随机密钥，默认不注册。"""
import http.client
import json
from planner_route import TokenLimit


class MuseSteps:
    def __init__(self, process, port, key):
        if not key or not 1024 <= port <= 65535:
            raise ValueError("invalid local endpoint")
        self.process, self.port, self.key = process, port, key

    def ready(self):
        return self.process.poll() is None

    def complete_step(self, policy, prompt, raw):
        if not self.ready() or policy.model != "muse":
            raise RuntimeError("Muse unavailable")
        body = dict(messages=[dict(role="system",content=prompt),dict(role="user",content=raw)],
                    temperature=0, max_tokens=policy.tokens, stream=False,
                    chat_template_kwargs={"reasoning_effort":"low"})
        if policy.effort == "off":
            body["reasoning_budget"] = 0
        # 仅连接本机，不读系统代理、不跟随跳转、不重试。
        conn = http.client.HTTPConnection("127.0.0.1",self.port,timeout=60)
        try:
            conn.request("POST","/v1/chat/completions",json.dumps(body).encode(),
                         {"Content-Type":"application/json","Authorization":"Bearer "+self.key})
            response = conn.getresponse()
            if response.status != 200 or not self.ready():
                raise RuntimeError("Muse response unavailable")
            choice = json.loads(response.read(65536))["choices"][0]
            if choice.get("finish_reason") == "length":
                raise TokenLimit()
            if choice.get("finish_reason") != "stop":
                raise ValueError("incomplete response")
            return choice["message"]["content"]
        finally:
            conn.close()
