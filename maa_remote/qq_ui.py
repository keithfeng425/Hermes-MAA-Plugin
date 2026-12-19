"""QQ C2C presentation only. Every interaction goes back through /maa."""
import re
from urllib.parse import quote


TASK_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TASKS = ("开始唤醒", "基建", "公招", "信用", "领取奖励", "刷理智", "肉鸽", "生息演算")
# Only fixed queries and navigation may be sent immediately. No control verbs.
QUERIES = {
    "": "菜单", "help": "完整帮助", "tasks": "选择任务", "results": "结果分类",
    "status": "状态", "heartbeat": "新心跳", "ss": "新截图",
    "result": "最近一项", "result start": "最近启动批次", "result ss": "最近截图",
    "result heartbeat": "上次心跳", "result stop": "停止确认",
}
HELP = """🎮 MAA 命令帮助
/maa　主菜单　 /maa tasks　选择任务　 /maa results　查询菜单
/maa status　查看状态　 /maa heartbeat　发起新心跳
/maa ss　获取新截图（别名 screenshot、cap）
/maa result　最近一项，可能为自动心跳或截图
/maa result start　最近启动批次
/maa result ss　最近截图（也可用 screenshot、cap）
/maa result heartbeat　上次心跳　 /maa result stop　停止确认
/maa result <任务UUID>　精确查询单项
/maa result batch <启动任务UUID>　查询该项所在批次
查询时加 --uuid 显示编号，例如 /maa result start --uuid

/maa linkstart 或 /maa start all　一键长草
/maa start 基建，信用，领取奖励　按输入顺序启动
可选：""" + "、".join(TASKS) + """
最多八项，用逗号或顿号分隔，不能重复或与一键长草混用。
/maa stop　请求停止，同时取消待领取的启动项
/maa clear　仅取消待领取的启动项
/maa list　设备列表　 /maa switch <设备>　切换设备
/maa rename <旧名> <新名>　重命名设备
控制前请核对当前设备。点击无效时可手动发送上述命令。"""


def _query(key):
    command = ("/maa " + key).rstrip()
    return f'{QUERIES[key]} <qqbot-cmd-enter text="{quote(command, safe="")}" />'


def _draft(args, label):
    # QQ's enter tag has no custom label. Keep long IDs out of visible text
    # and require the user to review and send the populated command.
    command = quote("/maa " + args, safe="")
    return f'<qqbot-cmd-input text="{command}" show="{quote(label, safe="")}" reference="false" />'


def _row(*keys):
    return "　".join(_query(key) for key in keys)


def _heading(title):
    # Match the heading observed in QQ Desktop's /maa results message.
    return "## " + title


def notice(title, body, interactive=True):
    """Keep the complete explanation and any commands out of the heading."""
    return _heading(title) + "\n" + body if interactive else body


def menu(page, interactive):
    if page == "help":
        return _heading(HELP) if interactive else HELP
    if not interactive:
        if page == "tasks":
            return "🚀 任务选择\n/maa start <任务1，任务2>\n" + "、".join(TASKS) + "\n/maa linkstart　一键长草\n/maa help"
        if page == "results":
            return "\n".join(line for line in HELP.splitlines() if line.startswith("/maa result")) + "\n/maa help"
        return HELP

    if page == "tasks":
        choices = [_draft("start " + name, name) for name in TASKS]
        return "\n".join([
            _heading("🚀 选择任务"), "点选后可编辑，再手动发送。按顺序用逗号分隔，最多八项，不可重复。",
            *("　".join(choices[i:i+3]) for i in range(0, len(choices), 3)),
            "", _draft("start 基建,信用,领取奖励", "基建＋信用＋领取奖励") + "　" + _draft("start ", "自定义组合"),
            _draft("linkstart", "一键长草") + "　按本机设置运行，不能与单项混用。",
            "", _row("status", "", "help"),
        ])
    if page == "results":
        return "\n".join([
            _heading("📋 结果查询"), _row("result start", "result"),
            _row("result heartbeat", "result stop"), _query("result ss"),
            "最近一项可能是自动心跳或截图。",
            "", "**填入编号后发送**", _draft("result ", "查询单项") + "　" + _draft("result batch ", "查询整批"),
            "查整批可用其中任意启动项的 UUID。", "", _row("", "help"),
        ])
    return "\n".join([
        _heading("🎮 MAA 遥控"), "**日常查询**", _row("status", "heartbeat"), _row("ss", "result ss"),
        "", "**任务结果**", _row("result start", "result"), _row("result heartbeat", "result stop"),
        _query("results"), "", "**任务操作 · 预填后手动发送**",
        _query("tasks") + "　" + _draft("linkstart", "一键长草") + "　" + _draft("start ", "自定义任务"),
        _draft("stop", "请求停止") + "　" + _draft("clear", "清理待领取任务"),
        "> 停止也会取消待领取的启动项。发送前请核对当前设备。", "", _query("help") + "　也可手输 /maa help",
    ])


