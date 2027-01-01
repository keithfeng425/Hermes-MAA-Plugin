"""Private-chat menus and single-device command coordination. No game task submission."""
import asyncio
from dataclasses import dataclass
from http.client import HTTPException
import re
import secrets
import string
import time
import unicodedata
import uuid

from . import level_windows as windows, qq_ui
from .level_windows import LevelError, Unconfirmed


USAGE = "发送 /maa level 查看关卡，或发送 /maa level 先/辅芯片组 按完整名称选择。"
REFRESH = "菜单已失效或设备已变化，本次未切换。请按以下新列表选择。"
CHANGED = "关卡列表或配置已变化，本次未切换。请按以下新列表选择。"
UNKNOWN = "关卡切换结果未确认，未自动重试。请先用 /maa level 核对，确认后再启动。"
REVOKED = "授权或本机配置已变化，请核对后重试。"


@dataclass
class Menu:
    route: tuple
    instance: windows.Instance
    view: dict
    token: str


def _route(target):
    return target["device"], target["alias"], target["revision"]


def _signature(view):
    # Both inventory counts and the daily text may change independently of the menu.
    return (view["profile"], view["task"], view["mode"], view.get("selector"),
            view["readonly"], view["choices"])


def _parse(text):
    # Preserve the name as entered, including slash, dash, spaces and case.
    # Only a separate final menu marker belongs to the transport.
    if not text:
        return "", None
    if len(text) > 2048 or any(ord(ch) < 32 for ch in text):
        raise LevelError(USAGE)
    marker = re.search(r"(?:^|\s)@([A-Z0-9]{6})\Z", text)
    if marker:
        name = text[:marker.start()].rstrip()
        if not name:
            raise LevelError(USAGE)
        return name, marker[1]
    return text, None


def _suggest(name, choices):
    # Normalization is for ranking only. It must never authorize a selection.
    def normalized(label):
        return unicodedata.normalize("NFKC", label).casefold()
    query = normalized(name)
    def score(label):
        candidate = normalized(label)
        # Edit distance treats one incorrect character as one change. Prefer
        # equally long names on ties (e.g. 芯片組 is closer to 芯片组 than 芯片).
        row = list(range(len(query) + 1))
        for i, a in enumerate(candidate, 1):
            new = [i]
            for j, b in enumerate(query, 1):
                new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (a != b)))
            row = new
        return row[-1], abs(len(candidate) - len(query))
    return min(choices, key=score)


def _current_label(view):
    if not view.get("unavailable"):
        return view["selected"]
    # Only the stored stage code survives on collapsed rows. Never use this
    # translation to construct choices or authorize a selection.
    stage = view["stage"]
    daily = {"AP": "红票", "CE": "龙门币", "CA": "技能", "LS": "经验", "SK": "碳"}
    chip = re.fullmatch(r"PR-([ABCD])-([12])", stage)
    if chip:
        pair = {"A": "奶/盾", "B": "术/狙", "C": "先/辅", "D": "近/特"}[chip[1]]
        return pair + ("芯片" if chip[2] == "1" else "芯片组") + "（今日不可选）"
    return daily.get(stage, stage) + "（今日不可选）"


def _validate(view, statuses):
    if (not isinstance(view, dict) or view.get("status") not in statuses
            or not all(isinstance(view.get(k), str) for k in
                       ("profile", "mode", "selected", "tips", "stage", "readonly"))
            or not all(view[k].strip() for k in ("profile", "selected", "tips"))
            or type(view.get("task")) is not int or view["task"] < 0
            or type(view.get("index")) is not int
            or not isinstance(view.get("choices"), list) or not view["choices"]
            or not all(isinstance(label, str) and label.strip() for label in view["choices"])
            or not 0 <= view["index"] <= len(view["choices"])
            or (view["index"] and view["selected"] != view["choices"][view["index"]-1])
            or type(view.get("unavailable", False)) is not bool
            or (view["mode"] != "single" and not view["readonly"])
            or (view.get("unavailable") and (view["index"] != 0 or not view["stage"].strip()
                                            or view["selected"] != view["stage"]))
            or (not view["index"] and not (view.get("unavailable") or view["readonly"]))):
        raise LevelError("关卡、选项或提示读取不完整，请重新查询。")
    return view


