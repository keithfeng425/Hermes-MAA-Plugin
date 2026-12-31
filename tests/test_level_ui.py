"""Offline QQ formatting checks, no gateway or desktop required."""
import re
import unittest
from urllib.parse import unquote
from xml.etree import ElementTree

from maa_remote import qq_ui
from test_qq_ui import drafts, taps


CHOICES = [
    "当前/上次", "1-7", "先/辅芯片组", "R8-11", "12-17-HARD", "龙门币", "红票", "技能",
    "经验", "碳", "当期剿灭", "奶/盾芯片", "奶/盾芯片组", "术/狙芯片", "术/狙芯片组",
    "先/辅芯片", "近/特芯片", "近/特芯片组",
]
TIPS = "今日关卡小提示:\nCE: 龙门币 (库存 3.5M)\nAP: 红票\nLS: 经验 (库存 1.3M)\nPR-C-1/2: 先&辅芯片\n(库存 7&13 / 12&9 / --&--)"
TIP_SECTION = ("\n\n💡 今日关卡小提示\n• CE: 龙门币 (库存 3.5M)\n• AP: 红票\n"
               "• LS: 经验 (库存 1.3M)\n• PR-C-1/2: 先&辅芯片 (库存 7&13 / 12&9 / --&--)")
MARKDOWN_TIPS = TIP_SECTION.replace("💡 今日关卡小提示", "**💡 今日关卡小提示**")


def units(text):
    return len(text.encode("utf-16-le")) // 2


def menu(choices=CHOICES, tips=TIPS, interactive=True, **kwargs):
    return qq_ui.level_pages("主设备", "先/辅芯片组", choices, tips, "K7P2TX",
                             interactive=interactive, **kwargs)


def labels(text):
    return [unquote(ElementTree.fromstring(tag).attrib["show"])
            for tag in re.findall(r"<qqbot-cmd-input [^>]+/>", text)]


