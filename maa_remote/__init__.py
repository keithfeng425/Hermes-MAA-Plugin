"""Hermes native /maa command. Does not register model-callable tools."""
import asyncio
import base64
import time
import uuid
import inspect
import json
import logging
import re
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, ProxyHandler, HTTPRedirectHandler, build_opener

from . import qq_ui
from .level import LevelService

_levels = LevelService()

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

class ConfigError(ValueError):
    pass

def _rpc(cfg, args, want_image=False, *, capture_after=None, batch_id=None, level=None):
    url = cfg.get("bridge_url", "http://127.0.0.1:2829")
    token = cfg["control_token"]
    if (not isinstance(url, str) or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/?", url)
        or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)):
        raise ConfigError("invalid local configuration")
    payload={"args":args,"want_image":want_image}
    if level is not None:
        payload["level"] = level
    if batch_id is not None:
        payload["batch_id"]=batch_id
    if capture_after is not None:
        payload["capture_after"]=capture_after
    request = Request(url.rstrip("/") + "/control/command",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    # Do not use system proxies or follow redirects with the controller credential.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        response = opener.open(request, timeout=5)
    except HTTPError as error:
        error.close()
        raise
    with response:
        limit = 12*1024*1024 if want_image else 16384
        data = response.read(limit+1)
        if len(data)>limit: raise ValueError("oversized bridge reply")
        reply = json.loads(data)
        if not isinstance(reply, dict):
            raise ValueError("invalid bridge reply")
        return reply

def _settings():
    return json.loads(Path(__file__).with_name("settings.local.json").read_text(encoding="utf-8-sig"))

def _operators(cfg):
    records=cfg["operators"] if "operators" in cfg else [cfg["owner"]]
    if not isinstance(records,list) or not 1<=len(records)<=8:
        raise ValueError("invalid MAA operator list")
    identities=set()
    users=set()
    chats=set()
    for entry in records:
        if not isinstance(entry,dict):
            raise ValueError("invalid MAA operator")
        keys=[entry.get(k) for k in ("platform","user_id","chat_id")]
        if any(not isinstance(k,str) or not k or k.strip()!=k for k in keys) or keys[0]!="qqbot":
            raise ValueError("invalid QQ DM identity")
        platform,user,chat=keys
        if user in users or chat in chats:
            raise ValueError("duplicate QQ DM identity")
        users.add(user)
        chats.add(chat)
        identities.add((platform,user,chat))
    return identities

def _from_source(source):
    if (source is None or getattr(source,"is_bot",False)
        or getattr(source,"chat_type",None) not in ("dm","private")):
        return None
    platform=getattr(source,"platform","")
    return (getattr(platform,"value",platform),
            str(getattr(source,"user_id","") or ""),str(getattr(source,"chat_id","") or ""))

def _matches_target(target, identity):
    return (target is not None and getattr(target,"platform",None)==identity[0]
            and getattr(target,"chat_id",None)==identity[2] and getattr(target,"live",None) is None
            and getattr(target,"adapter",None) is not None)

async def _post_summary(ctx, identity, message):
    # Use the installed Hermes session router, but check the destination before
    # sending any content. A stale or mismatched route is not a fallback.
    from gateway import plugin_messages
    from gateway.session_context import bound_session_key
    from hermes_cli.plugin_messages import _gateway_loop
    route=plugin_messages.bound_route()
    session_key=bound_session_key()
    runner,loop=_gateway_loop()
    if (not session_key or runner is None or loop is not asyncio.get_running_loop()
        or _from_source(route)!=identity):
        return None
    target,_=await asyncio.to_thread(plugin_messages.resolve,runner,session_key=session_key,
                                     route=route,plugin_home=ctx._manager.home_path,plugin_id=ctx.plugin_id)
    if not _matches_target(target,identity) or identity not in _operators(_settings()):
        return None
    result=await plugin_messages.post(target,message,plugin_id=ctx.plugin_id)
    return target if result.get("ok") else None

_watchers = set()
_pending_replies = set()
_FAST_POLLS = 6
_IMAGE_HINT = "图片未确认送达。用 /maa result ss 取最近截图，或 /maa ss 重新截图。"
_REVOKED = "此会话未授权使用 /maa。"
_log = logging.getLogger(__name__)
_TASK_ID = qq_ui.TASK_ID


def _interactive(cfg, source):
    """Fail back to plain commands if the gateway cannot confirm QQ Markdown."""
    if cfg.get("qq_interactions", True) is not True:
        return False
    try:
        from hermes_cli.plugin_messages import _gateway_loop
        runner, loop = _gateway_loop()
        if runner is None or loop is not asyncio.get_running_loop():
            return False
        adapter = runner._delivery_adapter_for(source)
        return getattr(adapter, "_markdown_support", False) is True
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, KeyError):
        return False

