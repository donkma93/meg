"""Python wrapper & GUI dạng bảng tích hợp HWIDTool.exe (mỗi Slot = 1 HWID riêng)."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


_PID_RE = re.compile(r"\bPID=(\d+)\b")
_SLOT_RE = re.compile(r"^(.*?)(\d+)$")
_IS_FROZEN = bool(getattr(sys, "frozen", False))
_APP_DIR = Path(sys.executable).resolve().parent if _IS_FROZEN else Path(__file__).resolve().parent
_BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", _APP_DIR))
_EXTRACTED_DIR = _APP_DIR / "HWID_Launcher_Pro_v1_extracted"
_CONFIG_FILE = _APP_DIR / "hwid_config.json"


def _find_default_tool() -> str:
    for candidate in (
        _APP_DIR / "bin" / "HWIDTool.exe",
        _APP_DIR / "HWIDTool.exe",
        _BUNDLE_DIR / "bin" / "HWIDTool.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return str(_APP_DIR / "bin" / "HWIDTool.exe")


def _find_default_dll() -> str:
    for candidate in (
        _APP_DIR / "bin" / "HWIDTool_x64.dll",
        _APP_DIR / "HWIDTool_x64.dll",
        _EXTRACTED_DIR / "HWIDTool_x64.dll",
        _BUNDLE_DIR / "bin" / "HWIDTool_x64.dll",
        _APP_DIR / "bin" / "HWIDTool_x86.dll",
        _APP_DIR / "HWIDTool_x86.dll",
        _EXTRACTED_DIR / "HWIDTool_x86.dll",
        _BUNDLE_DIR / "bin" / "HWIDTool_x86.dll",
    ):
        if candidate.is_file():
            return str(candidate)
    return ""


# ============================================================================
# Cấu hình cố định mặc định (có thể sửa trực tiếp tại đây hoặc chọn qua GUI)
# ============================================================================
DEFAULT_CONFIG = {
    "tool_path": _find_default_tool(),
    "exe_path": "",                   # Ví dụ: r"C:\Games\App\main.exe"
    "dll_path": _find_default_dll(),  # Tự động trỏ tới HWIDTool_x64.dll nếu có
    "wait_ms": 200,
    "target_proc_name": "",           # Tùy chọn, để trống nếu không dùng
    "bypass_mutex": True,
    "slots": ["Slot_01", "Slot_02", "Slot_03", "Slot_04", "Slot_05"],
}


def make_slot_seed(base_seed: str, offset: int) -> str:
    """Tạo tên slot tăng dần theo offset (ví dụ Slot_01 + 1 -> Slot_02)."""
    if offset == 0:
        return base_seed
    match = _SLOT_RE.match(base_seed)
    if match:
        prefix, num_str = match.groups()
        width = len(num_str)
        next_num = int(num_str) + offset
        return f"{prefix}{next_num:0{width}d}"
    return f"{base_seed}_{offset + 1:02d}"


def is_pid_alive(pid: int) -> bool:
    """Kiểm tra nhanh tiến trình có còn đang chạy trên Windows không."""
    if os.name != "nt" or pid <= 0:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        exit_code = ctypes.c_ulong(0)
        if k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return exit_code.value == STILL_ACTIVE
        return False
    finally:
        k32.CloseHandle(handle)


def enable_dpi_awareness() -> None:
    """Bật DPI awareness để lấy đúng kích thước màn hình thực trên Windows."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def get_monitors() -> list[tuple[str, tuple[int, int, int, int]]]:
    """Liệt kê các màn hình và vùng làm việc (trừ taskbar): [(label, (left, top, right, bottom)), ...]."""
    if os.name != "nt":
        return [("Màn hình chính (1920x1080)", (0, 0, 1920, 1080))]

    monitors: list[tuple[str, tuple[int, int, int, int]]] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_RECT), ctypes.c_ssize_t
    )

    def _cb(hmon, _hdc, _lprc, _lparam):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
            r = info.rcWork
            w = r.right - r.left
            h = r.bottom - r.top
            tag = " [Chính]" if (info.dwFlags & 1) else ""
            idx = len(monitors) + 1
            monitors.append((f"Màn hình {idx}{tag} ({w}x{h})", (r.left, r.top, r.right, r.bottom)))
        return 1

    cb = MONITORENUMPROC(_cb)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, cb, 0)
    if not monitors:
        rect = _RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
        monitors.append((
            f"Màn hình chính ({rect.right - rect.left}x{rect.bottom - rect.top})",
            (rect.left, rect.top, rect.right, rect.bottom),
        ))
    return monitors


def find_windows_for_pids(pids: list[int]) -> dict[int, int]:
    """Tìm HWND cửa sổ chính đang hiển thị tương ứng với từng PID."""
    if os.name != "nt" or not pids:
        return {}
    pid_set = set(pids)
    result: dict[int, int] = {}
    user32 = ctypes.windll.user32
    GW_OWNER = 4
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)

    def _enum_cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return 1
        if user32.GetWindow(hwnd, GW_OWNER):
            return 1
        proc_id = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        p = int(proc_id.value)
        if p in pid_set and p not in result:
            result[p] = int(hwnd)
        return 1

    cb = WNDENUMPROC(_enum_cb)
    user32.EnumWindows(cb, 0)
    return result