async def _persisted(instance, view):
    for _ in range(2):
        await asyncio.sleep(.3)
        if not await asyncio.to_thread(windows.check_disk, instance, view):
            raise Unconfirmed(UNKNOWN)


class _RouteChanged(LevelError):
    pass


class LevelService:
    def __init__(self):
        self.menus = {}
        self.pending = set()

    async def handle(self, bits, identity, cfg, interactive, rpc, authorized, send, *, argument=None):
        """The gateway passes a pinned, authenticated DM and its local transport."""
        def notice(message):
            return qq_ui.notice("关卡指定", message, interactive)

        try:
            name, token = _parse(" ".join(bits[1:]) if argument is None else argument)
        except LevelError as error:
            return notice(str(error))
        if identity in self.pending:
            return notice("正在处理本私聊的选关操作，请等待结果。")
        self.pending.add(identity)

        def check_access():
            if not authorized(identity):
                raise LevelError(REVOKED)

        async def request(op, **fields):
            if op != "end":
                check_access()
            data = await asyncio.to_thread(rpc, cfg, "level", level={"op": op, **fields})
            if op in ("target", "check"):
                check_access()
            if data.get("level_error") == "changed":
                raise _RouteChanged("设备已变化，请重新查询。")
            if data.get("level_error"):
                raise LevelError(data["text"])
            target = data.get("level")
            if (not isinstance(target, dict) or type(target.get("uncertain")) is not bool
                    or not all(isinstance(v, str) and v for v in _route(target))):
                raise LevelError("当前桥接不支持选关，请配套升级 bridge.py 和插件。")
            return target

        try:
            self.menus = {key: menu for key, menu in self.menus.items() if authorized(key)}
            previous = self.menus.pop(identity, None)
            try:
                result = await self._operate(cfg, request, previous, name, token)
            except _RouteChanged:
                # Re-resolve once, always as a read. Never replay a write on a new target.
                result = await self._operate(cfg, request, None, "", None)
                result = (*result[:3], REFRESH, None)
            target, instance, view, message, success = result
            check_access()
            key = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))
            if success == "suggest":
                reply = qq_ui.level_suggestion(target["alias"], _suggest(name, view["choices"]),
                                                key, interactive=interactive)
                self.menus[identity] = Menu(_route(target), instance, view, key)
                return reply
            if success is not None:
                # Use the confirmed readback, including inventory changes since the menu.
                pages = qq_ui.level_success_pages(target["alias"], view["selected"], view["tips"],
                                                  interactive=interactive, unchanged=success == "unchanged")
                key = previous.token if previous else key
                if len(pages) == 1:
                    self.menus[identity] = Menu(_route(target), instance, view, key)
                    return pages[0]
            else:
                pages = qq_ui.level_pages(target["alias"], _current_label(view), view["choices"], view["tips"],
                                          key, interactive=interactive, notice=message, readonly=view["readonly"])
            if not pages:
                raise LevelError("无法生成完整关卡列表，请重新查询。")
            response = ""
            for index, page in enumerate(pages):
                check_access()
                if _route(await request("target")) != _route(target):
                    raise LevelError("设备已变化，本次菜单已失效，请重新查询。")
                accepted = await send(page, index, len(pages))
                if accepted is None and len(pages) == 1:
                    # Standard Hermes command response when no bound adapter is available.
                    response = page
                elif not accepted:
                    if success is not None:
                        raise LevelError("换关回执未完整发送，请用 /maa level 核对当前关卡和今日提示。")
                    raise LevelError("选关菜单未完整发送，原菜单已失效。请用 /maa level 重新查询。")
            check_access()
            self.menus[identity] = Menu(_route(target), instance, view, key)
            return response
        except Unconfirmed:
            return notice(UNKNOWN)
        except LevelError as error:
            return notice(str(error))
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            return notice("无法确认本机选关状态。请检查插件和桥接配置，用 /maa level 重新查询。")
        finally:
            self.pending.discard(identity)

    async def _operate(self, cfg, request, previous, name, token):
        target = await request("target")
        message = ""
        if name:
            if ((token and (not previous or token != previous.token))
                    or (previous and previous.route != _route(target))):
                message = REFRESH
            elif previous and previous.view["readonly"]:
                message = "上次菜单仅供查看，本次未切换。"
            if message:
                name = ""
        if target["uncertain"]:
            message = "上次操作结果待核对，本次仅查询。请确认当前关卡后再操作。"
            name = ""
        # A new, manually typed name first gets a read-only snapshot. A typo,
        # a duplicate or a read-only plan must not reserve a write on the bridge.
        write = bool(name and previous and previous.view["choices"].count(name) == 1)
        lease = dict(device=target["device"], revision=target["revision"], lease=str(uuid.uuid4()))
        started = time.monotonic()
        locked = await request("begin", write=write, **lease)
        outcome = "clean"
        success = None
        try:
            instance = await asyncio.to_thread(windows.locate, cfg, target["device"])
            if name and previous and instance != previous.instance:
                name, message = "", REFRESH
            await request("check", **lease)
            if time.monotonic() - started > 20:
                raise LevelError("获取 MAA 窗口超时，请重新查询。")
            if not name or not write:
                view = _validate(await windows.run(instance), ("read",))
                if locked["uncertain"]:
                    if view["mode"] != "single":
                        raise LevelError("上次换关结果未确认，请先恢复单关卡设置后重新查询。")
                    if not view["index"]:
                        # Reading the same saved code twice cannot independently
                        # confirm an interrupted write when the UI has no label.
                        view["readonly"] = "上次换关结果未确认，请在 MAA 选择可用关卡后重新查询。"
                    else:
                        await _persisted(instance, view)
                        outcome = "verified"
                if name and previous and _signature(view) != _signature(previous.view):
                    name, message = "", CHANGED
                if name and view["readonly"]:
                    name, message = "", "当前设置仅供查看，本次未切换。"
                if name and view["choices"].count(name) > 1:
                    name, message = "", "存在同名关卡，无法唯一确定目标，本次未切换。"
                if name and name not in view["choices"]:
                    name, success = "", "suggest"
            else:
                view = previous.view
            if name and write:
                if view["choices"].count(name) != 1 or time.monotonic() - started > 28:
                    raise LevelError("无法安全定位关卡，请重新查询。")
                number = view["choices"].index(name) + 1
                expected = view
                # Until the helper confirms no write, any cancellation is ambiguous.
                outcome = "unknown"
                try:
                    raw = await windows.run(instance, expected, number)
                except Unconfirmed:
                    raise
                except LevelError:
                    outcome = "clean"
                    raise
                view = _validate(raw, ("selected", "changed", "unchanged"))
                if view["status"] == "changed":
                    outcome, message = "clean", CHANGED
                else:
                    success = view["status"]
                    if _signature(view) != _signature(expected):
                        raise Unconfirmed(UNKNOWN)
                    if success == "selected":
                        await asyncio.sleep(.6)
                        after = _validate(await windows.run(instance), ("read",))
                        if (_signature(after) != _signature(view) or after["index"] != number
                                or after["stage"] == view["stage"]):
                            raise Unconfirmed(UNKNOWN)
                        view = after
                    if view["index"] != number or view["selected"] != name:
                        raise Unconfirmed(UNKNOWN)
                    await _persisted(instance, view)
                    outcome = "verified"
        except Exception as error:
            if outcome == "unknown":
                raise Unconfirmed(UNKNOWN) from error
            raise
        finally:
            try:
                await request("end", outcome=outcome, **lease)
            except Exception as error:
                if write and outcome != "clean":
                    raise Unconfirmed(UNKNOWN) from error
                raise
        if name and not write:
            # The fresh read just proved that this name is unique. Reacquire
            # for writing and recheck route, instance and full menu once.
            if previous or view["choices"].count(name) != 1:
                raise LevelError("无法唯一定位关卡，请重新查询。")
            snapshot = Menu(_route(target), instance, view, "")
            return await self._operate(cfg, request, snapshot, name, None)
        return target, instance, view, message, success