def _cache_dir():
    return Path(__file__).resolve().parents[2] / "image_cache"

def _cache_image(image):
    ext=image.get("ext")
    if ext not in ("png","jpg") or not _TASK_ID.fullmatch(image.get("task","")):
        raise ValueError("invalid bridge image")
    raw=base64.b64decode(image["data"],validate=True)
    if not 8<=len(raw)<=8*1024*1024:
        raise ValueError("invalid bridge image size")
    if ext=="png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("invalid PNG")
    if ext=="jpg" and not (raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")):
        raise ValueError("invalid JPEG")
    parent=_cache_dir()
    parent.mkdir(exist_ok=True,parents=True)
    now=time.time()
    files=[]
    for f in parent.glob("maa-capture-*"):
        if not re.fullmatch(r"maa-capture-[a-f0-9]{32}\.(png|jpg)",f.name): continue
        try:
            age=f.stat().st_mtime
            if now-age>86400:
                f.unlink()
            else: files.append((age,f))
        except OSError:
            continue
    for _,f in sorted(files,key=lambda t:t[0],reverse=True)[7:]:
        try: f.unlink()
        except OSError: pass
    out=parent/f"maa-capture-{uuid.uuid4().hex}.{ext}"
    with out.open("xb") as fp:
        fp.write(raw)
    return out

def _render(data, identity, *, interactive=False):
    image=data.get("image")
    if not image:
        return data["text"]
    try:
        out=_cache_image(image)
    except OSError:
        return qq_ui.notice("截图保存失败", "⚠️ 无法保存截图，请检查缓存目录权限和磁盘空间，再用 /maa result ss 获取。", interactive)
    except (ValueError, KeyError, TypeError):
        return qq_ui.notice("截图读取失败", "⚠️ 截图数据无效，请用 /maa ss 重新截图。", interactive)
    if identity not in _operators(_settings()):
        out.unlink(missing_ok=True)
        return qq_ui.notice("访问受限", _REVOKED, interactive)
    return data["text"] + f'\nMEDIA:"{out.as_posix()}"'

async def _send_image(target, image, identity):
    if not _matches_target(target, identity):
        return False
    send = getattr(target.adapter, "send_image_file", None)
    if not callable(send) or identity not in _operators(_settings()):
        return False
    out = await asyncio.to_thread(_cache_image, image)
    try:
        if identity not in _operators(_settings()):
            return False
        result = await asyncio.wait_for(send(identity[2], str(out)), timeout=45)
        return bool(getattr(result, "success", False))
    finally:
        try:
            await asyncio.to_thread(out.unlink, missing_ok=True)
        except OSError:
            _log.warning("MAA temporary image cleanup failed")


async def _wait_result(cfg, tid, image, show_uuid, deadline, *, fast=False):
    # Only retry reads. A timed-out POST may have queued the task already.
    query = "result " + tid + (" --uuid" if show_uuid else "")
    attempts = 0
    while time.monotonic() < deadline:
        if fast:
            if attempts >= _FAST_POLLS:
                break
            await asyncio.sleep(0.55)
        elif attempts:
            await asyncio.sleep(2)
        attempts += 1
        try:
            reply = await asyncio.to_thread(_rpc, cfg, query, image)
        except (TimeoutError, OSError, HTTPException):
            continue
        if reply.get("terminal"):
            if reply.get("image") and reply["image"].get("task") != tid:
                raise ValueError("image task mismatch")
            return reply
    return None


class _CapturePending(Exception):
    """A capture was queued but its native image delivery was not confirmed."""


async def _capture_and_send(cfg, target, parent, identity):
    if (not _matches_target(target, identity)
            or not callable(getattr(target.adapter, "send_image_file", None))
            or identity not in _operators(_settings())):
        return False
    queued = await asyncio.to_thread(_rpc, cfg, "ss", capture_after=parent)
    ids = queued.get("ids", [])
    if len(ids) != 1 or not _TASK_ID.fullmatch(ids[0]):
        return False
    try:
        reply = await _wait_result(cfg, ids[0], True, False, time.monotonic()+66)
        if reply and reply.get("image") and await _send_image(target, reply["image"], identity):
            return True
    except (OSError, HTTPException, ValueError, KeyError, RuntimeError, AttributeError, TypeError, asyncio.TimeoutError) as exc:
        raise _CapturePending(ids[0]) from exc
    raise _CapturePending(ids[0])


async def _deliver(ctx, identity, message):
    # Resolve the original DM again for each delivery. Never retry uncertain sends.
    try:
        target = await asyncio.wait_for(_post_summary(ctx, identity, message), timeout=12)
        if _matches_target(target, identity):
            return target
    except (OSError, ValueError, RuntimeError, AttributeError, ImportError, KeyError, TypeError, asyncio.TimeoutError):
        pass
    _log.warning("MAA receipt delivery could not be confirmed")
    return None


async def _follow_up(ctx, cfg, identity, tid, key, show_uuid, deadline, *, interactive=False):
    try:
        reply = await _wait_result(cfg, tid, key=="ss", show_uuid, deadline)
        if reply:
            text = qq_ui.present(reply, key, show_uuid, interactive=interactive)
    except (ValueError, KeyError, TypeError, AttributeError):
        reply = None
    if not reply:
        hint = qq_ui.notice("结果待确认", f"⚠️ 暂时无法确认结果，请用 /maa result {key} 查看。", interactive)
        await _deliver(ctx, identity, qq_ui.for_task(hint, tid, key) if interactive else hint)
        return
    target = await _deliver(ctx, identity, text)
    if target and reply.get("image"):
        try:
            if await _send_image(target, reply["image"], identity):
                return
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, asyncio.TimeoutError):
            pass
        hint = qq_ui.notice("截图送达待确认", _IMAGE_HINT, interactive)
        await _deliver(ctx, identity, qq_ui.for_task(hint, tid, "ss") if interactive else hint)


