"""Round-trip QQ Markdown tags through the installed adapter, entirely offline."""
import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(Path(os.environ["LOCALAPPDATA"]) / "hermes" / "plugins")]


async def exercise():
    import maa_remote
    from gateway.config import PlatformConfig
    from gateway.platform_registry import PlatformEntry, platform_registry
    from gateway.plugin_messages import PostTarget, post
    from hermes_cli import plugin_messages
    from qqbot.adapter import QQAdapter

    platform_registry.register(PlatformEntry("qqbot", "Mock QQ", lambda _: None, lambda: True))
    chat = "simulated-qq"
    cfg = {"owner":{"platform":"qqbot", "user_id":chat, "chat_id":chat}, "control_token":"C"*40}
    adapter = QQAdapter(PlatformConfig(extra={
        "app_id":"fake", "client_secret":"fake", "markdown_support":True, "allow_from":[chat],
    }))
    adapter._ensure_connected = AsyncMock(return_value=True)
    adapter._api_request = AsyncMock(return_value={"id":"mock-out"})
    adapter.handle_message = AsyncMock()
    runner = SimpleNamespace(_delivery_adapter_for=lambda source: adapter)
    target = PostTarget(platform="qqbot", chat_id=chat, adapter=adapter)

    async def receive(content, num):
        await adapter._on_message("C2C_MESSAGE_CREATE", {
            "id":str(num), "author":{"user_openid":chat}, "content":content,
            "timestamp":"2026-01-01T10:00:00Z",
        })
        assert adapter.handle_message.await_count == num
        event = adapter.handle_message.await_args.args[0]
        assert event.get_command() == "maa"
        return event

    with (patch.object(plugin_messages, "_gateway_loop", return_value=(runner, asyncio.get_running_loop())),
          patch.object(maa_remote, "_settings", return_value=cfg),
          patch.object(maa_remote, "_rpc", return_value={"text":"🖥️ MAA 状态\n🟢 连接正常"}) as rpc):
        event = await receive("/maa", 1)
        menu = await maa_remote._handle(event.get_command_args(), source=event.source)
        rpc.assert_not_called()
        assert (await adapter.send(chat, menu, reply_to=event.message_id)).success
        method, path, body = adapter._api_request.await_args.args
        assert (method, path) == ("POST", f"/v2/users/{chat}/messages")
        assert body["msg_type"] == 2 and body["msg_id"] == "1"
        assert body["markdown"]["content"] == menu
        # Simulate the client sending the decoded command, not an actual QQ click.
        commands = re.findall(r'<qqbot-cmd-enter text="([^"]+)"', menu)
        command = next(unquote(c) for c in commands if unquote(c) == "/maa status")
        incoming = await receive(command, 2)
        result = await maa_remote._handle(incoming.get_command_args(), source=incoming.source)
        rpc.assert_called_once_with(cfg, "status", False)
        assert "<qqbot-cmd-enter" in result
        assert (await post(target, result, plugin_id="maa_remote"))["ok"]
        body = adapter._api_request.await_args.args[2]
        assert body["markdown"]["content"] == result and "msg_id" not in body
        assert result.startswith("## 🖥️ MAA 状态\n🟢 连接正常")
        # Desktop QQ reference: /maa results already has a distinct first line.
        tid = "12345678-1234-1234-1234-123456789abc"
        raw = f"📋 启动批次 [主设备] · 成功 1/1 · 待处理 0\n✅ 基建 · 已完成（UUID：{tid}）"
        rpc.side_effect = lambda *args: {"text":raw, "tasks":[{"id":tid, "name":"基建", "state":"SUCCESS"}]}
        for num, cmd, first in ((3, "/maa results", "## 📋 结果查询"),
                                (4, "/maa result start --uuid", "## 📋 启动批次 [主设备]")):
            incoming = await receive(cmd, num)
            reply = await maa_remote._handle(incoming.get_command_args(), source=incoming.source)
            assert (await adapter.send(chat, reply, reply_to=incoming.message_id)).success
            body = adapter._api_request.await_args.args[2]
            assert body["msg_type"] == 2 and body["markdown"]["content"] == reply
            assert reply.splitlines()[0] == first and reply.count("## ") == 1
        assert reply.splitlines()[1] == "成功 1/1 · 待处理 0"
        assert f"（UUID：{tid}）" in reply and "<qqbot-cmd-input" in reply
        assert (await post(target, reply, plugin_id="maa_remote"))["ok"]
        assert adapter._api_request.await_args.args[2]["markdown"]["content"] == reply
        launch = await receive("/maa start", 5)
        ack = ("✅ 已添加 1 项任务 [主设备]\n• 一键长草\n"
               "等待 MAA 领取，结束后会发回执，结果明确时附截图。\n进度 /maa result start")
        with (patch.object(maa_remote, "_rpc", return_value={"text":ack, "ids":[tid], "notify":True}),
              patch.object(maa_remote, "_notify", new=AsyncMock())):
            reply = await maa_remote._handle(launch.get_command_args(), source=launch.source,
                                             ctx=SimpleNamespace(apost_message=AsyncMock()))
        assert (await adapter.send(chat, reply, reply_to=launch.message_id)).success
        body = adapter._api_request.await_args.args[2]
        assert body["msg_id"] == "5" and body["markdown"]["content"] == reply
        summary = reply.partition("\n\n***\n")[0]
        links = re.findall(r'<qqbot-cmd-input text="([^"]+)" show="([^"]+)" reference="false" />', summary)
        assert [(unquote(cmd), unquote(label)) for cmd, label in links] == [
            ("/maa result start", "/maa result start"), ("/maa ss", "/maa ss")]
        assert "<qqbot-cmd-enter" not in summary
        adapter._markdown_support = False
        assert await maa_remote._handle("result start --uuid", source=event.source) == raw
        plain = await maa_remote._handle("", source=event.source)
        assert "<qqbot" not in plain and "/maa status" in plain
        assert (await adapter.send(chat, plain)).success
        body = adapter._api_request.await_args.args[2]
        assert body["msg_type"] == 0 and "/maa status" in body["content"]
    print("PASS: QQ C2C menu, simulated tap, results and batch headings, Markdown post and plain fallback (mock API)")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="maa-qq-ui-") as tmp:
        os.environ["HERMES_HOME"] = tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        asyncio.run(exercise())
