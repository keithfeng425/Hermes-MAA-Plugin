"""Presentation regressions using temporary routing data and mocked QQ delivery."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError

import maa_remote
from bridge import DeviceRouter
from maa_remote import qq_ui
from test_bridge import OWNER
from test_qq_ui import drafts, taps
from test_v020 import IDENTITY


class Titles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = {"owner":vars(OWNER), "control_token":"B"*40}
        self.router = DeviceRouter(Path(tmp.name)/"bridge.local.json",
                                   dict(self.cfg, device="sim", device_token="A"*40))

    def rpc(self, cfg, args, image=False, **params):
        body = dict(args=args, want_image=image, **params)
        return self.router.request("/control/command", "Bearer " + cfg["control_token"], body)

    def send(self, args, interactive=True, ctx=None):
        with (patch.object(maa_remote, "_settings", return_value=self.cfg),
              patch.object(maa_remote, "_rpc", side_effect=self.rpc),
              patch.object(maa_remote, "_interactive", return_value=interactive),
              patch.object(maa_remote, "_FAST_POLLS", 0)):
            return asyncio.run(maa_remote._handle(args, source=OWNER, ctx=ctx))

    def check_title(self, text, title):
        self.assertEqual(text.splitlines()[0], "## " + title)
        self.assertEqual(sum(line.startswith("#") for line in text.splitlines()), 1)
        self.assertNotIn("/maa", title)
        self.assertNotIn("<qqbot", title)
        self.assertNotIn("UUID", title)
        return text.partition("\n")[2]

    def test_menus_and_help(self):
        for key, title in (("", "🎮 MAA 遥控"), ("results", "📋 结果查询"),
                           ("tasks", "🚀 选择任务"), ("help", "🎮 MAA 命令帮助")):
            with self.subTest(key=key):
                self.check_title(self.send(key), title)
                plain = self.send(key, False)
                self.assertFalse(plain.startswith("#"))
                self.assertNotIn("<qqbot", plain)
        self.assertEqual(self.send("help"), "## " + self.send("help", False))

    def test_custom_task_drafts_do_not_launch_if_sent_unedited(self):
        for page in ("", "tasks"):
            commands = [cmd for cmd in drafts(self.send(page)) if "填写任务" in cmd]
            self.assertEqual(len(commands), 1)
            self.assertNotIn("ids", self.rpc(self.cfg, commands[0].strip().removeprefix("/maa ")))
        self.assertEqual(self.router.request("/maa/getTask", "", {"device":"sim", "user":"A"*40})["tasks"], [])

    def test_desktop_batch_with_uuid_counts_and_nested_status(self):
        ack = self.send("start base,mall --uuid")
        self.check_title(ack, "✅ 已添加 2 项任务 [主设备]")
        self.assertIn("/maa result start", drafts(ack))
        self.assertNotIn("/maa ss", drafts(ack))
        self.assertNotIn("结束后会发回执", ack)
        raw = self.send("result start --uuid", False)
        self.assertTrue(raw.startswith("📋 启动批次 [主设备] · 成功 0/2 · 待处理 2\n"))
        self.assertNotIn("<qqbot", raw)
        ids = [t["id"] for t in self.rpc(self.cfg, "result start")["tasks"]]
        for query in ("result start", "result batch " + ids[1]):
            with self.subTest(query=query):
                reply = self.send(query + " --uuid")
                body = self.check_title(reply, "📋 启动批次 [主设备]")
                self.assertEqual(body.split("\n\n***\n")[0], raw.partition(" · ")[2])
                self.assertIn("/maa result batch " + ids[0] + " --uuid", drafts(reply))
                self.assertIn("/maa result " + ids[1], drafts(reply))
                self.assertIn("/maa status", taps(reply))
        status = self.send("status --uuid")
        self.assertIn("📋 启动批次", self.check_title(status, "🖥️ MAA 状态 [主设备]"))
        pending = self.send("linkstart")
        self.assertTrue(pending.startswith("## ⏳ "))
        self.assertIn("\n📋 启动批次", pending)
        one = self.send("result " + ids[0] + " --uuid")
        self.assertIn("\n" + ids[0] + "\n", self.check_title(one, "📥 基建 [主设备]"))
        self.assertIn("/maa result batch " + ids[0], drafts(one))

    def test_actions_waiting_and_results(self):
        for key, title in (("heartbeat", "💓 已提交心跳请求"), ("ss", "📸 已提交截图请求"),
                           ("stop", "🛑 已提交停止任务请求")):
            with self.subTest(key=key):
                self.check_title(self.send(key), title + " [主设备]")
                pending = self.send(key)
                self.assertIn("等待处理", self.check_title(pending, "请求处理中"))
                self.assertTrue(drafts(pending)[0].startswith("/maa result "))
                self.assertTrue(self.send("result " + key).startswith("## 📥 "))

    def test_usage_lookup_failures_and_device_responses(self):
        for args, title in (("unknown", "🎮 MAA 遥控"), ("status --bad", "🎮 MAA 遥控"),
                            ("result batch", "结果查询"), ("result start", "结果查询"),
                            ("start base,base", "启动请求"), ("clear", "清理待领取任务"),
                            ("list", "设备列表"), ("switch 主设备", "切换设备"),
                            ("switch 无", "切换设备"), ("rename 无 备用", "重命名设备"),
                            ("bind", "设备配置"), ("unbind", "设备配置")):
            with self.subTest(args=args):
                raw = self.send(args, False)
                body = self.check_title(self.send(args), title)
                expected = raw.partition("\n")[2] if raw.startswith("🎮 ") else raw
                self.assertEqual(body.split("\n\n***\n")[0], expected)
                self.assertNotIn("<qqbot", raw)
        self.check_title(self.send("rename 主设备 备用"), "重命名设备")

    def test_early_errors_have_no_actions(self):
        for cfg, title in ((FileNotFoundError(), "插件配置缺失"), (ValueError(), "插件配置错误"),
                           ({"operators":[]}, "插件配置错误"), ({"owner":vars(OWNER)}, "插件配置错误"),
                           (dict(self.cfg, owner=dict(vars(OWNER), user_id="other")), "访问受限")):
            with (self.subTest(title=title), patch.object(maa_remote, "_settings", side_effect=[cfg,cfg]),
                  patch.object(maa_remote, "_interactive", side_effect=[True, False]),
                  patch.object(maa_remote, "_rpc") as rpc):
                reply, plain = [asyncio.run(maa_remote._handle("tasks", source=OWNER)) for _ in range(2)]
                self.assertEqual(self.check_title(reply, title), plain)
                self.assertNotIn("<qqbot", reply)
                rpc.assert_not_called()

    def test_config_opt_out_includes_denials_and_errors(self):
        cfg = dict(self.cfg, qq_interactions=False)
        with patch.object(maa_remote, "_rpc", side_effect=TimeoutError):
            for settings in (cfg, dict(cfg, operators=[]), dict(cfg, owner=dict(vars(OWNER), chat_id="other"))):
                with patch.object(maa_remote, "_settings", return_value=settings):
                    reply = asyncio.run(maa_remote._handle("status", source=OWNER))
                self.assertNotIn("##", reply)
                self.assertNotIn("<qqbot", reply)

    def test_transport_and_render_errors_keep_full_explanation(self):
        http = [HTTPError("", code, "", {}, None) for code in (400, 403, 503, 500)]
        for error in http:
            error.close()
        cases = [(exc, "桥接请求失败") for exc in http]
        cases.extend([(TimeoutError(), "桥接未响应"), (ValueError(), "桥接结果异常"),
                      (maa_remote.ConfigError(), "插件配置错误")])
        for exc, title in cases:
            with (self.subTest(exc=exc), patch.object(self, "rpc", side_effect=exc)):
                body = self.check_title(self.send("status"), title)
                self.assertEqual(body, self.send("status", False))
        for exc, title in ((OSError(), "截图保存失败"), (ValueError(), "截图读取失败")):
            with patch.object(maa_remote, "_cache_image", side_effect=exc):
                data = {"image":{"task":"sim"}}
                reply = maa_remote._render(data, IDENTITY, interactive=True)
                self.assertEqual(self.check_title(reply, title), maa_remote._render(data, IDENTITY))

    def test_queued_launch_links_only_prefill_and_keep_exact_batch(self):
        ctx = SimpleNamespace(apost_message=AsyncMock())
        with patch.object(maa_remote, "_notify", new=AsyncMock()):
            reply = self.send("linkstart", ctx=ctx)
        body = self.check_title(reply, "✅ 已添加 1 项任务 [主设备]")
        summary, footer = body.split("\n\n***\n")
        self.assertIn("• 一键长草\n\n等待 MAA 领取，结束后会发回执。\n结果明确时附截图。", summary)
        progress, screenshot = summary.splitlines()[-2:]
        self.assertEqual(drafts(progress), ["/maa result start"])
        self.assertEqual(drafts(screenshot), ["/maa ss"])
        self.assertEqual(taps(summary), [])
        self.assertNotIn("/maa ", summary)
        self.assertEqual(summary.count('reference="false"'), 2)
        task, = self.router.request("/maa/getTask", "", {"device":"sim", "user":"A"*40})["tasks"]
        self.assertEqual(task["type"], "LinkStart")
        batch = "/maa result batch " + task["id"]
        self.assertEqual(drafts(footer), [batch, batch + " --uuid"])
        self.assertIn("/maa result ss", taps(footer))
        ctx.apost_message.assert_not_awaited()

    def test_plain_launch_ack_keeps_copyable_commands(self):
        with patch.object(maa_remote, "_notify", new=AsyncMock()):
            reply = self.send("start", False, ctx=SimpleNamespace(apost_message=AsyncMock()))
        self.assertIn("进度 /maa result start · 未收到图片可用 /maa ss", reply)
        self.assertNotIn("<qqbot", reply)

    def test_oversized_launch_links_fall_back_to_whole_original_text(self):
        tid = "12345678-1234-1234-1234-123456789abc"
        raw = ("✅ 已添加 1 项任务 [主设备]\n• " + "关" * 3800
               + "\n等待 MAA 领取，结束后会发回执，结果明确时附截图。\n进度 /maa result start · 未收到图片可用 /maa ss")
        reply = qq_ui.present({"text":raw, "ids":[tid]}, "linkstart", interactive=True)
        self.assertEqual(reply.removeprefix("## "), raw)
        self.assertLessEqual(len(reply.encode("utf-16-le")), 7800)

    def test_receipt_states_preserve_details(self):
        tid = "12345678-1234-1234-1234-123456789abc"
        for state in ("SUCCESS", "CANCELLED", "FAILED", "TIMEOUT", "STOP_OVERLAP", "UNKNOWN"):
            item = dict(id=tid, state=state, name="基建", device="主设备", detail="保留原说明")
            raw = maa_remote._receipt([tid], {tid:item}, True)
            reply = qq_ui.decorate({"text":raw, "tasks":[item]}, "result", True)
            self.check_title(reply, raw.splitlines()[0])
            self.assertEqual(reply.split("\n\n***\n")[0], "## " + raw)
            self.assertIn("/maa result " + tid, drafts(reply))

    def test_follow_up_timeout_and_image_failure(self):
        tid = "12345678-1234-1234-1234-123456789abc"
        image = {"text":"✅ 截图\n已收到", "task":{"state":"SUCCESS"}, "task_id":tid, "image":{"task":tid}}
        for result, title in ((None, "结果待确认"), (image, "截图送达待确认")):
            with (patch.object(maa_remote, "_wait_result", AsyncMock(return_value=result)),
                  patch.object(maa_remote, "_deliver", AsyncMock()) as sent,
                  patch.object(maa_remote, "_send_image", AsyncMock(return_value=False))):
                asyncio.run(maa_remote._follow_up(None, self.cfg, IDENTITY, tid, "ss", False, 1, interactive=True))
                reply = sent.await_args.args[2]
                self.check_title(reply, title)
                self.assertIn("/maa result " + tid, drafts(reply))

    def test_near_limit_preserves_shortcuts_over_styling(self):
        original = "🖥️ MAA 状态\n"
        result = qq_ui.decorate({"text":original}, "status")
        space = 3900 - len(result.encode("utf-16-le")) // 2
        padded = qq_ui.decorate({"text":original + "测" * (space + 1)}, "status")
        self.assertFalse(padded.startswith("## "))
        self.assertEqual(taps(padded), taps(result))
        self.assertLessEqual(len(padded.encode("utf-16-le")) // 2, 3900)

    def test_missing_command_cannot_submit_or_bypass_permissions(self):
        for rich in (True, False):
            with (patch.object(maa_remote, "_settings", return_value=self.cfg),
                  patch.object(maa_remote, "_interactive", return_value=rich),
                  patch.object(maa_remote, "_rpc") as rpc):
                for args in (None, 0, ["start", "base"]):
                    self.assertEqual(asyncio.run(maa_remote._handle(args, source=OWNER)),
                                     qq_ui.menu("help", rich))
                    self.assertEqual(asyncio.run(maa_remote._handle(args)), maa_remote._REVOKED)
                rpc.assert_not_called()

    def test_bridge_empty_and_invalid_text(self):
        for rich in (True, False):
            for value in ("", " \t ", "\n\n", None, 0):
                with (self.subTest(rich=rich, value=value),
                      patch.object(self, "rpc", return_value={"text":value})):
                    reply = self.send("status", rich)
                    self.assertIn("无法确认当前状态" if isinstance(value, str) else "无法读取", reply)
                    self.assertNotIn("None", reply)
                    self.assertEqual(reply.startswith("## "), rich)
                    self.assertEqual(bool(taps(reply)), rich and isinstance(value, str))
                    if not rich:
                        self.assertNotIn("<qqbot", reply)

    def test_normalize_before_heading_and_links(self):
        for rich in (True, False):
            for sep in ("\n", "\r\n", "\r"):
                raw = sep.join([" ", "🖥️ MAA 状态 [_备用_]", "", "\t", "", "详情", ""])
                with self.subTest(rich=rich, sep=sep), patch.object(self, "rpc", return_value={"text":raw}):
                    reply = self.send("status", rich)
                    self.assertEqual(reply.partition("\n\n***\n")[0],
                                     ("## " if rich else "") + "🖥️ MAA 状态 [_备用_]\n\n详情")
                    self.assertEqual("/maa status" in taps(reply), rich)

    def test_raw_budget_keeps_whole_lines_and_utf16_characters(self):
        title = "🖥️ MAA 状态 [__二号__]\n"
        for rich in (True, False):
            for size in (3899, 3900, 3901, 8000):
                space = size - len(title.encode("utf-16-le")) // 2
                raw = title + "🟢" * (space // 2) + "字" * (space % 2)
                with self.subTest(rich=rich, size=size), patch.object(self, "rpc", return_value={"text":raw}):
                    reply = self.send("status", rich)
                    self.assertLessEqual(len(reply.encode("utf-16-le")), 7800)
                    if size <= 3900:
                        self.assertEqual(reply, raw)
                    else:
                        self.assertTrue(reply.startswith(title + "⚠️ MAA 回复过长"))
                        self.assertNotIn("<qqbot", reply)
                        self.assertNotIn("🟢", reply)

    def test_blank_launch_ack_only_looks_up_original_batch(self):
        with (patch.object(self, "rpc", return_value={"text":"\r\n"}) as rpc,
              patch.object(maa_remote.asyncio, "sleep", AsyncMock())):
            reply = self.send("start base")
        launch, first, second = rpc.call_args_list
        query = "result batch " + launch.kwargs["batch_id"]
        self.assertEqual(first.args[1], query)
        self.assertEqual(first, second)
        self.assertEqual(drafts(reply), ["/maa " + query])
        self.assertIn("勿直接重发", reply)

    def test_malformed_follow_up_is_not_silently_dropped(self):
        tid = "12345678-1234-1234-1234-123456789abc"
        for rich in (True, False):
            with (patch.object(maa_remote, "_wait_result", AsyncMock(return_value={"text":None})),
                  patch.object(maa_remote, "_deliver", AsyncMock()) as sent):
                asyncio.run(maa_remote._follow_up(None, self.cfg, IDENTITY, tid, "heartbeat", False, 1,
                                                 interactive=rich))
                sent.assert_awaited_once()
                reply = sent.await_args.args[2]
                self.assertIn("暂时无法确认结果", reply)
                # _exact supplies both the query and its UUID display toggle.
                query = "/maa result " + tid
                self.assertEqual(drafts(reply), [query, query + " --uuid"] if rich else [])