def _track(coro, reply_key=None):
    def finished(task):
        _watchers.discard(task)
        _pending_replies.discard(reply_key)
        if not task.cancelled() and task.exception() is not None:
            _log.warning("MAA background result lookup failed")
    watcher = asyncio.create_task(coro)
    _watchers.add(watcher)
    if reply_key is not None:
        _pending_replies.add(reply_key)
    watcher.add_done_callback(finished)

def _receipt(ids, done, show_uuid):
    states=[done[tid]["state"] for tid in ids]
    if "STOP_OVERLAP" in states:
        title="⚠️ MAA 任务结果 · 完成情况未确认"
    elif all(state=="SUCCESS" for state in states):
        title="✅ MAA 任务已完成"
    elif all(state=="CANCELLED" for state in states):
        title="🛑 MAA 任务已取消"
    elif all(state=="FAILED" for state in states):
        title="❌ MAA 任务执行失败"
    elif all(state=="TIMEOUT" for state in states):
        title="⌛ MAA 任务等待回报超时"
    else:
        title="📋 MAA 任务结果"
    device=done[ids[0]].get("device")
    if device:
        title+=f" [{device}]"
    lines=[]
    for tid in ids:
        item=done[tid]
        extra=f"（UUID：{tid}）" if show_uuid else ""
        lines.append(f"• {item['name']}：{item['detail']}{extra}")
    if "STOP_OVERLAP" in states:
        lines.append("请查看 MAA 本机记录或用 /maa ss 核对，空闲心跳只能确认当前状态。")
    if "TIMEOUT" in states or "UNKNOWN" in states:
        if all("未领取" in item["detail"] for item in done.values()):
            lines.append("用 /maa status 检查连接，恢复轮询后可重新提交未领取项。")
        else:
            lines.append("用 /maa result start 复查整批，重新启动前请用 /maa heartbeat 确认空闲。")
    elif "FAILED" in states:
        lines.append("请结合截图或 MAA 本机记录检查失败项。")
    return title+"\n"+"\n".join(lines)

