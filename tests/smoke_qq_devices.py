"""Offline QQ transport check. Point LOCALAPPDATA at an isolated adapter copy to test a patch."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

PLUGINS = Path(os.environ["LOCALAPPDATA"]) / "hermes" / "plugins"
sys.path.insert(0, str(PLUGINS))


async def exercise():
    from gateway.config import PlatformConfig
    from gateway.platform_registry import PlatformEntry, platform_registry
    from qqbot import adapter as qq

    assert Path(qq.__file__).resolve() == (PLUGINS / "qqbot" / "adapter.py").resolve()
    platform_registry.register(PlatformEntry("qqbot", "Mock QQ", lambda _: None, lambda: True))
    adapter = qq.QQAdapter(PlatformConfig(extra={
        "app_id":"fake", "client_secret":"fake", "markdown_support":False,
    }))
    adapter._ensure_connected = AsyncMock(return_value=True)
    adapter._api_request = AsyncMock(return_value={"id":"mock-out"})
    cases = {}
    for name in ("_备用_", "__二号__", "_A_", "_", "甲_乙", "_" + "甲" * 22 + "_"):
        cases["list " + name] = "🖥️ 已配置设备：" + name + "（当前）"
        cases["status " + name] = "🖥️ MAA 状态 [" + name + "]\n详情"
    cases.update({
        "multiple":"🖥️ 已配置设备：_备用_、__二号__（当前）、_A_、_开头、末尾_",
        "switch":"🖥️ 当前设备：_A_",
        "rename":"✅ 已重命名设备：__二号__",
        "nested":"已找到原批次，未重复提交。\n📋 启动批次 [_A_] · 成功 1/1 · 待处理 0",
        "receipt":"✅ MAA 任务已完成 [_备用_]\n• 基建：已完成",
        "single":"⌛ 截图 [__二号__]\n图片已过期，请用 /maa ss 重新截图。",
        "waiting":"⏳ 心跳仍在等待处理 [_A_]。",
        "control":"🧹 已清除 0 项待领取任务 [_备用_]。",
        "marker":"🖥️ MAA 状态 [_A_]\n\ue000 \ue000\ue001",
    })
    checks = [(key, text, text) for key, text in cases.items()]
    checks.extend([
        ("ordinary", "## 说明\n_斜体_ **加粗**", "说明\n斜体 加粗"),
        ("unrelated", "✅ 其他 [_A_]", "✅ 其他 [A]"),
        ("link", "🖥️ MAA 状态 [_A_](https://example.invalid)", "🖥️ MAA 状态 A"),
        ("body", "🖥️ MAA 状态 [_A_]\n_提示_", "🖥️ MAA 状态 [_A_]\n提示"),
    ])
    failures = []
    for markdown in (False, True):
        adapter._markdown_support = markdown
        for name, text, expected in checks:
            adapter._api_request.reset_mock()
            result = await adapter.send("simulated-qq", text, reply_to="mock-in")
            assert result.success and adapter._api_request.await_count == 1
            payload = adapter._api_request.await_args.args[2]
            assert payload["msg_type"] == (2 if markdown else 0)
            wire = payload["markdown"]["content"] if markdown else payload["content"]
            ok = wire == (text if markdown else expected)
            label = ("Markdown " if markdown else "plain ") + name
            print("PASS" if ok else "FAIL", label)
            if not ok:
                failures.append(label)
    assert not failures, failures


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="maa-qq-devices-") as tmp:
        os.environ["HERMES_HOME"] = tmp
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        asyncio.run(exercise())