def arrange_windows(
    hwnds: list[int],
    work_area: tuple[int, int, int, int],
    mode: str = "grid",
    fixed_size: tuple[int, int] | None = None,
    grid_shape: tuple[int, int] | None = None,
) -> int:
    """Sắp xếp và đổi kích thước các cửa sổ cho vừa vùng làm việc của màn hình."""
    if os.name != "nt" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    left, top, right, bottom = work_area
    area_w = max(200, right - left)
    area_h = max(200, bottom - top)
    n = len(hwnds)

    if mode == "horizontal":
        cols, rows = n, 1
    elif mode == "vertical":
        cols, rows = 1, n
    elif grid_shape is not None:
        cols = max(1, int(grid_shape[0]))
        rows = max(1, int(grid_shape[1]))
    else:
        cols = math.ceil(math.sqrt(n))
        rows = math.ceil(n / cols)

    count = 0
    if mode == "fixed" and fixed_size is not None:
        win_w = max(200, min(area_w, fixed_size[0]))
        win_h = max(150, min(area_h, fixed_size[1]))
        per_row = max(1, area_w // win_w)
        for idx, hwnd in enumerate(hwnds):
            c = idx % per_row
            r = idx // per_row
            x = left + c * win_w
            y = top + (r * win_h) % max(1, area_h - win_h + 1)
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.MoveWindow(hwnd, x, y, win_w, win_h, True)
            count += 1
        return count

    cell_w = area_w // cols
    cell_h = area_h // rows
    capacity = cols * rows
    for idx, hwnd in enumerate(hwnds):
        slot_idx = idx % capacity
        c = slot_idx % cols
        r = slot_idx // cols
        x = left + c * cell_w
        y = top + r * cell_h
        w = cell_w if c < cols - 1 else (right - x)
        h = cell_h if r < rows - 1 else (bottom - y)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.MoveWindow(hwnd, x, y, w, h, True)
        count += 1
    return count


def set_windows_state(hwnds: list[int], minimize: bool) -> int:
    """Thu gọn (minimize) hoặc hiện lại (restore) danh sách cửa sổ."""
    if os.name != "nt" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    cmd = 6 if minimize else 9  # SW_MINIMIZE = 6, SW_RESTORE = 9
    for hwnd in hwnds:
        user32.ShowWindow(hwnd, cmd)
    return len(hwnds)


def focus_window(hwnd: int) -> None:
    """Đưa cửa sổ lên trước."""
    if os.name != "nt" or not hwnd:
        return
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)


def close_pid(pid: int, wait_graceful_sec: float = 1.0) -> bool:
    """Đóng tiến trình theo PID: ưu tiên gửi WM_CLOSE, nếu chưa tắt thì TerminateProcess."""
    if os.name != "nt" or pid <= 0:
        return False
    if not is_pid_alive(pid):
        return True

    user32 = ctypes.windll.user32
    WM_CLOSE = 0x0010
    hwnd_map = find_windows_for_pids([pid])
    hwnd = hwnd_map.get(pid)
    if hwnd:
        user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0)
        deadline = time.time() + max(0.0, wait_graceful_sec)
        while time.time() < deadline:
            if not is_pid_alive(pid):
                return True
            time.sleep(0.1)

    PROCESS_TERMINATE = 0x0001
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not h:
        return not is_pid_alive(pid)
    try:
        k32.TerminateProcess(ctypes.c_void_p(h), 0)
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))
    time.sleep(0.1)
    return not is_pid_alive(pid)


class _MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("th32ModuleID", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("GlblcntUsage", ctypes.c_ulong),
        ("ProccntUsage", ctypes.c_ulong),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_ubyte)),
        ("modBaseSize", ctypes.c_ulong),
        ("hModule", ctypes.c_void_p),
        ("szModule", ctypes.c_wchar * 256),
        ("szExePath", ctypes.c_wchar * 260),
    ]


class _PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Reserved1", ctypes.c_void_p),
        ("PebBaseAddress", ctypes.c_void_p),
        ("Reserved2", ctypes.c_void_p * 2),
        ("UniqueProcessId", ctypes.c_void_p),
        ("Reserved3", ctypes.c_void_p),
    ]


def check_loaded_hwid_dll(pid: int, expected_dll_name: str = "") -> tuple[bool, str | None, str | None]:
    """Kiểm tra xem DLL tạo HWID đã được nạp vào tiến trình PID chưa."""
    if os.name != "nt" or pid <= 0:
        return False, None, "PID không hợp lệ"
    TH32CS_SNAPMODULE = 0x00000008
    TH32CS_SNAPMODULE32 = 0x00000010
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, int(pid))
    if snap == INVALID_HANDLE_VALUE or not snap:
        return False, None, f"err={k32.GetLastError()}"
    try:
        me = _MODULEENTRY32W()
        me.dwSize = ctypes.sizeof(_MODULEENTRY32W)
        expected_lower = Path(expected_dll_name).name.lower() if expected_dll_name else ""
        if k32.Module32FirstW(ctypes.c_void_p(snap), ctypes.byref(me)):
            while True:
                mod = me.szModule
                mod_lower = mod.lower()
                if (expected_lower and mod_lower == expected_lower) or ("hwidtool" in mod_lower):
                    return True, mod, None
                if not k32.Module32NextW(ctypes.c_void_p(snap), ctypes.byref(me)):
                    break
        return False, None, None
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))


