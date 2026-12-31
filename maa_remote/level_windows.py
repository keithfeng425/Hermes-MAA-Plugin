"""Local GUI access, scoped to one explicitly enrolled Windows executable."""
import asyncio
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time


class LevelError(Exception):
    """Only pass fixed, operator-safe messages to the chat."""


class Unconfirmed(LevelError):
    """The UI may already have accepted a selection."""


@dataclass(frozen=True)
class Instance:
    exe: str
    pid: int
    started: str
    hwnd: int
    navigate: bool
    device: str


def _process_identity(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wt.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        raise LevelError("无法访问 MAA 进程，请检查运行账号和权限。")
    try:
        started, end, system, user = (ctypes.c_ulonglong() for _ in range(4))
        if not kernel.GetProcessTimes(wt.HANDLE(handle), ctypes.byref(started), ctypes.byref(end),
                                      ctypes.byref(system), ctypes.byref(user)):
            raise LevelError("无法确认 MAA 的启动时间。")
        sessions = [wt.DWORD(), wt.DWORD()]
        if (not all(kernel.ProcessIdToSessionId(p, ctypes.byref(s))
                    for p, s in zip((pid, os.getpid()), sessions))
                or not sessions[0].value or sessions[0].value != sessions[1].value):
            raise LevelError("请让 Hermes Gateway 与 MAA 运行在同一 Windows 登录会话。")
        return str(started.value)
    finally:
        kernel.CloseHandle(wt.HANDLE(handle))


def _window(pid):
    user = ctypes.WinDLL("user32", use_last_error=True)
    found = []

    def owner(hwnd):
        value = wt.DWORD()
        user.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(value))
        return value.value

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def visit(hwnd, _):
        if owner(hwnd) == pid:
            title = ctypes.create_unicode_buffer(1024)
            user.GetWindowTextW(wt.HWND(hwnd), title, len(title))
            if re.search(r"\bMAA\s*-\s*v\d+\.", title.value):
                found.append(hwnd)
        return True

    if not user.EnumWindows(visit, 0) or len(found) != 1:
        raise LevelError("无法唯一定位此设备的 MAA 主窗口，请检查是否已启动并完成初始化。")
    hwnd = found[0]
    handle = wt.HWND(hwnd)
    if not user.IsWindowVisible(handle) or user.IsIconic(handle):
        if owner(hwnd) != pid:
            raise LevelError("MAA 窗口已变化，请重新查询。")
        user.ShowWindowAsync(handle, 9)  # SW_RESTORE, including a hidden tray window
        for _ in range(30):
            time.sleep(.1)
            if owner(hwnd) == pid and user.IsWindowVisible(handle) and not user.IsIconic(handle):
                break
        else:
            raise LevelError("未能恢复此设备的 MAA 窗口，请检查托盘状态。")
    if owner(hwnd) != pid or not user.IsWindowEnabled(handle):
        raise LevelError("MAA 窗口不可操作，请检查弹窗后重新查询。")
    return hwnd


def locate(config, device):
    enrolled = config.get("level_devices", {})
    entry = enrolled.get(device) if isinstance(enrolled, dict) else None
    if not isinstance(entry, dict) or not entry.get("exe"):
        raise LevelError("当前设备未配置本机选关，请在插件 settings.local.json 中设置 level_devices。")
    if os.name != "nt":
        raise LevelError("选关需要 Windows 桌面版 MAA 和同机的 Hermes Gateway。")
    try:
        import psutil
    except ImportError:
        raise LevelError("Gateway 的 Python 环境缺少 psutil，无法识别 MAA 进程。") from None
    name = entry["exe"]
    navigate = entry.get("navigate", False)
    if (not isinstance(name, str) or not re.match(r"^[A-Za-z]:[\\/]", name)
            or Path(name).name.lower() != "maa.exe" or not isinstance(navigate, bool)):
        raise LevelError("选关配置无效，请检查本机 MAA.exe 绝对路径和 navigate 开关。")
    exe = Path(name).resolve()
    if not exe.is_file() or exe.name.lower() != "maa.exe":
        raise LevelError("找不到当前设备配置的 MAA.exe。")
    for other, value in enrolled.items():
        if (other != device and isinstance(value, dict) and isinstance(value.get("exe"), str)
                and Path(value["exe"]).resolve() == exe):
            raise LevelError("有多个设备指向同一 MAA，请检查 level_devices。")
    ids = []
    for process in psutil.process_iter(["name", "exe"]):
        if (process.info["name"] or "").lower() == "maa.exe" and process.info["exe"]:
            if Path(process.info["exe"]).resolve() == exe:
                ids.append(process.pid)
    if len(ids) != 1:
        raise LevelError("未找到唯一运行中的目标 MAA，请核对设备路径及进程。")
    pid = ids[0]
    instance = Instance(str(exe), pid, _process_identity(pid), _window(pid), navigate, device)
    _profile(instance)
    return instance


