"""Check the adapter preparation CLI using local files and Git. No Hermes import."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(sys.argv[1]).resolve()


def smoke(root):
    # Simulate a Windows checkout (including spaces and CRLF patch bytes).
    tool = root / "prepare_qqbot.py"
    tool.write_bytes((ROOT / "compat" / tool.name).read_bytes())
    patch = root / "qqbot-plain-devices.patch"
    patch.write_bytes((ROOT / "compat" / patch.name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    source = root / "qqbot"
    source.mkdir()
    for path in [SOURCE / "plugin.yaml", *SOURCE.glob("*.py")]:
        (source / path.name).write_bytes(path.read_bytes())
    (source / "settings.local.json").write_text("dummy", encoding="utf8")
    target = source / "adapter.py"
    original = target.read_bytes().replace(b"\r\n", b"\n")
    env = dict(os.environ, TEMP=str(root), TMP=str(root), TMPDIR=str(root),
               GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="true")

    def run(folder, *flags, reject=None):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(tool), str(folder), *flags],
                                cwd=root, capture_output=True, encoding="utf8", env=env)
        if reject is not None:
            assert result.returncode and reject in result.stderr and not result.stdout, result.stderr
            return
        assert result.returncode == 0, result.stderr
        out = Path(result.stdout.strip()).resolve()
        assert out.is_relative_to(root) and out != folder
        assert not (out / "settings.local.json").exists()
        return out

    for newline in (b"\n", b"\r\n"):
        raw = original.replace(b"\n", newline)
        target.write_bytes(raw)
        candidate = run(source)
        changed = (candidate / "adapter.py").read_bytes()
        assert changed == changed.replace(b"\r\n", b"\n").replace(b"\n", newline)
        assert hashlib.sha256(changed.replace(b"\r\n", b"\n")).hexdigest() == (
            "b2156605b9703d90d0165cb3b4e943e383fb72cbab3afab719b1543a4cc39554")
        run(candidate, reject="已处于目标版本")
        restored = run(candidate, "--reverse")
        assert (restored / "adapter.py").read_bytes() == raw == target.read_bytes()
        assert (candidate / "adapter.py").read_bytes() == changed
        print("PASS", repr(newline), "apply, isolation, duplicate refusal, exact rollback")
    target.write_bytes(original.replace(b"\n", b"\r\n", 1))
    run(source, reject="换行不一致")
    target.write_bytes(original + b"# local edit\n")
    run(source, reject="与已验证版本不一致")
    target.write_bytes(original)
    manifest = source / "plugin.yaml"
    manifest.write_bytes(manifest.read_bytes().replace(b"version: 2.0.0", b"version: 2.0.1"))
    run(source, reject="需要 qqbot 2.0.0")
    manifest.write_bytes((SOURCE / "plugin.yaml").read_bytes())
    patch.write_bytes(patch.read_bytes() + b"\n")
    run(source, reject="补丁校验失败")
    print("PASS mixed endings, source drift, version mismatch and patch drift rejected")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    with tempfile.TemporaryDirectory(prefix="qq compat test ") as tmp:
        smoke(Path(tmp))
