# EVA 能力地图与性能基线

2026-12-29 · 开发候选 bc63648 · 正式版 V1.16.34 维持原状

## 从用户到执行

| 用户入口 | 实际调用 | 已知边界和后续工作 |
|---|---|---|
| 普通聊天 | web/app.js → POST /api/chat → server.Handler.chat → ModelInput → ModelPort → engine.Engine.stream → chat_capabilities.route_stream | 保留直答流、取消、权限变化后停止展示。冻结版 engine.route 按词分配思考预算。d29b33b 已改成先直答，需要时只允许追加一次推理，尚待真机复验。 |
| 本机快捷操作 | Handler.chat → local_intent、reminder_intents、life、goal_progress | 既有固定表达优先，部分直接写入待办。拆分解析、预览、写入，改口先处理未决请求。 |
| 聊天中的公开查询 | showToolCard → /api/agent/research-desk → prepare、search | 只展示候选词，用户核对后另行确认。保留查询绑定及回执核验。尚缺跨轮引用及公网质量验收。 |
| 项目原文 | showToolCard → /api/agent/project-preview → prepare_kb、confirm | 保留登记范围、临时授权、来源与版本。撤销后不可沿用旧内容。 |
| 复盘、定时待办与冲突 | showToolCard → /api/chat/agenda → task_loop | 只读预览。日期、会话和草稿有效期共同约束，复盘与其他计划入口待统一。 |
| 临时记忆与助理前缀 | Handler.chat → session_memory 或 run_tools → workspace_loop.run | 入口依赖前缀，规划与普通对话分离。复用授权和交付前复核，逐步移除前缀依赖。 |
| 独立任务 | /api/agent/run、decision、cancel → agent_loop.AgentLoop | 保留执行状态与确认机制。聊天尚未完整接入多步控制。 |
| 专项工作流 | /api/agent/workflow → release_plan.run → workflow.select、advance | 可复用依赖检查和检查点。设备、版本等专用模式限制了可选任务。 |
| 长期记忆 | web/app.js → /api/memory/suggest、decision、access → memory_review.Suggestions 与授权记录 | 保留逐项确认和权限撤销。偏好召回、纠错和跨天一致性待测。 |
| 提醒与主动服务 | server._run_service → reminders.collect、life.collect、proactive.collect → 收件箱与确认 | 分开核验普通到期、周期和冲突。Dot 独立复现重复问题，默认关闭的主动建议不计覆盖。 |
| 经验管理 | /api/experiences → experience.save、correct、activate、revoke、recall 等模块操作 | 保存、纠正、启用与撤销分离。尚未证明跨任务提升，禁止自动放宽权限。 |

语音、切网暂停。公开检索合成回执、离线夹具和实验性规划不得替代真实产品验收。

## 可复核的历史数据

证据位于 qa/evidence。以下是旧批次统计，未重新运行模型。两份对话记录已复算 history 校验和。P95 取向上取整排名，小样本下接近最大值。

| 文件 | 样本与结果 | 首字 P50 / P95 | 整答 P50 / P95 |
|---|---|---|---|
| p0-dialogue-20261229.json | 11 条完整返回，1 条不超过 120 字符 | 1165 / 4933 ms | 5651 / 14186 ms |
| p1-dialogue-next.json | 前 7 条，1 条不超过 120 字符 | 1256 / 3379 ms | 5121 / 10885 ms |

相同前七条的整答中位数从 5699 降至 5121 ms。样本少且单次运行，不能确认提速。未完成内容正确性评分。模板编码往返保留长度要求。engine.stream 把隐藏推理和可见输出一并计入预算，到上限会抛出 TokenLimit，直接缩短上限可能损失完整性。

p1-native-20261229.json 的 10 次分流均匹配，合成业务回执另计。模型冷启含预热 11.57 秒，启动后整卡显存 7175/8151 MiB。模型进程每轮 CPU 累计时间中位 9.10 秒，工作集中位 12898 MiB，峰值 13199 MiB。5 个有可见速率的样本中位 27.19 token/墙钟秒，包含等待。GPU 利用率和纯解码速率尚缺。

