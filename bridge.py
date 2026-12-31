"""Private HTTP bridge for MAA desktop instances (Python 3.10+)."""
import argparse
import base64
import binascii
import hmac
import json
import re
import sqlite3
import time
import threading
import uuid
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

TASK_TYPES = {"linkstart":"LinkStart","stop":"StopTask","heartbeat":"HeartBeat","screenshot":"CaptureImageNow"}
ALIAS_GROUPS = {
 "LinkStart": ("all","一键长草"),
 "LinkStart-Base": ("base","基建","基建换班"),
 "LinkStart-WakeUp": ("wakeup","开始唤醒","唤醒"),
 "LinkStart-Combat": ("combat","刷理智"),
 "LinkStart-Recruiting": ("recruiting","公招","自动公招"),
 "LinkStart-Mall": ("mall","信用","信用购物","获取信用及购物"),
 "LinkStart-Mission": ("mission","领取奖励"),
 "LinkStart-AutoRoguelike": ("autoroguelike","肉鸽","自动肉鸽"),
 "Toolbox-Reclamation": ("reclamation","生息演算"),
}
ALIASES = {alias: kind for kind, names in ALIAS_GROUPS.items() for alias in names}
START_TYPES = set(ALIAS_GROUPS)
START_ARGS = tuple(sorted(START_TYPES))
START_SQL = "type IN (" + ",".join("?" for _ in START_ARGS) + ")"
SYMBOLS = {"SUCCESS":"✅", "FAILED":"❌", "CANCELLED":"🛑", "TIMEOUT":"⌛",
           "RUNNING":"⏳", "QUEUED":"📥", "UNKNOWN":"⚠️", "STOP_OVERLAP":"⚠️"}
