"""模型直连对照。输入由 p7_window.frozen 校验，不读取题库，也不执行工具。"""


def scope(group):
    """纯文本质量可同条件比较；有卡片或回执依赖时只能观察原始模型输出。"""
    runner = group["runner"]
    if runner == "qa.native_chat_batch --receipts":
        mode = "receipt_required"
    elif runner == "qa.native_chat_batch --followups":
        expected = group["expected"]
        if not isinstance(expected, list) or len(expected) != len(group["turns"]):
            raise ValueError("invalid route metadata")
        mode = "proposal_proxy" if "fixture" in group or any(x is not None for x in expected) else "text_only"
    elif runner == "qa.blind_chat" and "fixture" not in group:
        mode = "text_only"
    else:
        raise ValueError("unsupported development runner")
    return dict(mode=mode, host_required=mode != "text_only", host_equivalent=False,
                text_comparable=mode == "text_only")


def messages(group, replies=(), *, system=None):
    """按已完成轮数逐轮构造输入，仅使用同一模型本组已完成的可见回复。

    不添加预期工具、参考答案、未来问题或模拟结果。回执依赖组只能作
    原始文本探针，严禁将这些消息作为宿主执行、验证或任务完成的证据。
    """
    scope(group)
    turns = group["turns"]
    if not isinstance(turns, (list, tuple)) or not isinstance(replies, (list, tuple)):
        raise TypeError("expected ordered turns and replies")
    if len(replies) >= len(turns):
        raise ValueError("no pending turn")

    def message(role, content):
        if not isinstance(content, str) or not content.strip():
            raise ValueError("missing visible message")
        return {"role": role, "content": content}

    out = [] if system is None else [message("system", system)]
    for index, answer in enumerate(replies):
        out.append(message("user", turns[index]))
        out.append(message("assistant", answer))
    out.append(message("user", turns[len(replies)]))
    return out
