"""Run with a Hermes Python environment; no model or QQ credentials required."""
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def main():
    with tempfile.TemporaryDirectory(prefix="maa-hermes-smoke-") as tmp:
        root = Path(tmp)
        os.environ["HERMES_HOME"] = str(root / "home")
        os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
        from hermes_cli.plugin_command_dispatch import invoke_plugin_command
        from gateway.config import Platform
        from gateway.session import SessionSource
        from gateway.platform_registry import PlatformEntry, platform_registry
        from bridge import Bridge, make_server

        profile = Path(os.environ["HERMES_HOME"])
        installed = profile / "plugins" / "maa_remote"
        shutil.copytree(ROOT / "maa_remote", installed, ignore=shutil.ignore_patterns("__pycache__", "*.local.json"))
        (profile / "config.yaml").write_text("plugins:\n  enabled: [maa_remote]\n", encoding="utf-8")
        token = "d"*40
        bridge = Bridge(root / "state.sqlite", "sim-device", token, "c"*40)
        dev = {"user": token, "device": "sim-device"}
        with make_server("127.0.0.1", 0, bridge) as server:
            (installed / "settings.local.json").write_text(json.dumps({
                "bridge_url": f"http://127.0.0.1:{server.server_port}", "control_token": "c"*40,
                "owner": {"platform": "qqbot", "user_id": "sim-user", "chat_id": "sim-chat"},
            }), encoding="utf-8")
            discover_plugins()
            # Simulate the platform identity without loading or connecting a real QQ adapter.
            platform_registry.register(PlatformEntry("qqbot", "Simulated QQ", lambda _: None, lambda: True))
            handler = get_plugin_command_handler("maa")
            assert handler is not None, "Hermes did not register /maa"
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.03}, daemon=True)
            thread.start()
            try:
                source = SessionSource(platform=Platform("qqbot"), user_id="sim-user", chat_id="sim-chat")
                def cmd(args, identity=source):
                    return asyncio.run(invoke_plugin_command(handler, args, platform="qqbot", source=identity))
                assert "未授权" in cmd("linkstart", None)
                assert "尚未" in cmd("status")
                ack = cmd("start all")
                assert "会发回执" in ack and not re.search(r"[0-9a-f-]{36}",ack)
                task = bridge.request("/maa/getTask",None,dev)["tasks"][0]["id"]
                assert bridge.request("/maa/getTask",None,dev) == {"tasks":[{"id":task,"type":"LinkStart"}]}
                bridge.request("/maa/reportStatus",None,{**dev,"task":task,"status":"SUCCESS"})
                assert "已完成" in cmd("result start")
                assert task not in cmd("result "+task)
                assert task in cmd("result start --uuid")
                print("PASS: official Hermes plugin discovery and command dispatcher -> HTTP bridge -> simulated MAA result")
            finally:
                server.shutdown()
                thread.join()
if __name__ == "__main__":
    main()
