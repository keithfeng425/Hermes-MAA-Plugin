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
          patch.object(maa_remote, "_rpc", return_value={"text":"🖥️ MAA 状态"}) as rpc):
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
        adapter._markdown_support = False
        plain = await maa_remote._handle("", source=event.source)
        assert "<qqbot" not in plain and "/maa status" in plain
        assert (await adapter.send(chat, plain)).success
        body = adapter._api_request.await_args.args[2]
        assert body["msg_type"] == 0 and "/maa status" in body["content"]
    print("PASS: QQ C2C menu, simulated tap -> /maa status, Markdown receipt and plain fallback (mock API)")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="maa-qq-ui-") as tmp:
        os.environ["HERMES_HOME"] = tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        asyncio.run(exercise())