PENDING = ("QUEUED", "RUNNING")
POLL_FRESH = 15
RECHECK_DELAY = 3
RECHECK_WINDOW = 15
DB_TIMEOUT = 2  # Leave time for an HTTP error before the plugin's 5 s deadline.
HEARTBEAT_FRESH = 60
LEVEL_LEASE_SECONDS = 120
MAX_IMAGE = 8 * 1024 * 1024
MAX_BODY = 4 * ((MAX_IMAGE + 2) // 3) + 65536
LABELS = {kind: names[1] for kind, names in ALIAS_GROUPS.items()}
LABELS.update({"StopTask":"停止任务","HeartBeat":"心跳","CaptureImageNow":"截图"})
TASK_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
NOT_FOUND = "🔎 找不到这项任务。"
HELP = ("🎮 MAA 遥控\n"
        "/maa start <任务1,任务2>  开始任务，结束后发汇总，结果明确时附截图\n"
        "/maa ss  截图｜/maa status  状态｜/maa heartbeat  心跳\n"
        "/maa stop  停止｜/maa clear  清空待领取的启动任务\n"
        "/maa result [start | ss | heartbeat | stop | UUID]  查询整批或单项\n"
        "/maa result batch <任务UUID>  查该项所在批次\n"
        "/maa list  设备｜/maa switch <设备>｜/maa rename <旧名> <新名>\n"
        "任务：all（一键长草）、刷理智、基建、公招、信用、领取奖励、开始唤醒、肉鸽、生息演算。\n"
        "要显示任务编号，在命令末尾加 --uuid。")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")

class Problem(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)

def equals(given, expected):
    return isinstance(given, str) and hmac.compare_digest(given.encode(), expected.encode())

class _LevelLease(NamedTuple):
    key: str
    write: bool
    deadline: float

def _level_error(code, text=None):
    return {"level_error": code, "text": text or {
        "changed": "当前设备已变更，请重新发送 /maa level。",
        "busy": "正在操作关卡，请稍后再试。",
        "expired": "本次关卡操作已失效，请重新发送 /maa level。",
        "uncertain": "上次关卡切换结果未确认，请先用 /maa level 核对，再切换或启动。",
    }[code]}

class Bridge:
    def __init__(self, db_path, device, device_token, control_token, clock=time.time):
        if (
            not isinstance(device, str) or not device.strip() or len(device) > 200
            or any(not isinstance(t, str) or not TOKEN.fullmatch(t) for t in (device_token, control_token))
            or equals(device_token, control_token)
        ):
            raise ValueError("请配置设备标识符和两个不同的随机令牌（至少 32 字符）")
        self.db_path, self.device, self.device_token, self.control_token = db_path, device, device_token, control_token
        self.clock = clock
        self._level_lease = None
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY, val TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, type TEXT NOT NULL, created REAL NOT NULL,
                expires REAL NOT NULL, offered REAL, result TEXT, payload TEXT)""")

            db.execute("""CREATE TABLE IF NOT EXISTS screenshots(
                task TEXT PRIMARY KEY, stored REAL NOT NULL, ext TEXT NOT NULL, content BLOB NOT NULL)""")
            row = db.execute("SELECT val FROM meta WHERE name='device'").fetchone()
            if row and row["val"] != device:
                raise ValueError("数据库属于另一台设备，请使用新的数据库文件")
            db.execute("INSERT OR IGNORE INTO meta VALUES ('device', ?)", (device,))
            # Existing single-task IDs and reports remain usable. Old batches had
            # one common creation time per command, but no durable batch ID.
            columns = {r["name"] for r in db.execute("PRAGMA table_info(tasks)")}
            for name, kind in (("batch_id","TEXT"), ("parent","TEXT"), ("reported","REAL"),
                               ("retired","REAL")):
                if name not in columns:
                    db.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
            db.execute("CREATE INDEX IF NOT EXISTS tasks_batch ON tasks(batch_id)")
            db.execute("CREATE INDEX IF NOT EXISTS tasks_parent ON tasks(parent)")
            db.execute("CREATE INDEX IF NOT EXISTS tasks_type ON tasks(type)")
            if "batch_id" not in columns:
                groups = {}
                legacy = db.execute(f"SELECT id,created FROM tasks WHERE {START_SQL} ORDER BY rowid", START_ARGS).fetchall()
                db.executemany("UPDATE tasks SET batch_id=? WHERE id=?",
                               ((groups.setdefault(r["created"], r["id"]), r["id"]) for r in legacy))

            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stop_overlaps'").fetchone():
                # One job can overlap multiple attempts whose reports arrive
                # out of order. A failure may only remove its own association.
                db.execute("""CREATE TABLE stop_overlaps(
                    job_id TEXT NOT NULL, stop_id TEXT NOT NULL, PRIMARY KEY(job_id,stop_id))""")
                # For legacy jobs only infer overlap from strict timestamp order.
                db.execute("""INSERT INTO stop_overlaps
                    SELECT j.id,s.id FROM tasks j JOIN tasks s ON s.type='StopTask' AND s.rowid>j.rowid
                    WHERE j.batch_id IS NOT NULL AND s.offered>j.offered
                    AND (j.result IS NULL OR (j.result='SUCCESS' AND j.reported IS NOT NULL))
                    AND (j.retired IS NULL OR s.offered<j.retired)
                    AND (j.reported IS NULL OR s.offered<j.reported)
                    AND (s.result='SUCCESS' OR s.result IS NULL)""")

    @contextmanager
    def tx(self, timeout=5):
        with closing(sqlite3.connect(self.db_path, timeout=timeout)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def task_state(db, row, now):
        result = row["result"]
        if result == "SUCCESS":
            if row["type"] == "HeartBeat":
                return result, "已回复"
            if row["type"] == "StopTask":
                return result, "已收到停止请求"
            if row["type"] in START_TYPES and db.execute(
                    "SELECT 1 FROM stop_overlaps WHERE job_id=? LIMIT 1", (row["id"],)).fetchone():
                return "STOP_OVERLAP", "停止请求下发后收到 SUCCESS，可能自然完成或提前停止"
            late = row["reported"] is not None and row["reported"] >= row["expires"]
            return result, "已完成（迟到回报）" if late else "已完成"
        if result == "FAILED":
            return result, "截图无效或超过 8 MiB" if row["payload"] == "invalid_image" else "执行失败"
        if result == "CANCELLED":
            return result, "已取消"
        if row["retired"] is not None:
            return "UNKNOWN", "未收到执行结果，后续心跳已确认空闲"
        if row["expires"] <= now:
            return "TIMEOUT", "等待回报超时，执行状态未知" if row["offered"] is not None else "未领取，已超时"
        return (("RUNNING", "已提供，等待回报") if row["offered"] is not None
                else ("QUEUED", "等待 MAA 领取"))

    def request(self, path, auth, body):
        if path not in ("/maa/getTask", "/maa/reportStatus", "/control/command"):
            raise Problem(404, "路由不存在")
        if path == "/control/command":
            if not equals(auth, "Bearer " + self.control_token):
                raise Problem(403, "访问被拒绝")
            return self.command(body)
        if not (equals(body.get("user"), self.device_token) and equals(body.get("device"), self.device)):
            raise Problem(403, "访问被拒绝")
        with self.tx() as db:
            now = self.clock()
            if path.endswith("getTask"):
                self._queue_recheck(db, now)
                db.execute("INSERT OR REPLACE INTO meta VALUES ('last_poll', ?)", (str(now),))
                # Do not offer the previous batch again alongside the post-stop check.
                rows = db.execute("""SELECT id,type FROM tasks
                    WHERE result IS NULL AND retired IS NULL AND expires > ?
                    AND (batch_id IS NULL OR rowid > COALESCE(
                         (SELECT max(rowid) FROM tasks WHERE type='StopTask' AND result='SUCCESS'
                          AND reported IS NOT NULL), 0))
                    ORDER BY CASE type WHEN 'StopTask' THEN 0 WHEN 'HeartBeat' THEN 1 WHEN 'CaptureImageNow' THEN 2 ELSE 3 END, rowid""", (now,)).fetchall()
                for item in rows:
                    if item["type"] == "StopTask":
                        # The first offer, not submission or acknowledgement, is
                        # the boundary. Preserve ordering even with equal clocks.
                        db.execute("""INSERT INTO stop_overlaps
                            SELECT j.id,s.id FROM tasks j JOIN tasks s ON j.rowid<s.rowid
                            WHERE s.id=? AND s.offered IS NULL AND j.batch_id IS NOT NULL
                            AND j.result IS NULL AND j.retired IS NULL AND j.offered IS NOT NULL""",
                                   (item["id"],))
                db.executemany("UPDATE tasks SET offered=COALESCE(offered,?) WHERE id=?",
                               [(now, row["id"]) for row in rows])
                return {"tasks": [dict(row) for row in rows]}
            task, status, payload = body.get("task"), body.get("status"), body.get("payload", "")
            if not isinstance(task, str) or status not in ("SUCCESS", "FAILED") or not isinstance(payload, str):
                raise Problem(400, "无效任务回报")
            row = db.execute("SELECT rowid,* FROM tasks WHERE id=? AND offered IS NOT NULL", (task,)).fetchone()
            if row is None:
                raise Problem(404, "未下发的任务")
            if row["result"] and row["result"] != status:
                raise Problem(409, "任务已有不同的回报")
            if not row["result"]:
                # Only retain the documented heartbeat value; do not store arbitrary callback content.
                value = None
                if row["type"] == "HeartBeat" and status == "SUCCESS" and "payload" in body:
                    if payload == "" or TASK_UUID.fullmatch(payload):
                        value = payload.lower()
                    if value == "" and now < row["expires"]:
                        self._confirm_idle(db, row, now)
                if row["type"] == "StopTask" and status == "FAILED":
                    db.execute("DELETE FROM stop_overlaps WHERE stop_id=?", (task,))
                if row["type"] == "StopTask" and status == "SUCCESS" and row["retired"] is None:
                    # A heartbeat queued before the stop cannot confirm it.
                    db.execute("""INSERT INTO tasks(id,type,created,expires,parent)
                                  VALUES(?, 'HeartBeat', ?, ?, ?)""",
                               (str(uuid.uuid4()), now, now+60, task))
                if row["type"] == "CaptureImageNow" and status == "SUCCESS":
                    pic = self.decode_image(payload)
                    if pic is None:
                        status, value = "FAILED", "invalid_image"
                    else:
                        db.execute("INSERT INTO screenshots VALUES(?,?,?,?)", (task, now, pic[0], pic[1]))
                        self.prune_images(db, now)
                db.execute("UPDATE tasks SET result=?,payload=?,reported=? WHERE id=?", (status, value, now, task))
            return {"ok": True}

    @staticmethod
    def decode_image(value):
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return None
        if not 8 <= len(data) <= MAX_IMAGE:
            return None
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            if len(data)<33 or data[12:16]!=b"IHDR":
                return None
            w,h=int.from_bytes(data[16:20],"big"),int.from_bytes(data[20:24],"big")
            if not (0<w<=8192 and 0<h<=8192 and w*h<=16_777_216):
                return None
            return "png",data
        if data[:3]==b"\xff\xd8\xff" and data[-2:]==b"\xff\xd9":
            return "jpg",data
        return None

    @staticmethod
    def prune_images(db, now):
        db.execute("DELETE FROM screenshots WHERE stored<=?", (now-86400,))
        db.execute("""DELETE FROM screenshots WHERE task IN
                    (SELECT task FROM screenshots ORDER BY stored DESC,rowid DESC LIMIT -1 OFFSET 8)""")

    def capture_after(self, parent):
        """Queue a fresh MAA capture, tied to a recently finished start task."""
        if not isinstance(parent,str) or not TASK_UUID.fullmatch(parent):
            raise Problem(400,"无效的截图来源任务")
        now=self.clock()
        with self.tx() as db:
            row=db.execute("SELECT * FROM tasks WHERE id=?",(parent,)).fetchone()
            if (row is None or row["type"] not in START_TYPES or now>row["expires"]+120
                    or self.task_state(db, row, now)[0] not in ("SUCCESS","FAILED")):
                return {"text":NOT_FOUND}
            # One new capture per completion, isolated from any pending manual screenshot.
            tid=str(uuid.uuid5(uuid.NAMESPACE_OID,"maa-capture-after:"+parent))
            db.execute("INSERT OR IGNORE INTO tasks(id,type,created,expires) VALUES(?,?,?,?)",
                       (tid,"CaptureImageNow",now,now+60))
            return {"ids":[tid]}

    @staticmethod
    def _confirm_idle(db, beat, now):
        # Never retire ordinary live jobs on an idle poll (they may be queued
        # inside MAA). Only reconcile expired offers or jobs preceding a stop.
        if db.execute("SELECT 1 FROM tasks WHERE type='HeartBeat' AND rowid>? LIMIT 1",
                      (beat["rowid"],)).fetchone():
            return  # A newer check supersedes this out-of-order reply.
        # Each unresolved stop owns a guard. A newer failed or unclaimed
        # attempt cannot hide it. One fresh idle reply can settle several.
        stops = db.execute("""SELECT s.rowid,s.id,s.expires,s.result,
            (SELECT min(h.rowid) FROM tasks h WHERE h.parent=s.id AND h.type='HeartBeat') AS first_check
            FROM tasks s WHERE s.type='StopTask' AND s.retired IS NULL AND s.offered IS NOT NULL
            AND (s.result='SUCCESS' OR s.result IS NULL)""").fetchall()
        cutoff = 0
        for stop in stops:
            confirmed = stop["first_check"] is not None and beat["rowid"] >= stop["first_check"]
            expired = stop["result"] is None and beat["created"] >= stop["expires"]
            if confirmed or expired:
                db.execute("UPDATE tasks SET retired=? WHERE id=?", (now, stop["id"]))
                if confirmed:
                    cutoff = max(cutoff, stop["rowid"])
        db.execute(f"""UPDATE tasks SET retired=? WHERE {START_SQL} AND result IS NULL
                       AND offered IS NOT NULL AND retired IS NULL AND (expires<=? OR rowid<?)""",
                   (now, *START_ARGS, beat["created"], cutoff))

    def _launch_block(self, db, now):
        stop = db.execute("""SELECT * FROM tasks WHERE type='StopTask' AND retired IS NULL
            AND ((result IS NULL AND (expires>? OR offered IS NOT NULL))
                 OR (result='SUCCESS' AND reported IS NOT NULL))
            ORDER BY rowid DESC LIMIT 1""", (now,)).fetchone()
        if stop:
            if not stop["result"] and stop["expires"] > now:
                return "停止请求尚未处理，请用 /maa result stop 查看。"
            if stop["result"] == "SUCCESS" and self._stop_detail(db, stop, now, False)[0] == "RUNNING":
                return "尚未确认停止，正在自动复查心跳。用 /maa result stop 查看。"
            return "尚未确认停止，请用 /maa heartbeat 确认空闲后再启动。"
        previous = db.execute(f"""SELECT type FROM tasks WHERE {START_SQL} AND result IS NULL
                                 AND retired IS NULL AND offered IS NOT NULL AND expires<=? LIMIT 1""",
                              (*START_ARGS, now)).fetchone()
        if previous:
            return f"{LABELS[previous['type']]}等待回报超时，可能仍在运行。请用 /maa heartbeat 确认空闲后再启动。"
        return None

    def level_lease(self):
        lease = self._level_lease
        return lease if lease and time.monotonic() < lease.deadline else None

    @staticmethod
    def _level_unconfirmed(db):
        # A write marks this device BEFORE the helper can run. Only its live
        # owner (or a subsequently verified read) can clear the durable marker.
        return db.execute("SELECT 1 FROM meta WHERE name='level_unconfirmed'").fetchone() is not None

    def _level_block(self, db):
        if self.level_lease():
            return _level_error("busy")
        if self._level_unconfirmed(db):
            return _level_error("uncertain")
        return None

    def _level_write_block(self, db, now):
        reason = self._launch_block(db, now)
        if reason:
            return reason
        if db.execute("""SELECT 1 FROM tasks WHERE result IS NULL AND retired IS NULL
                         AND expires > ? LIMIT 1""", (now,)).fetchone():
            return "当前设备有待处理或执行中的任务，请先用 /maa status 核对。"
        poll = db.execute("SELECT val FROM meta WHERE name='last_poll'").fetchone()
        if not poll or not 0 <= now - float(poll["val"]) <= POLL_FRESH:
            return "尚未确认当前设备在线，请先用 /maa status 核对。"
        beat = db.execute("""SELECT * FROM tasks WHERE type='HeartBeat' AND result='SUCCESS'
                             AND reported < expires ORDER BY rowid DESC LIMIT 1""").fetchone()
        if beat and beat["payload"] and now - beat["created"] <= HEARTBEAT_FRESH:
            return "最近心跳显示设备忙，请用 /maa heartbeat 确认空闲。"
        return None

    def coordinate_level(self, request, alias, revision):
        """Called under the router lock. No transaction spans an external operation."""
        op = request["op"]
        if op != "target" and (request["device"] != self.device or request["revision"] != revision):
            return _level_error("changed")
        with self.tx(timeout=DB_TIMEOUT) as db:
            lease = self.level_lease()
            if op == "begin" and lease:
                return _level_error("busy")
            if op in ("check", "end") and (not lease or not equals(request["lease"], lease.key)):
                return _level_error("expired")
            uncertain = self._level_unconfirmed(db) and not (lease and lease.write)
            if op == "begin" and uncertain and request["write"]:
                return _level_error("uncertain")
            if (op == "begin" and request["write"]) or (op == "check" and lease.write):
                reason = self._level_write_block(db, self.clock())
                if reason:
                    return _level_error("busy", "未切换关卡。" + reason)
                if op == "begin":
                    db.execute("INSERT INTO meta VALUES ('level_unconfirmed', '1')")
            if op == "begin":
                # Publish both read and write leases before releasing the same
                # transaction lock that serializes task submission.
                self._level_lease = _LevelLease(request["lease"], request["write"],
                                                time.monotonic() + LEVEL_LEASE_SECONDS)
            elif op == "end":
                # Writes may only start from a known state. A clean read alone
                # says nothing about an earlier interrupted write.
                if request["outcome"] == "verified" or (lease.write and request["outcome"] == "clean"):
                    db.execute("DELETE FROM meta WHERE name='level_unconfirmed'")
                    uncertain = False
                elif lease.write:
                    uncertain = True
                self._level_lease = None
        return {"level": {"device": self.device, "alias": alias, "revision": revision, "uncertain": uncertain}}

    @staticmethod
    def _heartbeat_detail(db, row, show_uuid):
        current = row["payload"]
        if current == "":
            return "当前没有顺序任务在运行（空闲）"
        if not current or not TASK_UUID.fullmatch(current):
            return "未收到运行状态，请重试 /maa heartbeat 或检查 MAA 本机"
        tracked = db.execute("SELECT type FROM tasks WHERE id=?", (current.lower(),)).fetchone()
        name = LABELS[tracked["type"]] if tracked else "有顺序任务"
        return "正在运行：" + name + ("\n运行中任务 UUID：" + current if show_uuid else "")

    @staticmethod
    def _recheck_candidate(db, now):
        # Only the latest, timely busy heartbeat can trigger a second check.
        # A manual heartbeat or a later stop supersedes this plan.
        return db.execute("""SELECT h.parent,h.reported FROM tasks h JOIN tasks s ON s.id=h.parent
            WHERE h.rowid=(SELECT max(rowid) FROM tasks WHERE type='HeartBeat')
            AND s.rowid=(SELECT max(rowid) FROM tasks WHERE type='StopTask')
            AND s.result='SUCCESS' AND s.retired IS NULL AND h.result='SUCCESS'
            AND h.payload<>'' AND h.reported<h.expires AND h.reported>?
            AND NOT EXISTS (SELECT 1 FROM tasks prior WHERE prior.parent=s.id AND prior.rowid<h.rowid)""",
                          (now-RECHECK_WINDOW,)).fetchone()

    def _queue_recheck(self, db, now):
        plan = self._recheck_candidate(db, now)
        if plan and now >= plan["reported"] + RECHECK_DELAY:
            db.execute("""INSERT INTO tasks(id,type,created,expires,parent)
                          VALUES(?, 'HeartBeat', ?, ?, ?)""",
                       (str(uuid.uuid4()), now, now+60, plan["parent"]))

    def _stop_detail(self, db, stop, now, show_uuid):
        check = db.execute("""SELECT * FROM tasks WHERE parent=? AND type='HeartBeat'
                              ORDER BY rowid DESC LIMIT 1""", (stop["id"],)).fetchone()
        prefix = "已收到停止请求。"
        if stop["retired"] is not None:
            return "SUCCESS", prefix + f"停止后心跳确认空闲（{max(0,int(now-stop['retired']))} 秒前）。"
        if check:
            state, _ = self.task_state(db, check, now)
            if state in PENDING:
                return "RUNNING", prefix + "正在用新心跳确认是否停止。"
            if state == "SUCCESS" and check["reported"] is not None and check["reported"] < check["expires"]:
                info = self._heartbeat_detail(db, check, show_uuid)
                plan = self._recheck_candidate(db, now)
                if plan and plan["parent"] == stop["id"]:
                    return "RUNNING", prefix + info + "。未确认停止，等待自动复查心跳。"
                return "UNKNOWN", prefix + info + "。未确认停止，请用 /maa heartbeat 复查。"
        return "UNKNOWN", prefix + "无法确认是否停止，请用 /maa heartbeat 复查。"

    @staticmethod
    def _batch_rows(db, tid=None):
        if tid is None:
            first = db.execute("SELECT batch_id FROM tasks WHERE batch_id IS NOT NULL ORDER BY rowid DESC LIMIT 1").fetchone()
        else:
            first = db.execute("SELECT batch_id FROM tasks WHERE id=?", (tid,)).fetchone()
        if not first or not first["batch_id"]:
            return []
        return db.execute("SELECT * FROM tasks WHERE batch_id=? ORDER BY rowid", (first["batch_id"],)).fetchall()

    def _batch(self, db, rows, now, device_tag, show_uuid):
        items = []
        for row in rows:
            state, detail = self.task_state(db, row, now)
            items.append(dict(id=row["id"], name=LABELS[row["type"]], state=state,
                              reported_state=row["result"], detail=detail))
        pending = sum(item["state"] in PENDING for item in items)
        success = sum(item["state"] == "SUCCESS" for item in items)
        lines = [f"📋 启动批次{device_tag} · 成功 {success}/{len(items)} · 待处理 {pending}"]
        for item in items:
            suffix = f"（UUID：{item['id']}）" if show_uuid else ""
            lines.append(f"{SYMBOLS[item['state']]} {item['name']} · {item['detail']}{suffix}")
        if any(i["state"] == "STOP_OVERLAP" for i in items):
            lines.append("完成情况未确认，请查看 MAA 本机记录或用 /maa ss 核对。")
        if any(r["offered"] is not None and i["state"] == "TIMEOUT" for r, i in zip(rows, items)):
            lines.append("请先用 /maa heartbeat 确认是否空闲，勿直接重发。")
        elif any(i["state"] == "TIMEOUT" for i in items):
            lines.append("用 /maa status 检查连接，恢复轮询后可重新提交未领取项。")
        elif any(i["state"] == "FAILED" for i in items):
            lines.append("请用 /maa ss 或检查 MAA 本机确认失败原因。")
        return {"text":"\n".join(lines), "terminal":not pending, "tasks":items}

    def _status(self, db, now, device_tag, show_uuid):
        lines = [f"🖥️ MAA 状态{device_tag}"]
        poll = db.execute("SELECT val FROM meta WHERE name='last_poll'").fetchone()
        age = max(0, int(now-float(poll["val"]))) if poll else None
        if age is None:
            lines.append("⚪ 尚未收到 MAA 轮询，请检查远程控制设置。")
        elif age > POLL_FRESH:
            lines.append(f"🔴 轮询中断 · {age} 秒前，请检查 MAA 和连接。")
        else:
            lines.append(f"🟢 连接正常 · {age} 秒前轮询")
        beat = db.execute("SELECT rowid,* FROM tasks WHERE type='HeartBeat' ORDER BY rowid DESC LIMIT 1").fetchone()
        recent = db.execute(f"SELECT rowid,* FROM tasks WHERE {START_SQL} OR type='StopTask' ORDER BY rowid DESC LIMIT 1",
                            START_ARGS).fetchone()
        # An older heartbeat can arrive after the expiry of an offered task.
        # Do not show "idle" beside a warning that a new check is needed.
        block = self._launch_block(db, now)
        running = None
        if (beat and beat["result"] == "SUCCESS" and beat["reported"] is not None
                and beat["reported"] < beat["expires"] and beat["payload"] is not None
                and not (block and beat["payload"] == "")
                and now - beat["created"] <= HEARTBEAT_FRESH and age is not None and age <= POLL_FRESH
                and (not recent or (beat["rowid"] > recent["rowid"]
                     and (recent["reported"] or recent["created"]) <= beat["created"]))):
            lines.append(f"💓 {self._heartbeat_detail(db, beat, show_uuid)} · {max(0,int(now-beat['reported']))} 秒前心跳")
            running = self._running_id(db, beat)
        elif beat and beat["parent"] and beat["result"] is None and beat["expires"] > now:
            lines.append("💓 正在等待停止后的心跳。")
        else:
            lines.append("💓 运行状态未确认，用 /maa heartbeat 查询。")
        level_block = self._level_block(db)
        if level_block:
            lines.append("⚠️ " + level_block["text"])
        if block:
            lines.append("⚠️ " + block)
        elif recent and recent["type"] == "StopTask":
            _, detail = self.task_state(db, recent, now)
            if recent["result"] == "SUCCESS":
                _, detail = self._stop_detail(db, recent, now, show_uuid)
            lines.append("最近停止请求 · " + detail)
        rows = self._batch_rows(db)
        if rows:
            batch = self._batch(db, rows, now, "", show_uuid)
            lines.append(batch["text"])
            if not block and not batch["terminal"]:
                lines.append(f"已排队 {max(0,int(now-rows[0]['created']))} 秒 · /maa stop 请求停止")
        else:
            lines.append("暂无启动任务。")
        return {"text":"\n".join(lines), "batch_task_id":rows[0]["id"] if rows else None,
                "running_task_id":running, "stop_pending":bool(block and recent and recent["type"]=="StopTask")}

    @staticmethod
    def _running_id(db, beat):
        # A heartbeat can refer to a local MAA job unknown to this bridge.
        tid = beat["payload"]
        if tid and db.execute(f"SELECT 1 FROM tasks WHERE id=? AND {START_SQL}", (tid, *START_ARGS)).fetchone():
            return tid
        return None

    def command(self, body, device_name=None):
        raw = body.get("args")
        if not isinstance(raw, str) or len(raw) > 160:
            raise Problem(400, "无效命令参数")
        if "capture_after" in body:
            return self.capture_after(body["capture_after"])
        bits = raw.split()
        action = bits[0].casefold() if bits else "help"
        action = {"ss":"screenshot","cap":"screenshot"}.get(action,action)
        opts = [v.casefold() for v in bits[1:] if v.startswith("--")]
        params = [v for v in bits[1:] if not v.startswith("--")]
        if any(v not in ("--uuid","--notify") for v in opts):
            return {"text":HELP}
        show_uuid = "--uuid" in opts
        launch = action in ("start","linkstart")
        if "--notify" in opts and not launch:
            return {"text":HELP}
        if action == "start":
            names = [v.strip().casefold() for v in re.split("[,，、]", " ".join(params))]
            if not 1<=len(names)<=8 or any(v not in ALIASES for v in names):
                return {"text":HELP}
            kinds = [ALIASES[v] for v in names]
            if len(set(kinds))!=len(kinds) or ("LinkStart" in kinds and len(kinds)!=1):
                return {"text":"⚠️ 同批次不要重复任务，也不要把「一键长草」和单项任务混用。"}
        elif action in TASK_TYPES and not params:
            kinds=[TASK_TYPES[action]]
        elif (action in ("help","status","clear") and not params) or (
                action=="result" and (len(params)<=1 or (len(params)==2 and params[0].casefold()=="batch"))):
            kinds=[]
        else:
            return {"text":HELP}

        device_tag = f" [{device_name}]" if device_name else ""
        def uuid_line(tid):
            return f"\nUUID：{tid}" if show_uuid else ""
        batch_id = body.get("batch_id") if launch else None
        if batch_id is not None and (not isinstance(batch_id, str) or not TASK_UUID.fullmatch(batch_id)):
            raise Problem(400, "无效批次编号")
        order=" ORDER BY rowid DESC LIMIT 1"
        with self.tx(timeout=DB_TIMEOUT) as db:
            now = self.clock()
            if action == "help":
                return {"text":HELP}
            if action == "status":
                return self._status(db, now, device_tag, show_uuid)
            if action == "result":
                key = params[0].casefold() if params else ""
                if key in ("start","batch"):
                    if key == "batch" and (len(params)!=2 or not TASK_UUID.fullmatch(params[1])):
                        return {"text":"用 /maa result batch <启动任务UUID> 查询整批。"}
                    rows = self._batch_rows(db, params[1].lower() if key=="batch" else None)
                    if not rows:
                        return {"text":NOT_FOUND}
                    return {**self._batch(db, rows, now, device_tag, show_uuid), "device":device_name}
                if key in ("ss","screenshot","cap","stop","heartbeat"):
                    kind = TASK_TYPES.get(key, "CaptureImageNow")
                    row=db.execute("SELECT * FROM tasks WHERE type=?"+order,(kind,)).fetchone()
                elif key:
                    row=db.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone() if TASK_UUID.fullmatch(key) else None
                else:
                    row=db.execute("SELECT * FROM tasks"+order).fetchone()
                if not row:
                    return {"text":NOT_FOUND}
                state, detail=self.task_state(db, row,now)
                kind = row["type"]
                if kind=="HeartBeat" and state=="SUCCESS":
                    detail = self._heartbeat_detail(db, row, show_uuid)
                    if row["payload"] is None or row["reported"] is None or row["reported"] >= row["expires"]:
                        state, detail = "UNKNOWN", "未收到有效运行状态，请重试 /maa heartbeat。"
                    else:
                        detail += f" · {max(0,int(now-row['reported']))} 秒前心跳"
                elif kind=="StopTask" and state=="SUCCESS":
                    state, detail = self._stop_detail(db, row, now, show_uuid)
                elif state == "STOP_OVERLAP":
                    detail += "。完成情况未确认，请查看 MAA 本机记录或用 /maa ss 核对。"
                elif state in ("TIMEOUT","FAILED"):
                    if kind in ("StopTask","HeartBeat") or (kind in START_TYPES and state=="TIMEOUT" and row["offered"] is not None):
                        detail += "。请用 /maa heartbeat 确认运行状态，勿直接重发启动任务。"
                    elif kind=="CaptureImageNow":
                        detail += "。请用 /maa status 检查连接，稍后用 /maa ss 重试。"
                    else:
                        detail += "。请用 /maa status 检查连接和批次。"
                label=LABELS[kind]
                if kind=="CaptureImageNow" and state=="SUCCESS" and row["reported"] is not None:
                    detail += f" · {max(0,int(now-row['reported']))} 秒前收到"
                reply={"text":f"{SYMBOLS[state]} {label}{device_tag}\n{detail}"+uuid_line(row["id"]),
                       "task_id":row["id"], "task_type":kind, "batch_task_id":row["id"] if row["batch_id"] else None,
                       "running_task_id":self._running_id(db, row) if kind=="HeartBeat" and state=="SUCCESS" else None,
                       "terminal":state not in PENDING,
                       "task":{"name":label,"state":state,"reported_state":row["result"],
                               "detail":detail,"device":device_name}}
                if row["type"]=="CaptureImageNow" and state=="SUCCESS":
                    self.prune_images(db,now)
                    img=db.execute("SELECT ext,content FROM screenshots WHERE task=?",(row["id"],)).fetchone()
                    if img and body.get("want_image") is True:
                        reply["image"]={"ext":img["ext"],"data":base64.b64encode(img["content"]).decode(),"task":row["id"]}
                    elif not img:
                        reply["text"]=f"⌛ 截图{device_tag}\n图片已过期，请用 /maa ss 重新截图。"+uuid_line(row["id"])
                return reply
            if launch and batch_id:
                # Optional client-generated first UUID. A lost response can be
                # reconciled using the existing read-only result batch command.
                batch_id = batch_id.lower()
                if db.execute("SELECT 1 FROM tasks WHERE id=?", (batch_id,)).fetchone():
                    rows = self._batch_rows(db, batch_id)
                    if not rows or rows[0]["id"] != batch_id or [r["type"] for r in rows] != kinds:
                        raise Problem(409, "批次编号与原请求不符")
                    return {"text":"已找到原批次，未重复提交。\n"+self._batch(db, rows, now, device_tag, show_uuid)["text"],
                            "ids":[r["id"] for r in rows], "notify":True, "show_uuid":show_uuid}
            if launch:
                # Check in the same BEGIN IMMEDIATE transaction as enqueue.
                # Keep original batch replay above this gate strictly read-only.
                level_block = self._level_block(db)
                if level_block:
                    return level_block
                reason = self._launch_block(db, now)
                if reason:
                    return {"text":f"⚠️ 未启动{device_tag}。{reason}"}
            if action=="clear" or kinds==["StopTask"]:
                removed=db.execute(f"""UPDATE tasks SET result='CANCELLED'
                  WHERE {START_SQL} AND result IS NULL AND offered IS NULL AND expires>?""",
                  (*START_ARGS,now)).rowcount
                if action=="clear":
                    return {"text":f"🧹 已清除 {removed} 项待领取任务{device_tag}。"}
            if action=="stop":
                last = db.execute("SELECT * FROM tasks WHERE type='StopTask'"+order).fetchone()
                if (last and last["result"] == "SUCCESS"
                        and self._stop_detail(db, last, now, show_uuid)[0] == "RUNNING"):
                    return {"text":f"⏳ 正在确认停止状态{device_tag}。用 /maa result stop 查看。"+uuid_line(last["id"]),
                            "waiting_id":last["id"],"show_uuid":show_uuid}
            existing=db.execute("""SELECT type,id,created FROM tasks WHERE result IS NULL
                                   AND (type!='HeartBeat' OR rowid=(SELECT max(rowid) FROM tasks WHERE type='HeartBeat'))
                                   AND retired IS NULL AND expires>? ORDER BY rowid DESC""",(now,))
            matched=next((r for r in existing if r["type"] in kinds or (launch and r["type"] in START_TYPES)),None)
            if matched and action=="heartbeat":
                # A queued heartbeat from before an unresolved expiry cannot
                # reconcile it, even if the client sends its response later.
                stale = db.execute("""SELECT 1 FROM tasks WHERE (batch_id IS NOT NULL OR type='StopTask')
                    AND result IS NULL AND offered IS NOT NULL AND retired IS NULL
                    AND expires>? AND expires<=? LIMIT 1""", (matched["created"], now)).fetchone()
                if stale:
                    matched = None
            if matched:
                kind, tid = matched["type"], matched["id"]
                msg = f"⏳ {LABELS[kind]}仍在等待处理{device_tag}。"
                if launch:
                    return {"text":msg+"\n"+self._batch(db, self._batch_rows(db,tid),now,"",show_uuid)["text"],
                            "batch_task_id":tid}
                query = "ss" if action=="screenshot" else action
                return {"text":msg+f"\n用 /maa result {query} 查看。"+uuid_line(tid),
                        "waiting_id":tid,"show_uuid":show_uuid}
            plan = self._recheck_candidate(db, now) if action=="heartbeat" else None
            ids=[str(uuid.uuid4()) for _ in kinds]
            if batch_id:
                ids[0] = batch_id
            for kind, tid in zip(kinds, ids):
                ttl=900 if launch else 60
                db.execute("INSERT INTO tasks(id,type,created,expires,batch_id,parent) VALUES(?,?,?,?,?,?)",
                           (tid,kind,now,now+ttl,ids[0] if launch else None,plan["parent"] if plan else None))
            if launch:
                items="\n".join(f"• {LABELS[k]}"+(f"（UUID：{tid}）" if show_uuid else "")
                                for k,tid in zip(kinds,ids))
                msg=f"✅ 已添加 {len(ids)} 项任务{device_tag}\n{items}\n等待 MAA 领取，结束后会发回执，结果明确时附截图。\n进度 /maa result start"
            else:
                symbol={"screenshot":"📸","heartbeat":"💓","stop":"🛑"}[action]
                query="ss" if action=="screenshot" else action
                note=f"已取消 {removed} 项待领取任务，正在确认停止状态，首次心跳仍忙时会自动复查一次。" if action=="stop" else "等待 MAA 响应。"
                msg=(f"{symbol} 已提交{LABELS[kinds[0]]}请求{device_tag}\n"
                     f"{note}用 /maa result {query} 查看。"+uuid_line(ids[0]))
            return {"text":msg,"ids":ids,"notify":launch,"show_uuid":show_uuid}

class DeviceRouter:
    """One shared route for authorized operators and enrolled MAA devices."""
    def __init__(self, config_path, cfg):
        root=config_path.resolve().parent
        extra=cfg.get("devices",{})
        if not isinstance(extra,dict) or len(extra)>7:
            raise ValueError("invalid devices")
        primary=cfg.get("alias","主设备")
        if primary in extra:
            raise ValueError("duplicate alias")
        specs={primary:cfg, **extra}
        self.control_token=cfg["control_token"]
        self.guard=threading.Lock()
        self.launch_guard=threading.Lock()
        self.root=self.active=primary
        self.revision = None
        self.names={}
        self.by_id={}
        self.db=root/"maa-routing.sqlite3"
        tokens=set()
        for name, obj in specs.items():
            if not self.valid_alias(name) or not isinstance(obj,dict):
                raise ValueError("invalid device entry")
            raw=obj["device"]
            token=obj["device_token"]
            if raw in self.by_id or token in tokens:
                raise ValueError("duplicate device or credential")
            key=("maa-state.sqlite3" if name==primary else
                 "maa-device-"+uuid.uuid5(uuid.NAMESPACE_OID,raw).hex+".sqlite3")
            self.by_id[raw]=Bridge(root/key,raw,token,self.control_token)
            self.names[name]=raw
            tokens.add(token)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            state=db.execute("SELECT value FROM settings WHERE name='routes'").fetchone()
            signature=dict(self.names)
            if state:
                data=json.loads(state[0])
                names=data.get("names",{})
                if (data.get("base")==signature and isinstance(names,dict)
                    and len(names)==len(signature) and set(names.values())==set(signature.values())
                    and all(self.valid_alias(n) for n in names)
                    and data.get("active") in names):
                    self.names,self.active=names,data["active"]
                    self.revision = data.get("revision")
            self.signature=signature
        if not isinstance(self.revision, str) or not TASK_UUID.fullmatch(self.revision):
            self.save(self.names, self.active)

    @staticmethod
    def valid_alias(name):
        return isinstance(name,str) and 1<=len(name)<=24 and all(c.isalnum() or c in "_-" for c in name)

    def save(self, names, active):
        revision = str(uuid.uuid4())
        with closing(sqlite3.connect(self.db, timeout=DB_TIMEOUT)) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES('routes',?)",
                       (json.dumps({"base":self.signature,"names":names,"active":active,"revision":revision}),))
        self.names, self.active, self.revision = names, active, revision

    @staticmethod
    def _level_request(body):
        request = body["level"]
        if (body.get("args") != "level" or "capture_after" in body or "batch_id" in body
                or not isinstance(request, dict) or request.get("op") not in ("target", "begin", "check", "end")):
            raise Problem(400, "无效关卡请求")
        op = request["op"]
        if op != "target":
            key = request.get("lease")
            if (not isinstance(request.get("device"), str) or not isinstance(request.get("revision"), str)
                    or not isinstance(key, str) or not TASK_UUID.fullmatch(key) or uuid.UUID(key).version != 4):
                raise Problem(400, "无效关卡请求")
        if op == "begin" and not isinstance(request.get("write"), bool):
            raise Problem(400, "无效关卡操作类型")
        if op == "end" and request.get("outcome") not in ("clean", "unknown", "verified"):
            raise Problem(400, "无效关卡确认状态")
        return request

    def request(self,path,auth,body):
        if path in ("/maa/getTask","/maa/reportStatus"):
            dev=body.get("device")
            bridge=self.by_id.get(dev) if isinstance(dev,str) else None
            if not bridge:
                raise Problem(403,"访问被拒绝")
            return bridge.request(path,auth,body)
        if path!="/control/command":
            raise Problem(404,"路由不存在")
        if not equals(auth,"Bearer "+self.control_token):
            raise Problem(403,"访问被拒绝")
        raw=body.get("args")
        if not isinstance(raw,str) or len(raw)>160:
            raise Problem(400,"无效命令参数")
        bits=raw.split()
        action=bits[0].casefold() if bits else ""
        with self.guard:
            current = self.by_id[self.names[self.active]]
            if "level" in body:
                return current.coordinate_level(self._level_request(body), self.active, self.revision)
            if action=="list" and len(bits)==1:
                return {"text":"🖥️ 已配置设备："+"、".join(n+("（当前）" if n==self.active else "") for n in self.names)}
            if action=="switch" and len(bits)==2:
                if bits[1] not in self.names: return {"text":"设备不存在，用 /maa list 查看。"}
                if bits[1] != self.active:
                    if current.level_lease():
                        return _level_error("busy")
                    self.save(self.names, bits[1])
                return {"text":"🖥️ 当前设备："+self.active}
            if action=="rename" and len(bits)==3:
                old,new=bits[1:]
                if old not in self.names or not self.valid_alias(new) or new in self.names:
                    return {"text":"设备不存在、名称冲突，或新名称不符合要求。"}
                if current.level_lease():
                    return _level_error("busy")
                names = dict(self.names)
                names[new] = names.pop(old)
                self.save(names, new if self.active == old else self.active)
                return {"text":"✅ 已重命名设备："+new}
            if action in ("bind","unbind"):
                return {"text":"出于安全考虑，请在本机桥接配置中添加或移除受信设备，不在 QQ 传设备凭据。"}
            active=self.active
            routes=tuple((name,self.by_id[raw_id]) for name,raw_id in self.names.items())
        if "capture_after" in body:
            for _,candidate in routes:
                capture=candidate.capture_after(body["capture_after"])
                if capture.get("ids"):
                    return capture
            return {"text":NOT_FOUND}
        bridge=dict(routes)[active]
        if action in ("start","linkstart") and "batch_id" in body:
            batch_id = body["batch_id"]
            if not isinstance(batch_id, str) or not TASK_UUID.fullmatch(batch_id):
                raise Problem(400, "无效批次编号")
            # Serialize keyed submissions across routes, without holding the
            # device selection lock or delaying MAA callbacks.
            if not self.launch_guard.acquire(timeout=DB_TIMEOUT):
                raise Problem(503, "启动请求繁忙")
            try:
                for name, other in routes:
                    if other is not bridge:
                        with closing(sqlite3.connect(other.db_path, timeout=DB_TIMEOUT)) as db:
                            if db.execute("SELECT 1 FROM tasks WHERE id=?", (batch_id.lower(),)).fetchone():
                                return other.command(body, device_name=name)
                return bridge.command(body, device_name=active)
            finally:
                self.launch_guard.release()
        reply=bridge.command(body,device_name=active)
        # Explicit UUIDs still resolve after switching devices, including when --uuid is present.
        if action=="result" and reply.get("text")==NOT_FOUND and any(TASK_UUID.fullmatch(v) for v in bits[1:]):
            for name,other in routes:
                if other is not bridge:
                    result=other.command(body,device_name=name)
                    if result.get("text")!=NOT_FOUND:
                        return result
        return reply

def make_server(host, port, bridge):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, fmt, *args):
            pass  # Do not print paths, tokens, or client payloads.

        def do_POST(self):
            try:
                lengths = self.headers.get_all("Content-Length") or []
                if len(lengths) != 1 or self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,8}", lengths[0]):
                    raise Problem(400, "需要有效 Content-Length")
                if self.headers.get_content_type() != "application/json":
                    raise Problem(415, "需要 JSON")
                length = int(lengths[0])
                limit = MAX_BODY if self.path == "/maa/reportStatus" else 65536
                if length > limit:
                    raise Problem(413, "请求过大")
                try:
                    data = json.loads(self.rfile.read(length))
                except (UnicodeError, ValueError, RecursionError):
                    raise Problem(400, "无效 JSON") from None
                if not isinstance(data, dict):
                    raise Problem(400, "需要 JSON 对象")
                result = bridge.request(self.path, self.headers.get("Authorization"), data)
                code = 200
            except Problem as e:
                code, result = e.code, {"error": str(e)}
            except sqlite3.Error:
                code, result = 503, {"error": "数据库暂不可用"}
            except TimeoutError:
                code, result = 408, {"error": "请求超时"}
            raw = json.dumps(result, ensure_ascii=False).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
    return ThreadingHTTPServer((host, port), Handler)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--port", default=2829, type=int)
    args = parser.parse_args()
    try:
        cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
        bridge = DeviceRouter(args.config, cfg)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error):
        parser.error("读取配置或状态库失败，请检查示例格式、文件权限及设备标识符。")
    with make_server("127.0.0.1", args.port, bridge) as server:
        print(f"MAA bridge: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

if __name__ == "__main__":
    main()
