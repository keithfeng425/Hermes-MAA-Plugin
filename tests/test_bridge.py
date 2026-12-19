import asyncio
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen, Request

import maa_remote
from bridge import Bridge, make_server

OWNER = SimpleNamespace(user_id="user-1", chat_id="chat-1", chat_type="dm", platform="qqbot")

class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "state.sqlite"
        self.now = 100
        self.bridge = Bridge(self.file, "sample-device", "A"*40, "B"*40, lambda: self.now)
        self.srv = make_server("127.0.0.1", 0, self.bridge)
        self.worker = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval":0.02}, daemon=True)
        self.worker.start()
        self.addCleanup(self.close_server)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        self.cfg = {"bridge_url": self.url, "control_token": "B"*40,
                    "owner":{"platform":"qqbot","user_id":"user-1","chat_id":"chat-1"}}
        self.device = {"device":"sample-device", "user":"A"*40}
        ctx = SimpleNamespace(register_command=self.register_command)
        maa_remote.register(ctx)

    def close_server(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.worker.join()

    def register_command(self, name, handler, **metadata):
        self.assertEqual(name, "maa")
        self.handler = handler

    def http(self, path, body, auth=None, mime="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = Request(self.url+path,data=data,headers={"Content-Type":mime})
        if auth:
            req.add_header("Authorization", auth)
        with urlopen(req, timeout=3) as res:
            return json.load(res)

    def cmd(self, text, source=OWNER, platform="qqbot", cfg=None):
        # This synchronous harness polls the simulated client only after cmd returns.
        with (patch.object(maa_remote, "_settings", return_value=self.cfg if cfg is None else cfg),
              patch.object(maa_remote, "_FAST_POLLS", 0)):
            return asyncio.run(self.handler(text, source=source, platform=platform))

    def poll(self):
        return self.http("/maa/getTask",self.device)["tasks"]

    def report(self, task, status="SUCCESS", payload=""):
        return self.http("/maa/reportStatus",{**self.device,"task":task,"status":status,"payload":payload})

    def code(self, expected, func, *args):
        with self.assertRaises(HTTPError) as error:
            func(*args)
        self.assertEqual(error.exception.code, expected)
        error.exception.close()

    def test_command_http_poll_and_result(self):
        self.assertIn("尚未",self.cmd("status"))
        self.assertEqual([],self.poll())
        self.assertIn("轮询",self.cmd("status"))
        msg=self.cmd("start ALL")
        self.assertIsNone(re.search(r"[0-9a-f-]{36}",msg))
        task=self.poll()[0]["id"]
        expected=[{"id":task,"type":"LinkStart"}]
        self.assertEqual(expected,self.poll())
        self.assertEqual(expected,self.poll())  # Response may be retried; IDs are stable.
        self.assertNotIn(task,self.cmd("linkstart"))
        self.assertIn(task,self.cmd("linkstart --uuid"))
        self.assertEqual({"ok":True},self.report(task))
        self.assertEqual({"ok":True},self.report(task))
        self.code(409,self.report,task,"FAILED")
        self.assertEqual([],self.poll())
        self.assertIn("已完成",self.cmd("result "+task))

    def test_stop_then_heartbeat(self):
        self.cmd("linkstart")
        current=self.poll()[0]["id"]
        self.cmd("stop")
        stop, start=self.poll()
        self.assertEqual((stop["type"], start["type"]),("StopTask","LinkStart"))
        self.report(stop["id"])
        self.assertIn("已收到停止请求",self.cmd("result "+stop["id"]))
        self.cmd("heartbeat")
        beat=self.poll()[0]
        self.assertEqual(beat["type"],"HeartBeat")
        self.report(beat["id"],payload=current)
        self.assertNotIn(current,self.cmd("result "+beat["id"]))
        self.assertIn(current,self.cmd("result --uuid "+beat["id"]))
        self.report(current,"FAILED")
        self.assertIn("执行失败",self.cmd("result "+current))
        self.cmd("heartbeat")
        beat=self.poll()[0]
        self.report(beat["id"])
        self.assertIn("没有顺序任务",self.cmd("result "+beat["id"]))

    def test_stop_cancels_start_not_yet_offered(self):
        self.cmd("linkstart")
        self.cmd("stop")
        self.assertEqual([row["type"] for row in self.poll()],["StopTask"])

    def test_denies_other_users_chats_and_channels(self):
        for source,platform in ((None,"qqbot"),(SimpleNamespace(**{**vars(OWNER),"user_id":"other"}),"qqbot"),
                                (SimpleNamespace(**{**vars(OWNER),"chat_id":"other"}),"qqbot"),
                                (SimpleNamespace(**{**vars(OWNER),"chat_type":"group"}),"qqbot"),(OWNER,"onebot"),
                                (SimpleNamespace(**{**vars(OWNER),"platform":"onebot"}),"qqbot"),
                                (SimpleNamespace(**vars(OWNER),is_bot=True),"qqbot")):
            self.assertIn("未授权",self.cmd("linkstart",source,platform))
        self.assertEqual([],self.poll())

    def test_denies_bad_credentials_routes_and_input(self):
        self.code(403,self.http,"/control/command",{"args":"linkstart"})
        self.code(403,self.http,"/maa/getTask",{**self.device,"device":"bad"})
        self.code(403,self.http,"/maa/getTask",{**self.device,"user":"B"*40})
        self.code(403,self.http,"/maa/reportStatus",{**self.device,"user":"bad"})
        self.code(404,self.http,"/maa/unknown",self.device)
        self.code(400,self.http,"/maa/getTask",b"[")
        self.code(400,self.http,"/maa/getTask",[])
        self.code(415,self.http,"/maa/getTask",self.device,None,"text/plain")
        self.code(413,self.http,"/maa/getTask",b"x"*65537)
        self.assertIn("status",self.cmd("linkstart ; command"))
        self.assertEqual([],self.poll())

    def test_does_not_accept_unsent_report_and_expires(self):
        task=re.search(r"[0-9a-f-]{36}",self.cmd("linkstart --uuid"))[0]
        self.code(404,self.report,task)
        self.now += 901
        self.assertEqual([],self.poll())
        self.assertIn("未领取，已超时",self.cmd("result "+task))
        self.cmd("linkstart")
        offered=self.poll()[0]["id"]
        self.now += 901
        self.assertIn("等待回报超时",self.cmd("result "+offered))
        self.report(offered)
        self.assertIn("已完成",self.cmd("result "+offered))

    def test_database_reopen_preserves_stable_id(self):
        self.cmd("linkstart")
        first=self.poll()
        second=Bridge(self.file,"sample-device","A"*40,"B"*40,lambda:self.now)
        self.assertEqual(first,second.request("/maa/getTask",None,self.device)["tasks"])
        with self.assertRaises(ValueError):
            Bridge(self.file,"other-device","A"*40,"B"*40)

    def test_bridge_url_cannot_point_to_other_host(self):
        self.assertIn("配置无效",self.cmd("status",cfg={**self.cfg,"bridge_url":"http://example.com"}))

if __name__=="__main__":
    unittest.main()
