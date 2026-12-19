import asyncio
import base64
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
import maa_remote

async def fake_summary(ctx, identity, text):
    from types import SimpleNamespace
    sent=await ctx.apost_message(text)
    return (getattr(sent,"_target",None) or SimpleNamespace(platform=identity[0],
            chat_id=identity[2],adapter=object())) if sent.ok else None

IDENTITY=("qqbot","user-1","chat-1")
import test_bridge

PNG=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jH1sAAAAASUVORK5CYII=")

class Added(test_bridge.Flow):
    def test_batch_validates_aliases_and_order(self):
        self.assertIn("刷理智",self.cmd("start 刷理智，信用,领取奖励"))
        tasks=self.poll()
        self.assertEqual([v["type"] for v in tasks],["LinkStart-Combat","LinkStart-Mall","LinkStart-Mission"])
        self.assertIn("等待",self.cmd("linkstart"))
        self.assertIn("清除 0",self.cmd("clear"))
        for row in tasks: self.report(row["id"])
        self.assertIn("不要",self.cmd("start all,base"))
        self.assertIn("不要",self.cmd("start base,基建"))
        self.assertEqual(self.poll(),[])

    def test_clear_only_unoffered(self):
        self.cmd("start 刷理智,基建")
        self.assertIn("清除 2",self.cmd("clear"))
        self.assertEqual(self.poll(),[])
        self.assertIn("取消",self.cmd("result"))

    def test_image_never_in_default_response_and_result_returns_media(self):
        data=maa_remote._rpc(self.cfg, "ss")
        tid=data["ids"][0]
        self.assertEqual(self.poll(),[{"id":tid,"type":"CaptureImageNow"}])
        self.report(tid,payload=base64.b64encode(PNG).decode())
        self.assertNotIn("image",maa_remote._rpc(self.cfg,"result "+tid))
        with patch.object(maa_remote,"_cache_dir",return_value=Path(self.tmp.name)/"images"):
            result=self.cmd("result "+tid)
            suffix=result.split('MEDIA:"')[1].split('"')[0]
            self.assertEqual(Path(suffix).read_bytes(),PNG)
        self.now += 86401
        self.assertIn("过期",self.cmd("result "+tid))

    def test_malformed_image_explicit_failure(self):
        tid=maa_remote._rpc(self.cfg,"screenshot")["ids"][0]
        self.poll()
        self.report(tid,payload=base64.b64encode(b"not an image").decode())
        self.assertIn("截图无效",self.cmd("result "+tid))
        self.assertNotIn("MEDIA:",self.cmd("result "+tid))

    def test_notification_reports_once_without_image(self):
        tid=maa_remote._rpc(self.cfg,"linkstart")["ids"][0]
        self.poll()
        self.report(tid)
        ctx=SimpleNamespace(apost_message=AsyncMock(return_value=SimpleNamespace(ok=True)))
        with patch.object(maa_remote.asyncio,"sleep",new=AsyncMock()), patch.object(maa_remote,"_post_summary",fake_summary):
            asyncio.run(maa_remote._notify(ctx,self.cfg,[tid],identity=IDENTITY))
        self.assertEqual(ctx.apost_message.await_count,1)
        self.assertNotIn(tid,ctx.apost_message.await_args.args[0])
        self.assertIn("✅ MAA 任务已完成",ctx.apost_message.await_args.args[0])
