"""First install for one Windows Hermes profile. Does not start any service."""
import argparse
import json
from pathlib import Path
import secrets
import shutil
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
PLUGIN_FILES = ("plugin.yaml", "__init__.py", "qq_ui.py", "level.py", "level_windows.py", "maa_level.ps1")


def write_config(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def install(config):
    if config.name.lower() != "config.yaml" or not config.is_file():
        raise ValueError("请传入 hermes config path 返回的 config.yaml 路径。")
    home = config.absolute().parent
    plugin = home / "plugins" / "maa_remote"
    data = home / "maa-remote-data"
    for folder in (plugin, data):
        if folder.exists() or folder.is_symlink():
            raise ValueError(f"{folder} 已存在，未覆盖。升级请看 GUIDE.md。")

    bridge = json.loads((ROOT / "bridge.example.json").read_text(encoding="utf-8-sig"))
    settings = json.loads((ROOT / "maa_remote/settings.example.json").read_text(encoding="utf-8-sig"))
    print(f"Hermes 配置目录：{home}")
    device = input("MAA 设备标识符：").strip()
    user = input("QQ 私聊 /whoami 显示的用户 ID：").strip()
    if not device or len(device) > 200 or not user:
        raise ValueError("请核对设备标识符和用户 ID。")
    location = input("允许自动打开理智作战面板时，请输入 MAA.exe 完整路径（回车跳过选关）：").strip().strip('"')
    if location:
        exe = Path(location)
        if not exe.is_absolute() or exe.name.lower() != "maa.exe" or not exe.is_file():
            raise ValueError("请填写已安装的 MAA.exe 完整路径，或留空。")
        settings["level_devices"] = {device: {"exe": str(exe), "navigate": True}}
    bridge.update(device=device, device_token=secrets.token_urlsafe(32), control_token=secrets.token_urlsafe(32))
    settings["control_token"] = bridge["control_token"]
    settings["operators"] = [{"platform": "qqbot", "user_id": user, "chat_id": user}]

    # Prepare every file before exposing the new plugin to Hermes.
    with TemporaryDirectory(dir=home, prefix="maa-install-") as temp:
        stage = Path(temp)
        (stage / "plugin").mkdir()
        (stage / "data").mkdir()
        for name in PLUGIN_FILES:
            shutil.copyfile(ROOT / "maa_remote" / name, stage / "plugin" / name)
        shutil.copyfile(ROOT / "bridge.py", stage / "data/bridge.py")
        write_config(stage / "plugin/settings.local.json", settings)
        write_config(stage / "data/bridge.local.json", bridge)
        plugin.parent.mkdir(exist_ok=True)
        (stage / "data").rename(data)
        (stage / "plugin").rename(plugin)
    print(f"已安装插件：{plugin}")
    print(f"桥接配置：{data / 'bridge.local.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="首次安装 Hermes MAA 插件和本机桥接")
    parser.add_argument("config", type=Path, help="hermes config path 返回的文件路径")
    try:
        install(parser.parse_args().config)
    except (ValueError, OSError, EOFError) as exc:
        parser.exit(1, f"安装未完成：{exc}\n")
