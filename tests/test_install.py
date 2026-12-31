import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import install
from bridge import DeviceRouter
from maa_remote import _operators


class FirstInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "新建 Profile"
        self.home.mkdir()
        self.config = self.home / "config.yaml"
        self.config.write_text("plugins: {}\n", encoding="utf-8")
        self.plugin = self.home / "plugins/maa_remote"
        self.data = self.home / "maa-remote-data"

    def run_install(self, location="", device="device-one", user="qq-user"):
        log = io.StringIO()
        with contextlib.redirect_stdout(log), patch("builtins.input", side_effect=[device, user, location]):
            install.install(self.config)
        return log.getvalue()

    def test_default_install_and_credentials(self):
        log = self.run_install()
        cfg = self.data / "bridge.local.json"
        bridge = json.loads(cfg.read_text(encoding="utf-8"))
        settings = json.loads((self.plugin / "settings.local.json").read_text(encoding="utf-8"))
        self.assertEqual(DeviceRouter(cfg, bridge).names, {"主设备": "device-one"})
        self.assertEqual(_operators(settings), {("qqbot", "qq-user", "qq-user")})
        self.assertEqual(settings["level_devices"], {})
        self.assertEqual(settings["control_token"], bridge["control_token"])
        self.assertNotEqual(bridge["control_token"], bridge["device_token"])
        for field in ("control_token", "device_token"):
            self.assertNotIn(bridge[field], log)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "plugins: {}\n")
        for src in (install.ROOT / "maa_remote").iterdir():
            if src.suffix in (".py", ".ps1", ".yaml"):
                self.assertEqual(src.read_bytes(), (self.plugin / src.name).read_bytes())
        self.assertEqual((self.data / "bridge.py").read_bytes(), (install.ROOT / "bridge.py").read_bytes())

    def test_opt_in_with_quoted_exe_and_no_reinstall(self):
        exe = self.home / "MAA.exe"
        exe.touch()
        self.run_install(f'"{exe}"')
        path = self.plugin / "settings.local.json"
        original = path.read_bytes()
        self.assertEqual(json.loads(original)["level_devices"],
                         {"device-one": {"exe": str(exe), "navigate": True}})
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.run_install()
        self.assertEqual(path.read_bytes(), original)

    def test_invalid_input_and_existing_data_leave_profile_intact(self):
        for args in ({"device": " "}, {"user": ""}, {"location": "MAA.exe"}):
            with self.assertRaises(ValueError):
                self.run_install(**args)
        self.assertEqual(list(self.home.iterdir()), [self.config])
        self.data.mkdir()
        with self.assertRaisesRegex(ValueError, "未覆盖"):
            self.run_install()
        self.assertFalse(self.plugin.exists())
        self.assertFalse(list(self.data.iterdir()))
