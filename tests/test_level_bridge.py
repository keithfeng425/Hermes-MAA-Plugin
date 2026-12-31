"""Isolated bridge coordination. No Windows helper, Hermes, MAA or QQ connection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from bridge import DeviceRouter, LEVEL_LEASE_SECONDS, POLL_FRESH, Problem


def key():
    return str(uuid.uuid4())


class LevelBridge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.json"
        self.cfg = dict(device="one", device_token="A"*40, control_token="C"*40,
                        devices={"备用": dict(device="two", device_token="B"*40)})
        self.auth = "Bearer " + self.cfg["control_token"]
        self.client = dict(device="one", user=self.cfg["device_token"])
        self.now = 100
        self.restart()
        self.route = self.target()
        self.owner = dict(device="one", revision=self.route["revision"], lease=key())

    def restart(self):
        self.router = DeviceRouter(self.path, self.cfg)
        for bridge in self.router.by_id.values():
            bridge.clock = lambda: self.now

    def cmd(self, args, **fields):
        return self.router.request("/control/command", self.auth, dict(args=args, **fields))

    def target(self):
        return self.cmd("level", level={"op": "target"})["level"]

    def op(self, action, **values):
        return self.cmd("level", level={**self.owner, "op": action, **values})

    def poll(self):
        return self.router.request("/maa/getTask", None, self.client)["tasks"]

    def report(self, task, payload=""):
        return self.router.request("/maa/reportStatus", None,
                                   dict(self.client, task=task, status="SUCCESS", payload=payload))

    def error(self, reply, code):
        self.assertEqual(set(reply), {"text", "level_error"})
        self.assertEqual(reply["level_error"], code)
        self.assertNotIn(self.owner["lease"], reply["text"])

    def test_authentication_and_structured_requests_only(self):
        request = dict(self.owner, op="begin", write=False)
        for auth in (None, "Bearer " + self.cfg["device_token"]):
            with self.assertRaises(Problem) as ex:
                self.router.request("/control/command", auth, dict(args="level", level=request))
            self.assertEqual(ex.exception.code, 403)
        for raw, data in (("start all", request), ("level begin", request), ("level", None),
                          ("level", dict(request, write=0)), ("level", dict(request, lease=str(uuid.UUID(int=0)))),
                          ("level", dict(request, op="end", outcome="invalid"))):
            with self.assertRaises(Problem) as ex:
                self.cmd(raw, level=data)
            self.assertEqual(ex.exception.code, 400)
        self.assertNotIn("level", self.cmd("level begin", **self.owner))
        self.assertEqual(self.op("begin", write=False)["level"], self.route)
        self.assertNotIn("level", self.cmd("level end", **self.owner, outcome="verified"))
        self.error(self.op("end", lease=key(), outcome="verified"), "expired")
        self.error(self.op("check", device="two"), "changed")
        self.error(self.op("begin", write=False, lease=key()), "busy")
        self.error(self.cmd("switch 备用"), "busy")
        self.error(self.cmd("rename 备用 其他"), "busy")
        self.assertEqual(self.op("check")["level"], self.route)
        self.assertEqual(self.op("end", outcome="clean")["level"], self.route)
        self.error(self.op("end", outcome="verified"), "expired")
        self.assertEqual(self.poll(), [])

    def test_read_blocks_only_new_launch_requests(self):
        self.assertEqual(self.op("begin", write=False)["level"], self.route)
        for args in ("linkstart", "start all", "start base"):
            self.error(self.cmd(args), "busy")
            self.error(self.cmd(args, batch_id=key()), "busy")
        self.assertEqual(self.poll(), [])
        self.op("end", outcome="clean")
        self.assertNotIn("ids", self.cmd("start"))
        self.assertEqual(self.poll(), [])
        self.assertIn("ids", self.cmd("start all"))

    def test_route_revision_survives_restart_and_rejects_old_menus(self):
        self.assertEqual(set(self.route), {"alias", "device", "revision", "uncertain"})
        self.restart()
        self.assertEqual(self.target(), self.route)
        self.cmd("switch 备用")
        self.assertEqual(self.target()["device"], "two")
        self.cmd("switch 主设备")
        changed = self.target()
        self.assertNotEqual(changed["revision"], self.route["revision"])
        self.error(self.op("begin", write=False), "changed")
        self.cmd("rename 主设备 一号")
        renamed = self.target()
        self.assertNotEqual(renamed["revision"], changed["revision"])
        self.assertEqual((renamed["alias"], renamed["device"]), ("一号", "one"))
        self.restart()
        self.assertEqual(self.target(), renamed)

    def test_old_routes_upgrade_keeps_alias_and_active_device(self):
        self.cmd("rename 备用 二号")
        self.cmd("switch 二号")
        with closing(sqlite3.connect(self.router.db)) as db, db:
            state = json.loads(db.execute("SELECT value FROM settings WHERE name='routes'").fetchone()[0])
            state.pop("revision")
            db.execute("UPDATE settings SET value=? WHERE name='routes'", (json.dumps(state),))
        self.restart()
        restored = self.target()
        self.assertEqual((restored["alias"], restored["device"]), ("二号", "two"))
        self.restart()
        self.assertEqual(restored, self.target())

    def test_queue_and_stop_guards_and_callback_progress(self):
        self.error(self.op("begin", write=True), "busy")
        self.poll()
        self.now += POLL_FRESH + 1
        self.error(self.op("begin", write=True), "busy")
        self.poll()
        started = self.cmd("linkstart")["ids"][0]
        self.error(self.op("begin", write=True), "busy")
        self.assertIn("level", self.op("begin", write=False))
        self.assertEqual(self.poll(), [{"type": "LinkStart", "id": started}])
        self.assertEqual(self.op("check")["level"], self.route)
        self.op("end", outcome="verified")
        self.error(self.op("begin", write=True, lease=key()), "busy")
        self.now += 901
        self.poll()
        self.error(self.op("begin", write=True, lease=key()), "busy")
        self.report(started)
        self.owner["lease"] = key()
        self.assertIn("level", self.op("begin", write=True))
        stop = self.cmd("stop")["ids"][0]
        self.assertEqual(self.poll()[0]["id"], stop)
        self.report(stop)
        self.error(self.op("check"), "busy")
        self.op("end", outcome="clean")
        self.error(self.op("begin", write=True, lease=key()), "busy")
        self.report(self.poll()[0]["id"])
        self.assertIn("level", self.op("begin", write=True, lease=key()))

    def test_busy_heartbeat_and_pending_auxiliary_tasks(self):
        self.poll()
        self.cmd("heartbeat")
        self.error(self.op("begin", write=True), "busy")
        self.report(self.poll()[0]["id"], key())
        self.error(self.op("begin", write=True), "busy")
        self.cmd("heartbeat")
        self.report(self.poll()[0]["id"])
        self.assertEqual(self.op("begin", write=True)["level"], self.route)
        self.assertEqual(self.op("end", outcome="verified")["level"], self.route)

    def test_writes_gate_all_launch_forms_but_allow_receipt_replay(self):
        batch = key()
        ids = self.cmd("start base", batch_id=batch)["ids"]
        self.poll()
        self.report(ids[0])
        self.assertEqual(self.op("begin", write=True)["level"], self.route)
        self.assertEqual(self.op("check")["level"], self.route)
        self.assertEqual(self.cmd("start base", batch_id=batch)["ids"], ids)
        for command in ("start base", "start all", "linkstart"):
            self.error(self.cmd(command), "busy")
            self.error(self.cmd(command, batch_id=key()), "busy")
        self.assertEqual(self.poll(), [])
        self.assertEqual(self.op("end", outcome="clean")["level"], self.route)
        self.assertIn("ids", self.cmd("linkstart"))

    def assert_needs_readback(self):
        self.assertTrue(self.target()["uncertain"])
        self.error(self.cmd("linkstart"), "uncertain")
        self.error(self.cmd("start base", batch_id=key()), "uncertain")
        self.error(self.op("begin", write=True, lease=key()), "uncertain")
        self.error(self.op("end", outcome="verified"), "expired")
        self.assertEqual(self.poll(), [])
        self.owner["lease"] = key()
        self.assertTrue(self.op("begin", write=False)["level"]["uncertain"])
        self.assertTrue(self.op("end", outcome="clean")["level"]["uncertain"])
        self.owner["lease"] = key()
        self.op("begin", write=False)
        self.assertFalse(self.op("end", outcome="verified")["level"]["uncertain"])
        self.assertIn("ids", self.cmd("linkstart"))

    def test_unknown_is_durable_and_per_device(self):
        self.poll()
        self.op("begin", write=True)
        self.assertTrue(self.op("end", outcome="unknown")["level"]["uncertain"])
        self.restart()
        self.cmd("switch 备用")
        self.assertFalse(self.target()["uncertain"])
        self.assertIn("ids", self.cmd("start all"))
        self.cmd("switch 主设备")
        self.owner["revision"] = self.target()["revision"]
        self.assert_needs_readback()

    def test_interrupted_write_survives_restart(self):
        self.poll()
        self.op("begin", write=True)
        self.restart()
        self.assert_needs_readback()

    def test_expired_write_cannot_be_verified_by_late_owner(self):
        self.poll()
        with patch("bridge.time.monotonic", return_value=100) as clock:
            self.op("begin", write=True)
            clock.return_value += LEVEL_LEASE_SECONDS
            self.error(self.op("check"), "expired")
            self.assert_needs_readback()

    def test_expired_read_does_not_block_device(self):
        with patch("bridge.time.monotonic", return_value=100) as clock:
            self.op("begin", write=False)
            clock.return_value += LEVEL_LEASE_SECONDS
            self.error(self.op("check"), "expired")
            self.assertFalse(self.target()["uncertain"])
            self.assertIn("ids", self.cmd("linkstart"))

    def test_already_routed_launch_rechecks_new_lease_at_enqueue(self):
        # Hold a launch after it took the route snapshot, before its transaction.
        bridge = self.router.by_id["one"]
        command = bridge.command
        entered, proceed = threading.Event(), threading.Event()

        def delayed(*args, **kw):
            entered.set()
            self.assertTrue(proceed.wait(3))
            return command(*args, **kw)

        self.poll()
        for write in (False, True):
            for opts in ({}, {"batch_id": key()}):
                entered.clear()
                proceed.clear()
                with patch.object(bridge, "command", delayed), ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(self.cmd, "start all", **opts)
                    try:
                        self.assertTrue(entered.wait(3))
                        self.assertIn("level", self.op("begin", write=write))
                    finally:
                        proceed.set()
                    self.error(pending.result(), "busy")
                    self.assertEqual(self.poll(), [])
                    self.op("end", outcome="clean")
                    self.owner["lease"] = key()

    def test_start_and_write_cannot_both_win(self):
        self.poll()
        for opts in ({}, {"batch_id": key()}):
            with self.subTest(keyed=bool(opts)), ThreadPoolExecutor(max_workers=2) as pool:
                barrier = threading.Barrier(2, timeout=3)

                def compete(fn, *args, **kw):
                    barrier.wait()
                    return fn(*args, **kw)

                write = pool.submit(compete, self.op, "begin", write=True)
                start = pool.submit(compete, self.cmd, "linkstart", **opts)
                change, launch = write.result(), start.result()
                self.assertNotEqual("level" in change, "ids" in launch)
                if "ids" in launch:
                    self.error(change, "busy")
                    self.report(self.poll()[0]["id"])
                else:
                    self.assertNotIn("ids", launch)
                    self.assertEqual(self.poll(), [])
                    self.op("end", outcome="verified")
                self.owner["lease"] = key()
