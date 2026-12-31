"""Offline QQ tag round trips against a temporary bridge and simulated MAA."""
import asyncio
import base64
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote
from xml.etree import ElementTree

import maa_remote
import test_bridge
from bridge import RECHECK_DELAY
from maa_remote import qq_ui
from test_bridge import OWNER
from test_v020 import IDENTITY, PNG


def actions(text, mode):
    tags = re.findall(r"<qqbot-cmd-" + mode + r" [^>]+/>", text)
    return [unquote(ElementTree.fromstring(tag).attrib["text"]) for tag in tags]


def drafts(text):
    return actions(text, "input")


def taps(text):
    return actions(text, "enter")


class Menus(unittest.TestCase):
    def test_mobile_main_menu_keeps_long_commands_on_separate_lines(self):
        lines = qq_ui.menu("", True).splitlines()
        self.assertIn("**日常查询**", lines)
        self.assertIn("**任务操作**", lines)
        self.assertNotIn("预填后手动发送", "\n".join(lines))
        self.assertNotIn("也可手输", lines[-1])
        self.assertEqual(taps(lines[-1]), ["/maa help"])
        self.assertEqual([taps(row) for row in lines if taps(row)], [
            ["/maa status", "/maa heartbeat"], ["/maa ss", "/maa result ss"], ["/maa level"],
            ["/maa result start"], ["/maa result"], ["/maa result heartbeat"],
            ["/maa result stop"], ["/maa results"], ["/maa tasks"], ["/maa help"],
        ])
        self.assertFalse(any(taps(row) and drafts(row) for row in lines))
        self.assertEqual([drafts(row) for row in lines if drafts(row)], [
            ["/maa linkstart", "/maa start 【填写任务】"], ["/maa stop", "/maa clear"],
        ])

    def test_tag_limits_encoding_and_control_safety(self):
        for key in ("", "tasks", "results"):
            page = qq_ui.menu(key, True)
            self.assertTrue(taps(page))
            self.assertTrue(drafts(page))
            self.assertLess(len(page), 4000)
            for raw in re.findall(r"<qqbot-cmd-[^>]+/>", page):
                tag = ElementTree.fromstring(raw)
                for field in ("text", "show"):
                    if field in tag.attrib:
                        self.assertLessEqual(len(tag.attrib[field]), 100)
                        self.assertNotRegex(tag.attrib[field], r"[^a-zA-Z0-9%._~-]")
                if tag.tag == "qqbot-cmd-input":
                    self.assertEqual(tag.attrib["reference"], "false")
            for command in taps(page):
                self.assertIn(command, ("/maa", "/maa help", "/maa tasks", "/maa results", "/maa status",
                                       "/maa ss", "/maa heartbeat", "/maa level", "/maa result", "/maa result ss",
                                       "/maa result start", "/maa result heartbeat", "/maa result stop"))
        menu = qq_ui.menu("", True)
        self.assertIn("/maa level", taps(menu))
        self.assertIn("选关", menu)
        custom = "/maa start 【填写任务】"
        self.assertEqual(set(drafts(menu)), {"/maa linkstart", custom, "/maa stop", "/maa clear"})
        self.assertEqual(drafts(qq_ui.menu("results", True)), ["/maa result ", "/maa result batch "])
        tasks = drafts(qq_ui.menu("tasks", True))
        self.assertIn(custom, tasks)
        self.assertNotIn("/maa start", [c.strip() for c in drafts(menu) + tasks])
        for name in qq_ui.TASKS:
            self.assertIn("/maa start " + name, tasks)
        self.assertIn("/maa start 基建,信用,领取奖励", tasks)

    def test_offline_menus_are_authorized_before_rendering(self):
        cfg = {"owner":vars(OWNER), "control_token":"B"*40}
        wrong = SimpleNamespace(**{**vars(OWNER), "chat_type":"group"})
        with (patch.object(maa_remote, "_settings", return_value=cfg),
              patch.object(maa_remote, "_interactive", return_value=True),
              patch.object(maa_remote, "_rpc") as rpc):
            for key in ("", "help", "tasks", "results"):
                self.assertIn("未授权", asyncio.run(maa_remote._handle(key, source=wrong)))
                text = asyncio.run(maa_remote._handle(key, source=OWNER))
                self.assertEqual(text, qq_ui.menu(key, True))
            rpc.assert_not_called()

    def test_plain_and_legacy_responses(self):
        for page in ("", "results", "tasks", "help"):
            self.assertIn("/maa ", qq_ui.menu(page, False))
            self.assertNotIn("<qqbot", qq_ui.menu(page, False))
        self.assertNotIn("<qqbot", qq_ui.menu("help", True))
        no_batch = qq_ui.decorate({"text":"旧版本"}, "status")
        self.assertIn("/maa result start", taps(no_batch))
        self.assertEqual(drafts(no_batch), [])
        self.assertEqual(qq_ui.decorate({"text":"旧回执", "ids":[]}, "start"), "旧回执")
        text = qq_ui.decorate({"text":"说明", "task_id":'bad" /><qqbot-cmd-enter', "running_task_id":"bad"}, "result")
        self.assertFalse(drafts(text))
        self.assertNotIn("bad", text)
        original = "🖥" * 1950
        self.assertEqual(qq_ui.decorate({"text":original}, "status"), original)

    def test_markdown_capability_and_config(self):
        adapter = SimpleNamespace(_markdown_support=True)
        runner = SimpleNamespace(_delivery_adapter_for=lambda source: adapter)
        async def check():
            facade = SimpleNamespace(_gateway_loop=lambda:(runner, asyncio.get_running_loop()))
            with patch.dict("sys.modules", {"hermes_cli.plugin_messages":facade}):
                self.assertTrue(maa_remote._interactive({}, OWNER))
                self.assertFalse(maa_remote._interactive({"qq_interactions":False}, OWNER))
                adapter._markdown_support = False
                self.assertFalse(maa_remote._interactive({}, OWNER))
                del adapter._markdown_support
                self.assertFalse(maa_remote._interactive({}, OWNER))
        asyncio.run(check())


