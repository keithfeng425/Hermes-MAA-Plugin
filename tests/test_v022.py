import asyncio
import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import maa_remote

async def fake_summary(ctx, identity, text):
    from types import SimpleNamespace
    sent=await ctx.apost_message(text)
    return (getattr(sent,"_target",None) or SimpleNamespace(platform=identity[0],
            chat_id=identity[2],adapter=object())) if sent.ok else None

IDENTITY=("qqbot","user-1","chat-1")
from bridge import DeviceRouter, NOT_FOUND
import test_bridge
from test_bridge import OWNER
from test_v020 import PNG

class CompletionCapture(unittest.TestCase):
    def setUp(self):
        self.flow=test_bridge.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)

    def test_one_fresh_image_after_confirmed_summary(self):
        async def exercise():
            flow=self.flow
            order=[]
            async def send(chat_id, file):
                order.append("image")
                self.assertEqual(chat_id,OWNER.chat_id)
                self.assertEqual(Path(file).read_bytes(),PNG)
                return SimpleNamespace(success=True)
            target=SimpleNamespace(platform="qqbot",chat_id=OWNER.chat_id,
                                   adapter=SimpleNamespace(send_image_file=send))
            async def post(text):
                self.assertIn("✅ MAA 任务已完成",text)
                self.assertNotIn("MEDIA:",text)
                self.assertEqual(flow.poll(),[])
                order.append("summary")
                return SimpleNamespace(ok=True,_target=target)
            with (patch.object(maa_remote,"_settings",return_value=flow.cfg),
                  patch.object(maa_remote,"_cache_dir",return_value=Path(flow.tmp.name)/"images")):
                await maa_remote._handle("start 基建，信用",source=OWNER,ctx=SimpleNamespace(apost_message=post))
                watcher,=maa_remote._watchers
                for task in flow.poll():
                    flow.report(task["id"])
                async def step(_seconds):
                    for task in flow.poll():
                        self.assertEqual(task["type"],"CaptureImageNow")
                        self.assertEqual(order,["summary"])
                        order.append("capture")
                        flow.report(task["id"],payload=base64.b64encode(PNG).decode())
                with patch.object(maa_remote,"_post_summary",fake_summary), patch.object(maa_remote,"asyncio",SimpleNamespace(
                        sleep=step,to_thread=asyncio.to_thread,wait_for=asyncio.wait_for)):
                    await watcher
                self.assertEqual(order,["summary","capture","image"])
                self.assertEqual(list(maa_remote._cache_dir().glob("*")),[])
        asyncio.run(exercise())

    def test_no_capture_after_rejected_summary_or_all_cancelled(self):
        flow=self.flow
        first=maa_remote._rpc(flow.cfg,"start all")["ids"][0]
        flow.poll()
        flow.report(first)
        ctx=SimpleNamespace(apost_message=AsyncMock(return_value=SimpleNamespace(ok=False)))
        with (patch.object(maa_remote.asyncio,"sleep",new=AsyncMock()),
              patch.object(maa_remote,"_post_summary",fake_summary),
              patch.object(maa_remote,"_capture_and_send",new=AsyncMock()) as capture):
            asyncio.run(maa_remote._notify(ctx,flow.cfg,[first],identity=IDENTITY,auto_capture=True))
            second=maa_remote._rpc(flow.cfg,"start all")["ids"][0]
            flow.cmd("clear")
            ctx.apost_message.return_value=SimpleNamespace(ok=True)
            asyncio.run(maa_remote._notify(ctx,flow.cfg,[second],identity=IDENTITY,auto_capture=True))
            capture.assert_not_awaited()

    def test_unexpected_qq_recipient_is_rejected_before_capture(self):
        adapter=SimpleNamespace(send_image_file=AsyncMock())
        handle=SimpleNamespace(ok=True,_target=SimpleNamespace(
            platform="qqbot",chat_id="another-chat",adapter=adapter))
        with patch.object(maa_remote,"_rpc") as rpc:
            self.assertFalse(asyncio.run(maa_remote._capture_and_send(self.flow.cfg,handle._target,"ignored",IDENTITY)))
            rpc.assert_not_called()
        adapter.send_image_file.assert_not_awaited()

    def test_capture_follows_original_device_after_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            admin="Bearer "+"C"*40
            a={"device":"primary","user":"A"*40}
            b={"device":"second","user":"B"*40}
            r=DeviceRouter(Path(tmp)/"conf.json",{"device":"primary","device_token":"A"*40,
                "control_token":"C"*40,"devices":{"second":{"device":"second","device_token":"B"*40}}})
            def cmd(args,**extras):
                return r.request("/control/command",admin,{"args":args,**extras})
            def poll(dev):
                return r.request("/maa/getTask",None,dev)["tasks"]
            first=cmd("start all")["ids"][0]
            self.assertEqual(cmd("ss",capture_after=first)["text"],NOT_FOUND)
            poll(a)
            r.request("/maa/reportStatus",None,{**a,"task":first,"status":"SUCCESS"})
            cmd("switch second")
            cap=cmd("ss",capture_after=first)["ids"][0]
            self.assertEqual(cmd("ss",capture_after=first)["ids"],[cap])
            self.assertEqual(poll(a),[{"id":cap,"type":"CaptureImageNow"}])
            self.assertEqual(poll(b),[])