def _valid(value):
    return isinstance(value, str) and TASK_ID.fullmatch(value) is not None


def _exact(tid, batch, show_uuid):
    args = ("result batch " if batch else "result ") + tid
    refresh = _draft(args + (" --uuid" if show_uuid else ""), "刷新本批" if batch else "查询此项")
    toggle = _draft(args, "简洁结果") if show_uuid else _draft(args + " --uuid", "显示编号")
    return refresh + "　" + toggle


def for_task(text, tid, action):
    return decorate({"text":text, "task_id":tid}, action)


_NOTICE_TITLES = {
    "list": "设备列表", "switch": "切换设备", "rename": "重命名设备",
    "bind": "设备配置", "unbind": "设备配置", "clear": "清理待领取任务",
    "result": "结果查询", "start": "启动请求", "linkstart": "启动请求",
}


def _titled_reply(text, data, action):
    # Only style the first line. A status or recovered launch may embed a
    # second batch summary, and its task rows must remain ordinary text.
    if text.startswith("## "):
        return text
    first, newline, body = text.partition("\n")
    if first == "🎮 MAA 遥控":  # bridge usage for unknown commands / invalid options
        return _heading(text)
    if data.get("unconfirmed_batch_id"):
        return notice("启动结果未确认", text)
    if data.get("waiting_id"):
        return notice("请求处理中", text)
    if data.get("tasks") and first.startswith("📋 启动批次"):
        title, sep, counts = first.partition(" · ")
        if sep:
            return notice(title, counts + newline + body)
    if (action == "status" or data.get("task") or data.get("tasks")
            or data.get("ids") or data.get("batch_task_id")):
        return _heading(text)
    # A launch with an empty ids list can be a legacy acknowledgement.
    # Keep it intact rather than guessing its outcome.
    if action in _NOTICE_TITLES and "ids" not in data:
        return notice(_NOTICE_TITLES[action], text)
    return text


_LIMIT = 3900  # UTF-16 code units, including markup


def _fits(text):
    return len(text.encode("utf-16-le")) <= 2 * _LIMIT


def present(data, action, show_uuid=False, *, interactive):
    """Normalize bridge prose before adding any markup or command links."""
    text = data["text"]
    if not isinstance(text, str):
        raise ValueError("invalid bridge text")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n(?:[ \t]*\n)+", "\n\n", text)
    if not text:
        if action != "status":
            raise ValueError("empty bridge text")
        text = "🖥️ MAA 状态\n⚠️ 桥接返回空内容，无法确认当前状态。请用 /maa status 复查。"
    if not _fits(text):
        # Keep complete lines only. Never split a device name or task ID.
        warning = "⚠️ MAA 回复过长，部分内容未显示。请核对状态，勿重复提交。"
        remaining = 2 * _LIMIT - len(warning.encode("utf-16-le"))
        lines = []
        for line in text.split("\n"):
            remaining -= len(line.encode("utf-16-le")) + 2
            if remaining < 0:
                break
            lines.append(line)
        return "\n".join([*lines, warning])
    if not interactive:
        return text
    return decorate({**data, "text":text}, action, show_uuid)