class Conversations(unittest.TestCase):
    def setUp(self):
        self.flow = test_bridge.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        for mock in (patch.object(maa_remote, "_interactive", return_value=True),
                     patch.object(maa_remote, "_cache_dir", return_value=Path(self.flow.tmp.name)/"images")):
            mock.start()
            self.addCleanup(mock.stop)

    def send(self, command):
        self.assertTrue(command.startswith("/maa "))
        return self.flow.cmd(command[5:])

    def test_old_batch_and_single_links_never_resubmit(self):
        ack = self.send("/maa start 基建，信用")
        a, b = self.flow.poll()
        batch = "/maa result batch " + a["id"]
        self.assertIn(batch, drafts(ack))
        self.assertIn(batch, drafts(self.send("/maa status")))
        for row in (a, b):
            self.flow.report(row["id"])
        self.send("/maa start 领取奖励")
        new, = self.flow.poll()
        previous = self.send(batch)
        self.assertNotIn("领取奖励", previous)
        self.assertIn("领取奖励", self.send("/maa result start"))
        self.assertIn(batch + " --uuid", drafts(previous))
        for row in (a, b):
            lookup = "/maa result " + row["id"]
            self.assertIn(lookup, drafts(previous))
            detail = self.send(lookup)
            self.assertIn("/maa result batch " + row["id"], drafts(detail))
            self.assertIn(lookup + " --uuid", drafts(detail))
            expanded = self.send(lookup + " --uuid")
            self.assertIn("```text\n" + row["id"] + "\n```", expanded)
            self.assertIn(lookup, drafts(expanded))
        self.assertEqual([new], self.flow.poll())

    def test_status_reads_no_jobs_and_only_links_known_running_tasks(self):
        self.send("/maa status")
        self.assertEqual(self.flow.poll(), [])
        self.send("/maa start base")
        job, = self.flow.poll()
        self.send("/maa heartbeat")
        beat, _ = self.flow.poll()
        self.flow.report(beat["id"], payload=job["id"])
        lookup = "/maa result " + job["id"]
        self.assertIn(lookup, drafts(self.send("/maa status")))
        self.assertIn(lookup, drafts(self.send("/maa result heartbeat")))
        self.flow.now += 61
        self.assertNotIn(lookup, drafts(self.send("/maa status")))
        self.assertEqual(self.flow.poll(), [job])

    def test_screenshot_aliases_and_exact_retrieval(self):
        for alias in ("cap", "screenshot", "ss"):
            ack = self.send("/maa " + alias)
            shot, = self.flow.poll()
            lookup = "/maa result " + shot["id"]
            self.assertIn(lookup, drafts(ack))
            self.flow.report(shot["id"], payload=base64.b64encode(PNG).decode())
            result = self.send("/maa result " + alias)
            self.assertTrue(result.startswith("## ✅ 截图\n"))
            self.assertIn(lookup, drafts(result))
            self.assertEqual(result.count("MEDIA:"), 1)
            self.assertTrue(result.splitlines()[-1].startswith('MEDIA:"'))
            self.assertEqual([], self.flow.poll())
        self.flow.now += 86401
        expired = self.send(lookup)
        self.assertTrue(expired.startswith("## ⌛ 截图\n"))
        self.assertIn("过期", expired)
        self.assertNotIn("MEDIA:", expired)
        self.assertIn("/maa ss", taps(expired))

    def test_timeout_only_offers_queries_and_preserves_launch_block(self):
        self.send("/maa linkstart")
        task, = self.flow.poll()
        self.flow.now += 901
        result = self.send("/maa result start")
        self.assertIn("/maa heartbeat", taps(result))
        self.assertTrue(all(cmd.startswith("/maa result ") for cmd in drafts(result)))
        self.assertTrue(self.send("/maa start base").startswith("## 启动请求\n⚠️ 未启动"))
        self.assertIn("/maa result " + task["id"], drafts(result))

    def test_stop_and_heartbeat_receipts_only_query_original_id(self):
        ack = self.send("/maa stop")
        stop, = self.flow.poll()
        self.assertIn("/maa result " + stop["id"], drafts(ack))
        self.assertIn("/maa result stop", taps(self.send("/maa status")))
        self.flow.report(stop["id"])
        beat, = self.flow.poll()
        self.flow.report(beat["id"])
        for row, category in ((stop, "stop"), (beat, "heartbeat")):
            result = self.send("/maa result " + category)
            lookup = "/maa result " + row["id"]
            self.assertEqual(drafts(result), [lookup, lookup + " --uuid"])
            self.send(drafts(result)[1])
        self.assertEqual(self.flow.poll(), [])

    def test_summary_and_late_reply_have_exact_actions(self):
        ids = self.flow.bridge.command({"args":"start base,mall"})["ids"]
        for row in self.flow.poll():
            self.flow.report(row["id"], "FAILED")
        self.send("/maa heartbeat")
        beat, = self.flow.poll()
        self.flow.report(beat["id"])
        async def check():
            with (patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
                  patch.object(maa_remote, "_deliver", AsyncMock()) as sent):
                await maa_remote._notify(None, self.flow.cfg, ids, identity=IDENTITY, interactive=True)
                summary = sent.await_args.args[2]
                self.assertTrue(summary.startswith("## ❌ MAA 任务执行失败\n• "))
                self.assertIn("/maa result batch " + ids[0], drafts(summary))
                self.assertIn("/maa result " + ids[1], drafts(summary))
                self.assertIn("/maa ss", taps(summary))
                await maa_remote._follow_up(None, self.flow.cfg, IDENTITY, beat["id"], "heartbeat",
                                            False, maa_remote.time.monotonic()+5, interactive=True)
                self.assertIn("/maa result " + beat["id"], drafts(sent.await_args.args[2]))
                self.assertTrue(sent.await_args.args[2].startswith("## ✅ 心跳\n"))
                self.assertEqual(sent.await_count, 2)
        asyncio.run(check())

    def test_failed_task_prefill_is_never_a_tap_or_an_automatic_retry(self):
        self.send("/maa start base,mall")
        first, second = self.flow.poll()
        self.flow.report(first["id"], "FAILED")
        self.assertNotIn("/maa start 基建", drafts(self.send("/maa result start")))
        self.flow.report(second["id"])
        result = self.send("/maa result start")
        self.assertIn("/maa start 基建", drafts(result))
        self.assertFalse(any(cmd.startswith("/maa start") for cmd in taps(result)))
        self.assertEqual(self.flow.poll(), [])

    def test_automatic_image_failure_links_queued_capture_without_resending(self):
        cfg = self.flow.cfg
        ids = self.flow.bridge.command({"args":"start base"})["ids"]
        self.flow.poll()
        self.flow.report(ids[0])
        send = AsyncMock(return_value=SimpleNamespace(success=False))
        target = SimpleNamespace(platform="qqbot", chat_id=OWNER.chat_id,
                                 adapter=SimpleNamespace(send_image_file=send))
        shots = []

        async def respond(_delay):
            for row in self.flow.poll():
                self.assertEqual(row["type"], "CaptureImageNow")
                shots.append(row["id"])
                self.flow.report(row["id"], payload=base64.b64encode(PNG).decode())

        async def check():
            with (patch.object(maa_remote, "_settings", return_value=cfg),
                  patch.object(maa_remote.asyncio, "sleep", respond),
                  patch.object(maa_remote, "_post_summary", AsyncMock(return_value=target)) as sent):
                await maa_remote._notify(None, cfg, ids, identity=IDENTITY, interactive=True, auto_capture=True)
                self.assertEqual(sent.await_count, 2)
                self.assertEqual(len(shots), 1)
                self.assertTrue(sent.await_args.args[2].startswith("## 截图送达待确认\n" + maa_remote._IMAGE_HINT))
                self.assertIn("/maa result " + shots[0], drafts(sent.await_args.args[2]))
                send.assert_awaited_once()

        asyncio.run(check())
        self.assertEqual(self.flow.poll(), [])

    def test_busy_stop_recheck_and_overlap_keep_original_shortcuts(self):
        self.send("/maa start base,mall")
        first, second = self.flow.poll()
        ids = [first["id"], second["id"]]
        self.flow.report(ids[0])
        waiting = self.send("/maa linkstart")
        self.assertIn("/maa result batch " + ids[1], drafts(waiting))
        self.send("/maa stop")
        stop, = [row for row in self.flow.poll() if row["type"] == "StopTask"]
        self.flow.report(stop["id"])
        status = self.send("/maa status")
        self.assertIn("正在等待停止后的心跳", status)
        self.assertIn("/maa result stop", taps(status))
        beat, = self.flow.poll()
        self.flow.report(beat["id"], payload=ids[1])
        status = self.send("/maa status")
        self.assertIn("自动复查", status)
        self.assertIn("/maa result " + ids[1], drafts(status))
        self.flow.report(ids[1])
        self.flow.now += RECHECK_DELAY
        check, = self.flow.poll()
        self.assertEqual(check["type"], "HeartBeat")
        self.flow.report(check["id"])
        self.assertIn("确认空闲", self.send("/maa result " + stop["id"]))
        self.assertNotIn("/maa result " + ids[1], drafts(self.send("/maa status")))
        with (patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_deliver", AsyncMock()) as sent,
              patch.object(maa_remote, "_capture_and_send", AsyncMock()) as capture):
            asyncio.run(maa_remote._notify(None, self.flow.cfg, ids, identity=IDENTITY,
                                          interactive=True, auto_capture=True))
        capture.assert_not_awaited()
        sent.assert_awaited_once()
        for text in (sent.await_args.args[2], self.send("/maa result start")):
            self.assertTrue(text.startswith("## "))
            self.assertEqual(text.count("## "), 1)
            self.assertIn("可能自然完成或提前停止", text)
            self.assertIn("/maa result batch " + ids[0], drafts(text))
            self.assertIn("/maa result " + ids[1], drafts(text))
            self.assertTrue(all(cmd.startswith("/maa result ") for cmd in drafts(text)))
        self.assertEqual([], self.flow.poll())

    def test_lost_launch_ack_shortcuts_only_query_original_batch(self):
        rpc = maa_remote._rpc
        def lose_ack(cfg, args, *pos, **kw):
            reply = rpc(cfg, args, *pos, **kw)
            if args.startswith("start "):
                task, = self.flow.poll()
                self.flow.report(task["id"])
                rpc(cfg, "start mall")
                raise TimeoutError()
            return reply

        with (patch.object(maa_remote, "_rpc", side_effect=lose_ack) as calls,
              patch.object(maa_remote.asyncio, "sleep", AsyncMock())):
            ack = self.send("/maa start base --uuid")
        write, read = calls.call_args_list
        query = "result batch " + write.kwargs["batch_id"] + " --uuid"
        self.assertEqual(read.args[1], query)
        self.assertIn("/maa " + query, drafts(ack))
        self.assertIn("未重复提交", ack)
        self.assertTrue(ack.startswith("## 已按原批次确认入队，未重复提交。\n📋 启动批次"))
        self.assertNotIn("信用", self.send("/maa " + query))
        self.assertEqual(["LinkStart-Mall"], [row["type"] for row in self.flow.poll()])

    def test_unknown_launch_only_prefills_original_lookup(self):
        with (patch.object(maa_remote, "_rpc", side_effect=TimeoutError) as calls,
              patch.object(maa_remote.asyncio, "sleep", AsyncMock())):
            ack = self.send("/maa linkstart --uuid")
        write, read1, read2 = calls.call_args_list
        query = "result batch " + write.kwargs["batch_id"] + " --uuid"
        self.assertEqual(read1.args[1], query)
        self.assertEqual(read1, read2)
        self.assertIn("勿直接重发", ack)
        self.assertTrue(ack.startswith("## 启动结果未确认\n⚠️ "))
        self.assertEqual(drafts(ack), ["/maa " + query])
        self.assertIn("/maa status", taps(ack))
        self.assertNotIn("/maa result start", taps(ack))
        self.assertEqual([], self.flow.poll())

    def test_capture_ack_interrupted_does_not_queue_a_second_image(self):
        ids = self.flow.bridge.command({"args":"start base"})["ids"]
        self.flow.poll()
        self.flow.report(ids[0])
        target = SimpleNamespace(platform="qqbot", chat_id=OWNER.chat_id,
                                 adapter=SimpleNamespace(send_image_file=AsyncMock()))
        rpc = maa_remote._rpc
        def interrupt(cfg, args, *pos, **kw):
            reply = rpc(cfg, args, *pos, **kw)
            if "capture_after" in kw:
                raise maa_remote.HTTPException()
            return reply

        with (patch.object(maa_remote, "_settings", return_value=self.flow.cfg),
              patch.object(maa_remote, "_rpc", side_effect=interrupt) as calls,
              patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_deliver", AsyncMock(return_value=target)) as sent):
            asyncio.run(maa_remote._notify(None, self.flow.cfg, ids, identity=IDENTITY,
                                          interactive=True, auto_capture=True))
        self.assertEqual([call.args[1] for call in calls.call_args_list], ["result batch " + ids[0], "ss"])
        self.assertEqual(sent.await_count, 2)
        self.assertEqual(sent.await_args.args[2], "## 截图送达待确认\n" + maa_remote._IMAGE_HINT)
        target.adapter.send_image_file.assert_not_awaited()
        shot, = self.flow.poll()
        self.assertEqual(shot["type"], "CaptureImageNow")

    def test_all_eight_tasks_fit_in_one_receipt(self):
        self.send("/maa start " + ",".join(qq_ui.TASKS))
        tasks = self.flow.poll()
        text = self.send("/maa result start --uuid")
        self.assertEqual(len(tasks), 8)
        self.assertLess(len(text.encode("utf-16-le")) // 2, 4000)
        for task in tasks:
            self.assertIn("/maa result " + task["id"], drafts(text))
