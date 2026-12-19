"""Build a separate QQ adapter copy. Never install it or write to the source."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


PATCH = Path(__file__).with_name("qqbot-plain-devices.patch")
BEFORE = "95f2d46b37dd3b7e8f94edd10e1b132dbc5ed5882175d17179dec80c72774f1f"
AFTER = "b2156605b9703d90d0165cb3b4e943e383fb72cbab3afab719b1543a4cc39554"
PATCH_SHA = "36f66b764a409c1bf2600b8f03f5e2cd296a1225d214a095fc2c3b26c84f584b"
MODULES = ("__init__", "chunked_upload", "constants", "crypto", "gateway_env",
           "keyboards", "onboard", "register", "send", "utils")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(source, reverse=False):
    manifest = (source / "plugin.yaml").read_bytes()
    meta = manifest.decode("utf-8-sig").replace("\r\n", "\n")
    for key, expected in (("name", "qqbot"), ("version", "2.0.0")):
        if re.findall(rf"^{key}:[ \t]*(.*)$", meta, re.M) != [expected]:
            raise ValueError("需要 qqbot 2.0.0 的原始 plugin.yaml")
    raw = (source / "adapter.py").read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    crlf = raw != lf
    if b"\r" in lf or (crlf and lf.replace(b"\n", b"\r\n") != raw):
        raise ValueError("adapter.py 换行不一致")
    start, end = (AFTER, BEFORE) if reverse else (BEFORE, AFTER)
    if sha(lf) == end:
        raise ValueError("已处于目标版本，无需重复应用")
    if sha(lf) != start:
        raise ValueError("adapter.py 与已验证版本不一致")
    patch = PATCH.read_bytes().replace(b"\r\n", b"\n")
    if sha(patch) != PATCH_SHA:
        raise ValueError("补丁校验失败")
    modules = {name: (source / (name + ".py")).read_bytes() for name in MODULES}
    with tempfile.TemporaryDirectory(prefix="maa-qq-check-") as tmp:
        target = Path(tmp) / "qqbot" / "adapter.py"
        target.parent.mkdir()
        target.write_bytes(lf)
        command = ["git", "-c", "core.autocrlf=false", "apply", "--no-index"]
        if reverse:
            command.append("--reverse")
        for flags in (["--check"], []):
            subprocess.run(command + flags, cwd=tmp, input=patch, check=True)
        result = target.read_bytes()
        if sha(result) != end:
            raise ValueError("输出校验失败")
    if crlf:
        result = result.replace(b"\n", b"\r\n")
    root = Path(tempfile.mkdtemp(prefix="maa-qq-candidate-"))
    folder = root / "hermes" / "plugins" / "qqbot"
    folder.mkdir(parents=True)
    for name, data in modules.items():
        (folder / (name + ".py")).write_bytes(data)
    (folder / "plugin.yaml").write_bytes(manifest)
    (folder / "adapter.py").write_bytes(result)
    if (folder / "adapter.py").read_bytes() != result:
        raise ValueError("落盘校验失败")
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="qqbot 插件目录")
    parser.add_argument("--reverse", action="store_true", help="从补丁版生成原版副本")
    parser.add_argument("--smoke", action="store_true", help="使用当前 Hermes Python 测试候选副本")
    args = parser.parse_args()
    if args.reverse and args.smoke:
        parser.error("还原的原版未修复设备名，请单独验证其原始哈希")
    folder = prepare(args.source, args.reverse)
    data = (folder / "adapter.py").read_bytes()
    print("adapter.py SHA-256", sha(data), "CRLF" if b"\r\n" in data else "LF", file=sys.stderr)
    if args.smoke:
        env = dict(os.environ, LOCALAPPDATA=str(folder.parents[2]), HERMES_DISABLE_LAZY_INSTALLS="1",
                   UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never", PIP_NO_INDEX="1", PYTHONOPTIMIZE="")
        smoke = PATCH.parents[1] / "tests" / "smoke_qq_devices.py"
        subprocess.run([sys.executable, "-B", "-X", "utf8", str(smoke)], env=env,
                       stdout=sys.stderr, check=True)
    print(folder)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
