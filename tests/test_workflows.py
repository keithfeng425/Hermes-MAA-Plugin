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
from bridge import Bridge, DeviceRouter, Problem, RECHECK_DELAY, RECHECK_WINDOW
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

    def busy_stop(self, current):
        stop = self.cmd("stop")["ids"][0]
        self.poll()
        self.report(stop)
        first, = self.poll()
        self.report(first["id"], payload=current)
        return stop

    def test_busy_stop_auto_rechecks_once_across_restart(self):
        job = self.cmd("start 领取奖励")["ids"][0]
        self.poll()
        stop = self.busy_stop(job)
        self.assertIn("自动复查", self.cmd("result stop")["text"])
        self.assertIn("自动复查", self.cmd("status")["text"])
        self.assertNotIn("/maa stop 请求停止", self.cmd("status")["text"])
        self.assertFalse(self.cmd("result stop")["terminal"])
        self.assertEqual(self.cmd("stop")["waiting_id"], stop)
        self.now += RECHECK_DELAY - 0.1
        self.assertEqual([], self.poll())
        self.report(job)
        self.assertNotIn("ids", self.cmd("start base"))
        self.now += 0.1
        self.bridge = self.open()
        self.cmd("status")
        self.cmd("result stop")
        with self.bridge.tx() as db:
            self.assertEqual(1, db.execute("SELECT count(*) FROM tasks WHERE parent=?", (stop,)).fetchone()[0])
        check, = self.poll()
        self.assertEqual("HeartBeat", check["type"])
        self.assertEqual([check], self.poll())
        self.assertEqual(check["id"], self.cmd("heartbeat")["waiting_id"])
        self.report(check["id"], payload="")
        self.assertIn("确认空闲", self.cmd("result "+stop)["text"])
        self.assertEqual([], self.poll())
        self.assertIn("ids", self.cmd("start base"))
        self.assertEqual("STOP_OVERLAP", self.cmd("result "+job)["task"]["state"])

    def test_recheck_busy_invalid_failed_or_missing_stays_blocked(self):
        for outcome in ("busy","invalid","failed","missing","offline"):
            with self.subTest(outcome=outcome):
                current = str(uuid.uuid4())
                self.busy_stop(current)
                if outcome == "offline":
                    self.now += RECHECK_WINDOW
                else:
                    self.now += RECHECK_DELAY
                    second, = self.poll()
                    if outcome == "busy":
                        self.report(second["id"], payload=current)
                    elif outcome == "invalid":
                        self.report(second["id"], payload="invalid")
                    elif outcome == "failed":
                        self.report(second["id"], "FAILED")
                    else:
                        self.now += 60
                        self.report(second["id"], payload="")
                self.now += RECHECK_DELAY
                self.assertEqual([], self.poll())
                result = self.cmd("result stop")
                self.assertTrue(result["terminal"])
                self.assertEqual("UNKNOWN", result["task"]["state"])
                self.assertIn("/maa heartbeat", result["text"])
                self.assertNotIn("ids", self.cmd("linkstart"))
                self.beat("")
                self.assertIn("确认空闲", self.cmd("result stop")["text"])

    def test_bad_first_check_never_triggers_recheck(self):
        for payload in ({}, {"payload":"busy"}):
            stop = self.cmd("stop")["ids"][0]
            self.poll()
            self.report(stop)
            first, = self.poll()
            self.report(first["id"], **payload)
            self.now += RECHECK_DELAY
            self.assertEqual([], self.poll())
            self.assertTrue(self.cmd("result stop")["terminal"])
            self.assertNotIn("ids", self.cmd("linkstart"))
            self.beat("")

    def test_retry_never_masks_previous_stop_guard(self):
        for retry in ("unclaimed","failed","offered","success"):
            with self.subTest(retry=retry):
                job = self.cmd("start base")["ids"][0]
                self.poll()
                first = self.busy_stop(job)
                self.report(job)
                self.now += RECHECK_DELAY
                check, = self.poll()
                self.report(check["id"], payload=job)
                second = self.cmd("stop")["ids"][0]
                if retry != "unclaimed":
                    self.poll()
                if retry == "failed":
                    self.report(second, "FAILED")
                if retry == "success":
                    self.report(second)
                    check, = self.poll()
                    self.report(check["id"], payload=job)
                self.now += 61
                self.bridge = self.open()
                self.assertIn("尚未确认停止", self.cmd("status")["text"])
                self.assertNotIn("ids", self.cmd("linkstart"))
                self.beat("")
                self.assertIn("确认空闲", self.cmd("result "+first)["text"])
                if retry == "success":
                    self.assertIn("确认空闲", self.cmd("result "+second)["text"])
                self.assertIn("ids", self.cmd("linkstart"))
                self.cmd("clear")

    def test_expired_offered_stop_guard_survives_failed_retry_and_stale_beat(self):
        first = self.cmd("stop")["ids"][0]
        self.poll()
        self.now += 59
        stale = self.cmd("heartbeat")["ids"][0]
        self.poll()
        self.now += 1
        retry = self.cmd("stop")["ids"][0]
        self.poll()
        self.report(retry, "FAILED")
        self.report(stale, payload="")
        self.assertNotIn("ids", self.cmd("start base"))
        self.beat("")
        self.report(first)  # Late acknowledgement must not start a new check.
        self.assertEqual([], self.poll())
        self.assertIn("ids", self.cmd("start base"))

    def test_natural_finish_and_overlap_are_per_item_even_with_equal_timestamps(self):
        a,b,c,d = self.cmd("start base,mission,mall,wakeup")["ids"]
        self.poll()
        self.report(a)
        stop = self.cmd("stop")["ids"][0]
        self.report(b)  # Queued stop has not been offered yet.
        self.poll()
        self.report(c)  # Offered stop, before stop acknowledgement.
        self.report(stop)
        self.report(d, "FAILED")
        first, = self.poll()
        self.report(first["id"], payload="")
        self.bridge = self.open()
        batch = self.cmd("result batch "+b)
        self.assertEqual(["SUCCESS","SUCCESS","STOP_OVERLAP","FAILED"],
                         [r["state"] for r in batch["tasks"]])
        self.assertEqual("SUCCESS", batch["tasks"][2]["reported_state"])
        self.assertTrue(batch["terminal"])
        self.assertIn("成功 2/4", batch["text"])
        self.assertIn("成功 2/4", self.cmd("status")["text"])
        self.assertIn("自然完成", self.cmd("result "+c)["text"])
        self.assertNotIn("已完成", self.cmd("result "+c)["text"])
        self.assertNotIn("ids", self.bridge.capture_after(c))

    def test_late_success_after_idle_preserves_overlap_and_new_job(self):
        old = self.cmd("linkstart")["ids"][0]
        self.poll()
        self.busy_stop(old)
        self.beat("")  # Manual check takes over before the timer.
        self.assertEqual("UNKNOWN", self.cmd("result "+old)["task"]["state"])
        new = self.cmd("start base")["ids"][0]
        self.now += 901
        self.report(old)
        self.assertEqual("STOP_OVERLAP", self.cmd("result "+old)["task"]["state"])
        self.assertEqual("TIMEOUT", self.cmd("result "+new)["task"]["state"])
        self.assertEqual([], self.poll())

    def test_failed_or_unclaimed_stop_does_not_change_normal_success(self):
        for offered in (True, False):
            job = self.cmd("start base")["ids"][0]
            self.poll()
            stop = self.cmd("stop")["ids"][0]
            if offered:
                self.poll()
                self.report(stop,"FAILED")
            else:
                self.now += 60
            self.report(job)
            self.assertEqual("SUCCESS", self.cmd("result "+job)["task"]["state"])

    def test_one_late_stop_failure_cannot_erase_second_overlap(self):
        job = self.cmd("linkstart")["ids"][0]
        self.poll()
        first = self.cmd("stop")["ids"][0]
        self.poll()
        self.now += 60
        self.busy_stop(job)
        self.report(job)
        self.report(first, "FAILED")
        self.assertEqual("STOP_OVERLAP", self.cmd("result "+job)["task"]["state"])

    def test_upgrade_backfills_only_evidenced_overlap_once(self):
        # Construct a pre-upgrade database with no overlap table.
        with self.bridge.tx() as db:
            db.execute("DROP TABLE stop_overlaps")
            for job,reported in (("natural",4),("tie",5),("uncertain",6),("legacy",None)):
                db.execute("""INSERT INTO tasks(id,batch_id,type,created,offered,expires,reported,result)
                              VALUES(?,?,'LinkStart',1,2,901,?,'SUCCESS')""", (job,job,reported))
            db.execute("""INSERT INTO tasks(id,type,created,offered,expires,reported,result)
                          VALUES('stop','StopTask',3,5,63,6,'SUCCESS')""")
        self.bridge = self.open()
        self.bridge = self.open()
        with self.bridge.tx() as db:
            rows = db.execute("SELECT job_id FROM stop_overlaps").fetchall()
            self.assertEqual(["uncertain"], [row[0] for row in rows])
            self.assertEqual(5, db.execute("SELECT count(*) FROM tasks WHERE result='SUCCESS'").fetchone()[0])

    def test_replay_is_bound_to_original_device_after_switch(self):
        router = DeviceRouter(self.root/"cfg", dict(device="sim",device_token="D"*40,
            control_token="C"*40,devices={"备用":dict(device="other",device_token="E"*40)}))
        def cmd(args, **kw):
            return router.request("/control/command","Bearer "+"C"*40,dict(args=args, **kw))
        key = str(uuid.uuid4())
        ids = cmd("start mission", batch_id=key)["ids"]
        cmd("switch 备用")
        self.assertEqual(ids, cmd("start mission", batch_id=key)["ids"])
        self.assertIn("主设备", cmd("result batch "+key)["text"])
        self.assertEqual([], router.request("/maa/getTask",None,dict(device="other",user="E"*40))["tasks"])

    def test_client_batch_id_replay_after_completion_and_restart(self):
        key = str(uuid.uuid4())
        body = dict(args="start base,mission --uuid", batch_id=key)
        ids = self.bridge.command(body)["ids"]
        self.assertEqual(key, ids[0])
        self.poll()
        for tid in ids:
            self.report(tid)
        self.bridge = self.open()
        replay = self.bridge.command(dict(body, args="start 基建,领取奖励"))
        self.assertEqual(ids, replay["ids"])
        self.assertIn("成功 2/2", replay["text"])
        self.assertEqual([], self.poll())
        for changes, code in ((dict(args="linkstart"),409), (dict(batch_id=ids[1]),409),
                              (dict(batch_id="invalid"),400)):
            with self.assertRaises(Problem) as exc:
                self.bridge.command(dict(body, **changes))
            self.assertEqual(code, exc.exception.code)

    def test_stop_check_stays_on_original_device_after_switch(self):
        router = DeviceRouter(self.root/"cfg", dict(device="sim",device_token="D"*40,
            control_token="C"*40,devices={"备用":dict(device="other",device_token="E"*40)}))
        def cmd(args):
            return router.request("/control/command","Bearer "+"C"*40,dict(args=args))
        router.by_id["sim"].clock = lambda: self.now
        tid = cmd("stop")["ids"][0]
        router.request("/maa/getTask",None,self.device)
        cmd("switch 备用")
        router.request("/maa/reportStatus",None,dict(self.device,task=tid,status="SUCCESS"))
        self.assertEqual([], router.request("/maa/getTask",None,dict(device="other",user="E"*40))["tasks"])
        beat, = router.request("/maa/getTask",None,self.device)["tasks"]
        router.request("/maa/reportStatus",None,dict(self.device,task=beat["id"],status="SUCCESS",payload=str(uuid.uuid4())))
        self.now += RECHECK_DELAY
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

    async def test_overlap_receipt_mixed_batch_skips_capture(self):
        ids = self.flow.bridge.command({"args":"start base,mission"})["ids"]
        self.flow.poll()
        self.flow.report(ids[0])
        stop = self.flow.bridge.command({"args":"stop"})["ids"][0]
        self.flow.poll()
        self.flow.report(stop)
        await self.respond(payload=ids[1])
        self.flow.report(ids[1])
        with (patch.object(maa_remote.asyncio,"sleep",AsyncMock()),
              patch.object(maa_remote,"_capture_and_send",AsyncMock()) as capture):
            await maa_remote._notify(self.ctx,self.flow.cfg,ids,True,identity=IDENTITY,auto_capture=True)
        self.post.assert_awaited_once()
        text = self.post.await_args.args[2]
        self.assertIn("基建：已完成", text)
        self.assertNotIn("MAA 任务已完成", text)
        self.assertNotIn("领取奖励：已完成", text)
        self.assertIn("可能自然完成或提前停止", text)
        self.assertIn(ids[1], text)
        self.assertIn("/maa ss", text)
        capture.assert_not_awaited()

    async def test_stop_background_recheck_follows_busy_to_idle(self):
        current = str(uuid.uuid4())
        with patch.object(maa_remote,"_FAST_POLLS",0):
            ack = await self.cmd("stop --uuid")
        watcher, = maa_remote._watchers
        self.assertIn("result stop", ack)
        await self.respond()
        await self.respond(payload=current)
        self.assertIn("自动复查", await self.cmd("result stop"))
        self.assertIn("无需重复提交", await self.cmd("stop"))
        self.flow.now += RECHECK_DELAY
        self.assertEqual("HeartBeat", await self.respond(payload=""))
        await asyncio.wait_for(watcher, 5)
        self.post.assert_awaited_once()
        self.assertEqual(IDENTITY, self.post.await_args.args[1])
        self.assertIn("确认空闲", self.post.await_args.args[2])
        self.assertFalse(maa_remote._pending_replies)

    async def test_lost_launch_ack_recovers_only_original_batch_and_receipt(self):
        rpc = maa_remote._rpc
        writes = []
        def lose_ack(cfg, args, *pos, **kw):
            result = rpc(cfg,args,*pos,**kw)
            if args.startswith("start "):
                writes.append(result["ids"])
                self.flow.poll()
                for tid in result["ids"]:
                    self.flow.report(tid)
                rpc(cfg,"start mall")  # A newer batch before transport recovery.
                raise TimeoutError()
            return result
        with (patch.object(maa_remote, "_rpc", side_effect=lose_ack),
              patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_capture_and_send", AsyncMock(return_value=True)) as capture):
            ack = await self.cmd("start base,mission --uuid")
            watcher, = maa_remote._watchers
            await watcher
        ids, = writes
        self.assertIn("未重复提交", ack)
        self.assertIn("成功 2/2", ack)
        self.post.assert_awaited_once()
        receipt = self.post.await_args.args[2]
        for tid in ids:
            self.assertIn(tid, ack)
            self.assertIn(tid, receipt)
        self.assertNotIn("信用", receipt)
        self.assertEqual(ids[1], capture.await_args.args[2])
        self.assertEqual(["LinkStart-Mall"], [r["type"] for r in self.flow.poll()])

    async def test_concurrent_identical_launch_requests_share_one_batch(self):
        key = str(uuid.uuid4())
        results = await asyncio.gather(*(asyncio.to_thread(
            maa_remote._rpc,self.flow.cfg,"start base,mission",batch_id=key) for _ in range(4)))
        ids = results[0]["ids"]
        self.assertEqual(ids[0], key)
        self.assertTrue(all(r["ids"] == ids for r in results))
        self.assertEqual(ids, [r["id"] for r in self.flow.poll()])

    async def test_malformed_ack_and_transient_lookup_failure_recover_without_writes(self):
        rpc = maa_remote._rpc
        calls = []
        def fail_once(cfg, args, *pos, **kw):
            calls.append(args)
            if len(calls) == 1:
                rpc(cfg,args,*pos,**kw)
                return {}
            if len(calls) == 2:
                error = HTTPError("",503,"",{},None)
                error.close()  # Mirror _rpc, which closes the HTTP response before raising.
                raise error
            return rpc(cfg,args,*pos,**kw)
        with (patch.object(maa_remote,"_rpc",side_effect=fail_once),
              patch.object(maa_remote.asyncio,"sleep",AsyncMock())):
            ack = await maa_remote._handle("linkstart",source=OWNER)
        task, = self.flow.poll()
        self.assertIn("确认入队", ack)
        self.assertNotIn(task["id"], ack)
        self.assertEqual(["linkstart"]+["result batch "+task["id"]]*2, calls)
        self.assertFalse(maa_remote._watchers)

    async def test_unknown_launch_never_reposts_or_attaches_to_latest(self):
        rpc = maa_remote._rpc
        rpc(self.flow.cfg,"start mall")
        def lose_request(cfg, args, *pos, **kw):
            if args.startswith("result "):
                return rpc(cfg,args,*pos,**kw)
            raise TimeoutError()
        with (patch.object(maa_remote,"_rpc", side_effect=lose_request) as calls,
              patch.object(maa_remote.asyncio,"sleep", AsyncMock())):
            result = await self.cmd("linkstart --uuid")
        write, read1, read2 = calls.call_args_list
        key = write.kwargs["batch_id"]
        self.assertEqual("result batch "+key+" --uuid", read1.args[1])
        self.assertEqual(read1, read2)
        self.assertIn("勿直接重发", result)
        self.assertIn(key, result)
        self.assertFalse(maa_remote._watchers)

    async def test_real_sqlite_lock_returns_503_without_delayed_enqueue(self):
        with self.flow.bridge.tx():
            ack = await self.cmd("start mission")
            self.assertIn("503", ack)
        self.assertEqual([], self.flow.poll())
        self.assertFalse(maa_remote._watchers)
        retry = self.flow.bridge.command({"args":"start mission"})
        self.assertEqual(retry["ids"], [r["id"] for r in self.flow.poll()])

    async def test_timeout_receipt_does_not_trigger_capture(self):
        data = await asyncio.to_thread(self.flow.bridge.command, {"args":"start base"})
        await asyncio.to_thread(self.flow.poll)
        self.flow.now += 901
        with (patch.object(maa_remote.asyncio, "sleep", AsyncMock()),
              patch.object(maa_remote, "_capture_and_send", AsyncMock()) as capture):
            await maa_remote._notify(self.ctx, self.flow.cfg, data["ids"], identity=IDENTITY, auto_capture=True)
        self.assertIn("heartbeat", self.post.await_args.args[2])
        capture.assert_not_awaited()
