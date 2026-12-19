import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import maa_remote
import test_bridge
from test_bridge import OWNER

class Operators(unittest.TestCase):
    def setUp(self):
        self.flow=test_bridge.Flow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.b=SimpleNamespace(platform="qqbot",chat_id="chat-2",user_id="user-2",chat_type="dm")
        self.cfg={**self.flow.cfg,"operators":[self.flow.cfg["owner"],
                  {"platform":"qqbot","chat_id":self.b.chat_id,"user_id":self.b.user_id}]}

    def test_two_operators_each_use_exact_verified_dm(self):
        for source in (OWNER,self.b):
            self.assertIn("MAA 状态",self.flow.cmd("status",source,cfg=self.cfg))
        for source in (SimpleNamespace(**{**vars(self.b),"chat_type":"group"}),
                       SimpleNamespace(**{**vars(self.b),"chat_id":OWNER.chat_id}),
                       SimpleNamespace(**{**vars(self.b),"user_id":"third"})):
            self.assertIn("未授权",self.flow.cmd("start all",source,cfg=self.cfg))
        self.assertEqual(self.flow.poll(),[])
        self.assertIn("未授权",self.flow.cmd("status",self.b))
        self.assertIn("配置无效",self.flow.cmd("status",cfg={**self.cfg,"operators":[]}))

    def test_notifications_use_each_initiating_identity(self):
        async def test():
            seen=[]
            flow=self.flow
            async def post(_ctx, identity, text):
                seen.append(("summary",identity[2]))
                return SimpleNamespace(platform=identity[0],chat_id=identity[2],adapter=object())
            async def capture(_cfg,target,_parent,identity):
                self.assertEqual(target.chat_id,identity[2])
                seen.append(("image",target.chat_id))
                return True
            with (patch.object(maa_remote,"_settings",return_value=self.cfg),
                  patch.object(maa_remote,"_post_summary",post),
                  patch.object(maa_remote,"_capture_and_send",capture)):
                for account in (self.b,OWNER):
                    await maa_remote._handle("start base",source=account,
                        ctx=SimpleNamespace(apost_message=AsyncMock()))
                    watcher,=maa_remote._watchers
                    flow.report(flow.poll()[0]["id"])
                    with patch.object(maa_remote,"asyncio",SimpleNamespace(
                            sleep=AsyncMock(),to_thread=asyncio.to_thread,wait_for=asyncio.wait_for)):
                        await watcher
            self.assertEqual(seen,[("summary","chat-2"),("image","chat-2"),
                                   ("summary","chat-1"),("image","chat-1")])
        asyncio.run(test())
