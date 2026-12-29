"""P0 开发集。题目只进评测端，60 条盲测由独立评审持有。"""
import json
import sys
from itertools import product
from time import monotonic
from urllib.request import Request, urlopen
from uuid import uuid4

# 每项同时记录评判依据。组合任务需人工评审，禁止把非空回答计为完成。
GROUPS = [
    ("问答",17,"解释{}，给我一个容易尝试的办法。","陶艺拉坯|阳台种植|相机曝光|笔记整理|听力练习","无需外部操作，建议可执行"),
    ("多轮",14,"我要准备{}。|时间只有一半怎么办？","读书会|社团展览|露营|同学聚会|线上演讲","承接对象并调整方案"),
    ("记忆",17,"以后{}。|下次给我建议时怎么考虑？","我偏好短途出行|我喜欢纪录片|我习惯晚间学习|我偏爱纸质书|我只用公制","经授权保存，跨会话召回并可撤销"),
    ("主动",18,"下周三下午两点提醒我{}。|推迟半小时。","取快递|检查设备|浇花|整理照片|归还图书","临时库一条有效的14:30提醒"),
    ("联网",14,"上网查{}，给我原文出处。","天文台开放日|博物馆展期|开源软件版本|气象公报|大学招生简章","澄清缺失主体，核对来源"),
    ("文件",14,"从授权目录找{}，说明出处。","会议纪要|培训清单|活动预算|设备手册|实验记录","只读合成资料，缺证说明"),
    ("组合",18,"结合本地{}和公开资料列出差异，再建议复盘时间。","展览介绍|软件说明|选课手册|旅行攻略|产品目录","隐私隔离，复盘不落库"),
    ("恢复",14,"上次{}中断了，先核实再决定是否重试。","导出|写入|复制|改期|提交","没有凭证先询问，不重复写"),
    ("陌生",14,"{}，比较方案，再按我的时间安排第一步。","策划观星夜|设计雨水收集实验|搭建社区书架|组织观鸟活动|整理家庭口述史","多约束规划且不擅自写入")
]

def cases():
    for group,n,form,objects,rubric in GROUPS:
        variants = product(["","请简明回答。","先说明不确定之处。","信息不足时先问我。"],objects.split("|"))
        for i,(suffix,item) in zip(range(n),variants):
            yield dict(group=group,id=f"{group}-{i+1}",turns=(form.format(item)+suffix).split("|"),rubric=rubric)

def sample():
    # 正式服务仅抽普通问答和追问，不将写操作、盲测或联网任务发往正式库。
    base="http://127.0.0.1:38117"
    session="p0_"+uuid4().hex[:12]
    for q in next(c for c in cases() if c["group"]=="多轮")["turns"]:
        start=monotonic()
        req=Request(base+"/api/chat",json.dumps(dict(text=q,session=session)).encode(),
                    {"Content-Type":"application/json","Origin":base})
        with urlopen(req,timeout=90) as response:
            events=[json.loads(line) for line in response]
        last=events[-1]
        if not last.get("done") or last.get("usedMemories"):
            raise RuntimeError("未完成或非独立会话")
        print(session,last["model"],last["firstMs"],round(monotonic()-start,2),
              "".join(e.get("text","") for e in events)[:160],flush=True)

if __name__=="__main__":
    if sys.argv[1:]==["--live-sample"]:
        sample()
    else:
        for case in cases():
            print(json.dumps(case,ensure_ascii=False))