p1-followups-20261229.json 与 p1-combined-42ac16b.json 的改口分流分别匹配 9/11、11/11。工具均未因改口样本而自动执行。后者冷启 10.90 秒。未验证所有取消、续办、完成回执及权限变更情形。

## 评测和结项缺口

qa.eva_baseline.cases 生成问答17、多轮14、记忆17、主动18、联网14、文件14、组合18、恢复14、陌生14，共140条，含同题改写。qa.dialogue_matrix 只覆盖前两类。首批11条完成返回，按140条分母仍有129条未跑，内容核验通过数尚为0。跨版本样本不得拼成单一批次。Dot 独立持有60条，首14条优先，另20条按能力划分、26条留后。

1. 分开报告回答正确、提议匹配、已执行、证据核验和未覆盖。记录每次人工介入、重复调用、失败及恢复，禁止将未跑项记为通过。
2. 先补齐能力输入输出约束、授权后结果承接和快答可读性，再统一多步任务。对权限与时效失效采用拒绝或重新确认。
3. 每个小版本用隔离环境集中验收。P1 直答正确率至少95%，工具识别至少90%，多余调用至多5%，热态无队列首字 P50/P95 至多2/5秒，手选入口和虚构执行均为0。当前证据不足以结项。

## 冻结后的版本差异

c9b23ec 起，普通聊天的改期建议和复习时段通过模型提议进入 /api/chat/agenda，复核会话、日期和草稿。改期还需本人确认 /api/tasks/decision。复习时段仅打开设置面板，本人预览、确认后才可创建。旧固定句式不再触发两项操作。2842ef0 真实开发批次的 9 次返回匹配 8 次，详见 qa/evidence/development-2842ef0bad15.report.json。c32f88c 已完成一次单模型窗口，9a0fda9 新增的跨版本续测只做过只读检查。

## 2026-12-30 单模型开发基线

数据来自 qa/evidence/development-c32f88c.report.json 与 performance-c32f88c.json。冷启含预热 15.15 秒，窗口 106.90 秒。下表按预期需求分组，包含分流错误。每项为 P50 / P95。

| 预期需求 | 客户端首字 ms | 整答 ms | 解码 token/s | 模型 CPU 秒 | 模型 RSS MiB | 返回后 GPU 占用率 | 返回后显存 MiB |
|---|---|---|---|---|---|---|---|
| 直答 5 轮 | 1488 / 1603 | 2094 / 3374 | 32.50 / 58.17 | 10.61 / 18.95 | 10807 / 10966 | 64% / 94% | 6928 / 7060 |
| 工具 13 轮 | 1698 / 3778 | 1820 / 5238 | 51.87 / 69.58 | 10.47 / 21.08 | 10634 / 10916 | 67% / 94% | 6928 / 7060 |

CPU 秒按进程累计，GPU 是返回后设备采样。18 轮均返回，12 轮分流匹配。工具请求匹配 8/13，失败包括遗漏预览、只查冲突和混合协议。未执行工具，不能推断执行完成率、人工干预次数或重复执行率。普通问答只完成 1/31 组问答及多轮矩阵，首答 1102 字。独立评审 bc63648 的日常问答 5/8 通过，首字 2622 / 7136 ms。两个版本分开计分，尚未达到 P1 要求。

## fdc75db 统一入口变更

- 聊天 → Handler.chat → reminder_intents 或模型提议 → checked_proposal → showToolCard → 本人确认 → /api/chat/reminder → reminder_preview.save。确认前不写待办。仅有效草稿可直接改期，旧卡失效。
- 带令牌的明确取消由 PendingDrafts.consume 处理，只丢弃未执行提议。取消已执行操作、跨天恢复未完成任务仍需单独验证。
- fdc75db 的一次压缩会改变含义，已于 12 月 30 日 05:08 停用。当前 response_length 仅核对显式上限，超限保留完整首答并标注。普通回答继续流式输出。3 条新增限字控制与原 18 轮分开汇总，仍需人工核对原意。