def _profile(instance):
    config = Path(instance.exe).parent / "config" / "gui.new.json"
    try:
        settings = json.loads(config.read_text(encoding="utf-8-sig"))
        name = settings["Current"]
        profile = settings["Configurations"][name]
        return name, profile["TaskQueue"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise LevelError("无法读取 MAA 当前配置，请核对版本和目录。") from None


def check_disk(instance, view):
    """Confirm the same task on disk. This function never writes MAA settings."""
    name, tasks = _profile(instance)
    try:
        task = tasks[view["task"]]
        return (name == view["profile"] and task["TaskType"] == "Fight" and task["Name"] == "理智作战"
                and task["StagePlan"] == [view["stage"]] and not task.get("IsStageManually")
                and not task.get("UseOptionalStage") and not task.get("UseWeeklySchedule"))
    except (IndexError, KeyError, TypeError, AttributeError):
        return False


def _invoke(instance, expected, number, stop):
    script = Path(__file__).with_name("maa_level.ps1")
    if not script.is_file():
        raise LevelError("缺少 maa_level.ps1，请安装完整的选关插件。")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    payload = json.dumps({**{k: v for k,v in vars(instance).items() if k != "device"},
                          "expected": expected, "number": number},
                         separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
    limit = 1024 * 1024
    if len(payload) > limit:
        raise LevelError("关卡列表过大，无法安全核对，请在 MAA 查看。")
    if stop.is_set():
        raise LevelError("选关操作已取消。")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as inp:
        inp.write(payload)
        inp.seek(0)
        with subprocess.Popen([str(shell), "-NoProfile", "-NonInteractive", "-File", str(script)],
                              stdin=inp, stdout=out, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            deadline = time.monotonic() + 40
            while process.poll() is None:
                if stop.wait(.08) or time.monotonic() >= deadline or os.fstat(out.fileno()).st_size > limit:
                    process.kill()
                    process.wait()
                    raise LevelError("读取 MAA 超时或返回过大，请重新查询。")
        out.seek(0)
        raw = out.read(limit + 1)
    if len(raw) > limit or not raw:
        raise LevelError("选关助手没有返回完整结果，请检查 PowerShell 权限及脚本。")
    result = json.loads(raw.decode("utf-8-sig"))
    if isinstance(result, dict) and isinstance(result.get("error"), str):
        error = Unconfirmed if result.get("uncertain", True) else _BeforeSelect
        raise error(result["error"])
    if process.returncode:
        raise LevelError("选关助手异常退出，请在 MAA 核对当前关卡。")
    return result


class _BeforeSelect(LevelError):
    pass


async def run(instance, expected=None, number=0):
    stop = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(_invoke, instance, expected, number, stop))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        stop.set()
        try:
            await asyncio.shield(worker)
        except Exception:
            pass
        raise
    except _BeforeSelect as error:
        raise LevelError(str(error)) from None
    except (OSError, ValueError, LevelError) as error:
        if number:
            raise Unconfirmed("切换结果未确认，请用 /maa level 核对。") from None
        if isinstance(error, LevelError):
            raise
        raise LevelError("无法读取选关助手返回的内容，请检查本机配置。") from None