def read_process_hwid_env(pid: int) -> tuple[str | None, str | None, str | None]:
    """Đọc HWID_SLOT_SEED và HWID_BYPASS_MUTEX thực tế từ PEB của tiến trình đích (x64)."""
    if os.name != "nt" or pid <= 0:
        return None, None, "PID không hợp lệ"
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    k32 = ctypes.windll.kernel32
    ntdll = ctypes.windll.ntdll
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid))
    if not h:
        return None, None, f"OpenProcess err={k32.GetLastError()} (cần Admin)"
    try:
        pbi = _PROCESS_BASIC_INFORMATION()
        ret_len = ctypes.c_ulong(0)
        st = ntdll.NtQueryInformationProcess(
            ctypes.c_void_p(h), 0, ctypes.byref(pbi), ctypes.sizeof(pbi), ctypes.byref(ret_len)
        )
        if st != 0 or not pbi.PebBaseAddress:
            return None, None, f"NtQueryInformationProcess status={st}"

        proc_params = ctypes.c_void_p()
        nread = ctypes.c_size_t()
        if not k32.ReadProcessMemory(
            ctypes.c_void_p(h), ctypes.c_void_p(pbi.PebBaseAddress + 0x20),
            ctypes.byref(proc_params), ctypes.sizeof(proc_params), ctypes.byref(nread)
        ) or not proc_params.value:
            return None, None, "Không đọc được ProcessParameters"

        env_ptr = ctypes.c_void_p()
        if not k32.ReadProcessMemory(
            ctypes.c_void_p(h), ctypes.c_void_p(proc_params.value + 0x80),
            ctypes.byref(env_ptr), ctypes.sizeof(env_ptr), ctypes.byref(nread)
        ) or not env_ptr.value:
            return None, None, "Không đọc được con trỏ Environment"

        # Đọc từng chunk 4KB cho đến khi gặp chuỗi kết thúc \x00\x00
        chunks: list[str] = []
        offset = 0
        chunk_bytes = 4096
        buf = ctypes.create_unicode_buffer(chunk_bytes // 2)
        for _ in range(16):  # Tối đa 64KB
            ok = k32.ReadProcessMemory(
                ctypes.c_void_p(h), ctypes.c_void_p(env_ptr.value + offset),
                buf, chunk_bytes, ctypes.byref(nread)
            )
            if not ok or nread.value == 0:
                break
            part = ctypes.wstring_at(buf, nread.value // 2)
            chunks.append(part)
            if "\x00\x00" in "".join(chunks):
                break
            offset += nread.value

        raw = "".join(chunks)
        end_idx = raw.find("\x00\x00")
        if end_idx != -1:
            raw = raw[:end_idx]

        envs = {}
        for item in raw.split("\x00"):
            if "=" in item:
                k, v = item.split("=", 1)
                envs[k.upper()] = v
        return envs.get("HWID_SLOT_SEED"), envs.get("HWID_BYPASS_MUTEX"), None
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def inspect_process_hwid(pid: int, expected_dll_name: str = "") -> dict:
    """Kiểm tra tổng hợp trạng thái sống, DLL đã nạp và HWID_SLOT_SEED của 1 PID."""
    if not is_pid_alive(pid):
        return {"alive": False, "dll_loaded": False, "dll_name": None, "seed": None, "bypass": None, "error": None}
    dll_ok, dll_name, mod_err = check_loaded_hwid_dll(pid, expected_dll_name)
    seed, bypass, env_err = read_process_hwid_env(pid)
    return {
        "alive": True,
        "dll_loaded": dll_ok,
        "dll_name": dll_name,
        "seed": seed,
        "bypass": bypass,
        "error": mod_err or env_err,
    }


def _run_hwid_probe_worker(dll_path: str, out_file: str | None = None) -> int:
    """Nạp DLL trong tiến trình con sạch để đọc chính xác HWID giả lập theo HWID_SLOT_SEED."""
    import winreg
    from ctypes import wintypes

    ctypes.WinDLL(dll_path)
    mg = ""
    hwg = ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
            mg, _ = winreg.QueryValueEx(k, "MachineGuid")
    except Exception:
        pass
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\IDConfigDB\Hardware Profiles\0001",
        ) as k:
            hwg, _ = winreg.QueryValueEx(k, "HwProfileGuid")
    except Exception:
        pass
    vol = wintypes.DWORD(0)
    ctypes.windll.kernel32.GetVolumeInformationW("C:\\", None, 0, ctypes.byref(vol), None, None, None, 0)
    payload = json.dumps({"machine_guid": mg, "hw_profile_guid": hwg, "volume_serial": f"0x{vol.value:08X}"})
    if out_file:
        Path(out_file).write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


def probe_hwid_values(dll_path: str | Path, slot_seed: str, timeout: float = 8.0) -> dict | None:
    """Chạy tiến trình con tách biệt để đọc chính xác thông số HWID mà DLL sinh ra cho slot_seed."""
    p = Path(dll_path)
    if not p.is_file():
        return None
    env = os.environ.copy()
    env["HWID_SLOT_SEED"] = slot_seed
    env["HWID_BYPASS_MUTEX"] = "1"
    try:
        with tempfile.TemporaryDirectory(prefix="hwid_probe_") as tmp_dir:
            out_path = Path(tmp_dir) / "probe.json"
            if _IS_FROZEN:
                cmd = [sys.executable, "--probe-hwid", str(p.resolve()), "--probe-out", str(out_path)]
            else:
                cmd = [sys.executable, str(Path(__file__).resolve()), "--probe-hwid", str(p.resolve()), "--probe-out", str(out_path)]
            proc = subprocess.run(
                cmd,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and out_path.is_file():
                return json.loads(out_path.read_text(encoding="utf-8"))
            if proc.returncode == 0 and proc.stdout.strip():
                return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    return None


@dataclass
class LaunchResult:
    success: bool
    returncode: int
    pid: int | None
    seed: str
    stdout: str
    stderr: str = ""
    errors: list[str] = field(default_factory=list)


class HWIDLauncher:
    """Wrapper gọi HWIDTool.exe qua subprocess với đầy đủ xử lý tham số và kết quả."""

    def __init__(self, tool_path: str | Path | None = None) -> None:
        if tool_path is None or str(tool_path).strip() == "":
            candidate = Path(_find_default_tool())
        else:
            candidate = Path(tool_path)
            if not candidate.is_absolute() and not candidate.exists():
                for base in (_APP_DIR / "bin", _APP_DIR):
                    if (base / candidate).is_file():
                        candidate = base / candidate
                        break

        self.tool_path = candidate.resolve()
        if not self.tool_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy HWIDTool.exe tại: {self.tool_path}")

    @staticmethod
    def is_admin() -> bool:
        """Kiểm tra tiến trình Python hiện tại có đang chạy với quyền Administrator không."""
        if os.name != "nt":
            return False
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    @staticmethod
    def relaunch_as_admin() -> bool:
        """Khởi chạy lại script hiện tại với quyền Administrator (UAC)."""
        if os.name != "nt":
            return False
        params = subprocess.list2cmdline([str(Path(__file__).resolve()), *sys.argv[1:]])
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return rc > 32

    def inject_pid(
        self,
        pid: int,
        dll_path: str | Path,
        slot_seed: str = "Slot_01",
        bypass_mutex: bool = True,
        timeout: float = 30.0,
    ) -> LaunchResult:
        """Nạp DLL vào tiến trình đang chạy theo PID."""
        if pid <= 0:
            raise ValueError(f"PID không hợp lệ: {pid}")

        seed = slot_seed or "Slot_01"
        cmd = [
            str(self.tool_path),
            "--pid",
            str(pid),
            str(Path(dll_path)),
            seed,
            "1" if bypass_mutex else "0",
        ]
        return self._run(cmd, seed=seed, timeout=timeout)

    def launch(
        self,
        exe_path: str | Path,
        dll_path: str | Path,
        slot_seed: str = "Slot_01",
        wait_ms: int = 200,
        target_proc_name: str | None = None,
        bypass_mutex: bool = True,
        timeout: float = 90.0,
    ) -> LaunchResult:
        """Khởi chạy file thực thi và nạp DLL vào tiến trình chính hoặc tiến trình con."""
        seed = slot_seed or "Slot_01"
        clamped_wait = max(0, min(2000, int(wait_ms)))
        # Truyền chuỗi rỗng "" cho targetProcName nếu không chỉ định để giữ đúng vị trí argv[7]
        target_arg = target_proc_name if target_proc_name else ""

        cmd = [
            str(self.tool_path),
            "--launch",
            str(Path(exe_path)),
            str(Path(dll_path)),
            seed,
            str(clamped_wait),
            target_arg,
            "1" if bypass_mutex else "0",
        ]
        return self._run(cmd, seed=seed, timeout=timeout)

    def launch_multi(
        self,
        exe_path: str | Path,
        dll_path: str | Path,
        start_slot: str = "Slot_01",
        qty: int = 1,
        wait_ms: int = 200,
        target_proc_name: str | None = None,
        bypass_mutex: bool = True,
        delay_between_sec: float = 0.5,
    ) -> list[LaunchResult]:
        """Khởi chạy nhiều cửa sổ liên tiếp với slot tự tăng (Slot_01, Slot_02, ...)."""
        count = max(1, min(20, int(qty)))
        results: list[LaunchResult] = []
        for idx in range(count):
            seed = make_slot_seed(start_slot or "Slot_01", idx)
            res = self.launch(
                exe_path=exe_path,
                dll_path=dll_path,
                slot_seed=seed,
                wait_ms=wait_ms,
                target_proc_name=target_proc_name,
                bypass_mutex=bypass_mutex,
            )
            results.append(res)
            if idx + 1 < count and delay_between_sec > 0:
                time.sleep(delay_between_sec)
        return results

    def _run(self, cmd: list[str], seed: str, timeout: float) -> LaunchResult:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        errors = [
            line.strip()
            for line in stdout.splitlines()
            if line.strip().startswith(("[ERROR]", "[FAIL]"))
        ]

        pid: int | None = None
        for line in reversed(stdout.splitlines()):
            if line.startswith("[OK]"):
                match = _PID_RE.search(line)
                if match:
                    pid = int(match.group(1))
                    break

        return LaunchResult(
            success=(proc.returncode == 0),
            returncode=proc.returncode,
            pid=pid,
            seed=seed,
            stdout=stdout,
            stderr=stderr,
            errors=errors,
        )


def load_saved_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if _CONFIG_FILE.is_file():
        try:
            data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    if not cfg.get("tool_path") or not Path(str(cfg["tool_path"])).is_file():
        cfg["tool_path"] = _find_default_tool()
    if not cfg.get("dll_path") or not Path(str(cfg["dll_path"])).is_file():
        cfg["dll_path"] = _find_default_dll()
    if not isinstance(cfg.get("slots"), list) or not cfg["slots"]:
        cfg["slots"] = list(DEFAULT_CONFIG["slots"])
    return cfg


def save_config(cfg: dict) -> None:
    _CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

    enable_dpi_awareness()
    cfg = load_saved_config()
    monitors = get_monitors()

    root = tk.Tk()
    root.title("HWID Launcher - Quản lý nhiều Slot & Màn hình")
    root.geometry("800x700")
    root.resizable(True, True)

    tool_var = tk.StringVar(value=cfg.get("tool_path", str(_APP_DIR / "HWIDTool.exe")))
    exe_var = tk.StringVar(value=cfg.get("exe_path", ""))
    dll_var = tk.StringVar(value=cfg.get("dll_path", _find_default_dll()))
    wait_var = tk.StringVar(value=str(cfg.get("wait_ms", 200)))
    target_var = tk.StringVar(value=cfg.get("target_proc_name", ""))
    bypass_var = tk.BooleanVar(value=bool(cfg.get("bypass_mutex", True)))
    monitor_var = tk.StringVar(value=monitors[0][0])
    grid_cols_var = tk.StringVar(value="3")
    grid_rows_var = tk.StringVar(value="2")
    win_w_var = tk.StringVar(value="800")
    win_h_var = tk.StringVar(value="600")

    def append_log(text: str) -> None:
        log_box.configure(state="normal")
        log_box.insert(tk.END, text + ("\n" if not text.endswith("\n") else ""))
        log_box.see(tk.END)
        log_box.configure(state="disabled")

    def browse_file(var: tk.StringVar, title: str, filetypes: list[tuple[str, str]]) -> None:
        initial_dir = str(Path(var.get()).parent) if var.get() else str(_APP_DIR)
        path = filedialog.askopenfilename(title=title, initialdir=initial_dir, filetypes=filetypes)
        if path:
            var.set(path)

    def get_table_slots() -> list[str]:
        return [str(tree.set(iid, "slot")) for iid in tree.get_children()]

    def current_cfg() -> dict:
        wait_raw = wait_var.get().strip()
        wait_val = max(0, min(2000, int(wait_raw))) if wait_raw.isdigit() else 200
        return {
            "tool_path": tool_var.get().strip(),
            "exe_path": exe_var.get().strip(),
            "dll_path": dll_var.get().strip(),
            "wait_ms": wait_val,
            "target_proc_name": target_var.get().strip(),
            "bypass_mutex": bool(bypass_var.get()),
            "slots": get_table_slots() or list(DEFAULT_CONFIG["slots"]),
        }

    def on_save() -> None:
        save_config(current_cfg())
        append_log(f"[INFO] Đã lưu cấu hình vào {_CONFIG_FILE.name}")

    def on_add_slot() -> None:
        existing = get_table_slots()
        suggested = make_slot_seed(existing[-1], 1) if existing else "Slot_01"
        name = simpledialog.askstring("Thêm Slot mới", "Nhập tên Slot (mỗi tên = 1 HWID riêng):", initialvalue=suggested, parent=root)
        if not name:
            return
        name = name.strip()
        if not name:
            return
        if name in existing:
            messagebox.showwarning("Trùng tên", f"Slot '{name}' đã có trong bảng.")
            return
        tree.insert("", tk.END, values=(name, "Chưa chạy", "-", "Bật" if bypass_var.get() else "Tắt", "-"))
        save_config(current_cfg())

    def on_remove_slot() -> None:
        selected = tree.selection()
        if not selected:
            messagebox.showinfo("Thông báo", "Hãy chọn ít nhất 1 dòng trong bảng để xóa.")
            return
        for iid in selected:
            tree.delete(iid)
        save_config(current_cfg())

    def refresh_pids() -> None:
        for iid in tree.get_children():
            pid_str = str(tree.set(iid, "pid"))
            if pid_str.isdigit():
                if is_pid_alive(int(pid_str)):
                    tree.set(iid, "status", "Đang chạy")
                else:
                    tree.set(iid, "status", "Đã thoát")
                    tree.set(iid, "pid", "-")
                    tree.set(iid, "hwid", "-")

    def on_check_hwid() -> None:
        refresh_pids()
        expected_dll = dll_var.get().strip()
        seen_seeds: dict[str, list[int]] = {}
        target_items = tree.selection() if tree.selection() else tree.get_children()
        if not target_items:
            messagebox.showinfo("Thông báo", "Bảng chưa có Slot nào.")
            return

        for iid in target_items:
            slot_name = str(tree.set(iid, "slot"))
            pid_str = str(tree.set(iid, "pid"))
            if pid_str.isdigit():
                pid = int(pid_str)
                info = inspect_process_hwid(pid, expected_dll)
                if not info["alive"]:
                    tree.set(iid, "status", "Đã thoát")
                    tree.set(iid, "pid", "-")
                    tree.set(iid, "hwid", "-")
                    continue
                seed = info["seed"] or slot_name
                dll_name = info["dll_name"]
                seen_seeds.setdefault(seed, []).append(pid)
                hwid_vals = probe_hwid_values(expected_dll, seed) if info["dll_loaded"] else None
                if hwid_vals:
                    mg = hwid_vals["machine_guid"]
                    vol = hwid_vals["volume_serial"]
                    tree.set(iid, "hwid", f"{seed} | {mg[:8]}.. | {vol}")
                    append_log(
                        f"[HWID] {slot_name} (PID={pid}, DLL={dll_name}): "
                        f"MachineGuid={mg} | HwProfileGuid={hwid_vals['hw_profile_guid']} | VolumeSerial={vol}"
                    )
                elif info["dll_loaded"]:
                    tree.set(iid, "hwid", f"OK ({seed} | {dll_name})")
                    append_log(f"[HWID] {slot_name} (PID={pid}, DLL={dll_name}): HWID_SLOT_SEED={seed}")
                else:
                    tree.set(iid, "hwid", f"THIẾU DLL ({seed})")
                    append_log(f"[HWID] {slot_name} (PID={pid}): CHƯA NẠP DLL | HWID_SLOT_SEED={seed}")
            else:
                # Chưa chạy: vẫn cho xem trước thông số HWID sẽ dùng cho Slot này
                hwid_vals = probe_hwid_values(expected_dll, slot_name)
                if hwid_vals:
                    mg = hwid_vals["machine_guid"]
                    vol = hwid_vals["volume_serial"]
                    tree.set(iid, "hwid", f"Dự kiến: {mg[:8]}.. | {vol}")
                    append_log(
                        f"[HWID-Dự kiến] {slot_name}: MachineGuid={mg} | "
                        f"HwProfileGuid={hwid_vals['hw_profile_guid']} | VolumeSerial={vol}"
                    )
                else:
                    tree.set(iid, "hwid", "-")

        dups = {s: ps for s, ps in seen_seeds.items() if len(ps) > 1}
        if dups:
            append_log(f"[WARN] Phát hiện Slot Seed bị trùng giữa các PID: {dups}")

    def get_running_hwnds(selected_only: bool = False) -> list[int]:
        refresh_pids()
        items = tree.selection() if selected_only and tree.selection() else tree.get_children()
        pids = [int(tree.set(iid, "pid")) for iid in items if str(tree.set(iid, "pid")).isdigit()]
        if not pids:
            return []
        hwnd_map = find_windows_for_pids(pids)
        return [hwnd_map[p] for p in pids if p in hwnd_map]

    def selected_work_area() -> tuple[int, int, int, int]:
        nonlocal monitors
        monitors = get_monitors()
        label = monitor_var.get()
        for m_label, area in monitors:
            if m_label == label:
                return area
        return monitors[0][1]

    def on_arrange(mode: str, grid_shape: tuple[int, int] | None = None) -> None:
        hwnds = get_running_hwnds(selected_only=False)
        if not hwnds:
            messagebox.showinfo("Thông báo", "Chưa có cửa sổ game nào đang chạy trong bảng.")
            return
        area = selected_work_area()
        fixed = None
        if mode == "fixed":
            if not win_w_var.get().strip().isdigit() or not win_h_var.get().strip().isdigit():
                messagebox.showwarning("Sai kích thước", "Vui lòng nhập chiều rộng (W) và chiều cao (H) hợp lệ.")
                return
            fixed = (int(win_w_var.get().strip()), int(win_h_var.get().strip()))
        elif mode == "custom_grid":
            if not grid_cols_var.get().strip().isdigit() or not grid_rows_var.get().strip().isdigit():
                messagebox.showwarning("Sai lưới", "Vui lòng nhập số cột và số hàng hợp lệ (>= 1).")
                return
            c_val = max(1, int(grid_cols_var.get().strip()))
            r_val = max(1, int(grid_rows_var.get().strip()))
            grid_shape = (c_val, r_val)
            mode = "grid"
        cnt = arrange_windows(hwnds, area, mode=mode, fixed_size=fixed, grid_shape=grid_shape)
        label = f"{grid_shape[0]}x{grid_shape[1]}" if grid_shape else mode
        append_log(f"[INFO] Đã sắp xếp {cnt} cửa sổ theo chế độ '{label}'.")

    def on_win_state(minimize: bool) -> None:
        hwnds = get_running_hwnds(selected_only=False)
        if not hwnds:
            messagebox.showinfo("Thông báo", "Chưa có cửa sổ game nào đang chạy trong bảng.")
            return
        cnt = set_windows_state(hwnds, minimize=minimize)
        append_log(f"[INFO] Đã {'thu gọn' if minimize else 'hiện lại'} {cnt} cửa sổ.")

    def on_focus_selected(_event=None) -> None:
        sel = tree.selection()
        if not sel:
            return
        pid_str = str(tree.set(sel[0], "pid"))
        if not pid_str.isdigit():
            return
        hwnd_map = find_windows_for_pids([int(pid_str)])
        hwnd = hwnd_map.get(int(pid_str))
        if hwnd:
            focus_window(hwnd)

    def on_close_items(item_ids: tuple[str, ...] | list[str], confirm_all: bool = False) -> None:
        running = [
            (iid, str(tree.set(iid, "slot")), int(tree.set(iid, "pid")))
            for iid in item_ids
            if str(tree.set(iid, "pid")).isdigit()
        ]
        if not running:
            messagebox.showinfo("Thông báo", "Không có tab game nào đang chạy trong vùng đã chọn.")
            return
        if confirm_all and not messagebox.askyesno(
            "Xác nhận đóng", f"Bạn có chắc muốn đóng tất cả {len(running)} cửa sổ game đang chạy?"
        ):
            return

        def worker() -> None:
            for iid, slot_name, pid in running:
                ok = close_pid(pid)

                def _upd(i=iid, s=slot_name, p=pid, closed=ok) -> None:
                    if closed:
                        tree.set(i, "status", "Đã đóng")
                        tree.set(i, "pid", "-")
                        tree.set(i, "hwid", "-")
                        append_log(f"[INFO] Đã đóng {s} (PID={p}).")
                    else:
                        append_log(f"[ERROR] Không thể đóng {s} (PID={p}) - hãy thử chạy với quyền Admin.")

                root.after(0, _upd)

        threading.Thread(target=worker, daemon=True).start()

    def launch_items(item_ids: tuple[str, ...] | list[str]) -> None:
        if not item_ids:
            messagebox.showwarning("Chưa chọn Slot", "Vui lòng chọn ít nhất 1 Slot trong bảng.")
            return
        try:
            c = current_cfg()
            save_config(c)
            launcher = HWIDLauncher(c["tool_path"])
            if not c["exe_path"]:
                messagebox.showwarning("Thiếu thông tin", "Vui lòng chọn file Target (Game EXE).")
                return
            if not c["dll_path"]:
                messagebox.showwarning("Thiếu thông tin", "Vui lòng chọn file HWID DLL (ví dụ HWIDTool_x64.dll).")
                return
            dll_name = Path(c["dll_path"]).name.lower()
            if "hwidtool" not in dll_name:
                ok_cont = messagebox.askyesno(
                    "Cảnh báo file DLL",
                    f"Bạn đang chọn '{Path(c['dll_path']).name}'.\n"
                    "Để tạo HWID riêng cho từng Slot, DLL thường phải là HWIDTool_x64.dll (hoặc HWIDTool_x86.dll).\n\n"
                    "Bạn có muốn tiếp tục không?",
                )
                if not ok_cont:
                    return
        except Exception as exc:
            messagebox.showerror("Lỗi cấu hình", str(exc))
            return

        btn_open_sel.configure(state="disabled")
        btn_open_all.configure(state="disabled")

        targets = [(iid, str(tree.set(iid, "slot"))) for iid in item_ids]
        append_log(f"[INFO] Bắt đầu mở {len(targets)} Slot: {', '.join(s for _, s in targets)}")

        def worker() -> None:
            try:
                for idx, (iid, seed) in enumerate(targets):
                    root.after(0, lambda i=iid: tree.set(i, "status", "Đang mở..."))
                    res = launcher.launch(
                        exe_path=c["exe_path"],
                        dll_path=c["dll_path"],
                        slot_seed=seed,
                        wait_ms=c["wait_ms"],
                        target_proc_name=c["target_proc_name"] or None,
                        bypass_mutex=c["bypass_mutex"],
                    )
                    out = (res.stdout + res.stderr).strip() or f"[INFO] Exit code: {res.returncode}"

                    def update_row(i=iid, r=res, msg=out) -> None:
                        tree.set(i, "mutex", "Bật" if c["bypass_mutex"] else "Tắt")
                        if r.success:
                            tree.set(i, "status", "Đang chạy")
                            tree.set(i, "pid", str(r.pid) if r.pid else "-")
                            if r.pid:
                                info = inspect_process_hwid(r.pid, c["dll_path"])
                                if info["dll_loaded"] and info["seed"]:
                                    tree.set(i, "hwid", f"OK ({info['seed']} | {info['dll_name']})")
                                elif info["dll_loaded"]:
                                    tree.set(i, "hwid", f"Có DLL ({info['dll_name']})")
                                else:
                                    tree.set(i, "hwid", "Chưa thấy DLL")
                        else:
                            tree.set(i, "status", "Lỗi")
                            tree.set(i, "hwid", "Lỗi")
                        append_log(msg)

                    root.after(0, update_row)
                    if idx + 1 < len(targets):
                        time.sleep(0.5)
            except Exception as exc:
                root.after(0, lambda e=exc: append_log(f"[ERROR] {e}"))
            finally:
                root.after(0, lambda: (
                    btn_open_sel.configure(state="normal"),
                    btn_open_all.configure(state="normal"),
                ))

        threading.Thread(target=worker, daemon=True).start()

    def on_admin() -> None:
        if HWIDLauncher.relaunch_as_admin():
            root.destroy()
        else:
            messagebox.showerror("Lỗi", "Không thể mở lại với quyền Administrator.")

    frm = tk.Frame(root, padx=12, pady=10)
    frm.pack(fill="both", expand=True)
    frm.columnconfigure(1, weight=1)

    # Admin status bar
    is_adm = HWIDLauncher.is_admin()
    status_frm = tk.Frame(frm)
    status_frm.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
    tk.Label(
        status_frm,
        text="Quyền: Administrator" if is_adm else "Quyền: User thường (khuyên chạy Admin)",
        fg="green" if is_adm else "red",
        font=("Segoe UI", 9, "bold"),
    ).pack(side="left")
    if not is_adm:
        tk.Button(status_frm, text="Chạy lại với quyền Admin", command=on_admin).pack(side="right")

    # Config inputs
    tk.Label(frm, text="Injector EXE:").grid(row=1, column=0, sticky="w", pady=2)
    tk.Entry(frm, textvariable=tool_var).grid(row=1, column=1, sticky="ew", padx=6)
    tk.Button(frm, text="Chọn...", command=lambda: browse_file(tool_var, "Chọn HWIDTool.exe", [("Executable", "*.exe"), ("All", "*.*")])).grid(row=1, column=2, sticky="e")

    tk.Label(frm, text="Target (Game EXE):").grid(row=2, column=0, sticky="w", pady=2)
    tk.Entry(frm, textvariable=exe_var).grid(row=2, column=1, sticky="ew", padx=6)
    tk.Button(frm, text="Browse...", command=lambda: browse_file(exe_var, "Chọn file Game EXE", [("Executable", "*.exe"), ("All", "*.*")])).grid(row=2, column=2, sticky="e")

    tk.Label(frm, text="HWID DLL:").grid(row=3, column=0, sticky="w", pady=2)
    tk.Entry(frm, textvariable=dll_var).grid(row=3, column=1, sticky="ew", padx=6)
    dll_btn_frm = tk.Frame(frm)
    dll_btn_frm.grid(row=3, column=2, sticky="e")
    tk.Button(dll_btn_frm, text="Browse...", command=lambda: browse_file(dll_var, "Chọn file DLL", [("DLL", "*.dll"), ("All", "*.*")])).pack(side="left")
    tk.Button(dll_btn_frm, text="Mặc định", command=lambda: dll_var.set(_find_default_dll())).pack(side="left", padx=(4, 0))

    opt_frm = tk.Frame(frm)
    opt_frm.grid(row=4, column=0, columnspan=3, sticky="ew", pady=4)
    tk.Label(opt_frm, text="Wait (ms):").pack(side="left")
    tk.Entry(opt_frm, textvariable=wait_var, width=7).pack(side="left", padx=(4, 12))
    tk.Label(opt_frm, text="Target Proc (tùy chọn):").pack(side="left")
    tk.Entry(opt_frm, textvariable=target_var, width=18).pack(side="left", padx=(4, 12))
    tk.Checkbutton(opt_frm, text="Bypass Mutex (mở nhiều cửa sổ)", variable=bypass_var).pack(side="left")
    tk.Button(opt_frm, text="Lưu cấu hình", command=on_save).pack(side="right")

    # Table header & Treeview
    tk.Label(
        frm,
        text="Bảng Slot (Mỗi dòng là 1 Slot với 1 HWID riêng — chọn 1 hoặc giữ Ctrl/Shift để chọn nhiều dòng):",
        font=("Segoe UI", 9, "bold"),
    ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 4))

    table_frm = tk.Frame(frm)
    table_frm.grid(row=6, column=0, columnspan=3, sticky="nsew")
    table_frm.rowconfigure(0, weight=1)
    table_frm.columnconfigure(0, weight=1)
    frm.rowconfigure(6, weight=2)

    columns = ("slot", "status", "pid", "mutex", "hwid")
    tree = ttk.Treeview(table_frm, columns=columns, show="headings", height=7, selectmode="extended")
    tree.heading("slot", text="Slot (HWID Seed)")
    tree.heading("status", text="Trạng thái")
    tree.heading("pid", text="PID")
    tree.heading("mutex", text="Bypass Mutex")
    tree.heading("hwid", text="HWID / DLL thực tế")
    tree.column("slot", width=130, anchor="w")
    tree.column("status", width=105, anchor="center")
    tree.column("pid", width=80, anchor="center")
    tree.column("mutex", width=95, anchor="center")
    tree.column("hwid", width=230, anchor="w")
    tree.grid(row=0, column=0, sticky="nsew")

    scroll = ttk.Scrollbar(table_frm, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.grid(row=0, column=1, sticky="ns")

    for s in cfg.get("slots", DEFAULT_CONFIG["slots"]):
        tree.insert("", tk.END, values=(s, "Chưa chạy", "-", "Bật" if bypass_var.get() else "Tắt", "-"))

    # Table action buttons
    tbl_btn_frm = tk.Frame(frm)
    tbl_btn_frm.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(8, 4))
    btn_open_sel = tk.Button(tbl_btn_frm, text="Mở Slot đã chọn", width=15, command=lambda: launch_items(tree.selection()))
    btn_open_sel.pack(side="left")
    btn_open_all = tk.Button(tbl_btn_frm, text="Mở tất cả Slot", width=14, command=lambda: launch_items(tree.get_children()))
    btn_open_all.pack(side="left", padx=5)
    tk.Button(tbl_btn_frm, text="Đóng Slot chọn", command=lambda: on_close_items(tree.selection(), confirm_all=False)).pack(side="left", padx=3)
    tk.Button(tbl_btn_frm, text="Đóng tất cả", command=lambda: on_close_items(tree.get_children(), confirm_all=True)).pack(side="left", padx=3)
    tk.Button(tbl_btn_frm, text="+ Thêm", command=on_add_slot).pack(side="left", padx=3)
    tk.Button(tbl_btn_frm, text="- Xóa", command=on_remove_slot).pack(side="left", padx=3)
    tk.Button(tbl_btn_frm, text="Focus", command=on_focus_selected).pack(side="right", padx=(3, 0))
    tk.Button(tbl_btn_frm, text="Kiểm tra HWID", command=on_check_hwid).pack(side="right", padx=(3, 0))
    tk.Button(tbl_btn_frm, text="Kiểm tra PID", command=refresh_pids).pack(side="right")

    # Screen / Window layout manager
    scr_frm = tk.LabelFrame(frm, text="Quản lý màn hình & Sắp xếp cửa sổ game", padx=8, pady=6)
    scr_frm.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(0, 8))

    scr_top = tk.Frame(scr_frm)
    scr_top.pack(fill="x", pady=(0, 6))
    tk.Label(scr_top, text="Màn hình:").pack(side="left")
    mon_combo = ttk.Combobox(scr_top, textvariable=monitor_var, values=[m[0] for m in monitors], state="readonly", width=32)
    mon_combo.pack(side="left", padx=(6, 10))
    tk.Button(scr_top, text="Tự động", command=lambda: on_arrange("grid")).pack(side="left", padx=2)
    tk.Button(scr_top, text="2x2", width=4, command=lambda: (grid_cols_var.set("2"), grid_rows_var.set("2"), on_arrange("grid", (2, 2)))).pack(side="left", padx=2)
    tk.Button(scr_top, text="3x2", width=4, command=lambda: (grid_cols_var.set("3"), grid_rows_var.set("2"), on_arrange("grid", (3, 2)))).pack(side="left", padx=2)
    tk.Button(scr_top, text="3x3", width=4, command=lambda: (grid_cols_var.set("3"), grid_rows_var.set("3"), on_arrange("grid", (3, 3)))).pack(side="left", padx=2)
    tk.Button(scr_top, text="4x2", width=4, command=lambda: (grid_cols_var.set("4"), grid_rows_var.set("2"), on_arrange("grid", (4, 2)))).pack(side="left", padx=2)
    tk.Button(scr_top, text="Ngang", command=lambda: on_arrange("horizontal")).pack(side="left", padx=2)
    tk.Button(scr_top, text="Dọc", command=lambda: on_arrange("vertical")).pack(side="left", padx=2)

    scr_mid = tk.Frame(scr_frm)
    scr_mid.pack(fill="x", pady=(0, 6))
    tk.Label(scr_mid, text="Lưới tùy chỉnh (Cột x Hàng):").pack(side="left")
    tk.Entry(scr_mid, textvariable=grid_cols_var, width=4).pack(side="left", padx=(6, 2))
    tk.Label(scr_mid, text="x").pack(side="left")
    tk.Entry(scr_mid, textvariable=grid_rows_var, width=4).pack(side="left", padx=(2, 6))
    tk.Button(scr_mid, text="Xếp lưới", command=lambda: on_arrange("custom_grid")).pack(side="left", padx=3)
    tk.Button(scr_mid, text="Thu gọn hết", command=lambda: on_win_state(True)).pack(side="right", padx=2)
    tk.Button(scr_mid, text="Hiện tất cả", command=lambda: on_win_state(False)).pack(side="right", padx=2)

    scr_bot = tk.Frame(scr_frm)
    scr_bot.pack(fill="x")
    tk.Label(scr_bot, text="Kích cỡ cố định (W x H):").pack(side="left")
    tk.Entry(scr_bot, textvariable=win_w_var, width=6).pack(side="left", padx=(6, 2))
    tk.Label(scr_bot, text="x").pack(side="left")
    tk.Entry(scr_bot, textvariable=win_h_var, width=6).pack(side="left", padx=(2, 6))
    tk.Button(scr_bot, text="Áp dụng cỡ", command=lambda: on_arrange("fixed")).pack(side="left", padx=3)
    tk.Button(scr_bot, text="800x600", command=lambda: (win_w_var.set("800"), win_h_var.set("600"), on_arrange("fixed"))).pack(side="left", padx=2)
    tk.Button(scr_bot, text="1024x768", command=lambda: (win_w_var.set("1024"), win_h_var.set("768"), on_arrange("fixed"))).pack(side="left", padx=2)

    tree.bind("<Double-1>", on_focus_selected)

    # Log box
    log_box = scrolledtext.ScrolledText(frm, height=8, state="disabled", font=("Consolas", 9))
    log_box.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=(2, 0))
    frm.rowconfigure(9, weight=1)

    root.mainloop()
    return 0


