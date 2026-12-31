"""Exercise the installed QQ C2C adapter and /maa level, with all I/O mocked."""
import asyncio
from contextlib import nullcontext
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
PLUGINS = Path(os.environ["LOCALAPPDATA"]) / "hermes" / "plugins"
sys.path[:0] = [str(ROOT), str(PLUGINS)]


def tags(text, kind):
    for tag in re.findall(r"<qqbot-cmd-" + kind + r" [^>]+/>", text):
        attrs = ElementTree.fromstring(tag).attrib
        if kind == "input":
            assert attrs["reference"] == "false"
        yield unquote(attrs.get("show", "")), unquote(attrs["text"])


async def exercise():
    import maa_remote
    from maa_remote import level, level_windows
    from gateway import plugin_messages
    from gateway.config import PlatformConfig
    from gateway.platform_registry import PlatformEntry, platform_registry
    from gateway.platforms.base import BasePlatformAdapter
    from hermes_cli import plugin_messages as facade
    from qqbot import adapter as qq

    assert Path(qq.__file__).resolve() == (PLUGINS / "qqbot" / "adapter.py").resolve()
    assert Path(maa_remote.__file__).resolve().parent == ROOT / "maa_remote"
    platform_registry.register(PlatformEntry("qqbot", "Mock QQ", lambda _: None, lambda: True))
    chat = "simulated-qq-level"
    cfg = {"owner": dict(platform="qqbot", user_id=chat, chat_id=chat), "control_token": "C"*40}
    adapter = qq.QQAdapter(PlatformConfig(extra={
        "app_id": "fake", "client_secret": "fake", "markdown_support": True, "allow_from": [chat],
    }))
    adapter._ensure_connected = AsyncMock(return_value=True)
    adapter._api_request = AsyncMock(return_value={"id": "mock-out"})
    runner = SimpleNamespace(_delivery_adapter_for=lambda source: adapter)
    ctx = SimpleNamespace(plugin_id="maa_remote")
    instance = level_windows.Instance("mock/MAA.exe", 20, "1234", 42, False, "test-device")
    view = dict(profile="test", task=1, mode="single", readonly="", status="read", stage="1-7",
                index=2, selected="1-7", choices=["当前/上次", "1-7", "先/辅芯片组", "活动  A-3"],
                tips="今日关卡小提示:\nPR-C-1/2: 先&辅芯片\n(库存 7&13 / 12&9 / --&--)")
    writes = []

    def rpc(config, args, *, level):
        assert config == cfg and args == "level"  # Never submit LinkStart or any other task.
        assert level["op"] in {"target", "begin", "check", "end"}
        return {"level": dict(device=instance.device, alias="主设备", revision="r1", uncertain=False)}

    async def ui(target, expected=None, number=0):
        assert target == instance
        result = view.copy()
        if number:
            assert expected["choices"] == view["choices"]
            writes.append(number)
            result["status"] = "selected"
            view.update(index=number, stage=["", "1-7", "PR-C-2", "A-3"][number-1],
                        selected=view["choices"][number-1])
        return result

    async def send(command, *, bound=True, reject_second=False):
        msg_id = str(inbox.await_count + 1)
        await adapter._on_message("C2C_MESSAGE_CREATE", {
            "id": msg_id, "author": {"user_openid": chat}, "content": command,
            "timestamp": "2026-01-01T10:00:00Z",
        })
        event = inbox.await_args.args[0]
        assert event.message_id == msg_id == adapter._last_msg_id[chat]
        assert event.get_command() == "maa"
        args = event.get_command_args()
        assert args == command[4:].strip(), (args, command)
        api = adapter._api_request
        api.reset_mock()
        api.side_effect = ([{"id": "p1"}, RuntimeError("forbidden: simulated rejection"), {"id": "error"}]
                           if reject_second else None)
        with plugin_messages.bind_live_source(event.source) if bound else nullcontext():
            response = await maa_remote._handle(args, source=event.source, ctx=ctx)
        if response:
            # Standard command response path, including the error after partial delivery.
            assert api.await_count == (2 if reject_second else 0), response
            assert (await adapter.send(chat, response, reply_to=msg_id)).success
        else:
            assert bound and api.await_count and not reject_second
        pages = []
        for call in api.await_args_list:
            method, path, body = call.args
            assert (method, path) == ("POST", f"/v2/users/{chat}/messages")
            assert body["msg_id"] == msg_id  # No proactive messages, including later parts.
            assert body["msg_type"] == (2 if adapter._markdown_support else 0)
            text = body["markdown"]["content"] if body["msg_type"] == 2 else body["content"]
            assert len(text.encode("utf-16-le")) <= 7800
            pages.append(text)
        return pages

    with (patch.object(BasePlatformAdapter, "handle_message", new=AsyncMock()) as inbox,
          patch.object(facade, "_gateway_loop", return_value=(runner, asyncio.get_running_loop())),
          patch.object(plugin_messages, "post", new=AsyncMock()) as proactive,
          patch.object(maa_remote, "_deliver", new=AsyncMock(return_value=False)) as extra,
          patch.object(maa_remote, "_settings", return_value=cfg),
          patch.object(maa_remote, "_levels", level.LevelService()),
          patch.object(maa_remote, "_rpc", side_effect=rpc) as bridge,
          patch.object(level_windows, "locate", return_value=instance),
          patch.object(level_windows, "check_disk", return_value=True) as disk,
          patch.object(level_windows, "run", side_effect=ui),
          patch.object(level, "asyncio", to_thread=asyncio.to_thread, sleep=AsyncMock())):
        menu, = await send("/maa")
        bridge.assert_not_called()
        query = next(cmd for _, cmd in tags(menu, "enter") if cmd == "/maa level")
        page, = await send(query)
        section = "\n\n**💡 今日关卡小提示**\n• PR-C-1/2: 先&辅芯片 (库存 7&13 / 12&9 / --&--)"
        assert "**当前关卡**：**1-7**" in page and "**可选关卡（4 项）**" in page and section in page
        selected, = [line for line in page.splitlines() if "✅" in line]
        assert selected.startswith("**<qqbot-cmd-input ") and selected.endswith(" ✅**")
        assert dict(tags(selected, "input"))["2. 1-7"].startswith("/maa level 1-7 @")
        assert [cmd for _, cmd in tags(page, "enter")] == [query, "/maa"]
        draft = dict(tags(page, "input"))["3. 先/辅芯片组"]
        assert re.fullmatch(r"/maa level 先/辅芯片组 @[A-Z0-9]{6}", draft)
        assert not writes and not disk.called
        receipt, = await send(draft)
        assert writes == [3] and disk.call_count == 2 and "已切换关卡" in receipt
        assert "**当前关卡**：**先/辅芯片组**" in receipt
        assert "请核对设备和关卡。\n<qqbot-cmd-input " in receipt and "点击预填，手动发送\n\n" in receipt
        assert section in receipt and receipt.count("今日关卡小提示") == 1
        assert list(tags(receipt, "input")) == [("一键长草", "/maa linkstart")]
        assert "/maa linkstart" not in [cmd for _, cmd in tags(receipt, "enter")]
        manual, = await send("/maa level 活动  A-3")
        assert writes == [3, 4] and "活动  A-3" in manual
        suggested, = await send("/maa level 先/辅芯片")
        assert "未切换" in suggested and writes == [3, 4]
        assert dict(tags(suggested, "input"))["先/辅芯片组"].startswith("/maa level 先/辅芯片组 @")

        lines = [f"第{i}项库存 7&13 / 12&9" for i in range(320)]
        view["tips"] = "\n".join(lines)
        pages = await send(query)
        assert 2 <= len(pages) <= 4
        assert [s[2:] for p in pages for s in p.splitlines() if s.startswith("• 第")] == lines
        receipts = await send("/maa level 1-7")
        assert len(receipts) >= 2 and "已切换关卡" in receipts[0]
        assert [s[2:] for p in receipts for s in p.splitlines() if s.startswith("• 第")] == lines
        assert [cmd for p in receipts for _, cmd in tags(p, "input")] == ["/maa linkstart"]
        with patch.object(qq.logger, "error") as errors:
            first, rejected, error = await send(query, reject_second=True)
            errors.assert_called_once()
        assert "未完整发送" in error and "2/" in rejected.splitlines()[0]
        stale = dict(tags(first, "input"))["3. 先/辅芯片组"]
        view["tips"] = "今日关卡小提示\nCE: 龙门币"
        refresh, = await send(stale)
        assert level.REFRESH in refresh and writes == [3, 4, 2]
        adapter._markdown_support = False
        plain, = await send(query, bound=False)
        assert "3. 先/辅芯片组" in plain and "<qqbot" not in plain
        assert "活动  A-3" in plain and "/maa level" in plain
        assert "\n\n💡 今日关卡小提示\n• CE: 龙门币" in plain
        receipt, = await send("/maa level 先/辅芯片组", bound=False)
        assert "已切换关卡" in receipt and "\n\n💡 今日关卡小提示\n• CE: 龙门币" in receipt
        proactive.assert_not_awaited()
        extra.assert_not_awaited()
    print("PASS: QQ level C2C, full-name drafts, exact spaces, suggestions, paging, "
          "rejected page, stale menu and plain text (mock API, bridge and MAA)")


async def offline():
    with (patch.object(socket.socket, "connect", side_effect=AssertionError("network disabled")) as connect,
          patch.object(socket.socket, "connect_ex", side_effect=AssertionError("network disabled")) as connect_ex):
        await exercise()
        connect.assert_not_called()
        connect_ex.assert_not_called()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="maa-qq-level-") as tmp:
        os.environ["HERMES_HOME"] = tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        asyncio.run(offline())
