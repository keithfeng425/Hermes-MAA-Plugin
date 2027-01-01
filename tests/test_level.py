"""Exercise the real command coordinator with an in-memory bridge, UI and QQ DM."""
import asyncio
import copy
from dataclasses import replace
import re
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

from maa_remote import level
from maa_remote.level_windows import Instance, LevelError, Unconfirmed


ALICE = ("qqbot", "a", "a")
BOB = ("qqbot", "b", "b")


class Levels(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = level.LevelService()
        self.allowed = {ALICE, BOB}
        self.route = dict(device="test-a", alias="甲", revision="v1", uncertain=False)
        self.instance = Instance("fixture/MAA.exe", 20, "12345678", 42, True, "test-a")
        self.view = dict(profile="default", task=1, mode="single", selector="normal", readonly="",
                         choices=["当前/上次", "1-7", "先/辅芯片组"], index=2, selected="1-7",
                         stage="1-7", tips="今日关卡小提示\nCE: 库存 300\n末行", status="read")
        self.ops, self.writes, self.pages = [], [], []
        self.rpc_hook = None
        self.sender = None
        self.locate = self._mock(level.windows, "locate", return_value=self.instance)
        self.ui = self._mock(level.windows, "run", side_effect=self.fake_ui)
        self.disk = self._mock(level.windows, "check_disk", return_value=True)
        self._mock(level, "asyncio", to_thread=asyncio.to_thread, sleep=AsyncMock())

    def _mock(self, obj, name, **kwargs):
        handle = patch.object(obj, name, **kwargs)
        self.addCleanup(handle.stop)
        return handle.start()

    def rpc(self, cfg, args, *, level):
        self.assertEqual(args, "level", "Level requests must never submit a game task")
        self.ops.append(level)
        if self.rpc_hook:
            response = self.rpc_hook(level)
            if response is not None:
                return response
        if level["op"] == "end":
            if level["outcome"] != "clean":
                self.route["uncertain"] = level["outcome"] == "unknown"
        return {"level": self.route.copy()}

    async def fake_ui(self, instance, expected=None, number=0):
        result = copy.deepcopy(self.view)
        if number:
            self.assertIsNotNone(expected)
            compared = ("profile", "task", "mode", "selector", "choices")
            if result["readonly"] or any(result[k] != expected[k] for k in compared):
                result["status"] = "changed"
            elif number == result["index"]:
                result["status"] = "unchanged"
            else:
                self.writes.append(number)
                result["status"] = "selected"
                self.view.update(index=number, unavailable=False, selected=result["choices"][number - 1],
                                 stage=["", "1-7", "PR-C-2"][number - 1])
        return result

    async def send(self, page, index, count):
        self.pages.append((page, index, count))
        if self.sender:
            return self.sender(index)
        return None if count == 1 else True

    async def cmd(self, command="level", who=ALICE, *, interactive=True, authorized=None):
        bits = command.strip().split(maxsplit=1)
        return await self.service.handle(bits, who, {}, interactive, self.rpc,
                                         authorized or self.allowed.__contains__, self.send,
                                         argument=bits[1] if len(bits) == 2 else "")

    def leases(self, op):
        return [entry for entry in self.ops if entry["op"] == op]

    async def test_qq_draft_only_switches_when_sent_and_confirms_twice(self):
        page = await self.cmd()
        self.assertIn("末行", page)
        commands = [unquote(s) for s in re.findall('<qqbot-cmd-input text="([^"]+)"', page)]
        self.assertEqual(self.writes, [])
        draft = next(s for s in commands if s.startswith("/maa level 先/辅芯片组 "))
        self.assertEqual(draft, f"/maa level 先/辅芯片组 @{self.service.menus[ALICE].token}")
        self.view["tips"] = "今日关卡小提示\nCE: 库存 400"
        reply = await self.cmd(draft.removeprefix("/maa "))
        self.assertIn("已切换关卡", reply)
        self.assertIn("先/辅芯片组", reply)
        self.assertIn("\n\n**💡 今日关卡小提示**\n• CE: 库存 400", reply)
        self.assertNotIn("库存 300", reply)
        self.assertIn("尚未启动", reply)
        self.assertGreaterEqual(self.ui.await_count, 3)  # read, select and independent readback
        self.assertEqual(self.writes, [3])
        self.assertEqual(self.disk.call_count, 2)
        self.assertEqual([e["write"] for e in self.leases("begin")], [False, True])
        self.assertEqual([e["outcome"] for e in self.leases("end")], ["clean", "verified"])
        leases = {e["lease"] for e in self.leases("begin")}
        self.assertEqual(len(leases), 2)
        self.assertEqual(leases, {e["lease"] for e in self.leases("check")})
        self.assertEqual(leases, {e["lease"] for e in self.leases("end")})
        self.assertIn("关卡未变", await self.cmd("level 先/辅芯片组"))
        self.assertEqual(self.writes, [3])
        self.assertIn("已切换关卡", await self.cmd("level 当前/上次"))  # empty raw stage code is valid
        self.assertEqual(self.view["stage"], "")

    async def test_missing_expired_foreign_and_restarted_menus_only_refresh(self):
        self.assertIn(level.REFRESH, await self.cmd("level 先/辅芯片组 @ABC123"))
        old = self.service.menus[ALICE].token
        await self.cmd()
        self.assertIn(level.REFRESH, await self.cmd("level 先/辅芯片组 @" + old))
        current = self.service.menus[ALICE].token
        self.assertIn(level.REFRESH, await self.cmd("level 先/辅芯片组 @" + current, BOB))
        self.assertEqual(self.service.menus[ALICE].token, current)
        self.service = level.LevelService()
        self.assertIn(level.REFRESH, await self.cmd("level 1-7 @" + current))
        self.assertTrue(all(not e["write"] for e in self.leases("begin")))
        self.assertFalse(self.writes)

    async def test_manual_exact_name_without_a_previous_menu_reads_before_writing(self):
        self.view["choices"][2] = "活动 A EX-3"
        reply = await self.cmd("level 活动 A EX-3", interactive=False)
        self.assertIn("已切换关卡", reply)
        self.assertIn("活动 A EX-3", reply)
        self.assertNotIn("qqbot-cmd", reply)
        self.assertEqual(self.writes, [3])
        self.assertEqual(len(self.ui.await_args_list[0].args), 1)
        self.assertEqual(self.disk.call_count, 2)

    async def test_exact_qq_name_preserves_internal_spaces_case_and_punctuation(self):
        name = "EX-3: A  B/C"
        self.view["choices"][2] = name
        page = unquote(await self.cmd())
        draft = f"/maa level {name} @{self.service.menus[ALICE].token}"
        self.assertIn(f'<qqbot-cmd-input text="{draft}"', page)
        self.assertIn("已切换关卡", await self.cmd(draft.removeprefix("/maa ")))
        self.assertEqual(self.writes, [3])

    async def test_normalization_and_token_typos_cannot_authorize_a_switch(self):
        name = "EX-3: A  B/C"
        self.view["choices"][2] = name
        await self.cmd()
        for typo in ["ＥＸ-３: A  B/C", "ex-3: A  B/C", "EX-3： A  B/C", "EX-3: A B/C",
                     "EX-3: A  B／C", "EX－3: A  B/C", name + " @bad", name + " @"]:
            with self.subTest(typo=typo):
                reply = await self.cmd("level " + typo, interactive=False)
                self.assertIn(name, reply)
                self.assertNotIn("已切换关卡", reply)
                self.assertFalse(self.writes)

    async def test_numeric_text_is_a_name_not_a_position(self):
        await self.cmd()
        await self.cmd("level 3")
        self.assertFalse(self.writes)
        self.service = level.LevelService()
        self.view["choices"][0] = "3"
        self.assertIn("已切换关卡", await self.cmd("level 3"))
        self.assertEqual(self.writes, [1])

    async def test_near_match_suggests_a_name_and_never_selects_it(self):
        reply = await self.cmd("level 先/辅芯片", interactive=False)
        self.assertIn("先/辅芯片组", reply)
        self.assertNotIn("已切换", reply)
        self.assertFalse(self.writes)
        self.assertNotIn("末行", reply)
        self.assertFalse(any(event["write"] for event in self.leases("begin")))

    async def test_wrong_final_character_prefers_same_length_and_no_input_is_rewritten(self):
        self.view["choices"] = ["先/辅芯片", "1-7", "先/辅芯片组", "近/特芯片组"]
        reply = await self.cmd("level 先/辅芯片組", interactive=False)
        self.assertIn("/maa level 先/辅芯片组", reply)
        self.assertFalse(self.writes)

    async def test_first_manual_name_cannot_cross_a_route_switch(self):
        def switch(request):
            if request["op"] == "end":
                self.route.update(device="test-b", revision="v2")
        self.rpc_hook = switch
        self.assertIn(level.REFRESH, await self.cmd("level 先/辅芯片组"))
        self.assertFalse(self.writes)

    async def test_interactive_suggestion_needs_manual_confirmation(self):
        page = unquote(await self.cmd("level 先/辅芯片"))
        drafts = re.findall('<qqbot-cmd-input text="([^"]+)"', page)
        self.assertEqual(len(drafts), 1)
        self.assertRegex(drafts[0], r"^/maa level 先/辅芯片组 @[A-Z0-9]{6}$")
        self.assertFalse(self.writes)
        self.assertIn("已切换关卡", await self.cmd(drafts[0].removeprefix("/maa ")))
        self.assertEqual(self.writes, [3])

    async def test_duplicate_names_and_fresh_readonly_menu_cannot_write(self):
        self.view["choices"].append("先/辅芯片组")
        self.assertNotIn("已切换", await self.cmd("level 先/辅芯片组"))
        self.assertFalse(self.writes)
        self.service = level.LevelService()
        self.view["choices"].pop()
        self.view.update(mode="weekly", readonly="每周计划仅供查看")
        self.assertIn("仅供查看", await self.cmd("level 先/辅芯片组"))
        self.assertFalse(self.writes)

    async def test_invalid_arguments_never_reach_bridge_or_gui(self):
        for bad in ["@ABC123", "1-7\n/maa start", "活动\t任务", "关" * 2049]:
            with self.subTest(bad=bad):
                self.assertIn(level.USAGE, await self.cmd("level " + bad))
        self.assertFalse(self.ops)
        self.ui.assert_not_awaited()

    async def test_target_rename_switch_back_and_process_replacement(self):
        await self.cmd()
        for change in (dict(alias="乙"), dict(device="test-b"), dict(revision="v2")):
            self.route.update(change)
            reply = await self.cmd("level 先/辅芯片组")
            self.assertIn(level.REFRESH, reply)
            self.assertIn("末行", reply)
            self.assertFalse(self.leases("begin")[-1]["write"])
        self.locate.return_value = replace(self.instance, started="12345679")
        self.assertIn(level.REFRESH, await self.cmd("level 先/辅芯片组"))
        self.assertEqual(len(self.ui.call_args.args), 1)
        self.assertFalse(self.writes)

    async def test_device_change_during_acquisition_retries_read_only(self):
        await self.cmd()

        def changed(req):
            if req["op"] == "begin" and req["write"]:
                self.route.update(device="test-b", alias="乙", revision="v2")
                return {"level_error": "changed"}

        self.rpc_hook = changed
        reply = await self.cmd("level 先/辅芯片组")
        self.assertIn(level.REFRESH, reply)
        self.assertIn("乙", reply)
        self.assertEqual([e["write"] for e in self.leases("begin")], [False, True, False])
        self.assertFalse(self.writes)

    async def test_config_order_and_mode_changes_show_new_list(self):
        await self.cmd()
        for change in [dict(profile="新配置"), dict(task=2), dict(selector="new"),
                       dict(choices=["先/辅芯片组", "1-7", "当前/上次"]),
                       dict(mode="multi", readonly="多关卡计划", index=0, selected="1-7 → 当前/上次")]:
            self.view.update(change)
            reply = await self.cmd("level 先/辅芯片组")
            self.assertIn(level.CHANGED, reply)
            self.assertIn("末行", reply)
            self.assertEqual(self.service.menus[ALICE].view["choices"], self.view["choices"])
        self.assertNotIn("qqbot-cmd-input", reply)
        self.assertIn("仅供查看", await self.cmd("level 当前/上次"))
        self.assertFalse(self.leases("begin")[-1]["write"])
        self.assertFalse(self.writes)

    async def test_old_bridge_busy_and_setup_failure(self):
        self.rpc_hook = lambda req: {"text": "旧版帮助"}
        self.assertIn("升级", await self.cmd())
        self.rpc_hook = lambda req: ({"level_error": "busy", "text": "队列忙"} if req["op"] == "begin" else None)
        self.assertIn("队列忙", await self.cmd())
        self.rpc_hook = None
        self.locate.side_effect = LevelError("找不到本机 MAA")
        self.assertIn("找不到", await self.cmd())
        self.assertEqual(self.leases("end")[-1]["outcome"], "clean")
        self.assertFalse(self.service.menus)
        self.ui.assert_not_awaited()

    async def test_incomplete_or_ambiguous_data_never_creates_a_menu(self):
        baseline = self.view
        for bad in [dict(tips=""), dict(index=5), dict(index=0), dict(choices=[]),
                    dict(index=0, unavailable=True, stage="", selected="AP"),
                    dict(index=0, unavailable=True, stage="AP", selected="CE"),
                    dict(index=0, unavailable="yes", stage="AP", selected="AP"),
                    dict(unavailable=True), dict(unavailable=True, index=0, mode="weekly"),
                    dict(selected="其他"), dict(choices=["", "1-7"]), dict(mode="manual")]:
            self.view = {**baseline, **bad}
            self.assertIn("不完整", await self.cmd())
            self.assertNotIn(ALICE, self.service.menus)

    async def test_hidden_yesterday_keeps_today_menu_writable_without_autoselection(self):
        self.view.update(index=0, unavailable=True, stage="AP", selected="AP")
        page = await self.cmd()
        self.assertIn("**红票（今日不可选）**", page)
        self.assertIn("末行", page)
        self.assertNotIn("✅", page)
        self.assertNotIn("只读", page)
        commands = [unquote(s) for s in re.findall('<qqbot-cmd-input text="([^"]+)"', page)]
        token = self.service.menus[ALICE].token
        self.assertEqual(commands, [f"/maa level {name} @{token}" for name in self.view["choices"]])
        self.assertEqual(self.writes, [])
        reply = await self.cmd(commands[2].removeprefix("/maa "))
        self.assertIn("已切换关卡", reply)
        self.assertIn("先/辅芯片组", reply)
        self.assertNotIn("不可选", reply)
        self.assertEqual(self.writes, [3])
        self.assertEqual(self.disk.call_count, 2)
        self.assertIn("✅", await self.cmd())

    async def test_day_change_invalidates_old_draft_even_if_target_is_still_available(self):
        self.view.update(index=4, selected="红票", stage="AP")
        self.view["choices"].append("红票")
        await self.cmd()
        token = self.service.menus[ALICE].token
        self.view["choices"].pop()
        self.view.update(index=0, selected="AP", unavailable=True)
        page = await self.cmd(f"level 1-7 @{token}")
        self.assertIn("列表或配置已变化", page)
        self.assertIn("红票（今日不可选）", page)
        self.assertNotIn("已切换", page)
        self.assertFalse(self.writes)
        self.assertIn("已切换关卡", await self.cmd("level 1-7"))

    async def test_hidden_stage_codes_are_display_only(self):
        for code, label in [("PR-D-2", "近/特芯片组"), ("PR-C-1", "先/辅芯片"), ("EV-99", "EV-99")]:
            self.view.update(index=0, unavailable=True, selected=code, stage=code)
            self.assertIn(label + "（今日不可选）", await self.cmd(interactive=False))
        self.view.update(mode="weekly", readonly="每周计划")
        self.assertNotIn("qqbot-cmd-input", await self.cmd())
        self.assertIn("仅供查看", await self.cmd("level 1-7"))
        self.assertFalse(self.writes)

    async def test_hidden_readback_cannot_verify_interrupted_write(self):
        await self.cmd()
        hidden = dict(self.view, index=0, unavailable=True, selected="AP", stage="AP")
        self.ui.side_effect = [dict(self.view, status="selected"), hidden, hidden]
        self.assertIn(level.UNKNOWN, await self.cmd("level 先/辅芯片组"))
        page = await self.cmd()
        self.assertIn("红票（今日不可选）", page)
        self.assertIn("只读", page)
        self.assertNotIn("qqbot-cmd-input", page)
        self.assertTrue(self.route["uncertain"])
        self.disk.assert_not_called()

    async def test_failed_or_revoked_multipart_delivery_invalidates_old_token(self):
        await self.cmd()
        old = self.service.menus[ALICE].token
        self.view["tips"] += "\n数据" * 4200
        self.pages.clear()
        self.sender = lambda i: i == 0
        self.assertIn("未完整", await self.cmd())
        self.assertEqual(len(self.pages), 2)
        self.assertNotIn(ALICE, self.service.menus)
        self.pages.clear()

        def revoke(index):
            self.allowed.remove(ALICE)
            return True

        self.sender = revoke
        self.assertIn(level.REVOKED, await self.cmd("level 先/辅芯片组 @" + old))
        self.assertEqual(len(self.pages), 1)
        self.assertFalse(self.writes)
        self.assertNotIn(ALICE, self.service.menus)

    async def test_long_receipt_uses_readback_and_failed_delivery_never_repeats_switch(self):
        await self.cmd()
        self.pages.clear()
        self.view["tips"] = "今日关卡小提示：\n" + "库存数据\n" * 1200
        self.sender = lambda i: i == 0
        reply = await self.cmd("level 先/辅芯片组")
        self.assertIn("换关回执未完整发送", reply)
        self.assertEqual(self.writes, [3])
        self.assertEqual(self.view["stage"], "PR-C-2")
        self.assertEqual(len(self.pages), 2)
        self.assertIn("已切换关卡", self.pages[0][0])
        self.assertNotIn(ALICE, self.service.menus)

    async def test_long_delivery_and_route_change_between_pages(self):
        self.view["tips"] += "\n数据" * 3300
        self.assertEqual(await self.cmd(), "")
        token = self.service.menus[ALICE].token
        self.assertGreater(len(self.pages), 1)
        self.assertEqual([i for _, i, _ in self.pages], list(range(len(self.pages))))
        self.assertEqual(sum(page.count("数据") for page, _, _ in self.pages), 3300)
        self.assertIn("@" + token, unquote(self.pages[0][0]))
        self.pages.clear()

        def moved(index):
            self.route["revision"] = "moved"
            return True

        self.sender = moved
        self.assertIn("设备已变化", await self.cmd())
        self.assertEqual(len(self.pages), 1)
        self.assertNotIn(ALICE, self.service.menus)

    async def test_lost_selection_response_is_never_retried_and_recovers_readonly(self):
        await self.cmd()

        async def lost(instance, expected, number):
            await self.fake_ui(instance, expected, number)
            raise Unconfirmed("test response lost")

        self.ui.side_effect = lost
        self.assertIn(level.UNKNOWN, await self.cmd("level 先/辅芯片组"))
        self.assertTrue(self.route["uncertain"])
        self.assertNotIn(ALICE, self.service.menus)
        self.ui.side_effect = self.fake_ui
        reply = await self.cmd("level 1-7")
        self.assertIn("本次仅查询", reply)
        self.assertIn("先/辅芯片组", reply)
        self.assertEqual(self.writes, [3])
        self.assertEqual(self.disk.call_count, 2)
        self.assertFalse(self.route["uncertain"])
        self.assertFalse(self.leases("begin")[-1]["write"])

    async def test_wrong_readback_or_unstable_disk_never_reports_success(self):
        await self.cmd()
        self.ui.side_effect = [dict(self.view, status="selected"), self.view]
        self.assertIn(level.UNKNOWN, await self.cmd("level 先/辅芯片组"))
        self.assertEqual(self.leases("end")[-1]["outcome"], "unknown")
        self.ui.side_effect = self.fake_ui
        await self.cmd()
        self.disk.side_effect = [True, False]
        self.assertIn(level.UNKNOWN, await self.cmd("level 先/辅芯片组"))
        self.assertEqual(self.leases("end")[-1]["outcome"], "unknown")
        self.assertNotIn(ALICE, self.service.menus)

    async def test_access_revoked_while_waiting_for_check_prevents_selection(self):
        await self.cmd()

        def revoked(req):
            if req["op"] == "check":
                self.allowed.remove(ALICE)

        self.rpc_hook = revoked
        self.assertIn(level.REVOKED, await self.cmd("level 先/辅芯片组"))
        self.assertFalse(self.writes)
        self.assertEqual(self.leases("end")[-1]["outcome"], "clean")

    async def test_manual_selection_checks_access_after_fresh_read(self):
        async def revoke_on_read(instance, expected=None, number=0):
            if not number:
                self.allowed.discard(ALICE)
            return await self.fake_ui(instance, expected, number)

        self.ui.side_effect = revoke_on_read
        self.assertIn(level.REVOKED, await self.cmd("level 先/辅芯片组"))
        self.assertFalse(self.writes)
        self.assertFalse(self.service.menus)

    async def test_lost_release_response_does_not_retry_selection(self):
        await self.cmd()

        def lost(req):
            if req["op"] == "end":
                raise TimeoutError("sensitive path")

        self.rpc_hook = lost
        reply = await self.cmd("level 先/辅芯片组")
        self.assertIn(level.UNKNOWN, reply)
        self.assertNotIn("sensitive path", reply)
        self.assertEqual(self.writes, [3])
        self.assertFalse(self.service.menus)

    async def test_failed_access_check_cannot_leave_a_stuck_request(self):
        await self.cmd()

        def unavailable(identity):
            raise OSError("private path")

        self.assertNotIn("private path", await self.cmd(authorized=unavailable))
        self.assertNotIn(ALICE, self.service.pending)
        self.assertIn("末行", await self.cmd())

    async def test_duplicate_command_and_cancellation_during_selection(self):
        await self.cmd()
        entered = asyncio.Event()

        async def slow(instance, expected, number):
            entered.set()
            await asyncio.Event().wait()

        self.ui.side_effect = slow
        task = asyncio.create_task(self.cmd("level 先/辅芯片组"))
        await asyncio.wait_for(entered.wait(), timeout=3)
        self.assertIn("正在处理", await self.cmd("level 先/辅芯片组"))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.leases("end")[-1]["outcome"], "unknown")
        self.assertEqual(len(self.leases("begin")), 2)
        self.assertNotIn(ALICE, self.service.pending)
        self.assertNotIn(ALICE, self.service.menus)