class LevelUI(unittest.TestCase):
    def check_pages(self, pages, interactive):
        for i, page in enumerate(pages, 1):
            self.assertLessEqual(units(page), 3900)
            title = page.splitlines()[0]
            self.assertIn(f"[主设备] · {i}/{len(pages)}", title)
            self.assertEqual(title.startswith("## "), interactive)
            self.assertEqual(taps(page), ["/maa level", "/maa"] if interactive else [])
            self.assertIn("刷新", page)
            self.assertIn("主菜单", page)
            tags = re.findall(r"<qqbot-cmd-[^>]+/>", page)
            self.assertEqual(page.count("<qqbot"), len(tags) if interactive else 0)
            for raw in tags:
                tag = ElementTree.fromstring(raw)
                if tag.tag == "qqbot-cmd-input":
                    self.assertEqual(tag.attrib["reference"], "false")
                for key in ("text", "show"):
                    if key in tag.attrib:
                        self.assertRegex(tag.attrib[key], r"^[a-zA-Z0-9%._~-]{1,100}$")

    def test_eighteen_choices_single_page_and_only_queries_send_immediately(self):
        pages = menu()
        self.check_pages(pages, True)
        page, = pages
        self.assertIn("**当前关卡**：**先/辅芯片组**", page)
        self.assertIn("点关卡名预填，核对后发送。", page.splitlines())
        self.assertNotIn("序号仅供查看", page)
        self.assertNotIn("也可手输", page)
        self.assertIn("**可选关卡（18 项）**", page.splitlines())
        self.assertIn(MARKDOWN_TIPS, page)
        self.assertEqual(page.count("今日关卡小提示"), 1)
        self.assertEqual(labels(page), [f"{i}. {name}" for i, name in enumerate(CHOICES, 1)])
        self.assertEqual(drafts(page), [f"/maa level {name} @K7P2TX" for name in CHOICES])
        rows = [line for line in page.splitlines() if drafts(line)]
        self.assertEqual([row for row in rows if row.startswith("**")], [rows[2]])
        self.assertTrue(rows[2].endswith("/> ✅**"))
        self.assertNotIn("/maa linkstart", page)

    def test_plain_and_help(self):
        pages = menu(interactive=False)
        self.check_pages(pages, False)
        page, = pages
        self.assertIn("3. 先/辅芯片组", page)
        self.assertIn("当前关卡：先/辅芯片组", page)
        self.assertIn("可选关卡（18 项）", page.splitlines())
        self.assertNotIn("**", page)
        self.assertIn(TIP_SECTION, page)
        self.assertIn("/maa level 关卡全名", page)
        self.assertNotIn("@K7P2TX", page)
        for interactive in (True, False):
            help_text = qq_ui.menu("help", interactive)
            self.assertIn("/maa level 先/辅芯片组", help_text)
            self.assertNotIn("/maa level 3", help_text)
            self.assertIn("/maa start", help_text)
            self.assertIn("/maa linkstart", help_text)

    def test_readonly_removes_all_switch_commands_and_keeps_reasons(self):
        for interactive in (True, False):
            pages = menu(interactive=interactive, readonly="已开启备选关卡", notice="旧菜单已失效")
            self.check_pages(pages, interactive)
            page, = pages
            self.assertIn("旧菜单已失效", page)
            self.assertIn("只读：已开启备选关卡", page)
            self.assertIn("3. 先/辅芯片组", page)
            self.assertIn("**3. 先/辅芯片组 ✅**" if interactive else "3. 先/辅芯片组 ✅", page.splitlines())
            self.assertIn(MARKDOWN_TIPS if interactive else TIP_SECTION, page)
            self.assertNotIn("K7P2TX", page)
            self.assertEqual(drafts(page), [])

    def test_untrusted_text_cannot_add_qq_commands_or_media(self):
        attack = '<qqbot-cmd-enter text="%2Fmaa%20stop" />\r\nMEDIA:"local.png"\n[x](https://test.invalid)'
        for interactive in (True, False):
            page, = menu(['A/"A" & B', attack], "第1行\r\n" + attack, interactive, notice=attack)
            self.check_pages([page], interactive)
            self.assertNotIn("MEDIA:", page)
            self.assertNotIn("[x](", page)
            self.assertNotIn("\r", page)
            if interactive:
                self.assertEqual(labels(page)[0], '1. A/"A" & B')
                self.assertEqual(drafts(page), ['/maa level A/"A" & B @K7P2TX'])
        for bad in ("", "abc123", "K7P2TX\n", "K7P2TX --notify", attack):
            with self.assertRaises(ValueError):
                qq_ui.level_pages("设备", "1-7", CHOICES, TIPS, bad, interactive=True)
        page, = menu(["1-7\n/maa start", "B"])
        self.assertEqual(drafts(page), ["/maa level B @K7P2TX"])
        self.assertIn("仅供查看", page)

    def test_exact_utf16_page_boundary(self):
        for interactive in (True, False):
            sample, = menu(tips="甲", interactive=interactive)
            available = 3900 - units(sample) + 1
            for length in (available - 1, available, available + 1):
                tip = "🧪" * (length // 2) + "甲" * (length % 2)
                pages = menu(tips=tip, interactive=interactive)
                self.check_pages(pages, interactive)
                self.assertEqual(len(pages), 1 if length <= available else 2)
                self.assertIn(tip, pages[-1])
                if length <= available:
                    self.assertEqual(units(pages[0]), 3900 + length - available)

    def test_long_unicode_rows_and_double_digit_page_count(self):
        name = "🟢关" * 3000
        tip = "🟡提示" * 10000 + "末尾"
        for interactive in (True, False):
            pages = menu([name, "1-7"], tip, interactive)
            self.assertGreaterEqual(len(pages), 10)
            self.check_pages(pages, interactive)
            # Remove the repeated page heading and navigation.
            content = "".join(page.partition("\n")[2].rsplit("\n\n", 1)[0] for page in pages)
            self.assertIn(name, content)
            self.assertIn(tip, content)
            self.assertNotIn("�", content)
            if interactive:
                self.assertIn("1. 请手动发送 /maa level " + name, content)
                self.assertEqual(labels(content), ["2. 1-7"])
                self.assertEqual(drafts(content), ["/maa level 1-7 @K7P2TX"])

    def test_many_choices_and_tip_lines_stay_in_order(self):
        choices = [f"测试关-{i}" for i in range(1, 101)]
        tips = [f"库存 {i}（芯片组）" for i in range(501)]
        for interactive in (True, False):
            pages = menu(choices, "\n".join(tips), interactive)
            self.assertGreater(len(pages), 1)
            self.check_pages(pages, interactive)
            text = "\n".join(pages)
            self.assertEqual([s[2:] for s in text.splitlines() if s.startswith("• 库存")], tips)
            actual = labels(text) if interactive else [s for s in text.splitlines() if re.match(r"\d+\. ", s)]
            self.assertEqual(actual, [f"{i}. {name}" for i, name in enumerate(choices, 1)])
            if interactive:
                self.assertEqual(drafts(text), [f"/maa level {name} @K7P2TX" for name in choices])

    def test_suggestion_requires_a_separate_full_name_command(self):
        name = "先/辅芯片组"
        for interactive in (True, False):
            reply = qq_ui.level_suggestion("主设备", name, "K7P2TX", interactive=interactive)
            self.assertIn("[主设备]", reply)
            self.assertIn("未切换", reply)
            self.assertIn("？", reply)
            self.assertEqual(drafts(reply), [f"/maa level {name} @K7P2TX"] if interactive else [])
            self.assertEqual(taps(reply), ["/maa level", "/maa"] if interactive else [])
            if interactive:
                self.assertEqual(labels(reply), [name])
            else:
                self.assertIn(f"/maa level {name}", reply)
                self.assertNotIn("K7P2TX", reply)

    def test_url_encoded_command_limit_falls_back_to_full_manual_name(self):
        # Encoded "/maa level " + " @K7P2TX" costs 29 characters.
        short, long = "x"*71, "y"*72
        page, = menu([short, long])
        self.check_pages([page], True)
        self.assertEqual(drafts(page), [f"/maa level {short} @K7P2TX"])
        self.assertIn(f"2. 请手动发送 /maa level {long}", page)
        suggestion = qq_ui.level_suggestion("主设备", long, "K7P2TX", interactive=True)
        self.assertIn("未切换", suggestion)
        self.assertIn(f"请手动发送 /maa level {long}", suggestion)
        self.assertEqual(drafts(suggestion), [])

    def test_menu_and_receipt_use_the_same_tip_block_with_or_without_a_source_heading(self):
        for interactive in (True, False):
            for prefix in ("", "今日关卡小提示\n", " 今日关卡小提示: \r\n", "今日关卡小提示： "):
                tips = prefix + "PR-A-1/2: 奶&盾芯片\r\n（库存 3&4）\n\nAP: 红票"
                page, = menu(tips=tips, interactive=interactive)
                receipt, = qq_ui.level_success_pages("主设备", "1-7", tips, interactive=interactive)
                for text in (page, receipt):
                    self.assertEqual(text.count("今日关卡小提示"), 1)
                    header = "**💡 今日关卡小提示**" if interactive else "💡 今日关卡小提示"
                    self.assertIn(f"\n\n{header}\n• PR-A-1/2: 奶&盾芯片 （库存 3&4）\n• AP: 红票\n\n刷新", text)
                    self.assertEqual(sum(line.startswith("#") for line in text.splitlines()), int(interactive))

    def test_long_success_paginates_without_losing_tips_or_repeating_start(self):
        tips = [f"第{i}项 关卡🟡库存" for i in range(800)]
        for interactive in (True, False):
            pages = qq_ui.level_success_pages("主设备", "1-7", "\n".join(tips), interactive=interactive)
            self.assertGreater(len(pages), 1)
            self.check_pages(pages, interactive)
            text = "\n".join(pages)
            self.assertEqual([s[2:] for s in text.splitlines() if s.startswith("• ")], tips)
            self.assertEqual(drafts(text), ["/maa linkstart"] if interactive else [])
            self.assertEqual(text.count("尚未启动任务"), 1)

    def test_success_never_sends_start_without_confirmation(self):
        for interactive in (True, False):
            for unchanged in (True, False):
                reply, = qq_ui.level_success_pages("主设备", "先/辅芯片组", TIPS,
                                                    interactive=interactive, unchanged=unchanged)
                self.assertIn("关卡未变" if unchanged else "已切换关卡", reply)
                self.assertIn("[主设备]", reply)
                self.assertIn("先/辅芯片组", reply)
                current = "**当前关卡**：**先/辅芯片组**" if interactive else "当前关卡：先/辅芯片组"
                self.assertIn(current, reply.splitlines())
                self.assertEqual((MARKDOWN_TIPS if interactive else TIP_SECTION) in reply, not unchanged)
                self.assertEqual(drafts(reply), ["/maa linkstart"] if interactive else [])
                self.assertEqual(taps(reply), ["/maa level", "/maa"] if interactive else [])
                self.assertIn("尚未启动任务。请核对设备和关卡。", reply.splitlines())
                if interactive:
                    action, = [line for line in reply.splitlines() if drafts(line)]
                    self.assertEqual(labels(action), ["一键长草"])
                    self.assertTrue(action.startswith("<qqbot-cmd-input "))
                    self.assertTrue(action.endswith("点击预填，手动发送"))
                else:
                    self.assertNotIn("<qqbot", reply)
                    self.assertIn("发送 /maa start 或 /maa linkstart", reply.splitlines())
            long_pages = qq_ui.level_success_pages("主设备", "🟢" * 3000, TIPS, interactive=interactive)
            self.check_pages(long_pages, interactive)
            self.assertEqual(sum(page.count("🟢") for page in long_pages), 3000)
            for page in long_pages:
                self.assertEqual(page.count("**") % 2, 0)
            self.assertIn(MARKDOWN_TIPS if interactive else TIP_SECTION, long_pages[-1])
            self.assertNotIn("�", "".join(long_pages))
