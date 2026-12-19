import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import maa_remote

async def fake_summary(ctx, identity, text):
    from types import SimpleNamespace
    sent=await ctx.apost_message(text)
    return (getattr(sent,"_target",None) or SimpleNamespace(platform=identity[0],
            chat_id=identity[2],adapter=object())) if sent.ok else None

IDENTITY=("qqbot","user-1","chat-1")
from test_bridge import OWNER
from test_v020 import PNG
import base64
import test_bridge

class Replies(unittest.TestCase):
    def setUp(self):
        self.flow=test_bridge.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
    def test_default_start_with_one_batched_receipt(self):
        async def exercise():
            flow=self.flow
            ctx=SimpleNamespace(apost_message=AsyncMock(return_value=SimpleNamespace(ok=True)))
            with patch.object(maa_remote,"_settings",return_value=flow.cfg):
                ack=await maa_remote._handle("start 基建，信用",source=OWNER,ctx=ctx)
                self.assertIn("会发回执",ack)
                self.assertIn("• 基建",ack)
                watcher,=maa_remote._watchers
                first,second=flow.poll()
                self.assertNotIn(first["id"],ack)
                self.assertNotIn(second["id"],ack)
                flow.report(first["id"])
                self.assertEqual(ctx.apost_message.await_count,0)
                flow.report(second["id"],"FAILED")
                # Shorten the first delay for the test without patching the global asyncio module.
                with patch.object(maa_remote,"_post_summary",fake_summary), patch.object(maa_remote,"asyncio",SimpleNamespace(
                    sleep=AsyncMock(),to_thread=asyncio.to_thread,wait_for=asyncio.wait_for)):
                    await watcher
            ctx.apost_message.assert_awaited_once()
            result=ctx.apost_message.await_args.args[0]
            self.assertIn("📋 MAA 任务结果",result)
            self.assertIn("基建：已完成",result)
            self.assertIn("信用：执行失败",result)
            self.assertNotIn(second["id"],result)
        asyncio.run(exercise())

    def test_uuid_and_compatibility(self):
        flow=self.flow
        data=maa_remote._rpc(flow.cfg,"start --uuid all --notify")
        tid=data["ids"][0]
        self.assertTrue(data["notify"])
        self.assertIn(tid,data["text"])
        flow.poll()
        flow.report(tid)
        ctx=SimpleNamespace(apost_message=AsyncMock(return_value=SimpleNamespace(ok=True)))
        with patch.object(maa_remote.asyncio,"sleep",new=AsyncMock()), patch.object(maa_remote,"_post_summary",fake_summary):
            asyncio.run(maa_remote._notify(ctx,flow.cfg,[tid],True,identity=IDENTITY))
        self.assertIn(tid,ctx.apost_message.await_args.args[0])

    def test_screenshot_result_without_task_id(self):
        flow=self.flow
        tid=maa_remote._rpc(flow.cfg,"ss")["ids"][0]
        flow.poll()
        flow.report(tid,payload=base64.b64encode(PNG).decode())
        flow.cmd("heartbeat")
        self.assertNotIn("image",maa_remote._rpc(flow.cfg,"result",True))
        screenshot=maa_remote._rpc(flow.cfg,"result ss",True)
        self.assertIn("image",screenshot)
        self.assertNotIn(tid,screenshot["text"])
        self.assertIn(tid,maa_remote._rpc(flow.cfg,"result ss --uuid")["text"])
