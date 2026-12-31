"""QQ C2C presentation only. Every interaction goes back through /maa."""
import re
from urllib.parse import quote


TASK_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TASKS = ("开始唤醒", "基建", "公招", "信用", "领取奖励", "刷理智", "肉鸽", "生息演算")
# Only fixed queries and navigation may be sent immediately. No control verbs.
QUERIES = {
    "": "菜单", "help": "完整帮助", "tasks": "选择任务", "results": "结果分类",
    "status": "状态", "heartbeat": "新心跳", "ss": "新截图",
    "level": "选关",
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

/maa level　查看当前关卡、全部选项和今日关卡小提示
/maa level 先/辅芯片组　按关卡全名切换，任务不会自动启动
序号仅供查看。手输时保留名称中的斜杠和空格，无需附加菜单代码。
/maa start、/maa linkstart 或 /maa start all　按本机勾选执行一键长草
/maa start 基建，信用，领取奖励　按输入顺序启动
可选：""" + "、".join(TASKS) + """
最多八项，用逗号或顿号分隔，不能重复或与一键长草混用。
/maa stop　请求停止，同时取消待领取的启动项
/maa clear　仅取消待领取的启动项
/maa list　设备列表　 /maa switch <设备>　切换设备
/maa rename <旧名> <新名>　重命名设备
控制前请核对当前设备。点击无效时可手动发送上述命令。"""


def _query(key, label=None):
    command = ("/maa " + key).rstrip()
    title = QUERIES[key]
    return f'{label or title} <qqbot-cmd-enter text="{quote(command, safe="")}" />'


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


def _section(title, interactive=True):
    return f"**{title}**" if interactive else title


def notice(title, body, interactive=True):
    """Keep the complete explanation and any commands out of the heading."""
    return _heading(title) + "\n" + body if interactive else body


def menu(page, interactive):
    if page == "help":
        return _heading(HELP) if interactive else HELP
    if not interactive:
        if page == "tasks":
            return ("🚀 任务选择\n/maa start <任务1，任务2>\n" + "、".join(TASKS)
                    + "\n/maa level　查看和切换关卡\n/maa start 或 /maa linkstart　一键长草\n/maa help")
        if page == "results":
            return "\n".join(line for line in HELP.splitlines() if line.startswith("/maa result")) + "\n/maa help"
        return HELP

    # A bare /maa start runs the whole queue, even if QQ trims trailing spaces.
    custom = "start 【填写任务】"
    if page == "tasks":
        choices = [_draft("start " + name, name) for name in TASKS]
        return "\n".join([
            _heading("🚀 选择任务"), "点选后可编辑，再手动发送。按顺序用逗号分隔，最多八项，不可重复。",
            *("　".join(choices[i:i+3]) for i in range(0, len(choices), 3)),
            "", _draft("start 基建,信用,领取奖励", "基建＋信用＋领取奖励") + "　" + _draft(custom, "自定义组合"),
            _draft("linkstart", "一键长草") + "　按本机设置运行，不能与单项混用。",
            "", _row("level", "status", "", "help"),
        ])
    if page == "results":
        return "\n".join([
            _heading("📋 结果查询"), _row("result start", "result"),
            _row("result heartbeat", "result stop"), _query("result ss"),
            "最近一项可能是自动心跳或截图。",
            "", "**填入编号后发送**", _draft("result ", "查询单项") + "　" + _draft("result batch ", "查询整批"),
            "查整批可用其中任意启动项的 UUID。", "", _row("", "help"),
        ])
    # QQ renders the entire slash command in each enter tag. Keep long links on their own line.
    return "\n".join([
        _heading("🎮 MAA 遥控"), _section("日常查询"),
        _row("status", "heartbeat"), _row("ss", "result ss"), _query("level"),
        "", _section("任务结果"),
        _query("result start"), _query("result"), _query("result heartbeat"), _query("result stop"),
        _query("results"), "", _section("任务操作"),
        _query("tasks"),
        _draft("linkstart", "一键长草") + "　" + _draft(custom, "自定义任务"),
        _draft("stop", "请求停止") + "　" + _draft("clear", "清理待领取任务"),
        "> 停止也会取消待领取的启动项。发送前请核对当前设备。", "", _query("help"),
    ])


def _valid(value):
    return isinstance(value, str) and TASK_ID.fullmatch(value) is not None


def _exact(tid, batch, show_uuid):
    args = ("result batch " if batch else "result ") + tid
    refresh = _draft(args + (" --uuid" if show_uuid else ""), "刷新本批" if batch else "查询此项")
    toggle = _draft(args, "简洁结果") if show_uuid else _draft(args + " --uuid", "显示编号")
    return refresh + "　" + toggle


def _launch_ack(text):
    """Keep the latest-batch shortcut distinct from the pinned batch below it."""
    body, sep, hint = text.rpartition("\n进度 /maa result start")
    if not sep or not body.startswith("✅ 已添加 ") or hint not in ("", " · 未收到图片可用 /maa ss"):
        return text
    # Preserve the bridge's actual receipt promise, including sessions without follow-ups.
    body = body.replace("\n等待 MAA 领取", "\n\n等待 MAA 领取", 1)
    body = body.replace("，结果明确时附截图。", "。\n结果明确时附截图。", 1)
    links = ["最新进度　" + _draft("result start", "/maa result start")]
    if hint:
        links.append("重新截图　" + _draft("ss", "/maa ss"))
    return body + "\n\n" + "\n".join(links)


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
_LEVEL_MARKUP = str.maketrans("<>[]`", "＜＞［］｀")
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _fits(text):
    return _units(text) <= _LIMIT


def _level_text(value, *, multiline=False):
    # Values come from the desktop. Don't let them create QQ tags, Markdown
    # links or Hermes media directives, even when interactions are disabled.
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.translate(_LEVEL_MARKUP)
    value = re.sub(r"(?i)(media):", r"\1：", value)
    value = re.sub(r"(?m)^([ \t]*)#", r"\1＃", value)
    return value if multiline else _UNSAFE_NAME.sub(" ", value)


def _level_nav(interactive):
    if not interactive:
        return "刷新 /maa level　主菜单 /maa"
    return _query("level", "刷新") + "　" + _query("", "主菜单")


def _level_draft(name, token, *, number=None):
    if not re.fullmatch(r"[A-Z0-9]{6}", token):
        raise ValueError("invalid level menu token")
    prefix = f"{number}. " if number else ""
    label = prefix + _level_text(name)
    if _UNSAFE_NAME.search(name):
        return label + "（名称含控制字符，仅供查看）"
    command = f"level {name} @{token}"
    # QQ limits both attributes after URL encoding. A shortened command or
    # a bare row number would no longer identify the intended stage.
    if len(quote("/maa " + command, safe="")) <= 100 and len(quote(label, safe="")) <= 100:
        return _draft(command, label)
    return prefix + "请手动发送 /maa level " + _level_text(name)


def _level_bodies(lines, budget, *, interactive):
    """Pack whole rows, splitting only rows that cannot fit on an empty page."""
    bodies, page = [], []
    used = 0
    for line in lines:
        length = _units(line)
        if page and used + 1 + length > budget:
            bodies.append("\n".join(page))
            page, used = [], 0
        if length > budget:
            # Tags fit on one page. Close and reopen emphasis when a long
            # literal stage name has to span several messages.
            bold = interactive and line.startswith("**") and line.endswith("**")
            if bold:
                line = line[2:-2]
            room = budget - (4 if bold else 0)
            start = length = 0
            for i, char in enumerate(line):
                width = 2 if ord(char) > 0xffff else 1
                if length + width > room:
                    bodies.append(_section(line[start:i], bold))
                    start, length = i, 0
                length += width
            line = _section(line[start:], bold)
            length = _units(line)
        used += length + bool(page)
        page.append(line)
    if page:
        bodies.append("\n".join(page))
    return bodies


def _current_level(selected, interactive):
    return _section("当前关卡", interactive) + "：" + _section(_level_text(selected), interactive)


def _level_tips(tips, interactive):
    """Keep the tip list readable with or without Markdown."""
    text = _level_text(tips, multiline=True).strip()
    text = re.sub(r"^今日关卡小提示[ \t]*(?:[:：]|(?=\n|$))", "", text)
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # MAA wraps chip inventory onto a separate line below its stage.
        if items and line.startswith(("(库存", "（库存")):
            items[-1] += " " + line
        else:
            items.append("• " + line)
    if not items:
        items.append("• 暂无提示")
    # Pack the heading with the first item so it cannot end a page on its own.
    items[0] = "\n" + _section("💡 今日关卡小提示", interactive) + "\n" + items[0]
    return items


def _level_reply_pages(title, lines, *, interactive, number_single):
    if interactive:
        title = _heading(title)
    footer = "\n\n" + _level_nav(interactive)
    if not number_single:
        reply = title + "\n" + "\n".join(lines) + footer
        if _fits(reply):
            return [reply]
    # Reserve exactly the page-number width needed, including 9 -> 10 pages.
    digits = 1
    while True:
        budget = _LIMIT - _units(f"{title} · /\n{footer}") - 2 * digits
        if budget < 264:  # A complete QQ tag plus the selected row's bold markers and check.
            raise ValueError("invalid level menu header")
        bodies = _level_bodies(lines, budget, interactive=interactive)
        total = len(bodies)
        if len(str(total)) <= digits:
            return [f"{title} · {i}/{total}\n{body}{footer}" for i, body in enumerate(bodies, 1)]
        digits = len(str(total))


def level_pages(alias, selected, choices, tips, token, *, interactive, notice="", readonly=""):
    """Render the entire menu. Only a full-name draft carries a snapshot token."""
    title = f"🎯 关卡指定 [{_level_text(alias)}]"
    lines = []
    if notice:
        lines.extend(_level_text(notice, multiline=True).split("\n"))
    lines.append(_current_level(selected, interactive))
    if readonly:
        lines.append("只读：" + _level_text(readonly))
    elif interactive:
        lines.append("点关卡名预填，核对后发送。")
    else:
        lines.append("发送 /maa level 关卡全名 切换关卡。")
    lines.append(_section(f"可选关卡（{len(choices)} 项）", interactive))
    for i, name in enumerate(choices, 1):
        row = (_level_draft(name, token, number=i) if interactive and not readonly
               else f"{i}. {_level_text(name)}")
        # Style the whole row outside the QQ tag. Keep both text and show unchanged.
        lines.append(_section(row + " ✅", interactive) if name == selected else row)
    lines.extend(_level_tips(tips, interactive))
    return _level_reply_pages(title, lines, interactive=interactive, number_single=True)


def level_suggestion(alias, name, token, *, interactive):
    title = f"🎯 确认关卡 [{_level_text(alias)}]"
    prompt = "本次未切换关卡。你想选择这个关卡吗？"
    choice = (_level_draft(name, token) if interactive
              else "请手动发送 /maa level " + _level_text(name))
    prefix = (_heading(title) if interactive else title) + "\n"
    footer = "\n\n" + _level_nav(interactive)
    reply = prefix + prompt + "\n" + choice + footer
    if not _fits(reply):
        return prefix + "本次未切换关卡。建议名称过长，请用 /maa level 查看完整列表。" + footer
    return reply


def level_success_pages(alias, selected, tips, *, interactive, unchanged=False):
    state = "关卡未变" if unchanged else "已切换关卡"
    title = f"✅ {state} [{_level_text(alias)}]"
    start = (_draft("linkstart", "一键长草") + "　点击预填，手动发送"
             if interactive else "发送 /maa start 或 /maa linkstart")
    lines = [_current_level(selected, interactive), "尚未启动任务。请核对设备和关卡。\n" + start]
    if not unchanged:
        lines.extend(_level_tips(tips, interactive))
    return _level_reply_pages(title, lines, interactive=interactive, number_single=False)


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
        elif ids:
            text = _launch_ack(text)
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
    return result if _fits(result) else data["text"]
