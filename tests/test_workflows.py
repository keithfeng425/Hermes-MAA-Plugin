"""Task lifecycle and QQ feedback using an isolated, simulated MAA client."""
import asyncio
import base64
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError, URLError

import maa_remote
import test_bridge
from bridge import Bridge, DeviceRouter
from test_bridge import OWNER
from test_v020 import PNG, IDENTITY


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 1000
        self.bridge = self.open()
        self.device = {"device":"sim", "user":"D"*40}

    def open(self):
        return Bridge(self.root/"tasks.db", "sim", "D"*40, "C"*40, lambda: self.now)

    def cmd(self, args):
        return self.bridge.command({"args":args}, "主设备")

    def poll(self):
        return self.bridge.request("/maa/getTask", None, self.device)["tasks"]

    def report(self, tid, status="SUCCESS", **kwargs):
        self.bridge.request("/maa/reportStatus", None, dict(self.device, task=tid, status=status, **kwargs))

    def beat(self, current):
        tid = self.cmd("heartbeat")["ids"][0]
        self.poll()
        self.report(tid, payload=current)

    def test_status_separates_poll_heartbeat_and_batch(self):
        self.assertIn("尚未", self.cmd("status")["text"])
        self.poll()
        self.assertIn("未确认", self.cmd("status")["text"])
        self.beat("")
        self.assertIn("空闲", self.cmd("status")["text"])
        first, last = self.cmd("start 基建，信用")["ids"]
        self.assertNotIn("空闲", self.cmd("status")["text"])
        self.poll()
        self.report(last)
        self.beat(first)
        self.cmd("ss")
        self.bridge = self.open()
        for query in ("status", "result start", "start 公招"):
            text = self.cmd(query)["text"]
            self.assertIn("成功 1/2", text)
            self.assertIn("待处理 1", text)
            self.assertLess(text.index("基建 ·"), text.index("信用 ·"))
            self.assertNotIn(first, text)
        self.assertIn("正在运行：基建", self.cmd("status")["text"])
        self.assertIn(last, self.cmd("status --uuid")["text"])
        self.now += 16
        self.assertIn("轮询中断", self.cmd("status")["text"])
        self.assertNotIn("正在运行", self.cmd("status")["text"])
        self.now += 60
        self.poll()
        self.assertIn("未确认", self.cmd("status")["text"])

    def test_batch_survives_newer_start_and_selects_individual_items(self):
        first, second = self.cmd("start base,mall")["ids"]
        self.poll()
        self.report(second)
        self.assertFalse(self.cmd("result start")["terminal"])
        self.report(first, "FAILED")
        self.cmd("start all")
        self.assertIn("一键长草", self.cmd("result start")["text"])
        old = self.cmd("result batch "+second+" --uuid")
        self.assertTrue(old["terminal"])
        self.assertEqual([t["state"] for t in old["tasks"]], ["FAILED","SUCCESS"])
        self.assertIn(first, old["text"])
        self.assertNotIn("信用", self.cmd("result "+first)["text"])

    def test_legacy_upgrade_preserves_tasks_and_reports(self):
        path = self.root/"legacy.db"
        ids = [str(uuid.uuid4()) for _ in range(2)]
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY,type TEXT,created REAL,expires REAL,offered REAL,result TEXT,payload TEXT)")
            for tid, kind in zip(ids, ("LinkStart-Base","LinkStart-Mall")):
                db.execute("INSERT INTO tasks VALUES(?,?,1,901,5,'SUCCESS',NULL)", (tid, kind))
        db.close()
        for _ in range(2):
            old = Bridge(path, "sim", "D"*40, "C"*40)
            batch = old.command({"args":"result start"})
            self.assertEqual([t["id"] for t in batch["tasks"]], ids)
            self.assertIn("成功 2/2", batch["text"])

    def test_expired_offer_requires_new_valid_idle_heartbeat(self):
        self.cmd("start base")
        self.now += 901  # unoffered, safe to replace
        tid = self.cmd("start base")["ids"][0]
        self.poll()
        self.now += 899
        stale = self.cmd("heartbeat")["ids"][0]
        self.poll()
        self.now += 2
        self.report(stale, payload="")
        self.bridge = self.open()
        self.assertIn("超时", self.cmd("linkstart")["text"])
        self.assertIn("heartbeat", self.cmd("status")["text"])
        self.assertNotIn("当前没有顺序任务", self.cmd("status")["text"])
        self.beat(tid)
        self.assertNotIn("ids", self.cmd("start base"))
        for kwargs in ({}, {"payload":"invalid"}):
            check = self.cmd("heartbeat")["ids"][0]
            self.poll()
            self.report(check, **kwargs)
            self.assertIn("未收到有效", self.cmd("result heartbeat")["text"])
            self.assertNotIn("ids", self.cmd("linkstart"))
        self.beat("")
        self.assertIn("已确认空闲", self.cmd("result start")["text"])
        self.assertIn("ids", self.cmd("linkstart"))
        self.report(tid)
        self.assertIn("迟到回报", self.cmd("result "+tid)["text"])
        self.assertEqual(len(self.poll()), 1)

    def test_pre_expiry_heartbeat_does_not_absorb_new_check(self):
        start = self.cmd("start base")["ids"][0]
        self.poll()
        self.now += 898
        old = self.cmd("heartbeat")["ids"][0]
        self.poll()
        self.now += 3
        new = self.cmd("heartbeat")["ids"][0]
        self.assertNotEqual(new, old)
        self.poll()
        self.report(new, payload=start)
        self.report(old, payload="")
        self.assertNotIn("ids", self.cmd("linkstart"))
        self.assertIn("正在运行", self.cmd("result heartbeat")["text"])
        self.beat("")
        self.assertIn("ids", self.cmd("linkstart"))

    def test_late_result_releases_block_without_new_heartbeat(self):
        tid = self.cmd("linkstart")["ids"][0]
        self.poll()
        self.now += 901
        self.assertNotIn("ids", self.cmd("start base"))
        self.report(tid)
        self.assertIn("ids", self.cmd("start base"))

    def test_stop_requires_new_heartbeat_and_never_reoffers_retired_start(self):
        tid = self.cmd("start base")["ids"][0]
        old = self.cmd("heartbeat")["ids"][0]
        self.poll()
        stop = self.cmd("stop")["ids"][0]
        self.assertNotIn("ids", self.cmd("linkstart"))
        self.poll()
        self.report(stop)
        self.report(stop)
        self.report(old, payload="")
        self.assertFalse(self.cmd("result stop")["terminal"])
        self.assertEqual(stop, self.cmd("stop")["waiting_id"])
        self.assertNotIn("ids", self.cmd("linkstart"))
        check, = self.poll()
        self.assertEqual(check["type"], "HeartBeat")
        self.report(check["id"], payload=tid)
        self.assertIn("未确认停止", self.cmd("result stop")["text"])
        self.assertNotIn("ids", self.cmd("start base"))
        self.beat("")
        self.assertIn("确认空闲", self.cmd("result stop")["text"])
        self.assertEqual([], self.poll())
        self.assertIn("ids", self.cmd("start base"))

    def test_stop_no_reply_and_failed_confirmation(self):
        stop = self.cmd("stop")["ids"][0]
        self.poll()
        self.report(stop)
        self.poll()
        self.now += 61
        result = self.cmd("result stop")
        self.assertTrue(result["terminal"])
        self.assertIn("无法确认", result["text"])
        self.assertNotIn("ids", self.cmd("linkstart"))
        self.beat("")
        self.assertIn("ids", self.cmd("linkstart"))
        stop = self.cmd("stop")["ids"][0]
        self.poll()
        self.report(stop, "FAILED")
        self.assertIn("执行失败", self.cmd("result stop")["text"])
        self.assertEqual([], self.poll())

    def test_stop_check_stays_on_original_device_after_switch(self):
        router = DeviceRouter(self.root/"cfg", dict(device="sim",device_token="D"*40,
            control_token="C"*40,devices={"备用":dict(device="other",device_token="E"*40)}))
        def cmd(args):
            return router.request("/control/command","Bearer "+"C"*40,dict(args=args))
        tid = cmd("stop")["ids"][0]
        router.request("/maa/getTask",None,self.device)
        cmd("switch 备用")
        router.request("/maa/reportStatus",None,dict(self.device,task=tid,status="SUCCESS"))
        self.assertEqual([], router.request("/maa/getTask",None,dict(device="other",user="E"*40))["tasks"])
        beat, = router.request("/maa/getTask",None,self.device)["tasks"]
        router.request("/maa/reportStatus",None,dict(self.device,task=beat["id"],status="SUCCESS",payload=""))
        self.assertIn("确认空闲", cmd("result "+tid)["text"])