async def _notify(ctx, cfg, ids, show_uuid=False, *, identity, auto_capture=False, interactive=False):
    # Preserve the originating authorized DM context. Read errors can be retried;
    # do not retry an uncertain send, which could duplicate the receipt.
    deadline=time.monotonic()+960
    done = {}
    # Fetch a consistent snapshot, even when a newer batch has already started.
    while time.monotonic() < deadline:
        await asyncio.sleep(5)
        try:
            data = await asyncio.to_thread(_rpc, cfg, "result batch " + ids[0])
            snapshot = {item["id"]:dict(item, device=data.get("device")) for item in data["tasks"]}
            if set(snapshot) != set(ids):
                continue
            done = snapshot
            if data["terminal"]:
                break
        except (OSError, HTTPException, ValueError, KeyError, RuntimeError, TypeError):
            continue
    for tid in ids:
        item = done.setdefault(tid, {"name":"任务"})
        if item.get("state") in (None, "QUEUED", "RUNNING"):
            item.update(state="UNKNOWN", detail="暂时无法查到最终回报")
    items = [dict(done[tid], id=tid) for tid in ids]
    text = qq_ui.present({"text":_receipt(ids, done, show_uuid), "tasks":items},
                         "result", show_uuid, interactive=interactive)
    target = await _deliver(ctx, identity, text)
    if not target:
        return
    states = [done[tid]["state"] for tid in ids]
    finished = [tid for tid in ids if done[tid]["state"] in ("SUCCESS","FAILED")]
    if auto_capture and finished and not {"TIMEOUT","UNKNOWN","STOP_OVERLAP"}.intersection(states):
        hint = qq_ui.notice("截图送达待确认", _IMAGE_HINT, interactive)
        try:
            if await _capture_and_send(cfg, target, finished[-1], identity):
                return
        except _CapturePending as exc:
            if interactive:
                hint = qq_ui.for_task(hint, exc.args[0], "ss")
        except (OSError, HTTPException, ValueError, KeyError, RuntimeError, AttributeError, TypeError, asyncio.TimeoutError):
            pass
        if callable(getattr(target.adapter, "send_image_file", None)):
            await _deliver(ctx, identity, hint)

async def _launch(cfg, args):
    batch_id = str(uuid.uuid4())
    try:
        reply = await asyncio.to_thread(_rpc, cfg, args, batch_id=batch_id)
        if not isinstance(reply.get("text"), str) or not reply["text"].strip():
            raise ValueError("missing launch response")
        return reply
    except (ConfigError, HTTPError):
        raise
    except (OSError, HTTPException, ValueError):
        # Never repeat a mutating POST on an ambiguous transport failure.
        # A different user's newer batch must not become this chat's receipt.
        pass
    show_uuid = "--uuid" in args.casefold().split()
    query = "result batch " + batch_id + (" --uuid" if show_uuid else "")
    for delay in (0.2, 0.8):
        await asyncio.sleep(delay)
        try:
            reply = await asyncio.to_thread(_rpc, cfg, query)
            ids = [item["id"] for item in reply.get("tasks", [])]
            if ids and ids[0] == batch_id:
                return {"text":"已按原批次确认入队，未重复提交。\n"+reply["text"],
                        "ids":ids, "notify":True, "show_uuid":show_uuid}
        except HTTPError as error:
            if error.code < 500:
                break
        except ConfigError:
            break
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            continue
    return {"text":f"⚠️ 未收到本机桥接响应，启动结果未确认。勿直接重发。请检查服务和端口，"
                   f"用 /maa result batch {batch_id} 复查，并核对 /maa status。",
            "unconfirmed_batch_id":batch_id}


