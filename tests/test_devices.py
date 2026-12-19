import tempfile, unittest
from pathlib import Path
from bridge import DeviceRouter, Problem
class Routing(unittest.TestCase):
    def test_two_clients_and_active_device_persist(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"bridge.local.json"
            admin="Bearer "+"C"*40
            cfg={"device":"sim-first","device_token":"A"*40,"control_token":"C"*40,
                 "devices":{"二号":{"device":"sim-second","device_token":"B"*40}}}
            r=DeviceRouter(path,cfg)
            go=lambda a:r.request("/control/command",admin,{"args":a})
            poll=lambda x,u:r.request("/maa/getTask",None,{"device":x,"user":u})
            self.assertIn("二号",go("list")["text"])
            self.assertIn("二号",go("switch 二号")["text"])
            tid=go("heartbeat")["ids"][0]
            self.assertEqual([],poll("sim-first","A"*40)["tasks"])
            with self.assertRaises(Problem):
                poll("sim-second","A"*40)
            self.assertEqual(tid,poll("sim-second","B"*40)["tasks"][0]["id"])
            r.request("/maa/reportStatus",None,{"device":"sim-second","user":"B"*40,"task":tid,"status":"SUCCESS","payload":""})
            self.assertIn("没有顺序任务",go("result "+tid)["text"])
            go("rename 二号 备用")
            r=DeviceRouter(path,cfg)
            self.assertIn("备用（当前）",go("list")["text"])
            go("switch 主设备")
            self.assertIn("没有顺序任务",go("result "+tid)["text"])
            detail=go("result --uuid "+tid)["text"]
            self.assertIn(tid,detail)
            self.assertIn("[备用]",detail)

    def test_single_device_keeps_original_db(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"bridge.local.json"
            r=DeviceRouter(path,{"device":"simulation","device_token":"A"*40,"control_token":"C"*40})
            self.assertEqual(r.by_id["simulation"].db_path,path.with_name("maa-state.sqlite3"))