class ChatFeedback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.flow = test_bridge.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.ctx = SimpleNamespace(apost_message=AsyncMock())
        self.adapter = SimpleNamespace(send_image_file=AsyncMock(return_value=SimpleNamespace(success=True)))
        self.target = SimpleNamespace(platform="qqbot",chat_id=OWNER.chat_id,adapter=self.adapter)
        self.post = AsyncMock(return_value=self.target)
        for mock in (patch.object(maa_remote,"_settings",return_value=self.flow.cfg),
                     patch.object(maa_remote,"_post_summary",self.post),
                     patch.object(maa_remote,"_cache_dir",return_value=Path(self.flow.tmp.name)/"images")):
            mock.start()
            self.addCleanup(mock.stop)

    async def cmd(self, args):
        return await maa_remote._handle(args, source=OWNER, ctx=self.ctx)

    async def respond(self, **kwargs):
        def simulate_maa():
            row, = self.flow.poll()
            self.flow.report(row["id"], **kwargs)
            return row["type"]
        return await asyncio.to_thread(simulate_maa)

    async def test_fast_heartbeat_and_stop_wait_for_real_confirmations(self):
        seen = []
        async def respond(_delay):
            seen.append(await self.respond())
        with patch.object(maa_remote.asyncio,"sleep",respond):
            self.assertIn("空闲", await self.cmd("heartbeat"))
            self.assertIn("确认空闲", await self.cmd("stop"))
        self.assertEqual(seen, ["HeartBeat","StopTask","HeartBeat"])
        self.assertFalse(maa_remote._watchers)
        self.post.assert_not_awaited()

    async def test_delayed_checks_use_original_uuid_even_after_other_queries(self):
        for command in ("heartbeat", "stop"):
            with patch.object(maa_remote,"_FAST_POLLS",0):
                ack = await self.cmd(command)
            self.assertIn("result "+command, ack)
            watcher, = maa_remote._watchers
            await self.respond()
            if command == "stop":
                await self.respond()
            await asyncio.to_thread(self.flow.bridge.command, {"args":"ss"})
            await watcher
            self.assertEqual(self.post.await_args.args[1], IDENTITY)
            self.assertIn("空闲", self.post.await_args.args[2])
            await self.respond(status="FAILED")
        self.assertEqual(self.post.await_count, 2)

    async def test_repeat_while_waiting_has_one_follow_up(self):
        with patch.object(maa_remote,"_FAST_POLLS",0):
            await self.cmd("heartbeat")
            self.assertIn("无需重复提交", await self.cmd("heartbeat"))
        watcher, = maa_remote._watchers
        await self.respond()
        await watcher
        self.post.assert_awaited_once()
        self.assertFalse(maa_remote._pending_replies)

    async def test_slow_screenshot_delivery_and_failure_hint(self):
        for success in (True, False):
            self.adapter.send_image_file.return_value = SimpleNamespace(success=success)
            with patch.object(maa_remote,"_FAST_POLLS",0):
                self.assertIn("result ss", await self.cmd("ss"))
            watcher, = maa_remote._watchers
            await self.respond(payload=base64.b64encode(PNG).decode())
            await watcher
            self.assertEqual(self.adapter.send_image_file.await_args.args[0],OWNER.chat_id)
            self.assertEqual(list(maa_remote._cache_dir().glob("*")),[])
            if not success:
                self.assertIn("result ss", self.post.await_args.args[2])

    async def test_cache_and_connection_errors_have_specific_guidance(self):
        await asyncio.to_thread(self.flow.bridge.command, {"args":"ss"})
        await self.respond(payload=base64.b64encode(PNG).decode())
        with patch.object(maa_remote,"_cache_image",side_effect=OSError()):
            self.assertIn("磁盘",await self.cmd("result ss"))
        for error, hint in ((URLError("down"), "端口"), (HTTPError("",403,"",{},None),"认证"),
                            (HTTPError("",503,"",{},None),"状态库")):
            if isinstance(error, HTTPError):
                self.addCleanup(error.close)
            with patch.object(maa_remote,"_rpc",side_effect=error):
                self.assertIn(hint,await self.cmd("status"))

    async def test_manual_capture_rechecks_identity(self):
        revoked = dict(self.flow.cfg, owner=dict(self.flow.cfg["owner"],user_id="changed"))
        async def respond(_delay):
            await self.respond(payload=base64.b64encode(PNG).decode())
        with (patch.object(maa_remote.asyncio,"sleep",respond),
              patch.object(maa_remote,"_settings",side_effect=[self.flow.cfg,revoked])):
            self.assertIn("未授权", await self.cmd("ss"))
        self.assertFalse(maa_remote._cache_dir().exists())

    async def test_summary_keeps_original_batch_and_explains_capture_failure(self):
        old = await asyncio.to_thread(self.flow.bridge.command, {"args":"start base"})
        await self.respond()
        await asyncio.to_thread(self.flow.bridge.command, {"args":"start mall"})
        with (patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_capture_and_send", AsyncMock(return_value=False))):
            await maa_remote._notify(self.ctx, self.flow.cfg, old["ids"], identity=IDENTITY, auto_capture=True)
        summary, warning = self.post.await_args_list
        self.assertIn("基建：已完成", summary.args[2])
        self.assertNotIn("信用", summary.args[2])
        self.assertIn("result ss", warning.args[2])

    async def test_timeout_receipt_does_not_trigger_capture(self):
        data = await asyncio.to_thread(self.flow.bridge.command, {"args":"start base"})
        await asyncio.to_thread(self.flow.poll)
        self.flow.now += 901
        with (patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_capture_and_send", AsyncMock()) as capture):
            await maa_remote._notify(self.ctx, self.flow.cfg, data["ids"], identity=IDENTITY, auto_capture=True)
        self.assertIn("heartbeat", self.post.await_args.args[2])
        capture.assert_not_awaited()