async def _level_command(raw_args, cfg, identity, interactive, source, ctx):
    def authorized(key):
        try:
            current = _settings()
            return current == cfg and key in _operators(current)
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def adapter_for_dm():
        if ctx is None:
            return None
        try:
            from gateway import plugin_messages
            from hermes_cli.plugin_messages import _gateway_loop
            runner, loop = _gateway_loop()
            if (runner and loop is asyncio.get_running_loop()
                    and _from_source(plugin_messages.bound_route()) == identity):
                return runner._delivery_adapter_for(source)
        except (AttributeError, ImportError, LookupError, RuntimeError, TypeError, ValueError):
            pass
        return None

    # Pin the inbound QQ message now. A later command can change the adapter's
    # last-message cache while the UI helper is running.
    adapter = adapter_for_dm()
    ref = getattr(source, "message_id", None)
    if not ref and adapter is not None:
        ref = getattr(adapter, "_last_msg_id", {}).get(identity[2])

    async def send(page, index, count):
        if adapter is not None and ref and index < 4:
            if adapter_for_dm() is not adapter or not authorized(identity):
                return False
            try:
                sent = await asyncio.wait_for(adapter.send(identity[2], page, reply_to=ref), 15)
                return bool(getattr(sent, "success", False))
            except Exception:
                return False
        if count == 1:
            return None
        return bool(ctx and await _deliver(ctx, identity, page))

    parts = raw_args.strip().split(maxsplit=1)
    return await _levels.handle(parts, identity, cfg, interactive, _rpc, authorized, send,
                                argument=parts[1] if len(parts) == 2 else "")