def main() -> int:
    # Chế độ nội bộ đọc HWID trong tiến trình con sạch (hỗ trợ cả bản build PyInstaller)
    if len(sys.argv) >= 3 and sys.argv[1] == "--probe-hwid":
        dll_arg = sys.argv[2]
        out_arg = sys.argv[4] if len(sys.argv) >= 5 and sys.argv[3] == "--probe-out" else None
        return _run_hwid_probe_worker(dll_arg, out_arg)

    if len(sys.argv) == 2 and sys.argv[1] == "--smoke-test":
        cfg = load_saved_config()
        tool_ok = Path(cfg["tool_path"]).is_file()
        dll_ok = bool(cfg["dll_path"]) and Path(cfg["dll_path"]).is_file()
        print(f"[SMOKE-TEST] app_dir={_APP_DIR} frozen={_IS_FROZEN} tool_ok={tool_ok} dll_ok={dll_ok} slots={len(cfg['slots'])}")
        return 0 if (tool_ok and dll_ok) else 1

    # Nếu chạy không tham số hoặc truyền --gui -> mở giao diện GUI
    if len(sys.argv) == 1 or (len(sys.argv) == 2 and sys.argv[1] == "--gui"):
        return run_gui()

    parser = argparse.ArgumentParser(description="Python wrapper & GUI cho HWIDTool.exe")
    parser.add_argument("--tool", default=DEFAULT_CONFIG["tool_path"], help="Đường dẫn tới HWIDTool.exe")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_pid = sub.add_parser("pid", help="Inject DLL vào PID đang chạy")
    p_pid.add_argument("pid", type=int)
    p_pid.add_argument("dll", nargs="?", default=DEFAULT_CONFIG["dll_path"], help="Đường dẫn file DLL")
    p_pid.add_argument("--seed", default="Slot_01")
    p_pid.add_argument("--no-bypass-mutex", action="store_true")

    p_launch = sub.add_parser("launch", help="Khởi chạy exe và inject DLL")
    p_launch.add_argument("exe", help="Đường dẫn file EXE")
    p_launch.add_argument("dll", nargs="?", default=DEFAULT_CONFIG["dll_path"], help="Đường dẫn file DLL")
    p_launch.add_argument("--seed", default="Slot_01")
    p_launch.add_argument("--qty", type=int, default=1, help="Số lượng cửa sổ (1-20)")
    p_launch.add_argument("--wait-ms", type=int, default=DEFAULT_CONFIG["wait_ms"])
    p_launch.add_argument("--target-proc", default=DEFAULT_CONFIG["target_proc_name"] or None)
    p_launch.add_argument("--no-bypass-mutex", action="store_true")

    args = parser.parse_args()
    launcher = HWIDLauncher(args.tool)

    if not launcher.is_admin():
        print("[WARN] Script không chạy với quyền Administrator, OpenProcess có thể thất bại.")

    if args.mode == "pid":
        res = launcher.inject_pid(
            pid=args.pid,
            dll_path=args.dll,
            slot_seed=args.seed,
            bypass_mutex=not args.no_bypass_mutex,
        )
        results = [res]
    else:
        results = launcher.launch_multi(
            exe_path=args.exe,
            dll_path=args.dll,
            start_slot=args.seed,
            qty=args.qty,
            wait_ms=args.wait_ms,
            target_proc_name=args.target_proc,
            bypass_mutex=not args.no_bypass_mutex,
        )

    all_ok = True
    for res in results:
        if res.stdout:
            print(res.stdout, end="" if res.stdout.endswith("\n") else "\n")
        if res.stderr:
            print(res.stderr, end="" if res.stderr.endswith("\n") else "\n")
        if not res.success:
            all_ok = False
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