def decorate(data, action, show_uuid=False):
    """Add shortcuts using structured fields only. Never infer an ID from prose."""
    text = _shortcuts(data, action, show_uuid)
    titled = _titled_reply(text, data, action)
    # Preserve the original reply and complete links at the adapter limit.
    return titled if _fits(titled) else text


def _shortcuts(data, action, show_uuid):
    text = data["text"]
    rows = []
    batch = data.get("batch_task_id")
    task = data.get("task") or {}
    kind = data.get("task_type")
    tid = data.get("task_id") or data.get("waiting_id")
    ids = data.get("ids") or []
    items = data.get("tasks") or []
    if action in ("start", "linkstart") and ids:
        batch = ids[0]
    elif action in ("ss", "cap", "screenshot", "heartbeat", "stop") and ids:
        tid = ids[0]

    unconfirmed = data.get("unconfirmed_batch_id")
    if action in ("start", "linkstart") and _valid(unconfirmed):
        # A preallocated ID is only a lookup key. Never offer a retry or a newer batch.
        args = "result batch " + unconfirmed + (" --uuid" if show_uuid else "")
        rows.append(_draft(args, "复查原批次") + "　" + _query("status"))
    elif action == "status":
        rows.append(_row("status", "heartbeat", "ss"))
        if data.get("stop_pending"):
            rows.append(_query("result stop"))
        if _valid(batch):
            rows.append(_draft("result batch " + batch, "本批详情"))
        else:
            rows.append(_query("result start"))
    elif items or (action in ("start", "linkstart") and _valid(batch)):
        if items:
            batch = items[0].get("id")
        if _valid(batch):
            rows.append(_exact(batch, True, show_uuid))
        details = [_draft("result " + item["id"], item["name"] + "详情")
                   for item in items[:8] if _valid(item.get("id")) and item.get("name") in (*TASKS, "一键长草")]
        rows.extend("　".join(details[i:i+3]) for i in range(0, len(details), 3))
        states = {item.get("state") for item in items}
        if states.intersection({"TIMEOUT", "UNKNOWN", "STOP_OVERLAP"}):
            rows.append(_row("heartbeat", "status"))
        elif "FAILED" in states:
            rows.append(_row("ss", "status"))
            failed = [item["name"] for item in items if item.get("state") == "FAILED" and item.get("name") in TASKS]
            if len(failed) == 1 and states <= {"FAILED", "SUCCESS", "CANCELLED"}:
                rows.append(_draft("start " + failed[0], "预填重试" + failed[0]) + "　请先核对当前设备。")
        else:
            rows.append(_row("status", "result ss"))
    elif _valid(tid):
        if show_uuid and text.endswith("\nUUID：" + tid):
            text = text.removesuffix("\nUUID：" + tid) + "\n\n任务编号\n```text\n" + tid + "\n```"
        rows.append(_exact(tid, False, show_uuid))
        if _valid(batch):
            rows.append(_draft("result batch " + tid, "所属批次"))
        if kind == "CaptureImageNow" or action in ("ss", "cap", "screenshot"):
            rows.append(_row("ss", "status"))
        elif (kind in ("StopTask", "HeartBeat") or action in ("stop", "heartbeat")
              or task.get("state") in ("TIMEOUT", "UNKNOWN", "STOP_OVERLAP")):
            rows.append(_row("heartbeat", "status"))
        else:
            rows.append(_row("status", "ss"))
    elif action == "result":
        rows.append(_row("result start", "result ss"))
    elif action == "clear":
        rows.append(_row("status", "result start"))
    else:
        return text
    running = data.get("running_task_id")
    if _valid(running):
        rows.append(_draft("result " + running, "心跳对应任务"))
    rows.append(_row("results", ""))
    result = text + "\n\n***\n" + "\n".join(rows)
    return result if _fits(result) else text