async def _handle(raw_args, *, platform="", source=None, ctx=None):
    identity = _from_source(source)
    caller_platform = getattr(platform, "value", platform)
    cfg = {}

    def early_notice(title, body):
        # Before authorization, only style a diagnostic in a confirmed QQ DM.
        # Never attach command links to configuration or permission errors.
        qq_dm = identity is not None and identity[0] == "qqbot" and caller_platform in ("", None, "qqbot")
        return qq_ui.notice(title, body, qq_dm and isinstance(cfg, dict) and _interactive(cfg, source))

    try:
        cfg = _settings()
        if (identity not in _operators(cfg)
                or (caller_platform and caller_platform != identity[0])):
            return early_notice("访问受限", _REVOKED)
        if "control_token" not in cfg:
            raise ConfigError("missing control token")
    except FileNotFoundError:
        return early_notice("插件配置缺失", "⚠️ 找不到 settings.local.json，请检查当前 Hermes Profile 的插件目录。")
    except (OSError, TypeError, ValueError, KeyError):
        return early_notice("插件配置错误", "MAA 插件配置无效，请检查 settings.local.json 的格式和账号名单。")

    if not isinstance(raw_args, str):
        return qq_ui.menu("help", _interactive(cfg, source))
    bits = raw_args.split()
    action = bits[0].casefold() if bits else ""
    interactive = _interactive(cfg, source)
    if not bits or (len(bits) == 1 and action in ("help", "tasks", "results")):
        return qq_ui.menu(action, interactive)
    if action == "level":
        return await _level_command(raw_args, cfg, identity, interactive, source, ctx)
    if action == "start" and len(bits) == 1:
        raw_args = action = "linkstart"
    requested_uuid = "--uuid" in raw_args.casefold().split()

    def present(reply):
        reply["text"] = qq_ui.present(reply, action, requested_uuid, interactive=interactive)
        return reply["text"]

    can_post = callable(getattr(ctx, "apost_message", None))
    try:
        if action in ("start","linkstart"):
            data = await _launch(cfg, raw_args)
        else:
            data = await asyncio.to_thread(_rpc, cfg, raw_args, action=="result")
        ids = data.get("ids", [])
        show_uuid = data.get("show_uuid", False)
        if not all(_TASK_ID.fullmatch(tid) for tid in ids):
            raise ValueError("invalid bridge task")
        if action in ("ss","cap","screenshot","heartbeat","stop") and (ids or data.get("waiting_id")):
            tid = ids[0] if ids else data["waiting_id"]
            if not _TASK_ID.fullmatch(tid):
                raise ValueError("invalid bridge task")
            reply_key = (identity, tid)
            if reply_key in _pending_replies:
                data["text"] += "\n已在本私聊跟进，无需重复提交。"
                return present(data)
            key = "ss" if action in ("ss","cap","screenshot") else action
            start = time.monotonic()
            reply = await _wait_result(cfg, tid, key=="ss", show_uuid, start+4, fast=True)
            if identity not in _operators(_settings()):
                return qq_ui.notice("访问受限", _REVOKED, interactive)
            if reply:
                present(reply)
                return await asyncio.to_thread(_render, reply, identity, interactive=interactive)
            if can_post:
                # Allow 60 s each for stop, first beat and recheck, plus the
                # scheduling window (15 s) and a final polling margin.
                deadline = start + (205 if action=="stop" else 66)
                if reply_key not in _pending_replies:
                    _track(_follow_up(ctx, cfg, identity, tid, key, show_uuid, deadline,
                                      interactive=interactive), reply_key)
                data["text"] += "\n收到结果后将尝试在本私聊回复。"
            return present(data)
        if data.get("notify") and ids:
            if can_post:
                reply_key = (identity, ids[0])
                if reply_key not in _pending_replies:
                    _track(_notify(ctx, cfg, ids, show_uuid, identity=identity,
                                   auto_capture=action in ("start","linkstart"), interactive=interactive), reply_key)
                data["text"] += " · 未收到图片可用 /maa ss"
            else:
                data["text"] = data["text"].replace("，结束后会发回执，结果明确时附截图", "")
        present(data)
        if action == "result":
            return await asyncio.to_thread(_render, data, identity, interactive=interactive)
        return data["text"]
    except HTTPError as error:
        hints = {400:"请检查命令格式和长度（最多 160 字符）。",
                 403:"桥接认证失败，请在本机核对两端的 control_token。",
                 503:"桥接状态库暂不可用，请稍后用 /maa status 查询。"}
        message = f"⚠️ MAA 桥接 HTTP {error.code}。" + hints.get(error.code,"请检查桥接服务并用 /maa status 复查。")
        return qq_ui.notice("桥接请求失败", message, interactive)
    except ConfigError:
        return qq_ui.notice("插件配置错误", "MAA 插件配置无效，请检查 settings.local.json 的 bridge_url 和 control_token。", interactive)
    except (URLError, TimeoutError, OSError, HTTPException):
        return qq_ui.notice("桥接未响应", "⚠️ 未收到本机桥接响应。请检查服务和端口，用 /maa status 或 /maa result 确认后再重试。", interactive)
    except (TypeError, ValueError, KeyError, AttributeError):
        return qq_ui.notice("桥接结果异常", "⚠️ 无法读取桥接结果，请检查插件和桥接版本，用 /maa status 复查。", interactive)

def register(ctx):
    options = {}
    if "busy_policy" in inspect.signature(ctx.register_command).parameters:
        options["busy_policy"] = "dispatch"
    async def handler(raw_args, *, platform="", source=None):
        return await _handle(raw_args,platform=platform,source=source,ctx=ctx)
    ctx.register_command("maa", handler=handler, description="控制已授权的 MAA 桌面实例",
                         args_hint="help | level [完整关卡名] | status | results | result | tasks | start | linkstart | stop | clear | heartbeat | ss | list | switch | rename", **options)
