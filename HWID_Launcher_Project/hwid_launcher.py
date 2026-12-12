"""Python wrapper & GUI dạng bảng tích hợp HWIDTool.exe (mỗi Slot = 1 HWID riêng)."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import signal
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
_REPO_DIR = _APP_DIR.parent if not _IS_FROZEN else _APP_DIR
_AUTOLOGIN_REG_LOCK = threading.Lock()


def _ensure_repo_on_sys_path() -> None:
    """Đảm bảo thư mục gốc chứa meg_account_manager / meg_direct_engine nằm trong sys.path."""
    for candidate in (_APP_DIR, _APP_DIR.parent, _BUNDLE_DIR):
        try:
            if (candidate / "meg_account_manager.py").is_file():
                s = str(candidate)
                if s not in sys.path:
                    sys.path.insert(0, s)
        except Exception:
            pass


def _resolve_accounts_config_dir() -> Path:
    """Chọn thư mục config/megamu_accounts.json bền vững khi chạy từ nguồn hoặc bản đóng gói EXE."""
    for candidate in (
        _APP_DIR.parent / "config",
        _APP_DIR / "config",
    ):
        try:
            if (candidate / "megamu_accounts.json").is_file():
                return candidate
        except Exception:
            pass
    if not _IS_FROZEN and (_APP_DIR.parent / "meg_account_manager.py").is_file():
        return _APP_DIR.parent / "config"
    return _APP_DIR / "config"


def _load_account_manager_module():
    """Import meg_account_manager và đảm bảo đường dẫn lưu JSON trỏ đúng thư mục bền vững."""
    _ensure_repo_on_sys_path()
    try:
        import meg_account_manager as _mam  # type: ignore

        cfg_dir = _resolve_accounts_config_dir()
        if _IS_FROZEN or not Path(getattr(_mam, "ACCOUNTS_CONFIG_FILE", "")).parent.exists():
            _mam.CONFIG_DIR = cfg_dir
            _mam.ACCOUNTS_CONFIG_FILE = cfg_dir / "megamu_accounts.json"
        return _mam
    except Exception:
        return None


def _autologin_engine_status() -> tuple[bool, str]:
    """Kiểm tra module Auto Login (meg_account_manager + meg_direct_engine + frida) có sẵn sàng không."""
    _ensure_repo_on_sys_path()
    mam = _load_account_manager_module()
    if mam is None:
        return False, "Thiếu module meg_account_manager.py"
    try:
        import meg_direct_engine as _mde  # type: ignore  # noqa: F401
    except Exception as exc:
        return False, f"Thiếu meg_direct_engine: {exc}"
    try:
        import frida  # type: ignore  # noqa: F401
    except Exception:
        return False, "Chưa cài thư viện Frida (frida) để hook Auto Login"
    return True, "Sẵn sàng Hook Auto Login (Frida)"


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


def _load_megamu_map_names() -> list[str]:
    """Đọc toàn bộ danh sách Map từ config/map_commands.json (đồng bộ với meg_gui_qt)."""
    for candidate in (
        _REPO_DIR / "config" / "map_commands.json",
        _REPO_DIR / "map_commands.json",
        _APP_DIR / "config" / "map_commands.json",
        _APP_DIR / "map_commands.json",
    ):
        try:
            if candidate.is_file():
                d = json.loads(candidate.read_text(encoding="utf-8"))
                names = [str(m.get("name", "")).strip() for m in d.get("maps", []) if m.get("name")]
                if names:
                    return names
        except Exception:
            pass
    return [
        "Lorencia", "Noria", "Elbeland", "Devias", "Dungeon", "Atlans",
        "Lost Tower", "Arena", "Acheron", "Tarkan", "Aida 1", "Icarus",
        "Kanturu", "Kanturu 2", "Kanturu 3", "Karutan", "Karutan 2",
        "Crywolf", "Vulcanus", "Raklion", "Ferea", "Nixies",
    ]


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
    "auto_login_enabled": True,       # Bật Auto Login khi mở Slot nếu Slot đã chọn tài khoản
    "auto_spot_enabled": False,       # Tự động ra bãi chỉ định & OffAttack sau khi Auto Login
    "spot_map": "Arena",
    "spot_x": 125,
    "spot_y": 125,
    "spot_auto_helper": True,
    "spot_auto_offattack": True,
    "spot_close_on_offattack": True,
    "spot_offattack_delay_sec": 60,
    "spot_throttle_fps": True,
    "spot_target_fps": 15,
    "spot_cycle_enabled": False,
    "spot_cycle_minutes": 30,
    "spot_auto_pk_report": True,
    "spot_pk_report_town": "auto",
    "spot_profiles": {
        "Arena Mặc định": {
            "map": "arena",
            "x": 125,
            "y": 125,
            "auto_helper": True,
            "auto_offattack": True,
            "throttle_fps": True,
            "target_fps": 15,
        }
    },
    "slot_spots": {},                 # Cấu hình bãi/OffAttack riêng cho Slot đăng nhập ngoài
    "slot_accounts": {},              # Ánh xạ { "Slot_01": "username", ... }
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
        """Khởi chạy lại ứng dụng hiện tại với quyền Administrator (UAC)."""
        if os.name != "nt":
            return False
        if _IS_FROZEN:
            params = subprocess.list2cmdline(sys.argv[1:])
        else:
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
    raw_sa = cfg.get("slot_accounts")
    if isinstance(raw_sa, dict):
        cfg["slot_accounts"] = {str(k): str(v or "") for k, v in raw_sa.items() if str(k).strip()}
    else:
        cfg["slot_accounts"] = {}
    cfg["auto_login_enabled"] = bool(cfg.get("auto_login_enabled", True))
    return cfg


def save_config(cfg: dict) -> None:
    _CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


HWID_APP_VERSION = "1.7.3"

HWID_DARK_QSS = """
QMainWindow, QDialog {
    background-color: #070b14;
    color: #f1f5f9;
    font-family: "Segoe UI", sans-serif;
    font-size: 12px;
}
QWidget {
    color: #f1f5f9;
    font-family: "Segoe UI", sans-serif;
}
QFrame#HeaderBar {
    background-color: #0b1220;
    border-bottom: 1px solid #1a2438;
}
QFrame#NavBar {
    background-color: #0c1424;
    border-bottom: 1px solid #1e293b;
}
QPushButton[navTab="true"] {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 14px;
    font-weight: 700;
    font-size: 12px;
}
QPushButton[navTab="true"]:hover {
    background-color: #162035;
    color: #e2e8f0;
}
QPushButton[navTab="true"]:checked, QPushButton[navTab="true"][active="true"] {
    background-color: #122033;
    color: #38bdf8;
    border: 1px solid #38bdf8;
}
QFrame[surface="card"] {
    background-color: #0a101d;
    border: 1px solid #1e293b;
    border-radius: 8px;
}
QFrame[surface="toolbar"] {
    background-color: #0f172a;
    border: 1px solid #1e293b;
    border-radius: 7px;
}
QFrame[metricChip="true"] {
    background-color: #131c30;
    border: 1px solid #243149;
    border-radius: 6px;
}
QFrame[metricChip="true"][tone="ok"] {
    background-color: #052e1c;
    border-color: #14532d;
}
QFrame[metricChip="true"][tone="info"] {
    background-color: #0b1f33;
    border-color: #1e3a5f;
}
QFrame[metricChip="true"][tone="warn"] {
    background-color: #2a1c05;
    border-color: #854d0e;
}
QFrame[metricChip="true"][tone="danger"] {
    background-color: #2a0b10;
    border-color: #7f1d1d;
}
QPushButton {
    background-color: #131c30;
    color: #e2e8f0;
    border: 1px solid #243149;
    border-radius: 6px;
    padding: 4px 10px;
    font-weight: 600;
    font-size: 11px;
}
QPushButton:hover {
    background-color: #1a2540;
    border-color: #38bdf8;
}
QPushButton:pressed {
    background-color: #0f172a;
}
QPushButton:disabled {
    background-color: #111827;
    color: #475569;
    border-color: #1e293b;
}
QPushButton[tone="primary"] {
    background-color: #0c4a6e;
    color: #38bdf8;
    border-color: #0284c7;
}
QPushButton[tone="primary"]:hover {
    background-color: #075985;
    color: #e0f2fe;
}
QPushButton[tone="success"] {
    background-color: #16a34a;
    color: #ffffff;
    border-color: #4ade80;
}
QPushButton[tone="success"]:hover {
    background-color: #15803d;
    border-color: #86efac;
}
QPushButton[tone="warn"] {
    background-color: #b45309;
    color: #fef3c7;
    border-color: #f59e0b;
}
QPushButton[tone="warn"]:hover {
    background-color: #d97706;
    color: #ffffff;
}
QPushButton[tone="danger"] {
    background-color: #dc2626;
    color: #ffffff;
    border-color: #f87171;
}
QPushButton[tone="danger"]:hover {
    background-color: #b91c1c;
    border-color: #fca5a5;
}
QPushButton[tone="purple"] {
    background-color: #2e1065;
    color: #c084fc;
    border-color: #7e22ce;
}
QPushButton[tone="purple"]:hover {
    background-color: #3b0764;
    color: #e9d5ff;
}
QPushButton[tone="ghost"] {
    background-color: transparent;
    color: #94a3b8;
    border-color: #1e293b;
}
QPushButton[tone="ghost"]:hover {
    background-color: #1a2540;
    color: #f1f5f9;
    border-color: #334155;
}
QPushButton[rowBtn="true"] {
    padding: 0px 6px;
    font-size: 11px;
    font-weight: 700;
    border-radius: 5px;
    min-height: 24px;
    max-height: 24px;
}
QPushButton[tone="delIcon"] {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid #1e293b;
    padding: 0px;
}
QPushButton[tone="delIcon"]:hover {
    background-color: #450a0a;
    color: #fca5a5;
    border-color: #ef4444;
}
QWidget#CellBox {
    background-color: transparent;
}
QLineEdit, QSpinBox {
    background-color: #0a101c;
    color: #f1f5f9;
    border: 1px solid #243149;
    border-radius: 5px;
    padding: 3px 7px;
    font-size: 11px;
    selection-background-color: #1d4ed8;
}
QLineEdit:focus, QSpinBox:focus {
    border-color: #38bdf8;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 14px;
    background-color: #131c30;
    border: none;
}
QComboBox {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #243149;
    border-radius: 5px;
    padding: 3px 22px 3px 8px;
    font-size: 11px;
}
QComboBox:hover, QComboBox:on {
    border-color: #38bdf8;
    background-color: #162035;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    background: transparent;
}
QComboBox QAbstractItemView, QComboBox QListView {
    background-color: #0b1220;
    color: #e2e8f0;
    border: 1px solid #38bdf8;
    selection-background-color: #132746;
    selection-color: #38bdf8;
    outline: 0px;
    padding: 3px;
}
QCheckBox {
    spacing: 6px;
    color: #e2e8f0;
    font-size: 11px;
}
QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #475569;
    background-color: #0a101c;
}
QCheckBox::indicator:hover {
    border-color: #38bdf8;
}
QCheckBox::indicator:checked {
    background-color: #0284c7;
    border-color: #38bdf8;
}
QTableWidget {
    background-color: #0a101d;
    alternate-background-color: #0f192c;
    color: #f1f5f9;
    gridline-color: #152033;
    border: 1px solid #1e293b;
    border-radius: 6px;
    selection-background-color: #132746;
    selection-color: #f8fafc;
    outline: none;
}
QTableWidget::item {
    padding: 2px 6px;
    border: none;
}
QHeaderView::section {
    background-color: #0e172a;
    color: #94a3b8;
    font-weight: 700;
    font-size: 11px;
    padding: 6px 6px;
    border: none;
    border-right: 1px solid #182234;
    border-bottom: 1px solid #1e293b;
}
QPlainTextEdit {
    background-color: #080d18;
    color: #e2e8f0;
    border: 1px solid #1e293b;
    border-radius: 6px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 11px;
    selection-background-color: #1d4ed8;
}
QSplitter::handle {
    background-color: #1e293b;
    height: 5px;
    border-radius: 2px;
}
QSplitter::handle:hover {
    background-color: #38bdf8;
}
QMenu {
    background-color: #0b1220;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #132746;
    color: #38bdf8;
}
QToolTip {
    background-color: #0b1220;
    color: #f1f5f9;
    border: 1px solid #334155;
    padding: 4px 8px;
    border-radius: 4px;
}
QScrollBar:vertical {
    background: #0a101d;
    width: 8px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: #243149;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #38bdf8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: #0a101d;
    height: 8px;
    margin: 0px;
}
QScrollBar::handle:horizontal {
    background: #243149;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #38bdf8;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
"""


def _find_window_icon() -> str | None:
    for cand in (
        _APP_DIR / "megamu_dashboard_icon.ico",
        _APP_DIR.parent / "megamu_dashboard_icon.ico",
        _BUNDLE_DIR / "megamu_dashboard_icon.ico",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _build_hwid_window_and_app(
    existing_app=None,
    initial_cfg: dict | None = None,
    initial_monitors: list | None = None,
    initial_account_mgr=None,
):
    """Khởi tạo Qt6 QApplication + HWIDLauncherWindow (tách riêng để test headless dễ dàng)."""
    from PySide6.QtCore import QObject, QPointF, Qt, QTimer, Signal
    from PySide6.QtGui import (
        QBrush,
        QColor,
        QIcon,
        QPalette,
        QPainter,
        QPen,
        QPolygonF,
        QTextCharFormat,
        QTextCursor,
    )
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QFormLayout,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QSpinBox,
        QSplitter,
        QStackedWidget,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )

    def _build_dark_palette() -> QPalette:
        pal = QPalette()
        pal.setColor(QPalette.Window, QColor("#070b14"))
        pal.setColor(QPalette.WindowText, QColor("#f1f5f9"))
        pal.setColor(QPalette.Base, QColor("#0b1220"))
        pal.setColor(QPalette.AlternateBase, QColor("#0f192c"))
        pal.setColor(QPalette.ToolTipBase, QColor("#0b1220"))
        pal.setColor(QPalette.ToolTipText, QColor("#f1f5f9"))
        pal.setColor(QPalette.Text, QColor("#f1f5f9"))
        pal.setColor(QPalette.Button, QColor("#131c30"))
        pal.setColor(QPalette.ButtonText, QColor("#f1f5f9"))
        pal.setColor(QPalette.BrightText, QColor("#38bdf8"))
        pal.setColor(QPalette.Highlight, QColor("#132746"))
        pal.setColor(QPalette.HighlightedText, QColor("#38bdf8"))
        pal.setColor(QPalette.PlaceholderText, QColor("#64748b"))
        pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#475569"))
        pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#475569"))
        return pal

    class _ChevronComboBox(QComboBox):
        """QComboBox tự vẽ mũi tên vector để luôn sắc nét trên Dark Ops HiDPI."""

        def paintEvent(self, event) -> None:
            super().paintEvent(event)
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            cx = self.width() - 12.0
            cy = self.height() / 2.0
            pen = QPen(QColor("#38bdf8" if self.underMouse() else "#94a3b8"), 1.6)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(
                QPolygonF([QPointF(cx - 4.0, cy - 1.5), QPointF(cx, cy + 2.5), QPointF(cx + 4.0, cy - 1.5)])
            )
            p.end()

    class _UiSignals(QObject):
        log_msg = Signal(str, str)
        row_update = Signal(str, dict)
        launch_finished = Signal()
        hwid_finished = Signal(str)
        accounts_changed = Signal()

    class _AccountEditDialog(QDialog):
        """Hộp thoại thêm / sửa tài khoản Auto Login cho MEGAMU."""

        def __init__(self, account: dict | None = None, spot_profiles: dict | None = None, parent=None):
            super().__init__(parent)
            is_edit = account is not None
            self.setWindowTitle("✏ Sửa tài khoản Auto Login" if is_edit else "+ Thêm tài khoản Auto Login")
            self.setMinimumWidth(460)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            acc = account or {}
            form = QFormLayout()
            form.setSpacing(8)

            self.ed_user = QLineEdit(str(acc.get("username", "")))
            self.ed_user.setPlaceholderText("Tên đăng nhập MEGAMU...")
            self.ed_user.setFixedHeight(28)

            self.ed_pass = QLineEdit(str(acc.get("password", "")))
            self.ed_pass.setEchoMode(QLineEdit.Password)
            self.ed_pass.setPlaceholderText("Mật khẩu đăng nhập...")
            self.ed_pass.setFixedHeight(28)
            btn_eye = QPushButton("👁")
            btn_eye.setCheckable(True)
            btn_eye.setFixedSize(32, 28)
            btn_eye.setToolTip("Hiện / ẩn mật khẩu")
            btn_eye.toggled.connect(lambda on: self.ed_pass.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
            pass_row = QHBoxLayout()
            pass_row.setSpacing(6)
            pass_row.addWidget(self.ed_pass, 1)
            pass_row.addWidget(btn_eye)

            self.sp_server = QSpinBox()
            self.sp_server.setRange(1, 20)
            try:
                self.sp_server.setValue(max(1, min(20, int(acc.get("server", 3) or 3))))
            except Exception:
                self.sp_server.setValue(3)
            self.sp_server.setFixedHeight(28)

            self.cb_char = _ChevronComboBox()
            self.cb_char.setEditable(True)
            self.cb_char.setFixedHeight(28)
            char_items = [""]
            for c_name in acc.get("characters_list") or []:
                c_str = str(c_name or "").strip()
                if c_str and c_str not in char_items:
                    char_items.append(c_str)
            cur_char = str(acc.get("character", "") or "").strip()
            if cur_char and cur_char not in char_items:
                char_items.append(cur_char)
            for c_str in char_items:
                self.cb_char.addItem(c_str)
            self.cb_char.setCurrentText(cur_char)
            if self.cb_char.lineEdit():
                self.cb_char.lineEdit().setPlaceholderText("Tên nhân vật hoặc để trống = nhân vật đầu tiên")

            self.cb_slot_pref = _ChevronComboBox()
            self.cb_slot_pref.setFixedHeight(28)
            self.cb_slot_pref.addItem("(Không cố định)", None)
            for idx in range(1, 31):
                self.cb_slot_pref.addItem(f"Slot #{idx}", idx)
            pref_val = acc.get("preferred_slot")
            if pref_val is not None:
                try:
                    p_int = int(pref_val)
                    found_idx = self.cb_slot_pref.findData(p_int)
                    if found_idx >= 0:
                        self.cb_slot_pref.setCurrentIndex(found_idx)
                except Exception:
                    pass

            self.ed_cat = QLineEdit(str(acc.get("category", "Chung") or "Chung"))
            self.ed_cat.setPlaceholderText("VD: Chung, Cày Zen, Boss...")
            self.ed_cat.setFixedHeight(28)

            self.ed_token = QLineEdit(str(acc.get("token", "") or ""))
            self.ed_token.setPlaceholderText("Tùy chọn — dùng nếu không lưu mật khẩu")
            self.ed_token.setFixedHeight(28)

            self.cb_spot_profile = _ChevronComboBox()
            self.cb_spot_profile.setFixedHeight(28)
            self.cb_spot_profile.addItem("(Theo cấu hình chung)", "")
            for p_name in sorted((spot_profiles or {}).keys()):
                p_cfg = (spot_profiles or {}).get(p_name) or {}
                self.cb_spot_profile.addItem(
                    f"{p_name} ({p_cfg.get('map', 'arena')} {p_cfg.get('x', 125)},{p_cfg.get('y', 125)})",
                    p_name,
                )
            cur_sp_prof = str(acc.get("spot_profile", "") or "").strip()
            sp_idx = self.cb_spot_profile.findData(cur_sp_prof)
            if sp_idx >= 0:
                self.cb_spot_profile.setCurrentIndex(sp_idx)
            elif cur_sp_prof:
                self.cb_spot_profile.addItem(cur_sp_prof, cur_sp_prof)
                self.cb_spot_profile.setCurrentIndex(self.cb_spot_profile.count() - 1)

            self.cb_spot_map = _ChevronComboBox()
            self.cb_spot_map.setEditable(True)
            self.cb_spot_map.setFixedHeight(28)
            for m_opt in [""] + _load_megamu_map_names():
                self.cb_spot_map.addItem(m_opt)
            self.cb_spot_map.setCurrentText(str(acc.get("spot_map", "") or ""))
            if self.cb_spot_map.lineEdit():
                self.cb_spot_map.lineEdit().setPlaceholderText("Để trống = dùng Map chung trong Cài đặt")

            self.sp_spot_x = QSpinBox()
            self.sp_spot_x.setRange(-1, 255)
            self.sp_spot_x.setSpecialValueText("Mặc định")
            try:
                self.sp_spot_x.setValue(int(acc["spot_x"]) if acc.get("spot_x") is not None else -1)
            except Exception:
                self.sp_spot_x.setValue(-1)
            self.sp_spot_x.setFixedHeight(28)

            self.sp_spot_y = QSpinBox()
            self.sp_spot_y.setRange(-1, 255)
            self.sp_spot_y.setSpecialValueText("Mặc định")
            try:
                self.sp_spot_y.setValue(int(acc["spot_y"]) if acc.get("spot_y") is not None else -1)
            except Exception:
                self.sp_spot_y.setValue(-1)
            self.sp_spot_y.setFixedHeight(28)

            spot_xy_row = QHBoxLayout()
            spot_xy_row.setSpacing(6)
            spot_xy_row.addWidget(QLabel("X:"))
            spot_xy_row.addWidget(self.sp_spot_x, 1)
            spot_xy_row.addWidget(QLabel("Y:"))
            spot_xy_row.addWidget(self.sp_spot_y, 1)

            self.sp_off_sec = QSpinBox()
            self.sp_off_sec.setRange(-1, 3600)
            self.sp_off_sec.setSpecialValueText("Mặc định (chung)")
            self.sp_off_sec.setSuffix(" giây")
            try:
                self.sp_off_sec.setValue(int(acc["offattack_delay_sec"]) if acc.get("offattack_delay_sec") is not None else -1)
            except Exception:
                self.sp_off_sec.setValue(-1)
            self.sp_off_sec.setFixedHeight(28)

            self.sp_cycle_min = QSpinBox()
            self.sp_cycle_min.setRange(0, 1440)
            self.sp_cycle_min.setSpecialValueText("Mặc định (chung)")
            self.sp_cycle_min.setSuffix(" phút")
            try:
                self.sp_cycle_min.setValue(max(0, min(1440, int(acc.get("cycle_minutes") or 0))))
            except Exception:
                self.sp_cycle_min.setValue(0)
            self.sp_cycle_min.setFixedHeight(28)

            self.cb_spot_mode = _ChevronComboBox()
            self.cb_spot_mode.setFixedHeight(28)
            self.cb_spot_mode.addItem("Theo cấu hình chung", "")
            self.cb_spot_mode.addItem("Bật (Ra bãi + OffAttack)", "spot_off")
            self.cb_spot_mode.addItem("Chỉ ra bãi (Không OffAttack)", "spot_only")
            self.cb_spot_mode.addItem("Tắt (Chỉ mở & Login bình thường)", "none")
            sm_idx = self.cb_spot_mode.findData(str(acc.get("spot_mode", "") or "").strip())
            if sm_idx >= 0:
                self.cb_spot_mode.setCurrentIndex(sm_idx)

            form.addRow("Tài khoản (Username):", self.ed_user)
            form.addRow("Mật khẩu:", pass_row)
            form.addRow("Server mặc định:", self.sp_server)
            form.addRow("Nhân vật mục tiêu:", self.cb_char)
            form.addRow("Slot ưu tiên:", self.cb_slot_pref)
            form.addRow("Nhóm (Category):", self.ed_cat)
            form.addRow("Token (tùy chọn):", self.ed_token)
            form.addRow("Chế độ Ra bãi / OffAttack:", self.cb_spot_mode)
            form.addRow("Config bãi (Profile):", self.cb_spot_profile)
            form.addRow("Map bãi riêng (tùy chọn):", self.cb_spot_map)
            form.addRow("Tọa độ bãi riêng (X/Y):", spot_xy_row)
            form.addRow("Chờ OffAttack (giây):", self.sp_off_sec)
            form.addRow("Chu kỳ Relog (phút):", self.sp_cycle_min)
            lay.addLayout(form)

            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.button(QDialogButtonBox.Ok).setText("Lưu tài khoản")
            btns.button(QDialogButtonBox.Ok).setProperty("tone", "success")
            btns.button(QDialogButtonBox.Cancel).setText("Hủy")
            btns.accepted.connect(self._on_accept)
            btns.rejected.connect(self.reject)
            lay.addWidget(btns)

        def _on_accept(self) -> None:
            if not self.ed_user.text().strip():
                QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng nhập Tên tài khoản (Username).")
                self.ed_user.setFocus()
                return
            self.accept()

        def get_data(self) -> dict:
            return {
                "username": self.ed_user.text().strip(),
                "password": self.ed_pass.text(),
                "server": int(self.sp_server.value()),
                "character": self.cb_char.currentText().strip(),
                "preferred_slot": self.cb_slot_pref.currentData(),
                "category": self.ed_cat.text().strip() or "Chung",
                "token": self.ed_token.text().strip(),
                "spot_profile": str(self.cb_spot_profile.currentData() or "").strip(),
                "spot_map": self.cb_spot_map.currentText().strip(),
                "spot_x": int(self.sp_spot_x.value()),
                "spot_y": int(self.sp_spot_y.value()),
                "offattack_delay_sec": int(self.sp_off_sec.value()),
                "cycle_minutes": int(self.sp_cycle_min.value()),
                "spot_mode": str(self.cb_spot_mode.currentData() or "").strip(),
            }

    class _SpotQuickSetupDialog(QDialog):
        """Hộp thoại setup nhanh Profile bãi, Map, Tọa độ X/Y và Chu kỳ cho từng tài khoản hoặc Slot đăng nhập ngoài."""

        def __init__(
            self,
            account: dict,
            spot_profiles: dict | None = None,
            title_name: str = "",
            is_manual_slot: bool = False,
            parent=None,
        ):
            super().__init__(parent)
            uname = title_name or str(account.get("username", "") or "")
            self.setWindowTitle(f"🗺 Setup Bãi & Thời Gian — {uname}")
            self.setMinimumWidth(420)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            form = QFormLayout()
            form.setSpacing(8)

            self.cb_profile = _ChevronComboBox()
            self.cb_profile.setFixedHeight(28)
            self.cb_profile.addItem("(Theo cấu hình chung)", "")
            for p_name in sorted((spot_profiles or {}).keys()):
                p_cfg = (spot_profiles or {}).get(p_name) or {}
                self.cb_profile.addItem(
                    f"{p_name} ({p_cfg.get('map', 'arena')} {p_cfg.get('x', 125)},{p_cfg.get('y', 125)})",
                    p_name,
                )
            cur_prof = str(account.get("spot_profile", "") or "").strip()
            p_idx = self.cb_profile.findData(cur_prof)
            if p_idx >= 0:
                self.cb_profile.setCurrentIndex(p_idx)

            self.cb_map = _ChevronComboBox()
            self.cb_map.setEditable(True)
            self.cb_map.setFixedHeight(28)
            for m_opt in [""] + _load_megamu_map_names():
                self.cb_map.addItem(m_opt)
            self.cb_map.setCurrentText(str(account.get("spot_map", "") or ""))
            if self.cb_map.lineEdit():
                self.cb_map.lineEdit().setPlaceholderText("Để trống = dùng theo Profile / Chung")

            self.sp_x = QSpinBox()
            self.sp_x.setRange(-1, 255)
            self.sp_x.setSpecialValueText("Mặc định")
            self.sp_x.setFixedHeight(28)
            try:
                self.sp_x.setValue(int(account["spot_x"]) if account.get("spot_x") is not None else -1)
            except Exception:
                self.sp_x.setValue(-1)

            self.sp_y = QSpinBox()
            self.sp_y.setRange(-1, 255)
            self.sp_y.setSpecialValueText("Mặc định")
            self.sp_y.setFixedHeight(28)
            try:
                self.sp_y.setValue(int(account["spot_y"]) if account.get("spot_y") is not None else -1)
            except Exception:
                self.sp_y.setValue(-1)

            xy_row = QHBoxLayout()
            xy_row.setSpacing(6)
            xy_row.addWidget(QLabel("X:"))
            xy_row.addWidget(self.sp_x, 1)
            xy_row.addWidget(QLabel("Y:"))
            xy_row.addWidget(self.sp_y, 1)

            self.sp_off_sec = QSpinBox()
            self.sp_off_sec.setRange(-1, 3600)
            self.sp_off_sec.setSpecialValueText("Mặc định (chung)")
            self.sp_off_sec.setSuffix(" giây")
            self.sp_off_sec.setFixedHeight(28)
            try:
                self.sp_off_sec.setValue(int(account["offattack_delay_sec"]) if account.get("offattack_delay_sec") is not None else -1)
            except Exception:
                self.sp_off_sec.setValue(-1)

            self.sp_cycle = QSpinBox()
            self.sp_cycle.setRange(0, 1440)
            self.sp_cycle.setSpecialValueText("Mặc định (chung)")
            self.sp_cycle.setSuffix(" phút")
            self.sp_cycle.setFixedHeight(28)
            try:
                self.sp_cycle.setValue(max(0, min(1440, int(account.get("cycle_minutes") or 0))))
            except Exception:
                self.sp_cycle.setValue(0)

            self.cb_spot_mode = _ChevronComboBox()
            self.cb_spot_mode.setFixedHeight(28)
            if is_manual_slot:
                self.cb_spot_mode.addItem("Tắt (Đăng nhập ngoài bình thường — không auto bãi)", "none")
                self.cb_spot_mode.addItem("Bật (Ra bãi + OffAttack)", "spot_off")
                self.cb_spot_mode.addItem("Chỉ ra bãi (Không OffAttack)", "spot_only")
                default_mode = str(account.get("spot_mode", "none") or "none").strip()
            else:
                self.cb_spot_mode.addItem("Theo cấu hình chung", "")
                self.cb_spot_mode.addItem("Bật (Ra bãi + OffAttack)", "spot_off")
                self.cb_spot_mode.addItem("Chỉ ra bãi (Không OffAttack)", "spot_only")
                self.cb_spot_mode.addItem("Tắt (Chỉ mở & Login bình thường)", "none")
                default_mode = str(account.get("spot_mode", "") or "").strip()
            sm_idx = self.cb_spot_mode.findData(default_mode)
            if sm_idx >= 0:
                self.cb_spot_mode.setCurrentIndex(sm_idx)

            form.addRow("Chế độ Ra bãi / OffAttack:", self.cb_spot_mode)
            form.addRow("Profile Config bãi:", self.cb_profile)
            form.addRow("Map riêng (tùy chọn):", self.cb_map)
            form.addRow("Tọa độ riêng (X / Y):", xy_row)
            form.addRow("Chờ OffAttack (giây):", self.sp_off_sec)
            form.addRow("Chu kỳ Relog (phút):", self.sp_cycle)
            lay.addLayout(form)

            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.button(QDialogButtonBox.Ok).setText("Lưu cấu hình bãi")
            btns.button(QDialogButtonBox.Ok).setProperty("tone", "success")
            btns.button(QDialogButtonBox.Cancel).setText("Hủy")
            btns.accepted.connect(self.accept)
            btns.rejected.connect(self.reject)
            lay.addWidget(btns)

        def get_data(self) -> dict:
            return {
                "spot_profile": str(self.cb_profile.currentData() or "").strip(),
                "spot_map": self.cb_map.currentText().strip(),
                "spot_x": int(self.sp_x.value()),
                "spot_y": int(self.sp_y.value()),
                "offattack_delay_sec": int(self.sp_off_sec.value()),
                "cycle_minutes": int(self.sp_cycle.value()),
                "spot_mode": str(self.cb_spot_mode.currentData() or "").strip(),
            }

    class _ImportAccountsDialog(QDialog):
        """Hộp thoại nhập hàng loạt tài khoản từ văn bản hoặc file TXT."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("📥 Nhập hàng loạt tài khoản (TXT)")
            self.setMinimumSize(540, 360)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(8)

            hint = QLabel(
                "Mỗi dòng 1 tài khoản theo định dạng: username|password|character|server (hỗ trợ dấu | , ; hoặc khoảng trắng).\n"
                "Ví dụ: acc_farm01|Pass123|TenNV|3"
            )
            hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
            hint.setWordWrap(True)
            lay.addWidget(hint)

            self.txt_lines = QPlainTextEdit()
            self.txt_lines.setPlaceholderText("acc_farm01|Pass123|NhanVat01|3\nacc_farm02|Pass456|NhanVat02|3")
            lay.addWidget(self.txt_lines, 1)

            row = QHBoxLayout()
            btn_file = QPushButton("📂 Nạp từ file .TXT...")
            btn_file.clicked.connect(self._pick_file)
            row.addWidget(btn_file)
            row.addStretch(1)
            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.button(QDialogButtonBox.Ok).setText("📥 Nhập danh sách")
            btns.button(QDialogButtonBox.Ok).setProperty("tone", "success")
            btns.button(QDialogButtonBox.Cancel).setText("Hủy")
            btns.accepted.connect(self.accept)
            btns.rejected.connect(self.reject)
            row.addWidget(btns)
            lay.addLayout(row)

        def _pick_file(self) -> None:
            p, _ = QFileDialog.getOpenFileName(
                self, "Chọn file TXT danh sách tài khoản", str(_APP_DIR), "Text (*.txt);;All (*.*)"
            )
            if p:
                try:
                    self.txt_lines.setPlainText(Path(p).read_text(encoding="utf-8", errors="replace"))
                except Exception as exc:
                    QMessageBox.warning(self, "Lỗi đọc file", str(exc))

        def raw_text(self) -> str:
            return self.txt_lines.toPlainText()

    class _InjectPidDialog(QDialog):
        """Hộp thoại nạp nhanh HWID DLL vào tiến trình đang chạy theo PID."""

        def __init__(self, default_dll: str, default_seed: str, default_bypass: bool, parent=None):
            super().__init__(parent)
            self.setWindowTitle("💉 Nạp HWID DLL vào PID đang chạy")
            self.setMinimumWidth(460)
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 14, 14, 14)
            lay.setSpacing(10)

            form = QFormLayout()
            form.setSpacing(8)
            self.sp_pid = QSpinBox()
            self.sp_pid.setRange(1, 9_999_999)
            self.sp_pid.setValue(1000)

            self.ed_seed = QLineEdit(default_seed or "Slot_01")
            self.ed_dll = QLineEdit(default_dll or _find_default_dll())
            dll_row = QHBoxLayout()
            dll_row.setSpacing(6)
            dll_row.addWidget(self.ed_dll, 1)
            btn_br = QPushButton("Chọn...")
            btn_br.clicked.connect(self._browse_dll)
            dll_row.addWidget(btn_br)

            self.chk_bypass = QCheckBox("Bypass Mutex")
            self.chk_bypass.setChecked(default_bypass)

            form.addRow("PID tiến trình:", self.sp_pid)
            form.addRow("Slot HWID Seed:", self.ed_seed)
            form.addRow("File DLL:", dll_row)
            form.addRow("", self.chk_bypass)
            lay.addLayout(form)

            btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btns.button(QDialogButtonBox.Ok).setText("Nạp DLL ngay")
            btns.button(QDialogButtonBox.Ok).setProperty("tone", "success")
            btns.button(QDialogButtonBox.Cancel).setText("Hủy")
            btns.accepted.connect(self.accept)
            btns.rejected.connect(self.reject)
            lay.addWidget(btns)

        def _browse_dll(self) -> None:
            p, _ = QFileDialog.getOpenFileName(
                self, "Chọn HWID DLL", str(Path(self.ed_dll.text()).parent if self.ed_dll.text() else _APP_DIR),
                "DLL (*.dll);;All (*.*)",
            )
            if p:
                self.ed_dll.setText(p)

    class HWIDLauncherWindow(QMainWindow):
        """Giao diện chính HWID Launcher Pro — Qt6 Dark Ops."""

        COL_DEL = 0
        COL_SLOT = 1
        COL_ACC = 2
        COL_STATUS = 3
        COL_PID = 4
        COL_MUTEX = 5
        COL_SPOT = 6
        COL_HWID = 7
        COL_ACTIONS = 8

        def __init__(
            self,
            initial_cfg: dict | None = None,
            initial_monitors: list | None = None,
            initial_account_mgr=None,
        ):
            super().__init__()
            self._cfg = dict(initial_cfg if initial_cfg is not None else load_saved_config())
            self._monitors = list(initial_monitors if initial_monitors is not None else get_monitors())
            self._slot_accounts: dict[str, str] = {
                str(k): str(v or "") for k, v in (self._cfg.get("slot_accounts") or {}).items()
            }
            self._init_warnings: list[str] = []
            self._account_mgr = initial_account_mgr if initial_account_mgr is not None else self._init_account_manager()
            self._busy_launching = False
            self._busy_hwid = False
            self._closing = False
            self._rows: dict[str, dict] = {}
            self._spot_profiles: dict[str, dict] = self._load_spot_profiles_from_cfg(self._cfg)
            self._slot_spots: dict[str, dict] = {
                str(k): dict(v) for k, v in (self._cfg.get("slot_spots") or {}).items() if isinstance(v, dict)
            }
            self._slot_next_cycle_at: dict[str, float] = {}
            self._slot_offattack_rem: dict[str, int] = {}
            self._slot_cycle_busy: set[str] = set()
            self._slot_pk_guard_busy: set[str] = set()
            self._last_pk_guard_ts: float = 0.0
            self._slot_paused: set[str] = set()
            self._slot_ops_locks: dict[str, threading.Lock] = {}
            self._slot_ops_guard = threading.Lock()
            self._signals = _UiSignals(self)
            self._signals.log_msg.connect(self._append_log)
            self._signals.row_update.connect(self._apply_row_patch)
            self._signals.launch_finished.connect(self._on_launch_finished)
            self._signals.hwid_finished.connect(self._on_hwid_finished)
            self._signals.accounts_changed.connect(self._on_accounts_synced_from_engine)

            self.setWindowTitle(f"HWID Launcher Pro v{HWID_APP_VERSION} (Qt6) — Đa Slot HWID & Auto Login")
            ico = _find_window_icon()
            if ico:
                self.setWindowIcon(QIcon(ico))
            self.resize(1320, 820)
            self.setMinimumSize(1120, 680)

            self._seed_preferred_slot_defaults()
            self._build_ui()
            self._populate_initial_slots()
            self._refresh_accounts_table()
            self._refresh_status_chips()

            self._pid_timer = QTimer(self)
            self._pid_timer.setInterval(2500)
            self._pid_timer.timeout.connect(self._auto_poll_pids)
            self._pid_timer.start()

            self._spot_cycle_timer = QTimer(self)
            self._spot_cycle_timer.setInterval(1000)
            self._spot_cycle_timer.timeout.connect(self._on_spot_cycle_tick)
            self._spot_cycle_timer.start()

            acc_cnt = len(getattr(self._account_mgr, "accounts", []) or []) if self._account_mgr else 0
            self._append_log(
                f"Sẵn sàng · Phát hiện {len(self._monitors)} màn hình · {self.table.rowCount()} Slot HWID · {acc_cnt} tài khoản Auto Login.",
                "INFO",
            )
            for w in self._init_warnings:
                self._append_log(w, "WARN")

        # ------------------------------------------------------------------
        # UI CONSTRUCTION
        # ------------------------------------------------------------------
        def _make_chip(self, title: str, value: str, tone: str = "info") -> tuple[QFrame, QLabel]:
            chip = QFrame()
            chip.setProperty("metricChip", True)
            chip.setProperty("tone", tone)
            chip.setFixedHeight(32)
            hl = QHBoxLayout(chip)
            hl.setContentsMargins(10, 2, 10, 2)
            hl.setSpacing(6)
            lbl_k = QLabel(title)
            lbl_k.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
            lbl_v = QLabel(value)
            lbl_v.setStyleSheet("color: #f8fafc; font-size: 11px; font-weight: 700;")
            hl.addWidget(lbl_k)
            hl.addWidget(lbl_v)
            return chip, lbl_v

        def _set_chip_tone(self, chip: QFrame, tone: str) -> None:
            if chip.property("tone") != tone:
                chip.setProperty("tone", tone)
                chip.style().unpolish(chip)
                chip.style().polish(chip)

        def _btn(self, text: str, cb=None, tone: str = "neutral", tip: str = "", h: int = 28, w: int | None = None) -> QPushButton:
            b = QPushButton(text)
            if tone != "neutral":
                b.setProperty("tone", tone)
            b.setFixedHeight(h)
            if w is not None:
                b.setFixedWidth(w)
            if tip:
                b.setToolTip(tip)
            if cb:
                b.clicked.connect(cb)
            return b

        def _sep(self) -> QFrame:
            s = QFrame()
            s.setFrameShape(QFrame.VLine)
            s.setFixedHeight(18)
            s.setStyleSheet("color: #243149;")
            return s

        def _build_ui(self) -> None:
            central = QWidget()
            self.setCentralWidget(central)
            root = QVBoxLayout(central)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # 1. HEADER BAR
            hdr = QFrame()
            hdr.setObjectName("HeaderBar")
            hdr.setFixedHeight(56)
            hl = QHBoxLayout(hdr)
            hl.setContentsMargins(14, 6, 14, 6)
            hl.setSpacing(10)

            badge = QLabel("⚡ HWID")
            badge.setStyleSheet(
                "background-color: #0c4a6e; color: #38bdf8; border: 1px solid #0284c7; "
                "border-radius: 6px; padding: 4px 9px; font-weight: 800; font-size: 12px;"
            )
            hl.addWidget(badge)

            title_box = QVBoxLayout()
            title_box.setSpacing(1)
            t_row = QHBoxLayout()
            t_row.setSpacing(6)
            lbl_title = QLabel("HWID LAUNCHER PRO")
            lbl_title.setStyleSheet("color: #f8fafc; font-weight: 800; font-size: 14px; letter-spacing: 0.4px;")
            lbl_ver = QLabel(f"Qt6 v{HWID_APP_VERSION}")
            lbl_ver.setStyleSheet(
                "background-color: #132746; color: #38bdf8; border: 1px solid #1e3a5f; "
                "border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;"
            )
            t_row.addWidget(lbl_title)
            t_row.addWidget(lbl_ver)
            t_row.addStretch(1)
            lbl_sub = QLabel("Khởi chạy đa cửa sổ · Mỗi Slot 1 HWID riêng · Chia lưới màn hình")
            lbl_sub.setStyleSheet("color: #64748b; font-size: 11px;")
            title_box.addLayout(t_row)
            title_box.addWidget(lbl_sub)
            hl.addLayout(title_box)
            hl.addStretch(1)

            self.chip_slots, self.lbl_chip_slots = self._make_chip("Slots:", "0 / 0 đang chạy", "info")
            self.chip_engine, self.lbl_chip_engine = self._make_chip("Engine:", "Kiểm tra...", "info")
            is_adm = HWIDLauncher.is_admin()
            self.chip_admin, self.lbl_chip_admin = self._make_chip(
                "Quyền:",
                "Administrator ✓" if is_adm else "User thường",
                "ok" if is_adm else "danger",
            )
            hl.addWidget(self.chip_slots)
            hl.addWidget(self.chip_engine)
            hl.addWidget(self.chip_admin)
            if not is_adm:
                self.btn_admin = self._btn(
                    "🛡 Chạy Admin",
                    self._on_admin,
                    tone="warn",
                    tip="Khởi động lại ứng dụng với quyền Administrator để đọc/nạp PID ổn định",
                    h=32,
                )
                hl.addWidget(self.btn_admin)
            else:
                self.btn_admin = None

            root.addWidget(hdr)

            # 2. NAVIGATION BAR (Tách riêng Tab Bảng Slot rộng tối đa & Tab Cài đặt)
            nav = QFrame()
            nav.setObjectName("NavBar")
            nav.setFixedHeight(40)
            nl = QHBoxLayout(nav)
            nl.setContentsMargins(14, 4, 14, 4)
            nl.setSpacing(8)

            self.btn_tab_main = QPushButton("🚀 Quản lý Slot & Màn hình")
            self.btn_tab_main.setProperty("navTab", True)
            self.btn_tab_main.setCheckable(True)
            self.btn_tab_main.setFixedHeight(28)
            self.btn_tab_main.clicked.connect(lambda: self.switch_tab(0))

            self.btn_tab_accounts = QPushButton("🔑 Tài khoản Auto Login")
            self.btn_tab_accounts.setProperty("navTab", True)
            self.btn_tab_accounts.setCheckable(True)
            self.btn_tab_accounts.setFixedHeight(28)
            self.btn_tab_accounts.clicked.connect(lambda: self.switch_tab(1))

            self.btn_tab_settings = QPushButton("⚙ Cài đặt & Cấu hình")
            self.btn_tab_settings.setProperty("navTab", True)
            self.btn_tab_settings.setCheckable(True)
            self.btn_tab_settings.setFixedHeight(28)
            self.btn_tab_settings.clicked.connect(lambda: self.switch_tab(2))

            nl.addWidget(self.btn_tab_main)
            nl.addWidget(self.btn_tab_accounts)
            nl.addWidget(self.btn_tab_settings)
            nl.addStretch(1)

            self.lbl_cfg_summary = QLabel("")
            self.lbl_cfg_summary.setStyleSheet("color: #94a3b8; font-size: 11px;")
            nl.addWidget(self.lbl_cfg_summary)
            nl.addWidget(self._sep())
            nl.addWidget(
                self._btn(
                    "💉 Nạp PID ngoài",
                    self._on_inject_external_pid,
                    tone="ghost",
                    h=26,
                    tip="Nạp HWID DLL vào 1 tiến trình PID đang chạy bên ngoài",
                )
            )
            self._update_info: dict | None = None
            self.btn_update = self._btn(
                "🔄 Cập nhật",
                lambda: self.check_for_updates_ui(manual=True),
                tone="ghost",
                h=26,
                tip="Kiểm tra và tải bản cập nhật HWID Launcher mới nhất từ GitHub Releases",
            )
            nl.addWidget(self.btn_update)
            root.addWidget(nav)
            QTimer.singleShot(2500, lambda: self.check_for_updates_ui(manual=False))

            # 3. STACKED PAGES
            self.stack = QStackedWidget()
            root.addWidget(self.stack, 1)

            # ==============================================================
            # PAGE 0: WORKSPACE CHÍNH (MAXIMIZED CHO BẢNG SLOT + MÀN HÌNH)
            # ==============================================================
            self.page_main = QWidget()
            ml = QVBoxLayout(self.page_main)
            ml.setContentsMargins(10, 8, 10, 8)
            ml.setSpacing(6)

            splitter = QSplitter(Qt.Vertical)
            splitter.setHandleWidth(5)

            top_panel = QWidget()
            tpl = QVBoxLayout(top_panel)
            tpl.setContentsMargins(0, 0, 0, 0)
            tpl.setSpacing(6)

            # 3A. Slot Action Toolbar
            bar = QFrame()
            bar.setProperty("surface", "toolbar")
            bar.setFixedHeight(40)
            tbl = QHBoxLayout(bar)
            tbl.setContentsMargins(10, 4, 10, 4)
            tbl.setSpacing(6)

            self.btn_select_all = self._btn(
                "☑ Chọn hết",
                self._on_toggle_select_all,
                tone="ghost",
                tip="Chọn tất cả dòng trong bảng (hoặc bỏ chọn nếu đã chọn hết) — hỗ trợ Ctrl/Shift",
            )
            tbl.addWidget(self.btn_select_all)
            tbl.addWidget(self._sep())

            self.btn_open_sel = self._btn("▶ Mở chọn", lambda: self._launch_slots(self._get_target_slots(selected_only=True)), tone="success", tip="Mở các Slot đang chọn trong bảng")
            self.btn_open_all = self._btn("🚀 Mở hết", lambda: self._launch_slots(self._get_target_slots(selected_only=False)), tone="primary", tip="Mở tất cả Slot trong bảng")
            self.btn_close_sel = self._btn("⏹ Đóng chọn", lambda: self._on_close_slots(self._get_target_slots(selected_only=True), confirm_all=False), tone="warn", tip="Đóng các Slot đang chọn")
            self.btn_close_all = self._btn("✕ Đóng hết", lambda: self._on_close_slots(self._get_target_slots(selected_only=False), confirm_all=True), tone="danger", tip="Đóng toàn bộ Slot đang chạy")

            tbl.addWidget(self.btn_open_sel)
            tbl.addWidget(self.btn_open_all)
            tbl.addWidget(self.btn_close_sel)
            tbl.addWidget(self.btn_close_all)
            tbl.addWidget(self._sep())

            tbl.addWidget(self._btn("+ Thêm", self._on_add_slot, tip="Thêm nhanh 1 Slot HWID nối tiếp (không cần nhập tên)"))
            tbl.addWidget(self._btn("- Xóa", self._on_remove_slots, tone="ghost", tip="Xóa các Slot đang chọn"))
            tbl.addWidget(self._sep())
            self.chk_auto_login = QCheckBox("🔑 Auto Login")
            self.chk_auto_login.setChecked(bool(self._cfg.get("auto_login_enabled", True)))
            self.chk_auto_login.setToolTip("Tự động chọn Server và đăng nhập tài khoản đã chọn cho từng Slot khi mở game")
            self.chk_auto_login.toggled.connect(self._on_autologin_toggled)
            tbl.addWidget(self.chk_auto_login)

            self.chk_auto_spot = QCheckBox("🗺 Ra bãi + OffAttack")
            self.chk_auto_spot.setChecked(bool(self._cfg.get("auto_spot_enabled", False)))
            self.chk_auto_spot.setToolTip("Tự động di chuyển tới bãi chỉ định trong Cài đặt và gửi /offattack sau khi vào game")
            self.chk_auto_spot.toggled.connect(self._on_auto_spot_toggled)
            tbl.addWidget(self.chk_auto_spot)
            tbl.addStretch(1)

            tbl.addWidget(self._btn("🔄 Quét PID", self._on_refresh_pids_clicked, tip="Làm mới trạng thái PID sống/chết"))
            self.btn_check_hwid = self._btn("🔍 Check HWID", self._on_check_hwid, tone="purple", tip="Đọc thông số MachineGuid / HwProfileGuid / VolumeSerial thực tế")
            tbl.addWidget(self.btn_check_hwid)
            self.btn_dispatch_spot = self._btn("🚀 Ra bãi", self._on_dispatch_spot_selected, tone="primary", tip="Đưa các Slot đang chạy (đã chọn, hoặc tất cả nếu chưa chọn) ra bãi chỉ định & OffAttack")
            tbl.addWidget(self.btn_dispatch_spot)
            tbl.addWidget(self._btn("🎯 Focus", self._on_focus_selected, tip="Đưa cửa sổ của Slot đang chọn lên trên cùng"))
            tpl.addWidget(bar)

            # 3B. Slots Table (chiếm toàn bộ phần mở rộng chính)
            self.table = QTableWidget(0, 9)
            self.table.setHorizontalHeaderLabels([
                "Xóa", "Slot (HWID Seed)", "Tài khoản Auto Login", "Trạng thái", "PID", "Mutex", "Bãi / Đếm ngược", "HWID / Nhân vật", "Thao tác"
            ])
            self.table.setAlternatingRowColors(True)
            self.table.setWordWrap(False)
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.setContextMenuPolicy(Qt.CustomContextMenu)
            self.table.customContextMenuRequested.connect(self._on_table_context_menu)
            self.table.cellDoubleClicked.connect(self._on_table_double_click)
            self.table.verticalHeader().setVisible(False)
            self.table.verticalHeader().setDefaultSectionSize(34)

            thdr = self.table.horizontalHeader()
            thdr.setSectionResizeMode(self.COL_DEL, QHeaderView.Fixed)
            thdr.setSectionResizeMode(self.COL_SLOT, QHeaderView.Interactive)
            thdr.setSectionResizeMode(self.COL_ACC, QHeaderView.Interactive)
            thdr.setSectionResizeMode(self.COL_STATUS, QHeaderView.Fixed)
            thdr.setSectionResizeMode(self.COL_PID, QHeaderView.Fixed)
            thdr.setSectionResizeMode(self.COL_MUTEX, QHeaderView.Fixed)
            thdr.setSectionResizeMode(self.COL_SPOT, QHeaderView.Interactive)
            thdr.setSectionResizeMode(self.COL_HWID, QHeaderView.Stretch)
            thdr.setSectionResizeMode(self.COL_ACTIONS, QHeaderView.Fixed)
            self.table.setColumnWidth(self.COL_DEL, 42)
            self.table.setColumnWidth(self.COL_SLOT, 118)
            self.table.setColumnWidth(self.COL_ACC, 200)
            self.table.setColumnWidth(self.COL_STATUS, 128)
            self.table.setColumnWidth(self.COL_PID, 68)
            self.table.setColumnWidth(self.COL_MUTEX, 56)
            self.table.setColumnWidth(self.COL_SPOT, 205)
            self.table.setColumnWidth(self.COL_ACTIONS, 230)
            tpl.addWidget(self.table, 1)

            # 3C. Screen & Window Manager Card
            scr_card = QFrame()
            scr_card.setProperty("surface", "card")
            sl = QVBoxLayout(scr_card)
            sl.setContentsMargins(12, 7, 12, 7)
            sl.setSpacing(6)

            scr_row1 = QHBoxLayout()
            scr_row1.setSpacing(6)
            lbl_scr = QLabel("🖥 MÀN HÌNH:")
            lbl_scr.setStyleSheet("color: #2dd4bf; font-weight: 800; font-size: 11px;")
            scr_row1.addWidget(lbl_scr)

            self.cb_monitor = _ChevronComboBox()
            self.cb_monitor.setFixedHeight(26)
            self.cb_monitor.setMinimumWidth(210)
            self.cb_monitor.setMaximumWidth(280)
            for label, _area in self._monitors:
                self.cb_monitor.addItem(label)
            scr_row1.addWidget(self.cb_monitor)
            btn_ref_mon = self._btn("🔄", self._refresh_monitors, tone="ghost", h=26, w=34, tip="Quét lại danh sách màn hình")
            btn_ref_mon.setStyleSheet("padding: 0px;")
            scr_row1.addWidget(btn_ref_mon)
            scr_row1.addWidget(self._sep())

            scr_row1.addWidget(self._btn("⚡ Tự động", lambda: self._on_arrange("grid"), tone="primary", h=26))
            for c_num, r_num in ((2, 2), (3, 2), (3, 3), (4, 2)):
                scr_row1.addWidget(
                    self._btn(
                        f"{c_num}x{r_num}",
                        lambda _=False, cc=c_num, rr=r_num: self._on_preset_grid(cc, rr),
                        h=26,
                        w=48,
                    )
                )
            scr_row1.addWidget(self._btn("⬌ Ngang", lambda: self._on_arrange("horizontal"), h=26))
            scr_row1.addWidget(self._btn("⬍ Dọc", lambda: self._on_arrange("vertical"), h=26))
            scr_row1.addStretch(1)
            scr_row1.addWidget(self._btn("🗕 Thu gọn", lambda: self._on_win_state(True), tone="ghost", h=26, tip="Thu gọn tất cả cửa sổ"))
            scr_row1.addWidget(self._btn("🗖 Hiện hết", lambda: self._on_win_state(False), tone="ghost", h=26, tip="Hiện lại tất cả cửa sổ"))
            sl.addLayout(scr_row1)

            scr_row2 = QHBoxLayout()
            scr_row2.setSpacing(6)
            l_grid = QLabel("Lưới:")
            l_grid.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
            self.sp_cols = QSpinBox()
            self.sp_cols.setRange(1, 12)
            self.sp_cols.setValue(3)
            self.sp_cols.setFixedSize(46, 26)
            self.sp_rows = QSpinBox()
            self.sp_rows.setRange(1, 12)
            self.sp_rows.setValue(2)
            self.sp_rows.setFixedSize(46, 26)

            scr_row2.addWidget(l_grid)
            scr_row2.addWidget(self.sp_cols)
            scr_row2.addWidget(QLabel("×"))
            scr_row2.addWidget(self.sp_rows)
            scr_row2.addWidget(self._btn("⊞ Xếp lưới", lambda: self._on_arrange("custom_grid"), h=26))
            scr_row2.addWidget(self._sep())

            l_size = QLabel("Cỡ:")
            l_size.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
            self.sp_win_w = QSpinBox()
            self.sp_win_w.setRange(200, 3840)
            self.sp_win_w.setSingleStep(50)
            self.sp_win_w.setValue(800)
            self.sp_win_w.setFixedSize(64, 26)
            self.sp_win_h = QSpinBox()
            self.sp_win_h.setRange(150, 2160)
            self.sp_win_h.setSingleStep(50)
            self.sp_win_h.setValue(600)
            self.sp_win_h.setFixedSize(64, 26)

            scr_row2.addWidget(l_size)
            scr_row2.addWidget(self.sp_win_w)
            scr_row2.addWidget(QLabel("×"))
            scr_row2.addWidget(self.sp_win_h)
            scr_row2.addWidget(self._btn("📐 Áp dụng", lambda: self._on_arrange("fixed"), h=26))
            scr_row2.addWidget(self._btn("800x600", lambda: self._on_preset_fixed(800, 600), tone="ghost", h=26))
            scr_row2.addWidget(self._btn("1024x768", lambda: self._on_preset_fixed(1024, 768), tone="ghost", h=26))
            scr_row2.addStretch(1)

            self.chk_arrange_selected = QCheckBox("Chỉ Slot đang chọn")
            self.chk_arrange_selected.setToolTip("Mặc định sắp xếp toàn bộ game đang chạy; bật để chỉ xếp các Slot đang chọn trong bảng")
            scr_row2.addWidget(self.chk_arrange_selected)
            sl.addLayout(scr_row2)

            tpl.addWidget(scr_card)
            splitter.addWidget(top_panel)

            # 3D. Live Log Card (Bottom of splitter)
            log_card = QFrame()
            log_card.setProperty("surface", "card")
            ll = QVBoxLayout(log_card)
            ll.setContentsMargins(10, 6, 10, 8)
            ll.setSpacing(4)

            lh = QHBoxLayout()
            lh.setSpacing(6)
            lbl_log = QLabel("📜 NHẬT KÝ HOẠT ĐỘNG")
            lbl_log.setStyleSheet("color: #f59e0b; font-weight: 800; font-size: 11px;")
            lh.addWidget(lbl_log)
            lh.addStretch(1)
            lh.addWidget(self._btn("📋 Sao chép", self._copy_logs, tone="ghost", h=22))
            lh.addWidget(self._btn("🗑 Xóa log", lambda: self.log_view.clear(), tone="ghost", h=22))
            ll.addLayout(lh)

            self.log_view = QPlainTextEdit()
            self.log_view.setReadOnly(True)
            self.log_view.setMaximumBlockCount(1000)
            ll.addWidget(self.log_view, 1)
            splitter.addWidget(log_card)

            splitter.setSizes([545, 140])
            ml.addWidget(splitter, 1)
            self.stack.addWidget(self.page_main)

            # ==============================================================
            # PAGE 1: QUẢN LÝ TÀI KHOẢN AUTO LOGIN
            # ==============================================================
            self.page_accounts = QWidget()
            acl_page = QVBoxLayout(self.page_accounts)
            acl_page.setContentsMargins(12, 10, 12, 10)
            acl_page.setSpacing(8)

            acc_bar = QFrame()
            acc_bar.setProperty("surface", "toolbar")
            acc_bar.setFixedHeight(42)
            abl = QHBoxLayout(acc_bar)
            abl.setContentsMargins(10, 4, 10, 4)
            abl.setSpacing(5)

            abl.addWidget(self._btn("+ Thêm", self._on_add_account, tone="success", tip="Thêm tài khoản Auto Login mới"))
            abl.addWidget(self._btn("✏ Sửa", self._on_edit_selected_account, tip="Sửa tài khoản đang chọn"))
            abl.addWidget(self._btn("🗑 Xóa", self._on_delete_selected_accounts, tone="danger", tip="Xóa các tài khoản đang chọn"))
            abl.addWidget(self._sep())
            abl.addWidget(self._btn("📥 Nhập TXT", self._on_import_accounts, tone="primary", tip="Nhập hàng loạt từ text hoặc file TXT"))
            abl.addWidget(self._btn("📤 Xuất TXT", self._on_export_accounts, tone="ghost", tip="Xuất danh sách tài khoản ra file TXT"))
            abl.addWidget(self._sep())
            abl.addWidget(self._btn("⚡ Tự gán Slot", self._on_auto_assign_slots, tone="purple", tip="Tự động ghép tài khoản vào các Slot HWID"))
            abl.addWidget(self._btn("🔄 Tải lại", self._on_reload_accounts, tone="ghost", tip="Đọc lại từ config/megamu_accounts.json"))
            abl.addStretch(1)

            self.cb_acc_group = _ChevronComboBox()
            self.cb_acc_group.setFixedHeight(28)
            self.cb_acc_group.setMinimumWidth(110)
            self.cb_acc_group.setMaximumWidth(150)
            self.cb_acc_group.addItem("Tất cả nhóm", "__ALL__")
            self.cb_acc_group.currentIndexChanged.connect(lambda _i=0: self._refresh_accounts_table())
            abl.addWidget(self.cb_acc_group)

            self.ed_acc_search = QLineEdit()
            self.ed_acc_search.setPlaceholderText("🔍 Tìm TK / NV...")
            self.ed_acc_search.setFixedHeight(28)
            self.ed_acc_search.setMinimumWidth(140)
            self.ed_acc_search.setMaximumWidth(200)
            self.ed_acc_search.textChanged.connect(lambda _t="": self._refresh_accounts_table())
            abl.addWidget(self.ed_acc_search, 1)
            acl_page.addWidget(acc_bar)

            self.acc_table = QTableWidget(0, 12)
            self.acc_table.setHorizontalHeaderLabels([
                "#", "Tài khoản", "Mật khẩu", "Sv", "Nhân vật", "Nhóm", "Profile bãi", "Map riêng", "Tọa độ X / Y", "Off(s) / Relog(p)", "Slot gắn", "Thao tác"
            ])
            self.acc_table.setAlternatingRowColors(True)
            self.acc_table.setWordWrap(False)
            self.acc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.acc_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.acc_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.acc_table.verticalHeader().setVisible(False)
            self.acc_table.verticalHeader().setDefaultSectionSize(34)
            self.acc_table.cellDoubleClicked.connect(lambda r, _c: self._on_edit_account_by_row(r))

            ahdr = self.acc_table.horizontalHeader()
            ahdr.setSectionResizeMode(0, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(1, QHeaderView.Interactive)
            ahdr.setSectionResizeMode(2, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(3, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(4, QHeaderView.Stretch)
            ahdr.setSectionResizeMode(5, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(6, QHeaderView.Interactive)
            ahdr.setSectionResizeMode(7, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(8, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(9, QHeaderView.Fixed)
            ahdr.setSectionResizeMode(10, QHeaderView.Interactive)
            ahdr.setSectionResizeMode(11, QHeaderView.Fixed)
            self.acc_table.setColumnWidth(0, 36)
            self.acc_table.setColumnWidth(1, 122)
            self.acc_table.setColumnWidth(2, 78)
            self.acc_table.setColumnWidth(3, 44)
            self.acc_table.setColumnWidth(5, 72)
            self.acc_table.setColumnWidth(6, 132)
            self.acc_table.setColumnWidth(7, 108)
            self.acc_table.setColumnWidth(8, 122)
            self.acc_table.setColumnWidth(9, 146)
            self.acc_table.setColumnWidth(10, 96)
            self.acc_table.setColumnWidth(11, 100)
            acl_page.addWidget(self.acc_table, 1)

            acc_foot = QFrame()
            acc_foot.setProperty("surface", "card")
            afl = QHBoxLayout(acc_foot)
            afl.setContentsMargins(14, 10, 14, 10)
            afl.setSpacing(10)
            self.lbl_acc_store_info = QLabel("📄 Kho tài khoản Auto Login")
            self.lbl_acc_store_info.setStyleSheet("color: #94a3b8; font-size: 11px;")
            afl.addWidget(self.lbl_acc_store_info, 1)
            self.lbl_autologin_ready = QLabel("")
            self.lbl_autologin_ready.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 700;")
            afl.addWidget(self.lbl_autologin_ready)
            afl.addWidget(self._btn("← Quay lại Bảng Slot", lambda: self.switch_tab(0), tone="primary", h=30))
            acl_page.addWidget(acc_foot)
            self.stack.addWidget(self.page_accounts)

            # ==============================================================
            # PAGE 2: CÀI ĐẶT & ĐƯỜNG DẪN (TÁCH RIÊNG GỌN ĐẸP)
            # ==============================================================
            self.page_settings = QWidget()
            sl_page = QVBoxLayout(self.page_settings)
            sl_page.setContentsMargins(16, 14, 16, 14)
            sl_page.setSpacing(12)

            # Settings Card 1: Đường dẫn Thực thi & DLL
            path_card = QFrame()
            path_card.setProperty("surface", "card")
            pcl = QVBoxLayout(path_card)
            pcl.setContentsMargins(16, 14, 16, 14)
            pcl.setSpacing(10)

            lbl_pc = QLabel("📁 ĐƯỜNG DẪN THỰC THI & HWID DLL")
            lbl_pc.setStyleSheet("color: #38bdf8; font-weight: 800; font-size: 12px; letter-spacing: 0.4px;")
            pcl.addWidget(lbl_pc)

            p_grid = QGridLayout()
            p_grid.setHorizontalSpacing(10)
            p_grid.setVerticalSpacing(10)
            p_grid.setColumnStretch(1, 1)

            self.ed_tool = QLineEdit(str(self._cfg.get("tool_path", _find_default_tool())))
            self.ed_tool.setPlaceholderText("Đường dẫn tới HWIDTool.exe...")
            self.ed_tool.setFixedHeight(30)
            self.ed_tool.textChanged.connect(self._refresh_status_chips)

            self.ed_exe = QLineEdit(str(self._cfg.get("exe_path", "")))
            self.ed_exe.setPlaceholderText("Chọn file Game EXE mục tiêu (VD: MEGAMU.exe)...")
            self.ed_exe.setFixedHeight(30)
            self.ed_exe.textChanged.connect(self._refresh_status_chips)

            self.ed_dll = QLineEdit(str(self._cfg.get("dll_path", _find_default_dll())))
            self.ed_dll.setPlaceholderText("Đường dẫn tới HWIDTool_x64.dll hoặc HWIDTool_x86.dll...")
            self.ed_dll.setFixedHeight(30)
            self.ed_dll.textChanged.connect(self._refresh_status_chips)

            def _slbl(t: str) -> QLabel:
                l = QLabel(t)
                l.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: 600;")
                l.setFixedWidth(138)
                return l

            def _st_badge() -> QLabel:
                l = QLabel("...")
                l.setFixedWidth(96)
                l.setAlignment(Qt.AlignCenter)
                return l

            self.lbl_st_tool = _st_badge()
            self.lbl_st_exe = _st_badge()
            self.lbl_st_dll = _st_badge()

            p_grid.addWidget(_slbl("Injector EXE:"), 0, 0)
            p_grid.addWidget(self.ed_tool, 0, 1)
            p_grid.addWidget(self.lbl_st_tool, 0, 2)
            p_grid.addWidget(
                self._btn("📂 Chọn...", lambda: self._browse_file(self.ed_tool, "Chọn HWIDTool.exe", "Executable (*.exe);;All (*.*)"), h=30),
                0, 3, 1, 2,
            )

            p_grid.addWidget(_slbl("Target (Game EXE):"), 1, 0)
            p_grid.addWidget(self.ed_exe, 1, 1)
            p_grid.addWidget(self.lbl_st_exe, 1, 2)
            p_grid.addWidget(
                self._btn("📂 Chọn Game...", lambda: self._browse_file(self.ed_exe, "Chọn file Game EXE", "Executable (*.exe);;All (*.*)"), tone="primary", h=30),
                1, 3, 1, 2,
            )

            p_grid.addWidget(_slbl("HWID DLL (x64/x86):"), 2, 0)
            p_grid.addWidget(self.ed_dll, 2, 1)
            p_grid.addWidget(self.lbl_st_dll, 2, 2)
            p_grid.addWidget(
                self._btn("📂 Chọn DLL...", lambda: self._browse_file(self.ed_dll, "Chọn file DLL", "DLL (*.dll);;All (*.*)"), h=30, w=116),
                2, 3,
            )
            p_grid.addWidget(
                self._btn("↺ Mặc định", lambda: self.ed_dll.setText(_find_default_dll()), tone="ghost", h=30, w=96, tip="Tự dò HWIDTool_x64.dll / x86.dll mặc định"),
                2, 4,
            )
            pcl.addLayout(p_grid)
            sl_page.addWidget(path_card)

            # Settings Card 2: Tham số Khởi chạy & Bypass Mutex
            opt_card = QFrame()
            opt_card.setProperty("surface", "card")
            ocl = QVBoxLayout(opt_card)
            ocl.setContentsMargins(16, 14, 16, 14)
            ocl.setSpacing(10)

            lbl_oc = QLabel("⚙ THAM SỐ INJECT & CÔ LẬP TIẾN TRÌNH")
            lbl_oc.setStyleSheet("color: #2dd4bf; font-weight: 800; font-size: 12px; letter-spacing: 0.4px;")
            ocl.addWidget(lbl_oc)

            o_grid = QGridLayout()
            o_grid.setHorizontalSpacing(12)
            o_grid.setVerticalSpacing(10)
            o_grid.setColumnStretch(2, 1)

            self.sp_wait = QSpinBox()
            self.sp_wait.setRange(0, 2000)
            self.sp_wait.setSingleStep(50)
            self.sp_wait.setSuffix(" ms")
            self.sp_wait.setFixedSize(110, 30)
            try:
                self.sp_wait.setValue(max(0, min(2000, int(self._cfg.get("wait_ms", 200)))))
            except Exception:
                self.sp_wait.setValue(200)
            self.sp_wait.valueChanged.connect(self._refresh_status_chips)

            self.ed_target = QLineEdit(str(self._cfg.get("target_proc_name", "")))
            self.ed_target.setPlaceholderText("VD: main.exe hoặc để trống")
            self.ed_target.setFixedHeight(30)
            self.ed_target.setFixedWidth(220)

            self.chk_bypass = QCheckBox("Bật Bypass Mutex (cho phép mở nhiều cửa sổ game cùng lúc)")
            self.chk_bypass.setChecked(bool(self._cfg.get("bypass_mutex", True)))
            self.chk_bypass.toggled.connect(self._on_bypass_toggled)
            self.chk_bypass.toggled.connect(self._refresh_status_chips)

            lbl_w_hint = QLabel("Chờ sau khi chạy EXE rồi mới nạp HWID DLL (mặc định 200ms, tối đa 2000ms).")
            lbl_w_hint.setStyleSheet("color: #64748b; font-size: 11px;")
            lbl_w_hint.setWordWrap(True)
            lbl_tp_hint = QLabel("Dùng khi EXE là Launcher gọi tiến trình con; để trống nếu chạy trực tiếp.")
            lbl_tp_hint.setStyleSheet("color: #64748b; font-size: 11px;")
            lbl_tp_hint.setWordWrap(True)

            o_grid.addWidget(_slbl("Wait trước Inject:"), 0, 0)
            o_grid.addWidget(self.sp_wait, 0, 1)
            o_grid.addWidget(lbl_w_hint, 0, 2)

            o_grid.addWidget(_slbl("Target Proc (tùy chọn):"), 1, 0)
            o_grid.addWidget(self.ed_target, 1, 1)
            o_grid.addWidget(lbl_tp_hint, 1, 2)

            o_grid.addWidget(_slbl("Cô lập Mutex:"), 2, 0)
            o_grid.addWidget(self.chk_bypass, 2, 1, 1, 2)
            ocl.addLayout(o_grid)
            sl_page.addWidget(opt_card)

            # Settings Card 2B: Bãi Train & OffAttack
            spot_card = QFrame()
            spot_card.setProperty("surface", "card")
            spcl = QVBoxLayout(spot_card)
            spcl.setContentsMargins(16, 14, 16, 14)
            spcl.setSpacing(10)

            lbl_spc = QLabel("🗺 CẤU HÌNH BÃI TRAIN & OFFATTACK (HỖ TRỢ NHIỀU CONFIG)")
            lbl_spc.setStyleSheet("color: #38bdf8; font-weight: 800; font-size: 12px; letter-spacing: 0.4px;")
            spcl.addWidget(lbl_spc)

            prof_row = QHBoxLayout()
            prof_row.setSpacing(8)
            prof_row.addWidget(_slbl("Profile Config bãi:"))
            self.cb_spot_profile = _ChevronComboBox()
            self.cb_spot_profile.setEditable(True)
            self.cb_spot_profile.setFixedHeight(30)
            self.cb_spot_profile.setMinimumWidth(220)
            if self.cb_spot_profile.lineEdit():
                self.cb_spot_profile.lineEdit().setPlaceholderText("Nhập tên Config mới hoặc chọn Config có sẵn...")
            self.cb_spot_profile.currentIndexChanged.connect(self._on_spot_profile_selected)
            prof_row.addWidget(self.cb_spot_profile, 1)
            prof_row.addWidget(
                self._btn("💾 Lưu / Cập nhật Config", self._on_save_spot_profile, tone="success", h=30, tip="Lưu cấu hình Map/Tọa độ/OffAttack hiện tại thành 1 Config riêng để gán cho từng tài khoản")
            )
            prof_row.addWidget(
                self._btn("🗑 Xóa Config", self._on_delete_spot_profile, tone="danger", h=30, tip="Xóa Profile Config bãi đang chọn")
            )
            spcl.addLayout(prof_row)
            self._refresh_spot_profile_combo()

            sp_grid = QGridLayout()
            sp_grid.setHorizontalSpacing(12)
            sp_grid.setVerticalSpacing(10)
            sp_grid.setColumnStretch(3, 1)

            self.cb_spot_map = _ChevronComboBox()
            self.cb_spot_map.setEditable(True)
            self.cb_spot_map.setFixedSize(200, 30)
            for m_opt in _load_megamu_map_names():
                self.cb_spot_map.addItem(m_opt)
            self.cb_spot_map.setCurrentText(str(self._cfg.get("spot_map", "Arena") or "Arena"))

            self.sp_spot_x = QSpinBox()
            self.sp_spot_x.setRange(0, 255)
            self.sp_spot_x.setFixedSize(90, 30)
            try:
                self.sp_spot_x.setValue(max(0, min(255, int(self._cfg.get("spot_x", 125)))))
            except Exception:
                self.sp_spot_x.setValue(125)

            self.sp_spot_y = QSpinBox()
            self.sp_spot_y.setRange(0, 255)
            self.sp_spot_y.setFixedSize(90, 30)
            try:
                self.sp_spot_y.setValue(max(0, min(255, int(self._cfg.get("spot_y", 125)))))
            except Exception:
                self.sp_spot_y.setValue(125)

            self.chk_spot_helper = QCheckBox("Bật MuHelper khi tới bãi")
            self.chk_spot_helper.setChecked(bool(self._cfg.get("spot_auto_helper", True)))

            self.chk_spot_offattack = QCheckBox("Tự động gửi lệnh /offattack sau khi tới bãi")
            self.chk_spot_offattack.setChecked(bool(self._cfg.get("spot_auto_offattack", True)))

            self.chk_spot_fps = QCheckBox("Hạ FPS sau khi ra bãi:")
            self.chk_spot_fps.setChecked(bool(self._cfg.get("spot_throttle_fps", True)))

            self.sp_spot_fps = QSpinBox()
            self.sp_spot_fps.setRange(5, 60)
            self.sp_spot_fps.setSuffix(" FPS")
            self.sp_spot_fps.setFixedSize(96, 30)
            try:
                self.sp_spot_fps.setValue(max(5, min(60, int(self._cfg.get("spot_target_fps", 15)))))
            except Exception:
                self.sp_spot_fps.setValue(15)

            xy_wrap = QWidget()
            xy_lay = QHBoxLayout(xy_wrap)
            xy_lay.setContentsMargins(0, 0, 0, 0)
            xy_lay.setSpacing(8)
            xy_lay.addWidget(QLabel("X:"))
            xy_lay.addWidget(self.sp_spot_x)
            xy_lay.addWidget(QLabel("Y:"))
            xy_lay.addWidget(self.sp_spot_y)
            xy_lay.addStretch(1)

            sp_grid.addWidget(_slbl("Map bãi mặc định:"), 0, 0)
            sp_grid.addWidget(self.cb_spot_map, 0, 1)
            sp_grid.addWidget(_slbl("Tọa độ (X, Y):"), 0, 2)
            sp_grid.addWidget(xy_wrap, 0, 3)

            sp_grid.addWidget(self.chk_spot_helper, 1, 0, 1, 2)
            sp_grid.addWidget(self.chk_spot_offattack, 1, 2, 1, 2)

            fps_wrap = QWidget()
            fps_lay = QHBoxLayout(fps_wrap)
            fps_lay.setContentsMargins(0, 0, 0, 0)
            fps_lay.setSpacing(8)
            fps_lay.addWidget(self.chk_spot_fps)
            fps_lay.addWidget(self.sp_spot_fps)
            fps_lay.addWidget(QLabel("Chờ ổn định trước /offattack:"))
            self.sp_spot_offattack_delay = QSpinBox()
            self.sp_spot_offattack_delay.setRange(0, 3600)
            self.sp_spot_offattack_delay.setSuffix(" giây")
            self.sp_spot_offattack_delay.setFixedSize(96, 30)
            try:
                self.sp_spot_offattack_delay.setValue(max(0, min(3600, int(self._cfg.get("spot_offattack_delay_sec", 60)))))
            except Exception:
                self.sp_spot_offattack_delay.setValue(60)
            fps_lay.addWidget(self.sp_spot_offattack_delay)
            fps_lay.addStretch(1)
            sp_grid.addWidget(fps_wrap, 2, 0, 1, 4)

            self.chk_spot_cycle = QCheckBox("⏰ Tự động Relog (Login & Check bãi lại) sau mỗi:")
            self.chk_spot_cycle.setChecked(bool(self._cfg.get("spot_cycle_enabled", False)))
            self.chk_spot_cycle.toggled.connect(lambda _on=False: save_config(self.current_cfg()))

            self.sp_spot_cycle_min = QSpinBox()
            self.sp_spot_cycle_min.setRange(1, 1440)
            self.sp_spot_cycle_min.setSuffix(" phút")
            self.sp_spot_cycle_min.setFixedSize(110, 30)
            try:
                self.sp_spot_cycle_min.setValue(max(1, min(1440, int(self._cfg.get("spot_cycle_minutes", 30)))))
            except Exception:
                self.sp_spot_cycle_min.setValue(30)
            self.sp_spot_cycle_min.valueChanged.connect(lambda _v=0: save_config(self.current_cfg()))

            cyc_wrap = QWidget()
            cyc_lay = QHBoxLayout(cyc_wrap)
            cyc_lay.setContentsMargins(0, 0, 0, 0)
            cyc_lay.setSpacing(8)
            cyc_lay.addWidget(self.chk_spot_cycle)
            cyc_lay.addWidget(self.sp_spot_cycle_min)
            cyc_lay.addWidget(QLabel("(Nếu game thoát / rớt mạng / lệch bãi sẽ tự mở lại → Login → Ra bãi → /offattack)"))
            cyc_lay.addStretch(1)
            sp_grid.addWidget(cyc_wrap, 3, 0, 1, 4)

            self.chk_spot_close_offattack = QCheckBox(
                "💤 Đóng cửa sổ game sau khi /offattack (chờ đến chu kỳ Relog mới tự mở lại)"
            )
            self.chk_spot_close_offattack.setChecked(bool(self._cfg.get("spot_close_on_offattack", True)))
            self.chk_spot_close_offattack.toggled.connect(lambda _on=False: save_config(self.current_cfg()))
            sp_grid.addWidget(self.chk_spot_close_offattack, 4, 0, 1, 4)

            self.chk_spot_pk_report = QCheckBox("🚨 Tự động về thành Report khi bị PK (sau đó quay lại bãi):")
            self.chk_spot_pk_report.setChecked(bool(self._cfg.get("spot_auto_pk_report", True)))
            self.chk_spot_pk_report.toggled.connect(lambda _on=False: save_config(self.current_cfg()))

            self.cb_spot_pk_town = _ChevronComboBox()
            self.cb_spot_pk_town.setFixedSize(210, 30)
            for lbl_t, val_t in (
                ("Tự động (Lorencia/Noria/Devias)", "auto"),
                ("Lorencia", "lorencia"),
                ("Noria", "noria"),
                ("Devias", "devias"),
            ):
                self.cb_spot_pk_town.addItem(lbl_t, val_t)
            pk_t_idx = self.cb_spot_pk_town.findData(str(self._cfg.get("spot_pk_report_town", "auto") or "auto").strip())
            if pk_t_idx >= 0:
                self.cb_spot_pk_town.setCurrentIndex(pk_t_idx)
            self.cb_spot_pk_town.currentIndexChanged.connect(lambda _i=0: save_config(self.current_cfg()))

            pk_wrap = QWidget()
            pk_lay = QHBoxLayout(pk_wrap)
            pk_lay.setContentsMargins(0, 0, 0, 0)
            pk_lay.setSpacing(8)
            pk_lay.addWidget(self.chk_spot_pk_report)
            pk_lay.addWidget(self.cb_spot_pk_town)
            pk_lay.addStretch(1)
            sp_grid.addWidget(pk_wrap, 5, 0, 1, 4)

            spcl.addLayout(sp_grid)
            sl_page.addWidget(spot_card)

            # Settings Card 3: Lưu & Tiện ích
            act_card = QFrame()
            act_card.setProperty("surface", "card")
            acl = QHBoxLayout(act_card)
            acl.setContentsMargins(16, 12, 16, 12)
            acl.setSpacing(10)

            lbl_cfg_file = QLabel(f"📄 File cấu hình: {_CONFIG_FILE.name}")
            lbl_cfg_file.setToolTip(str(_CONFIG_FILE))
            lbl_cfg_file.setStyleSheet("color: #94a3b8; font-size: 11px;")
            acl.addWidget(lbl_cfg_file, 1)

            acl.addWidget(
                self._btn("💉 Nạp PID ngoài", self._on_inject_external_pid, tone="purple", h=32)
            )
            acl.addWidget(
                self._btn("↺ Khôi phục mặc định", self._on_reset_defaults, tone="ghost", h=32)
            )
            acl.addWidget(
                self._btn("💾 Lưu cấu hình", self._on_save, tone="success", h=32)
            )
            acl.addWidget(
                self._btn("← Quay lại Bảng Slot", lambda: self.switch_tab(0), tone="primary", h=32)
            )
            sl_page.addWidget(act_card)
            sl_page.addStretch(1)

            self.stack.addWidget(self.page_settings)
            self.switch_tab(0)

        def _load_spot_profiles_from_cfg(self, cfg: dict) -> dict[str, dict]:
            raw = cfg.get("spot_profiles")
            out: dict[str, dict] = {}
            if isinstance(raw, dict):
                for name, p in raw.items():
                    nm = str(name or "").strip()
                    if not nm or not isinstance(p, dict):
                        continue
                    out[nm] = {
                        "map": str(p.get("map", "arena") or "arena").strip(),
                        "x": max(0, min(255, int(p.get("x", 125) or 0))),
                        "y": max(0, min(255, int(p.get("y", 125) or 0))),
                        "auto_helper": bool(p.get("auto_helper", True)),
                        "auto_offattack": bool(p.get("auto_offattack", True)),
                        "throttle_fps": bool(p.get("throttle_fps", True)),
                        "target_fps": max(5, min(60, int(p.get("target_fps", 15) or 15))),
                    }
            if not out:
                out = {k: dict(v) for k, v in DEFAULT_CONFIG["spot_profiles"].items()}
            return out

        def _refresh_spot_profile_combo(self, select_name: str | None = None) -> None:
            if not hasattr(self, "cb_spot_profile"):
                return
            cur = select_name if select_name is not None else self.cb_spot_profile.currentText().strip()
            self.cb_spot_profile.blockSignals(True)
            self.cb_spot_profile.clear()
            for p_name in sorted(self._spot_profiles.keys()):
                p = self._spot_profiles[p_name]
                self.cb_spot_profile.addItem(p_name, p_name)
                idx_last = self.cb_spot_profile.count() - 1
                self.cb_spot_profile.setItemData(
                    idx_last,
                    f"{p.get('map', 'arena')} ({p.get('x', 125)}, {p.get('y', 125)})",
                    Qt.ToolTipRole,
                )
            idx = self.cb_spot_profile.findText(cur)
            if idx >= 0:
                self.cb_spot_profile.setCurrentIndex(idx)
            elif self.cb_spot_profile.count() > 0:
                self.cb_spot_profile.setCurrentIndex(0)
            self.cb_spot_profile.blockSignals(False)

        def _on_spot_profile_selected(self) -> None:
            if not hasattr(self, "cb_spot_profile"):
                return
            name = self.cb_spot_profile.currentText().strip()
            p = self._spot_profiles.get(name)
            if not p:
                return
            self.cb_spot_map.setCurrentText(str(p.get("map", "arena") or "arena"))
            self.sp_spot_x.setValue(max(0, min(255, int(p.get("x", 125)))))
            self.sp_spot_y.setValue(max(0, min(255, int(p.get("y", 125)))))
            self.chk_spot_helper.setChecked(bool(p.get("auto_helper", True)))
            self.chk_spot_offattack.setChecked(bool(p.get("auto_offattack", True)))
            self.chk_spot_fps.setChecked(bool(p.get("throttle_fps", True)))
            self.sp_spot_fps.setValue(max(5, min(60, int(p.get("target_fps", 15)))))

        def _on_save_spot_profile(self) -> None:
            name = self.cb_spot_profile.currentText().strip()
            if not name:
                name, ok = QInputDialog.getText(self, "Lưu Config bãi", "Nhập tên Config bãi (VD: Icarus 77, Kanturu3 88):")
                if not ok or not name.strip():
                    return
                name = name.strip()
            self._spot_profiles[name] = {
                "map": self.cb_spot_map.currentText().strip() or "arena",
                "x": max(0, min(255, int(self.sp_spot_x.value()))),
                "y": max(0, min(255, int(self.sp_spot_y.value()))),
                "auto_helper": bool(self.chk_spot_helper.isChecked()),
                "auto_offattack": bool(self.chk_spot_offattack.isChecked()),
                "throttle_fps": bool(self.chk_spot_fps.isChecked()),
                "target_fps": max(5, min(60, int(self.sp_spot_fps.value()))),
            }
            self._refresh_spot_profile_combo(select_name=name)
            self._refresh_accounts_table()
            self._refresh_all_spot_cells()
            save_config(self.current_cfg())
            p = self._spot_profiles[name]
            self._append_log(f"Đã lưu Config bãi '{name}': {p['map']} ({p['x']}, {p['y']}).", "OK")

        def _on_delete_spot_profile(self) -> None:
            name = self.cb_spot_profile.currentText().strip()
            if not name or name not in self._spot_profiles:
                return
            if len(self._spot_profiles) <= 1:
                QMessageBox.information(self, "Thông báo", "Cần giữ lại ít nhất 1 Profile Config bãi.")
                return
            self._spot_profiles.pop(name, None)
            self._refresh_spot_profile_combo()
            self._on_spot_profile_selected()
            self._refresh_accounts_table()
            self._refresh_all_spot_cells()
            save_config(self.current_cfg())
            self._append_log(f"Đã xóa Config bãi '{name}'.", "INFO")

        def _on_account_spot_profile_changed(self, username: str, profile_name: str) -> None:
            if not self._account_mgr:
                return
            self._account_mgr.update_account(username=username, spot_profile=profile_name)
            self._refresh_all_spot_cells()
            self._append_log(
                f"Đã gán Config bãi '{profile_name or '(Mặc định)'}' cho tài khoản '{username}'.",
                "INFO",
            )

        def _resolve_spot_cfg_for_account(self, acc: dict | None, cfg: dict | None = None, slot_name: str | None = None) -> dict:
            c = cfg if cfg is not None else self.current_cfg()
            if acc is not None:
                acc_d = acc
            elif slot_name:
                slot_spots = c.get("slot_spots") if isinstance(c.get("slot_spots"), dict) else self._slot_spots
                acc_d = slot_spots.get(slot_name) or {"spot_mode": "none"}
            else:
                acc_d = {}
            global_cyc = max(1, int(c.get("spot_cycle_minutes", 30) or 30))
            global_off = max(0, min(3600, int(c.get("spot_offattack_delay_sec", 60))))
            acc_cyc = 0
            acc_off = -1
            try:
                acc_cyc = max(0, int(acc_d.get("cycle_minutes") or 0))
            except Exception:
                acc_cyc = 0
            try:
                if acc_d.get("offattack_delay_sec") is not None:
                    acc_off = int(acc_d["offattack_delay_sec"])
            except Exception:
                acc_off = -1
            res = {
                "map": str(c.get("spot_map", "arena") or "arena").strip(),
                "x": int(c.get("spot_x", 125)),
                "y": int(c.get("spot_y", 125)),
                "auto_helper": bool(c.get("spot_auto_helper", True)),
                "auto_offattack": bool(c.get("spot_auto_offattack", True)),
                "offattack_delay_sec": acc_off if acc_off >= 0 else global_off,
                "throttle_fps": bool(c.get("spot_throttle_fps", True)),
                "target_fps": int(c.get("spot_target_fps", 15)),
                "profile_name": "",
                "cycle_minutes": acc_cyc if acc_cyc > 0 else global_cyc,
                "has_custom_cycle": acc_cyc > 0,
                "cycle_enabled": bool(c.get("spot_cycle_enabled", False) or acc_cyc > 0),
                "auto_pk_report": bool(c.get("spot_auto_pk_report", True)),
                "pk_report_town": str(c.get("spot_pk_report_town", "auto") or "auto").strip(),
            }
            prof_name = str(acc_d.get("spot_profile", "") or "").strip()
            profiles = c.get("spot_profiles") if isinstance(c.get("spot_profiles"), dict) else self._spot_profiles
            if prof_name and isinstance(profiles, dict) and prof_name in profiles:
                p = profiles[prof_name]
                res["map"] = str(p.get("map", res["map"]) or res["map"]).strip()
                res["x"] = int(p.get("x", res["x"]))
                res["y"] = int(p.get("y", res["y"]))
                res["auto_helper"] = bool(p.get("auto_helper", res["auto_helper"]))
                res["auto_offattack"] = bool(p.get("auto_offattack", res["auto_offattack"]))
                res["throttle_fps"] = bool(p.get("throttle_fps", res["throttle_fps"]))
                res["target_fps"] = int(p.get("target_fps", res["target_fps"]))
                res["profile_name"] = prof_name
            if acc_d.get("spot_map"):
                res["map"] = str(acc_d["spot_map"]).strip()
            if acc_d.get("spot_x") is not None:
                res["x"] = int(acc_d["spot_x"])
            if acc_d.get("spot_y") is not None:
                res["y"] = int(acc_d["spot_y"])
            spot_mode = str(acc_d.get("spot_mode", "") or "").strip()
            global_spot_on = bool(c.get("auto_spot_enabled", False))
            if spot_mode == "none":
                res["spot_enabled"] = False
                res["auto_offattack"] = False
                res["cycle_enabled"] = False
            elif spot_mode == "spot_only":
                res["spot_enabled"] = global_spot_on
                res["auto_offattack"] = False
            elif spot_mode == "spot_off":
                res["spot_enabled"] = global_spot_on
                res["auto_offattack"] = True
            else:
                res["spot_enabled"] = global_spot_on
            if not global_spot_on:
                res["cycle_enabled"] = False
            close_on_off = bool(c.get("spot_close_on_offattack", True))
            res["close_on_offattack"] = bool(close_on_off and res["auto_offattack"] and res["spot_enabled"])
            if res["close_on_offattack"]:
                res["cycle_enabled"] = True
            res["spot_mode"] = spot_mode
            return res

        def _format_slot_spot_text(self, slot_name: str, now_ts: float | None = None) -> tuple[str, str, str]:
            acc = self._resolve_account_for_slot(slot_name)
            sp = self._resolve_spot_cfg_for_account(acc, slot_name=slot_name)
            if acc is None and sp.get("spot_mode", "none") == "none":
                return "○ Đăng nhập ngoài", "#64748b", "Chưa gán tài khoản Auto Login (bấm ⚙ nếu muốn setup bãi & OffAttack cho Slot này)"
            now = now_ts if now_ts is not None else time.time()
            coord_txt = f"{sp['map']} ({sp['x']},{sp['y']})"
            prof_lbl = sp["profile_name"] or "Chung"
            off_lbl = "OffAttack" if sp["auto_offattack"] else "Train"
            cyc_min = sp["cycle_minutes"]
            owner_lbl = acc.get("username", "") if acc is not None else f"{slot_name} (Đăng nhập ngoài)"
            tip = (
                f"Tài khoản: {owner_lbl}\n"
                f"Config bãi: {prof_lbl}\n"
                f"Map & Tọa độ: {coord_txt}\n"
                f"Chờ OffAttack: {sp['offattack_delay_sec']} giây\n"
                f"Chu kỳ Relog: {cyc_min} phút ({'Bật' if sp['cycle_enabled'] else 'Tắt'})"
            )
            off_rem = self._slot_offattack_rem.get(slot_name)
            if self._is_slot_paused(slot_name) and sp["spot_enabled"]:
                return f"⏸ Tạm dừng · {coord_txt}", "#fbbf24", tip
            if not sp["spot_enabled"]:
                reason = "Tắt riêng" if sp.get("spot_mode") == "none" else "Chưa bật Ra bãi"
                return f"○ {reason} ({coord_txt})", "#64748b", tip
            if off_rem is not None and off_rem > 0:
                return f"🛡 Off {off_rem}s · {coord_txt}", "#4ade80", tip
            next_at = self._slot_next_cycle_at.get(slot_name)
            if next_at is not None and sp["cycle_enabled"]:
                rem = max(0, int(next_at - now))
                hh, rem_s = divmod(rem, 3600)
                mm, ss = divmod(rem_s, 60)
                cd_str = f"{hh:d}:{mm:02d}:{ss:02d}" if hh > 0 else f"{mm:02d}:{ss:02d}"
                color = "#fbbf24" if rem <= 60 else "#38bdf8"
                return f"⏳ {cd_str} · {coord_txt}", color, tip
            tag = f"Off {sp['offattack_delay_sec']}s" if sp["auto_offattack"] else "Train"
            cyc_tag = f"{cyc_min}p" if sp["cycle_enabled"] else tag
            return f"{coord_txt} · {cyc_tag}", "#cbd5e1", tip

        def _refresh_slot_spot_cell(self, slot_name: str, now_ts: float | None = None) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            txt, col, tip = self._format_slot_spot_text(slot_name, now_ts=now_ts)
            lbl = meta.get("lbl_spot")
            if lbl is not None:
                if lbl.text() != txt:
                    lbl.setText(txt)
                    lbl.setStyleSheet(f"color: {col}; font-size: 11px; font-weight: 600;")
                if lbl.toolTip() != tip:
                    lbl.setToolTip(tip)
            it = meta.get("it_spot")
            if it is not None and it.toolTip() != tip:
                it.setToolTip(tip)

        def _on_quick_setup_slot_spot(self, slot_name: str) -> None:
            acc = self._resolve_account_for_slot(slot_name)
            if acc is None:
                cur_slot_sp = dict(self._slot_spots.get(slot_name) or {"spot_mode": "none"})
                dlg = _SpotQuickSetupDialog(
                    cur_slot_sp,
                    spot_profiles=self._spot_profiles,
                    title_name=f"{slot_name} (Đăng nhập ngoài)",
                    is_manual_slot=True,
                    parent=self,
                )
                if dlg.exec() != QDialog.Accepted:
                    return
                data = dlg.get_data()
                if data["spot_mode"] == "none" and not data["spot_profile"] and not data["spot_map"]:
                    self._slot_spots.pop(slot_name, None)
                else:
                    entry: dict = {
                        "spot_mode": data["spot_mode"],
                        "spot_profile": data["spot_profile"],
                        "spot_map": data["spot_map"],
                        "offattack_delay_sec": data["offattack_delay_sec"],
                        "cycle_minutes": data["cycle_minutes"],
                    }
                    if data["spot_x"] >= 0:
                        entry["spot_x"] = data["spot_x"]
                    if data["spot_y"] >= 0:
                        entry["spot_y"] = data["spot_y"]
                    self._slot_spots[slot_name] = entry
                save_config(self.current_cfg())
                self._refresh_all_spot_cells()
                self._append_log(
                    f"[{slot_name}] Đã lưu setup bãi cho Slot đăng nhập ngoài (mode={data['spot_mode']}, map={data['spot_map'] or data['spot_profile'] or 'Chung'}).",
                    "OK",
                )
                return
            dlg = _SpotQuickSetupDialog(acc, spot_profiles=self._spot_profiles, parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            data = dlg.get_data()
            if self._account_mgr:
                self._account_mgr.update_account(
                    username=str(acc.get("username", "")),
                    spot_profile=data["spot_profile"],
                    spot_map=data["spot_map"],
                    spot_x=data["spot_x"],
                    spot_y=data["spot_y"],
                    offattack_delay_sec=data["offattack_delay_sec"],
                    cycle_minutes=data["cycle_minutes"],
                    spot_mode=data["spot_mode"],
                )
            self._refresh_accounts_table()
            self._refresh_all_spot_cells()
            self._append_log(
                f"[{slot_name}] Đã lưu bãi riêng cho '{acc.get('username')}': "
                f"map={data['spot_map'] or data['spot_profile'] or 'Chung'}, X={data['spot_x']}, Y={data['spot_y']}, "
                f"OffAttack={data['offattack_delay_sec']}s, Relog={data['cycle_minutes']}p.",
                "OK",
            )

        def _on_account_inline_spot_changed(
            self,
            username: str,
            spot_map: str | None = None,
            spot_x: int | None = None,
            spot_y: int | None = None,
            cycle_minutes: int | None = None,
            offattack_delay_sec: int | None = None,
        ) -> None:
            if not self._account_mgr:
                return
            self._account_mgr.update_account(
                username=username,
                spot_map=spot_map,
                spot_x=spot_x,
                spot_y=spot_y,
                cycle_minutes=cycle_minutes,
                offattack_delay_sec=offattack_delay_sec,
            )
            self._refresh_all_spot_cells()

        def _refresh_all_spot_cells(self, now_ts: float | None = None) -> None:
            now = now_ts if now_ts is not None else time.time()
            for s in list(self._rows.keys()):
                self._refresh_slot_spot_cell(s, now_ts=now)

        # ------------------------------------------------------------------
        # LOGGING & STATUS HELPERS
        # ------------------------------------------------------------------
        def _append_log(self, text: str, level: str = "INFO") -> None:
            ts = time.strftime("%H:%M:%S")
            msg = str(text or "").rstrip()
            if not msg:
                return
            lv = level.upper()
            up = msg.upper()
            if lv == "INFO":
                if "[ERROR]" in up or "[FAIL]" in up:
                    lv = "ERROR"
                elif "[WARN]" in up:
                    lv = "WARN"
                elif "[OK]" in up:
                    lv = "OK"
                elif "[HWID" in up:
                    lv = "HWID"
            color_map = {
                "INFO": "#cbd5e1",
                "OK": "#4ade80",
                "WARN": "#fbbf24",
                "ERROR": "#f87171",
                "HWID": "#c084fc",
            }
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color_map.get(lv, "#cbd5e1")))
            cur = self.log_view.textCursor()
            cur.movePosition(QTextCursor.End)
            cur.setCharFormat(fmt)
            prefix = "" if msg.startswith("[") else f"[{lv}] "
            cur.insertText(f"[{ts}] {prefix}{msg}\n")
            self.log_view.setTextCursor(cur)
            self.log_view.ensureCursorVisible()

        def _copy_logs(self) -> None:
            txt = self.log_view.toPlainText()
            if txt:
                QApplication.clipboard().setText(txt)
                self._append_log("Đã sao chép toàn bộ nhật ký vào Clipboard.", "INFO")

        def check_for_updates_ui(self, manual: bool = False) -> None:
            try:
                if str(_REPO_DIR) not in sys.path:
                    sys.path.insert(0, str(_REPO_DIR))
                import updater
            except Exception:
                if manual:
                    QMessageBox.information(self, "Cập nhật", "Module updater chưa khả dụng.")
                return

            if manual and self._update_info and self._update_info.get("has_update"):
                try:
                    from ui_qt.dialogs import UpdateDialogQt
                    UpdateDialogQt(self._update_info, f"v{HWID_APP_VERSION}", self).exec()
                except Exception as exc:
                    QMessageBox.information(self, "Cập nhật", f"Có bản mới {self._update_info.get('latest_version')}.\n{self._update_info.get('release_url')}\n({exc})")
                return

            if manual:
                self.btn_update.setEnabled(False)
                self.btn_update.setText("⏳ Kiểm tra...")

            def _w() -> None:
                try:
                    res = updater.check_for_updates(f"v{HWID_APP_VERSION}", asset_keywords=("hwid",))
                    has_u = bool(isinstance(res, dict) and res.get("has_update"))
                    def _done() -> None:
                        self.btn_update.setEnabled(True)
                        if has_u:
                            self._update_info = res
                            latest = res.get("latest_version", "?")
                            self.btn_update.setText(f"🔥 Bản {latest}!")
                            self.btn_update.setProperty("tone", "warn")
                            self.btn_update.style().unpolish(self.btn_update)
                            self.btn_update.style().polish(self.btn_update)
                            if manual:
                                try:
                                    from ui_qt.dialogs import UpdateDialogQt
                                    UpdateDialogQt(res, f"v{HWID_APP_VERSION}", self).exec()
                                except Exception as exc:
                                    QMessageBox.information(self, "Cập nhật", f"Có bản mới {latest}:\n{res.get('release_url')}\n({exc})")
                        else:
                            self.btn_update.setText("🔄 Cập nhật")
                            if manual:
                                QMessageBox.information(self, "Cập nhật", f"Bạn đang dùng phiên bản mới nhất (v{HWID_APP_VERSION}).")
                    QTimer.singleShot(0, _done)
                except Exception as e:
                    def _err() -> None:
                        self.btn_update.setEnabled(True)
                        self.btn_update.setText("🔄 Cập nhật")
                        if manual:
                            QMessageBox.warning(self, "Cập nhật", str(e))
                    QTimer.singleShot(0, _err)

            threading.Thread(target=_w, daemon=True).start()

        def switch_tab(self, idx: int) -> None:
            idx = max(0, min(2, int(idx)))
            self.stack.setCurrentIndex(idx)
            self.btn_tab_main.setChecked(idx == 0)
            self.btn_tab_accounts.setChecked(idx == 1)
            self.btn_tab_settings.setChecked(idx == 2)

        def _on_reset_defaults(self) -> None:
            self.ed_tool.setText(_find_default_tool())
            self.ed_dll.setText(_find_default_dll())
            self.sp_wait.setValue(int(DEFAULT_CONFIG["wait_ms"]))
            self.ed_target.setText(str(DEFAULT_CONFIG["target_proc_name"]))
            self.chk_bypass.setChecked(bool(DEFAULT_CONFIG["bypass_mutex"]))
            self.chk_auto_spot.setChecked(bool(DEFAULT_CONFIG["auto_spot_enabled"]))
            self.cb_spot_map.setCurrentText(str(DEFAULT_CONFIG["spot_map"]))
            self.sp_spot_x.setValue(int(DEFAULT_CONFIG["spot_x"]))
            self.sp_spot_y.setValue(int(DEFAULT_CONFIG["spot_y"]))
            self.chk_spot_helper.setChecked(bool(DEFAULT_CONFIG["spot_auto_helper"]))
            self.chk_spot_offattack.setChecked(bool(DEFAULT_CONFIG["spot_auto_offattack"]))
            self.chk_spot_close_offattack.setChecked(bool(DEFAULT_CONFIG["spot_close_on_offattack"]))
            self.chk_spot_pk_report.setChecked(bool(DEFAULT_CONFIG["spot_auto_pk_report"]))
            pk_t_idx = self.cb_spot_pk_town.findData(str(DEFAULT_CONFIG["spot_pk_report_town"]))
            if pk_t_idx >= 0:
                self.cb_spot_pk_town.setCurrentIndex(pk_t_idx)
            self.chk_spot_fps.setChecked(bool(DEFAULT_CONFIG["spot_throttle_fps"]))
            self.sp_spot_fps.setValue(int(DEFAULT_CONFIG["spot_target_fps"]))
            self._refresh_status_chips()
            self._append_log("Đã khôi phục thông số mặc định (chưa thay đổi Target Game EXE).", "INFO")

        def _browse_file(self, target_edit: QLineEdit, title: str, file_filter: str) -> None:
            cur_val = target_edit.text().strip()
            init_dir = str(Path(cur_val).parent) if cur_val else str(_APP_DIR)
            path, _ = QFileDialog.getOpenFileName(self, title, init_dir, file_filter)
            if path:
                target_edit.setText(path)

        def _refresh_status_chips(self) -> None:
            total = self.table.rowCount()
            running = sum(1 for m in self._rows.values() if m["it_pid"].text().isdigit())
            self.lbl_chip_slots.setText(f"{running} / {total} đang chạy")
            self._set_chip_tone(self.chip_slots, "ok" if running > 0 else "info")

            tool_ok = Path(self.ed_tool.text().strip()).is_file() if self.ed_tool.text().strip() else False
            dll_p = self.ed_dll.text().strip()
            dll_ok = Path(dll_p).is_file() if dll_p else False
            exe_p = self.ed_exe.text().strip()
            exe_ok = Path(exe_p).is_file() if exe_p else False

            def _upd_badge(lbl: QLabel, ok: bool, ok_text: str, bad_text: str) -> None:
                lbl.setText(ok_text if ok else bad_text)
                if ok:
                    lbl.setStyleSheet(
                        "background-color: #052e1c; color: #4ade80; border: 1px solid #14532d; "
                        "border-radius: 5px; padding: 3px 6px; font-size: 11px; font-weight: 700;"
                    )
                else:
                    lbl.setStyleSheet(
                        "background-color: #2a0b10; color: #f87171; border: 1px solid #7f1d1d; "
                        "border-radius: 5px; padding: 3px 6px; font-size: 11px; font-weight: 700;"
                    )

            _upd_badge(self.lbl_st_tool, tool_ok, "✓ Sẵn sàng", "✕ Thiếu file")
            _upd_badge(self.lbl_st_exe, exe_ok, "✓ Hợp lệ", "! Chưa có")
            _upd_badge(self.lbl_st_dll, dll_ok, "✓ Sẵn sàng", "✕ Thiếu DLL")

            if tool_ok and dll_ok:
                dll_tag = "x86" if "x86" in Path(dll_p).name.lower() else "x64"
                self.lbl_chip_engine.setText(f"Tool + DLL {dll_tag} ✓")
                self._set_chip_tone(self.chip_engine, "ok")
            elif not tool_ok:
                self.lbl_chip_engine.setText("Thiếu HWIDTool")
                self._set_chip_tone(self.chip_engine, "danger")
            else:
                self.lbl_chip_engine.setText("Thiếu HWID DLL")
                self._set_chip_tone(self.chip_engine, "warn")

            exe_name = Path(exe_p).name if exe_p else "Chưa chọn Game EXE"
            exe_mark = "✓" if exe_ok else "!"
            mutex_lbl = "Bật" if self.chk_bypass.isChecked() else "Tắt"
            assigned_cnt = sum(
                1 for s in self.get_table_slots() if str(self._slot_accounts.get(s, "") or "").strip()
            )
            acc_total = len(getattr(self._account_mgr, "accounts", []) or []) if self._account_mgr else 0
            auto_lbl = f"{assigned_cnt}/{total} ({acc_total} TK)" if self.chk_auto_login.isChecked() else "Tắt"
            self.lbl_cfg_summary.setText(
                f"Target: {exe_name} [{exe_mark}] · Wait: {self.sp_wait.value()}ms · AutoLogin: {auto_lbl}"
            )
            self.lbl_cfg_summary.setToolTip(
                f"Game: {exe_p or '(Chưa chọn)'}\nWait: {self.sp_wait.value()}ms\nBypass Mutex: {mutex_lbl}\nAuto Login: {auto_lbl}"
            )

        # ------------------------------------------------------------------
        # AUTO LOGIN & ACCOUNT MANAGER HELPERS
        # ------------------------------------------------------------------
        def _init_account_manager(self):
            mam = _load_account_manager_module()
            if mam is None:
                return None
            try:
                mgr = mam.AccountManager()
                if not str(self._cfg.get("exe_path", "")).strip() and getattr(mgr, "exe_path", ""):
                    self._cfg["exe_path"] = str(mgr.exe_path)
                return mgr
            except Exception as exc:
                self._init_warnings.append(f"Không thể khởi tạo AccountManager: {exc}")
                return None

        def _seed_preferred_slot_defaults(self) -> None:
            """Nếu chưa có cấu hình slot_accounts trong JSON, tự ghép theo preferred_slot từ kho tài khoản."""
            if self._slot_accounts or not self._account_mgr:
                return
            slots = list(self._cfg.get("slots", DEFAULT_CONFIG["slots"]))
            if not slots:
                return
            idx_to_slot: dict[int, str] = {}
            for pos, s_name in enumerate(slots, start=1):
                s_str = str(s_name)
                idx_to_slot.setdefault(pos, s_str)
                m = _SLOT_RE.match(s_str)
                if m:
                    try:
                        idx_to_slot[int(m.group(2))] = s_str
                    except Exception:
                        pass
            for acc in getattr(self._account_mgr, "accounts", []) or []:
                pref = acc.get("preferred_slot")
                uname = str(acc.get("username", "") or "").strip()
                if not uname or pref is None:
                    continue
                try:
                    p_int = int(pref)
                except Exception:
                    continue
                target_slot = idx_to_slot.get(p_int)
                if target_slot and target_slot not in self._slot_accounts:
                    self._slot_accounts[target_slot] = uname

        def _find_account(self, username: str) -> dict | None:
            u_low = str(username or "").strip().lower()
            if not u_low or not self._account_mgr:
                return None
            for acc in getattr(self._account_mgr, "accounts", []) or []:
                if str(acc.get("username", "") or "").strip().lower() == u_low:
                    return acc
            return None

        def _resolve_account_for_slot(self, slot_name: str) -> dict | None:
            uname = str(self._slot_accounts.get(slot_name, "") or "").strip()
            if not uname:
                return None
            return self._find_account(uname)

        def _format_account_combo_label(self, acc: dict) -> str:
            u = str(acc.get("username", "") or "").strip()
            srv = acc.get("server", 3) or 3
            ch = str(acc.get("character", "") or "").strip()
            return f"{u} · Sv{srv} · {ch}" if ch else f"{u} · Sv{srv}"

        def _populate_slot_combo(self, combo: _ChevronComboBox, selected_username: str) -> None:
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("-- Không Auto Login --", "")
            accounts = list(getattr(self._account_mgr, "accounts", []) or []) if self._account_mgr else []
            sel_low = str(selected_username or "").strip().lower()
            assigned_elsewhere = {
                str(v or "").strip().lower()
                for v in self._slot_accounts.values()
                if str(v or "").strip()
            }
            if sel_low:
                assigned_elsewhere.discard(sel_low)
            chosen_idx = 0
            for acc in accounts:
                u = str(acc.get("username", "") or "").strip()
                if not u:
                    continue
                if u.lower() in assigned_elsewhere:
                    continue
                combo.addItem(self._format_account_combo_label(acc), u)
                if sel_low and u.lower() == sel_low:
                    chosen_idx = combo.count() - 1
            if sel_low and chosen_idx == 0:
                combo.addItem(f"{selected_username} (chưa có trong kho)", selected_username)
                chosen_idx = combo.count() - 1
            combo.setCurrentIndex(chosen_idx)
            acc = self._find_account(selected_username)
            if acc:
                srv = acc.get("server", 3) or 3
                ch = str(acc.get("character", "") or "").strip() or "(Tự chọn đầu tiên)"
                combo.setToolTip(f"Tài khoản: {acc.get('username')}\nServer: {srv}\nNhân vật: {ch}")
            else:
                combo.setToolTip("Chọn tài khoản Auto Login tương ứng khi mở Slot này")
            combo.blockSignals(False)

        def _is_slot_account_locked(self, slot_name: str) -> bool:
            meta = self._rows.get(slot_name)
            if not meta:
                return False
            if meta["it_pid"].text().isdigit():
                return True
            bound_u = str(self._slot_accounts.get(slot_name, "") or "").strip()
            if not bound_u:
                return False
            st_low = meta["it_status"].text().lower()
            if "đã đóng" in st_low or "đã thoát" in st_low:
                return False
            return any(k in st_low for k in ("mở", "login", "trong game", "ra ", "offattack", "train"))

        def _sync_slot_combo_lock(self, slot_name: str) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            cb = meta.get("cb_acc")
            if cb is None:
                return
            locked = self._is_slot_account_locked(slot_name)
            cb.setEnabled(not locked)
            if locked:
                bound_u = str(self._slot_accounts.get(slot_name, "") or "").strip()
                if bound_u:
                    cb.setToolTip(f"🔒 Slot đang chạy/đăng nhập với '{bound_u}' — đóng Slot để đổi tài khoản khác")
                else:
                    cb.setToolTip("🔒 Slot đang chạy (đăng nhập ngoài) — đóng Slot nếu muốn gán tài khoản Auto Login")

        def _refresh_all_slot_combos(self) -> None:
            for slot_name, meta in self._rows.items():
                cb = meta.get("cb_acc")
                if cb is not None:
                    self._populate_slot_combo(cb, self._slot_accounts.get(slot_name, ""))
                    self._sync_slot_combo_lock(slot_name)

        def _on_slot_account_changed(self, slot_name: str) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            cb = meta.get("cb_acc")
            if cb is None:
                return
            cur_bound = str(self._slot_accounts.get(slot_name, "") or "").strip()
            if self._is_slot_account_locked(slot_name):
                self._populate_slot_combo(cb, cur_bound)
                self._sync_slot_combo_lock(slot_name)
                return
            uname = str(cb.currentData() or "").strip()
            if uname:
                self._slot_accounts[slot_name] = uname
            else:
                self._slot_accounts.pop(slot_name, None)
            acc = self._find_account(uname)
            if acc:
                srv = acc.get("server", 3) or 3
                ch = str(acc.get("character", "") or "").strip() or "(Tự chọn đầu tiên)"
                cb.setToolTip(f"Tài khoản: {acc.get('username')}\nServer: {srv}\nNhân vật: {ch}")
            else:
                cb.setToolTip("Chọn tài khoản Auto Login tương ứng khi mở Slot này")
            save_config(self.current_cfg())
            self._refresh_all_slot_combos()
            self._refresh_accounts_table()
            self._refresh_slot_spot_cell(slot_name)
            self._refresh_status_chips()

        def _on_autologin_toggled(self, checked: bool) -> None:
            save_config(self.current_cfg())
            self._refresh_status_chips()
            self._append_log(
                f"Đã {'bật' if checked else 'tắt'} chế độ Auto Login tự động khi mở Slot.",
                "INFO",
            )

        def _on_accounts_synced_from_engine(self) -> None:
            self._refresh_accounts_table()
            self._refresh_all_slot_combos()
            self._refresh_all_spot_cells()
            self._refresh_status_chips()

        def _refresh_accounts_table(self) -> None:
            if not hasattr(self, "acc_table"):
                return
            mgr = self._account_mgr
            accounts = list(getattr(mgr, "accounts", []) or []) if mgr else []

            # Update category filter while preserving selection
            cur_group = self.cb_acc_group.currentData()
            groups = sorted({str(a.get("category", "Chung") or "Chung") for a in accounts})
            self.cb_acc_group.blockSignals(True)
            self.cb_acc_group.clear()
            self.cb_acc_group.addItem("Tất cả nhóm", "__ALL__")
            for g in groups:
                self.cb_acc_group.addItem(g, g)
            g_idx = self.cb_acc_group.findData(cur_group)
            self.cb_acc_group.setCurrentIndex(g_idx if g_idx >= 0 else 0)
            self.cb_acc_group.blockSignals(False)

            flt_group = self.cb_acc_group.currentData()
            q = self.ed_acc_search.text().strip().lower()

            user_to_slots: dict[str, list[str]] = {}
            for s_name, u_name in self._slot_accounts.items():
                if u_name:
                    user_to_slots.setdefault(u_name.lower(), []).append(s_name)

            filtered: list[dict] = []
            for acc in accounts:
                u = str(acc.get("username", "") or "")
                ch = str(acc.get("character", "") or "")
                cat = str(acc.get("category", "Chung") or "Chung")
                chars_str = " ".join(str(x) for x in (acc.get("characters_list") or []))
                if flt_group and flt_group != "__ALL__" and cat != flt_group:
                    continue
                if q and q not in f"{u} {ch} {cat} {chars_str}".lower():
                    continue
                filtered.append(acc)

            self.acc_table.setRowCount(0)
            for idx, acc in enumerate(filtered, start=1):
                r = self.acc_table.rowCount()
                self.acc_table.insertRow(r)
                self.acc_table.setRowHeight(r, 34)
                uname = str(acc.get("username", "") or "")
                pwd = str(acc.get("password", "") or "")
                tok = str(acc.get("token", "") or "")
                srv = int(acc.get("server", 3) or 3)
                ch = str(acc.get("character", "") or "")
                chars_list = [str(c) for c in (acc.get("characters_list") or []) if str(c).strip()]
                cat = str(acc.get("category", "Chung") or "Chung")
                pref = acc.get("preferred_slot")

                if pwd:
                    pwd_disp = "•" * min(8, max(4, len(pwd)))
                    pwd_col = "#4ade80"
                elif tok:
                    pwd_disp = "Token ✓"
                    pwd_col = "#38bdf8"
                else:
                    pwd_disp = "(Chưa có)"
                    pwd_col = "#f59e0b"

                if ch and chars_list:
                    char_disp = f"{ch} ({len(chars_list)} NV: {', '.join(chars_list[:4])})"
                elif ch:
                    char_disp = ch
                elif chars_list:
                    char_disp = f"(Mặc định) [{', '.join(chars_list[:4])}]"
                else:
                    char_disp = "(Chưa quét — chọn nhân vật đầu tiên)"

                mapped_slots = user_to_slots.get(uname.lower(), [])
                if mapped_slots:
                    slot_disp = ", ".join(mapped_slots)
                    slot_col = "#38bdf8"
                elif pref is not None:
                    slot_disp = f"Ưu tiên #{pref}"
                    slot_col = "#c084fc"
                else:
                    slot_disp = "-"
                    slot_col = "#64748b"

                def _ait(txt: str, align=Qt.AlignVCenter | Qt.AlignLeft, color: str = "#e2e8f0", bold: bool = False):
                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(align)
                    it.setForeground(QBrush(QColor(color)))
                    if bold:
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                    return it

                it_idx = _ait(str(idx), Qt.AlignCenter, "#94a3b8")
                it_user = _ait(uname, Qt.AlignVCenter | Qt.AlignLeft, "#f8fafc", bold=True)
                it_user.setData(Qt.UserRole, uname)
                it_pwd = _ait(pwd_disp, Qt.AlignCenter, pwd_col)
                it_srv = _ait(f"Sv{srv}", Qt.AlignCenter, "#2dd4bf", bold=True)
                it_char = _ait(char_disp, Qt.AlignVCenter | Qt.AlignLeft, "#e2e8f0" if ch else "#94a3b8")
                it_cat = _ait(cat, Qt.AlignCenter, "#cbd5e1")
                it_slot = _ait(slot_disp, Qt.AlignCenter, slot_col, bold=bool(mapped_slots))

                for c_idx, it_obj in (
                    (0, it_idx),
                    (1, it_user),
                    (2, it_pwd),
                    (3, it_srv),
                    (4, it_char),
                    (5, it_cat),
                    (10, it_slot),
                ):
                    self.acc_table.setItem(r, c_idx, it_obj)

                cb_prof = _ChevronComboBox()
                cb_prof.setFixedHeight(26)
                sp_resolved = self._resolve_spot_cfg_for_account(acc)
                cb_prof.addItem("(Theo chung)", "")
                for p_name in sorted(self._spot_profiles.keys()):
                    p_cfg = self._spot_profiles.get(p_name) or {}
                    cb_prof.addItem(
                        f"{p_name} ({p_cfg.get('map', 'arena')} {p_cfg.get('x', 125)},{p_cfg.get('y', 125)})",
                        p_name,
                    )
                cur_prof = str(acc.get("spot_profile", "") or "").strip()
                p_idx = cb_prof.findData(cur_prof)
                if p_idx >= 0:
                    cb_prof.setCurrentIndex(p_idx)
                elif cur_prof:
                    cb_prof.addItem(cur_prof, cur_prof)
                    cb_prof.setCurrentIndex(cb_prof.count() - 1)
                cb_prof.currentIndexChanged.connect(
                    lambda _i=0, u=uname, c=cb_prof: self._on_account_spot_profile_changed(u, str(c.currentData() or ""))
                )
                prof_wrap = QWidget()
                prof_wrap.setObjectName("CellBox")
                pl = QHBoxLayout(prof_wrap)
                pl.setContentsMargins(3, 3, 3, 3)
                pl.addWidget(cb_prof)
                self.acc_table.setCellWidget(r, 6, prof_wrap)

                # Column 7: Inline Map selector per account
                cb_map = _ChevronComboBox()
                cb_map.setEditable(True)
                cb_map.setFixedHeight(26)
                for m_opt in [""] + _load_megamu_map_names():
                    cb_map.addItem(m_opt)
                cb_map.setCurrentText(str(acc.get("spot_map", "") or ""))
                if cb_map.lineEdit():
                    cb_map.lineEdit().setPlaceholderText(sp_resolved["map"])
                cb_map.currentTextChanged.connect(
                    lambda txt, u=uname: self._on_account_inline_spot_changed(u, spot_map=txt.strip())
                )
                map_wrap = QWidget()
                map_wrap.setObjectName("CellBox")
                ml_c = QHBoxLayout(map_wrap)
                ml_c.setContentsMargins(3, 3, 3, 3)
                ml_c.addWidget(cb_map)
                self.acc_table.setCellWidget(r, 7, map_wrap)

                # Column 8: Inline X / Y coordinates per account
                sp_ax = QSpinBox()
                sp_ax.setRange(-1, 255)
                sp_ax.setSpecialValueText("-")
                sp_ax.setFixedHeight(26)
                sp_ax.setToolTip("Tọa độ X riêng (-1 = theo Profile/Chung)")
                try:
                    sp_ax.setValue(int(acc["spot_x"]) if acc.get("spot_x") is not None else -1)
                except Exception:
                    sp_ax.setValue(-1)
                sp_ax.valueChanged.connect(
                    lambda v, u=uname: self._on_account_inline_spot_changed(u, spot_x=int(v))
                )

                sp_ay = QSpinBox()
                sp_ay.setRange(-1, 255)
                sp_ay.setSpecialValueText("-")
                sp_ay.setFixedHeight(26)
                sp_ay.setToolTip("Tọa độ Y riêng (-1 = theo Profile/Chung)")
                try:
                    sp_ay.setValue(int(acc["spot_y"]) if acc.get("spot_y") is not None else -1)
                except Exception:
                    sp_ay.setValue(-1)
                sp_ay.valueChanged.connect(
                    lambda v, u=uname: self._on_account_inline_spot_changed(u, spot_y=int(v))
                )

                xy_wrap = QWidget()
                xy_wrap.setObjectName("CellBox")
                xyl = QHBoxLayout(xy_wrap)
                xyl.setContentsMargins(3, 3, 3, 3)
                xyl.setSpacing(3)
                xyl.addWidget(sp_ax, 1)
                xyl.addWidget(sp_ay, 1)
                self.acc_table.setCellWidget(r, 8, xy_wrap)

                # Column 9: Inline OffAttack (s) / Relog (p) per account
                sp_off = QSpinBox()
                sp_off.setRange(-1, 3600)
                sp_off.setSpecialValueText("-")
                sp_off.setSuffix("s")
                sp_off.setFixedHeight(26)
                sp_off.setToolTip("Chờ ổn định trước /offattack riêng (-1 = theo Cấu hình chung)")
                try:
                    sp_off.setValue(int(acc["offattack_delay_sec"]) if acc.get("offattack_delay_sec") is not None else -1)
                except Exception:
                    sp_off.setValue(-1)
                sp_off.valueChanged.connect(
                    lambda v, u=uname: self._on_account_inline_spot_changed(u, offattack_delay_sec=int(v))
                )

                sp_cyc = QSpinBox()
                sp_cyc.setRange(0, 1440)
                sp_cyc.setSpecialValueText("0")
                sp_cyc.setSuffix("p")
                sp_cyc.setFixedHeight(26)
                sp_cyc.setToolTip("Chu kỳ tự Relog / Check bãi riêng (0 = theo Cấu hình chung)")
                try:
                    sp_cyc.setValue(max(0, min(1440, int(acc.get("cycle_minutes") or 0))))
                except Exception:
                    sp_cyc.setValue(0)
                sp_cyc.valueChanged.connect(
                    lambda v, u=uname: self._on_account_inline_spot_changed(u, cycle_minutes=int(v))
                )
                cyc_wrap = QWidget()
                cyc_wrap.setObjectName("CellBox")
                cl_c = QHBoxLayout(cyc_wrap)
                cl_c.setContentsMargins(3, 3, 3, 3)
                cl_c.setSpacing(3)
                cl_c.addWidget(sp_off, 1)
                cl_c.addWidget(sp_cyc, 1)
                self.acc_table.setCellWidget(r, 9, cyc_wrap)

                act_w = QWidget()
                act_w.setObjectName("CellBox")
                al = QHBoxLayout(act_w)
                al.setContentsMargins(4, 3, 4, 3)
                al.setSpacing(4)
                b_ed = QPushButton("✏ Sửa")
                b_ed.setProperty("rowBtn", True)
                b_ed.setProperty("tone", "ghost")
                b_ed.clicked.connect(lambda _=False, u=uname: self._on_edit_account_by_username(u))
                b_dl = QPushButton("🗑")
                b_dl.setProperty("rowBtn", True)
                b_dl.setProperty("tone", "delIcon")
                b_dl.setFixedWidth(28)
                b_dl.clicked.connect(lambda _=False, u=uname: self._delete_single_account(u))
                al.addWidget(b_ed, 1)
                al.addWidget(b_dl)
                self.acc_table.setCellWidget(r, 11, act_w)

            mam = _load_account_manager_module()
            store_path = str(getattr(mam, "ACCOUNTS_CONFIG_FILE", "")) if mam else "Không khả dụng"
            self.lbl_acc_store_info.setText(f"📄 Kho tài khoản ({len(accounts)} TK): {store_path}")
            self.lbl_acc_store_info.setToolTip(store_path)

            ready, msg = _autologin_engine_status()
            self.lbl_autologin_ready.setText(f"✅ {msg}" if ready else f"⚠ {msg}")
            self.lbl_autologin_ready.setStyleSheet(
                f"color: {'#4ade80' if ready else '#fbbf24'}; font-size: 11px; font-weight: 700;"
            )

        def _get_selected_account_usernames(self) -> list[str]:
            rows = sorted({idx.row() for idx in self.acc_table.selectionModel().selectedRows()})
            out = []
            for r in rows:
                it = self.acc_table.item(r, 1)
                if it:
                    out.append(str(it.data(Qt.UserRole) or it.text()))
            return out

        def _on_add_account(self) -> None:
            if not self._account_mgr:
                QMessageBox.warning(self, "Không khả dụng", "Chưa nạp được module AccountManager.")
                return
            dlg = _AccountEditDialog(spot_profiles=self._spot_profiles, parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            data = dlg.get_data()
            ok = self._account_mgr.add_account(
                username=data["username"],
                password=data["password"],
                character=data["character"],
                server=data["server"],
                slot=data["preferred_slot"],
                category=data["category"],
            )
            if not ok:
                QMessageBox.warning(self, "Trùng tài khoản", f"Tài khoản '{data['username']}' đã tồn tại trong danh sách.")
                return
            if (
                data["token"]
                or data.get("spot_profile")
                or data.get("spot_map")
                or data.get("spot_x", -1) >= 0
                or data.get("spot_y", -1) >= 0
                or data.get("offattack_delay_sec", -1) >= 0
                or data.get("cycle_minutes", 0) > 0
                or bool(data.get("spot_mode"))
            ):
                self._account_mgr.update_account(
                    data["username"],
                    token=data["token"] or None,
                    spot_profile=data.get("spot_profile", ""),
                    spot_map=data.get("spot_map", ""),
                    spot_x=data.get("spot_x", -1),
                    spot_y=data.get("spot_y", -1),
                    offattack_delay_sec=data.get("offattack_delay_sec", -1),
                    cycle_minutes=data.get("cycle_minutes", 0),
                    spot_mode=data.get("spot_mode", ""),
                )
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã thêm tài khoản Auto Login: {data['username']} (Sv{data['server']})", "OK")

        def _on_edit_account_by_row(self, row: int) -> None:
            it = self.acc_table.item(row, 1)
            if it:
                self._on_edit_account_by_username(str(it.data(Qt.UserRole) or it.text()))

        def _on_edit_selected_account(self) -> None:
            selected = self._get_selected_account_usernames()
            if not selected:
                QMessageBox.information(self, "Thông báo", "Hãy chọn 1 tài khoản trong bảng để sửa.")
                return
            self._on_edit_account_by_username(selected[0])

        def _on_edit_account_by_username(self, username: str) -> None:
            if not self._account_mgr:
                return
            acc = self._find_account(username)
            if not acc:
                return
            dlg = _AccountEditDialog(account=acc, spot_profiles=self._spot_profiles, parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            data = dlg.get_data()
            new_u = data["username"]
            if new_u.lower() != username.lower() and self._find_account(new_u):
                QMessageBox.warning(self, "Trùng tài khoản", f"Tài khoản '{new_u}' đã tồn tại.")
                return
            self._account_mgr.update_account(
                username=username,
                password=data["password"],
                character=data["character"],
                server=data["server"],
                new_username=new_u,
                slot=data["preferred_slot"],
                token=data["token"],
                category=data["category"],
                spot_profile=data.get("spot_profile", ""),
                spot_map=data.get("spot_map", ""),
                spot_x=data.get("spot_x", -1),
                spot_y=data.get("spot_y", -1),
                offattack_delay_sec=data.get("offattack_delay_sec", -1),
                cycle_minutes=data.get("cycle_minutes", 0),
                spot_mode=data.get("spot_mode", ""),
            )
            if new_u != username:
                for s_name, mapped in list(self._slot_accounts.items()):
                    if mapped.lower() == username.lower():
                        self._slot_accounts[s_name] = new_u
                save_config(self.current_cfg())
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã cập nhật tài khoản: {new_u} (Sv{data['server']})", "OK")

        def _delete_single_account(self, username: str) -> None:
            if not self._account_mgr:
                return
            ans = QMessageBox.question(self, "Xóa tài khoản", f"Bạn có chắc muốn xóa tài khoản '{username}'?")
            if ans != QMessageBox.Yes:
                return
            self._account_mgr.remove_account(username)
            changed_cfg = False
            for s_name, mapped in list(self._slot_accounts.items()):
                if mapped.lower() == username.lower():
                    self._slot_accounts.pop(s_name, None)
                    changed_cfg = True
            if changed_cfg:
                save_config(self.current_cfg())
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã xóa tài khoản: {username}", "INFO")

        def _on_delete_selected_accounts(self) -> None:
            if not self._account_mgr:
                return
            selected = self._get_selected_account_usernames()
            if not selected:
                QMessageBox.information(self, "Thông báo", "Hãy chọn ít nhất 1 tài khoản để xóa.")
                return
            ans = QMessageBox.question(self, "Xóa tài khoản", f"Bạn có chắc muốn xóa {len(selected)} tài khoản đã chọn?")
            if ans != QMessageBox.Yes:
                return
            removed = self._account_mgr.remove_accounts_batch(selected)
            sel_low = {u.lower() for u in selected}
            changed_cfg = False
            for s_name, mapped in list(self._slot_accounts.items()):
                if mapped.lower() in sel_low:
                    self._slot_accounts.pop(s_name, None)
                    changed_cfg = True
            if changed_cfg:
                save_config(self.current_cfg())
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã xóa {removed} tài khoản khỏi kho.", "INFO")

        def _on_import_accounts(self) -> None:
            if not self._account_mgr:
                return
            dlg = _ImportAccountsDialog(parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            raw = dlg.raw_text().strip()
            if not raw:
                return
            added = self._account_mgr.import_from_txt(raw)
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã nhập {added} tài khoản mới từ TXT.", "OK")

        def _on_export_accounts(self) -> None:
            if not self._account_mgr:
                return
            p, _ = QFileDialog.getSaveFileName(
                self, "Xuất danh sách tài khoản ra TXT", str(_APP_DIR / "accounts_export.txt"), "Text (*.txt);;All (*.*)"
            )
            if not p:
                return
            ok = self._account_mgr.export_to_txt(p)
            if ok:
                self._append_log(f"Đã xuất danh sách tài khoản ra: {p}", "OK")
            else:
                QMessageBox.warning(self, "Lỗi xuất file", "Không thể ghi file TXT.")

        def _on_auto_assign_slots(self) -> None:
            if not self._account_mgr:
                return
            accounts = list(getattr(self._account_mgr, "accounts", []) or [])
            slots = self.get_table_slots()
            if not accounts or not slots:
                QMessageBox.information(self, "Thông báo", "Cần có ít nhất 1 Slot và 1 tài khoản để tự động ghép.")
                return
            used_users = {u.lower() for u in self._slot_accounts.values() if u}
            slot_by_num: dict[int, str] = {}
            for pos, s_name in enumerate(slots, start=1):
                slot_by_num.setdefault(pos, s_name)
                m = _SLOT_RE.match(s_name)
                if m:
                    try:
                        slot_by_num[int(m.group(2))] = s_name
                    except Exception:
                        pass

            assigned = 0
            # Pass 1: honor preferred_slot for empty slots
            for acc in accounts:
                u = str(acc.get("username", "") or "").strip()
                pref = acc.get("preferred_slot")
                if not u or u.lower() in used_users or pref is None:
                    continue
                try:
                    target_slot = slot_by_num.get(int(pref))
                except Exception:
                    target_slot = None
                if target_slot and not self._slot_accounts.get(target_slot) and not self._is_slot_account_locked(target_slot):
                    self._slot_accounts[target_slot] = u
                    used_users.add(u.lower())
                    assigned += 1

            # Pass 2: assign remaining accounts into empty slots sequentially
            remaining_accs = [
                str(a.get("username", "") or "").strip()
                for a in accounts
                if str(a.get("username", "") or "").strip()
                and str(a.get("username", "") or "").strip().lower() not in used_users
            ]
            for s_name in slots:
                if not remaining_accs:
                    break
                if not self._slot_accounts.get(s_name) and not self._is_slot_account_locked(s_name):
                    u = remaining_accs.pop(0)
                    self._slot_accounts[s_name] = u
                    used_users.add(u.lower())
                    assigned += 1

            save_config(self.current_cfg())
            self._on_accounts_synced_from_engine()
            self._append_log(f"Đã tự động ghép {assigned} tài khoản vào các Slot trống.", "OK")

        def _on_reload_accounts(self) -> None:
            if not self._account_mgr:
                self._account_mgr = self._init_account_manager()
            if self._account_mgr:
                self._account_mgr.load_accounts()
            self._on_accounts_synced_from_engine()
            cnt = len(getattr(self._account_mgr, "accounts", []) or []) if self._account_mgr else 0
            self._append_log(f"Đã tải lại kho tài khoản ({cnt} tài khoản).", "INFO")

        # ------------------------------------------------------------------
        # CONFIG & TABLE STATE
        # ------------------------------------------------------------------
        def current_cfg(self) -> dict:
            slots = self.get_table_slots() or list(DEFAULT_CONFIG["slots"])
            slot_accounts = {
                s: str(self._slot_accounts.get(s, "") or "").strip()
                for s in slots
                if str(self._slot_accounts.get(s, "") or "").strip()
            }
            cfg = {
                "tool_path": self.ed_tool.text().strip(),
                "exe_path": self.ed_exe.text().strip(),
                "dll_path": self.ed_dll.text().strip(),
                "wait_ms": max(0, min(2000, int(self.sp_wait.value()))),
                "target_proc_name": self.ed_target.text().strip(),
                "bypass_mutex": bool(self.chk_bypass.isChecked()),
                "auto_login_enabled": bool(self.chk_auto_login.isChecked()),
                "auto_spot_enabled": bool(self.chk_auto_spot.isChecked()),
                "spot_map": self.cb_spot_map.currentText().strip() or "arena",
                "spot_x": max(0, min(255, int(self.sp_spot_x.value()))),
                "spot_y": max(0, min(255, int(self.sp_spot_y.value()))),
                "spot_auto_helper": bool(self.chk_spot_helper.isChecked()),
                "spot_auto_offattack": bool(self.chk_spot_offattack.isChecked()),
                "spot_close_on_offattack": bool(self.chk_spot_close_offattack.isChecked()),
                "spot_offattack_delay_sec": max(0, min(3600, int(self.sp_spot_offattack_delay.value()))),
                "spot_throttle_fps": bool(self.chk_spot_fps.isChecked()),
                "spot_target_fps": max(5, min(60, int(self.sp_spot_fps.value()))),
                "spot_cycle_enabled": bool(self.chk_spot_cycle.isChecked()),
                "spot_cycle_minutes": max(1, min(1440, int(self.sp_spot_cycle_min.value()))),
                "spot_auto_pk_report": bool(self.chk_spot_pk_report.isChecked()),
                "spot_pk_report_town": str(self.cb_spot_pk_town.currentData() or "auto"),
                "spot_profiles": {k: dict(v) for k, v in self._spot_profiles.items()},
                "slot_spots": {k: dict(v) for k, v in self._slot_spots.items()},
                "slot_accounts": slot_accounts,
                "slots": slots,
            }
            self._cfg = dict(cfg)
            return cfg

        def get_table_slots(self) -> list[str]:
            return [self.table.item(r, self.COL_SLOT).text() for r in range(self.table.rowCount()) if self.table.item(r, self.COL_SLOT)]

        def _populate_initial_slots(self) -> None:
            for s in self._cfg.get("slots", DEFAULT_CONFIG["slots"]):
                self._add_slot_row(str(s))

        def _add_slot_row(self, slot_name: str) -> None:
            if slot_name in self._rows:
                return
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setRowHeight(r, 34)

            del_wrap = QWidget()
            del_wrap.setObjectName("CellBox")
            dl = QHBoxLayout(del_wrap)
            dl.setContentsMargins(0, 0, 0, 0)
            dl.setAlignment(Qt.AlignCenter)
            btn_del = QPushButton("🗑")
            btn_del.setProperty("rowBtn", True)
            btn_del.setProperty("tone", "delIcon")
            btn_del.setFixedSize(26, 24)
            btn_del.setToolTip(f"Xóa {slot_name}")
            btn_del.clicked.connect(lambda _=False, s=slot_name: self._remove_single_slot(s))
            dl.addWidget(btn_del)
            self.table.setCellWidget(r, self.COL_DEL, del_wrap)

            def _item(text: str, align=Qt.AlignVCenter | Qt.AlignLeft, color: str = "#e2e8f0", bold: bool = False):
                it = QTableWidgetItem(text)
                it.setTextAlignment(align)
                it.setForeground(QBrush(QColor(color)))
                if bold:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                return it

            it_slot = _item(slot_name, Qt.AlignVCenter | Qt.AlignLeft, "#38bdf8", bold=True)
            cb_acc = _ChevronComboBox()
            cb_acc.setFixedHeight(26)
            self._populate_slot_combo(cb_acc, self._slot_accounts.get(slot_name, ""))
            cb_acc.currentIndexChanged.connect(lambda _i=0, s=slot_name: self._on_slot_account_changed(s))
            acc_wrap = QWidget()
            acc_wrap.setObjectName("CellBox")
            acc_l = QHBoxLayout(acc_wrap)
            acc_l.setContentsMargins(4, 3, 4, 3)
            acc_l.addWidget(cb_acc)
            self.table.setCellWidget(r, self.COL_ACC, acc_wrap)

            it_status = _item("○ Chưa chạy", Qt.AlignCenter, "#94a3b8")
            it_pid = _item("-", Qt.AlignCenter, "#94a3b8", bold=True)
            mutex_txt = "Bật" if self.chk_bypass.isChecked() else "Tắt"
            it_mutex = _item(mutex_txt, Qt.AlignCenter, "#4ade80" if self.chk_bypass.isChecked() else "#94a3b8")
            spot_txt, spot_col, spot_tip = self._format_slot_spot_text(slot_name)
            it_spot = _item("", Qt.AlignVCenter | Qt.AlignLeft, spot_col)
            it_spot.setToolTip(spot_tip)
            it_hwid = _item("-", Qt.AlignVCenter | Qt.AlignLeft, "#cbd5e1")

            for c, it in (
                (self.COL_SLOT, it_slot),
                (self.COL_STATUS, it_status),
                (self.COL_PID, it_pid),
                (self.COL_MUTEX, it_mutex),
                (self.COL_SPOT, it_spot),
                (self.COL_HWID, it_hwid),
            ):
                self.table.setItem(r, c, it)

            spot_wrap = QWidget()
            spot_wrap.setObjectName("CellBox")
            spl = QHBoxLayout(spot_wrap)
            spl.setContentsMargins(4, 2, 4, 2)
            spl.setSpacing(4)
            lbl_spot = QLabel(spot_txt)
            lbl_spot.setStyleSheet(f"color: {spot_col}; font-size: 11px; font-weight: 600;")
            lbl_spot.setToolTip(spot_tip)
            btn_spot_cfg = QPushButton("⚙")
            btn_spot_cfg.setProperty("rowBtn", True)
            btn_spot_cfg.setProperty("tone", "ghost")
            btn_spot_cfg.setFixedSize(24, 22)
            btn_spot_cfg.setToolTip(f"Setup Map / Tọa độ / Chu kỳ riêng cho tài khoản của {slot_name}")
            btn_spot_cfg.clicked.connect(lambda _=False, s=slot_name: self._on_quick_setup_slot_spot(s))
            spl.addWidget(lbl_spot, 1)
            spl.addWidget(btn_spot_cfg)
            self.table.setCellWidget(r, self.COL_SPOT, spot_wrap)

            act_wrap = QWidget()
            act_wrap.setObjectName("CellBox")
            al = QHBoxLayout(act_wrap)
            al.setContentsMargins(4, 3, 4, 3)
            al.setSpacing(4)

            btn_toggle = QPushButton("▶ Mở")
            btn_toggle.setProperty("rowBtn", True)
            btn_toggle.setProperty("tone", "success")
            btn_toggle.setToolTip("Mở hoặc đóng Slot này (tự động Auto Login nếu đang bật)")
            btn_toggle.clicked.connect(lambda _=False, s=slot_name: self._on_row_toggle(s))

            btn_login = QPushButton("🔑")
            btn_login.setProperty("rowBtn", True)
            btn_login.setProperty("tone", "primary")
            btn_login.setFixedWidth(28)
            btn_login.setToolTip("Gửi lệnh Auto Login vào PID đang chạy (hoặc mở & Auto Login ngay)")
            btn_login.clicked.connect(lambda _=False, s=slot_name: self._on_slot_login_btn(s))

            btn_focus = QPushButton("🎯")
            btn_focus.setProperty("rowBtn", True)
            btn_focus.setProperty("tone", "ghost")
            btn_focus.setFixedWidth(28)
            btn_focus.setToolTip("Focus cửa sổ game của Slot")
            btn_focus.clicked.connect(lambda _=False, s=slot_name: self._focus_slot(s))

            btn_hwid = QPushButton("🔍")
            btn_hwid.setProperty("rowBtn", True)
            btn_hwid.setProperty("tone", "purple")
            btn_hwid.setFixedWidth(28)
            btn_hwid.setToolTip("Kiểm tra HWID cho riêng Slot này")
            btn_hwid.clicked.connect(lambda _=False, s=slot_name: self._check_hwid_for_slots([s]))

            btn_pause = QPushButton("⏸")
            btn_pause.setCheckable(True)
            btn_pause.setProperty("rowBtn", True)
            btn_pause.setProperty("tone", "warn")
            btn_pause.setFixedWidth(28)
            btn_pause.setToolTip("Tạm dừng / Tiếp tục Auto (Ra bãi, OffAttack, Giữ bãi) cho riêng Slot này")
            btn_pause.toggled.connect(lambda chk=False, s=slot_name: self._on_slot_pause_toggled(s, bool(chk)))

            al.addWidget(btn_toggle, 1)
            al.addWidget(btn_pause)
            al.addWidget(btn_login)
            al.addWidget(btn_focus)
            al.addWidget(btn_hwid)
            self.table.setCellWidget(r, self.COL_ACTIONS, act_wrap)

            self._rows[slot_name] = {
                "row": r,
                "btn_del": btn_del,
                "it_slot": it_slot,
                "cb_acc": cb_acc,
                "it_status": it_status,
                "it_pid": it_pid,
                "it_mutex": it_mutex,
                "it_spot": it_spot,
                "lbl_spot": lbl_spot,
                "btn_spot_cfg": btn_spot_cfg,
                "it_hwid": it_hwid,
                "btn_toggle": btn_toggle,
                "btn_pause": btn_pause,
                "btn_login": btn_login,
                "btn_focus": btn_focus,
                "btn_hwid": btn_hwid,
            }

        def _reindex_rows(self) -> None:
            for r in range(self.table.rowCount()):
                it = self.table.item(r, self.COL_SLOT)
                if it and it.text() in self._rows:
                    self._rows[it.text()]["row"] = r

        def _on_toggle_select_all(self) -> None:
            if self.table.rowCount() == 0:
                return
            sel = self._get_highlighted_slots()
            if len(sel) >= self.table.rowCount():
                self.table.clearSelection()
            else:
                self.table.selectAll()

        def _on_bypass_toggled(self, enabled: bool) -> None:
            for m in self._rows.values():
                if not m["it_pid"].text().isdigit():
                    m["it_mutex"].setText("Bật" if enabled else "Tắt")
                    m["it_mutex"].setForeground(QBrush(QColor("#4ade80" if enabled else "#94a3b8")))

        def _get_highlighted_slots(self) -> list[str]:
            sel_rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
            if not sel_rows:
                sel_rows = sorted({it.row() for it in self.table.selectedItems()})
            out = []
            for r in sel_rows:
                it = self.table.item(r, self.COL_SLOT)
                if it:
                    out.append(it.text())
            return out

        def _get_target_slots(self, selected_only: bool) -> list[str]:
            if not selected_only:
                return self.get_table_slots()
            return self._get_highlighted_slots()

        def _apply_row_patch(self, slot_name: str, patch: dict) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            if "status" in patch:
                st = str(patch["status"])
                meta["it_status"].setText(st)
                st_low = st.lower()
                if ("chạy" in st_low and "chưa" not in st_low) or "trong game" in st_low or "thành công" in st_low:
                    col = "#4ade80"
                elif "mở" in st_low or "đang login" in st_low:
                    col = "#38bdf8"
                elif "lỗi" in st_low or "thiếu" in st_low:
                    col = "#f87171"
                elif "thoát" in st_low or "cần" in st_low or "cảnh báo" in st_low:
                    col = "#f59e0b"
                else:
                    col = "#94a3b8"
                meta["it_status"].setForeground(QBrush(QColor(col)))
            if "pid" in patch:
                p_txt = str(patch["pid"])
                meta["it_pid"].setText(p_txt)
                running_now = p_txt.isdigit()
                meta["it_pid"].setForeground(QBrush(QColor("#f8fafc" if running_now else "#64748b")))
                btn = meta["btn_toggle"]
                btn.setText("⏹ Đóng" if running_now else "▶ Mở")
                btn.setProperty("tone", "danger" if running_now else "success")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
            if "mutex" in patch:
                mx = str(patch["mutex"])
                meta["it_mutex"].setText(mx)
                meta["it_mutex"].setForeground(QBrush(QColor("#4ade80" if mx == "Bật" else "#94a3b8")))
            if "hwid" in patch:
                hw = str(patch["hwid"])
                meta["it_hwid"].setText(hw)
                if hw.startswith("OK"):
                    hcol = "#4ade80"
                elif hw.startswith("THIẾU") or hw == "Lỗi":
                    hcol = "#f87171"
                elif hw.startswith("Dự kiến"):
                    hcol = "#c084fc"
                else:
                    hcol = "#e2e8f0"
                meta["it_hwid"].setForeground(QBrush(QColor(hcol)))
            if patch.get("spot_refresh") or "status" in patch or "pid" in patch:
                self._refresh_slot_spot_cell(slot_name)
                self._sync_slot_combo_lock(slot_name)
            if "hwid_tooltip" in patch:
                meta["it_hwid"].setToolTip(str(patch["hwid_tooltip"]))
            self._refresh_status_chips()

        # ------------------------------------------------------------------
        # SLOT ACTIONS
        # ------------------------------------------------------------------
        def _on_save(self) -> None:
            save_config(self.current_cfg())
            self._refresh_status_chips()
            self._append_log(f"Đã lưu cấu hình vào {_CONFIG_FILE.name}", "OK")

        def _on_add_slot(self) -> None:
            existing = self.get_table_slots()
            if existing:
                step = 1
                name = make_slot_seed(existing[-1], step)
                while name in self._rows:
                    step += 1
                    name = make_slot_seed(existing[-1], step)
            else:
                name = "Slot_01"
            self._add_slot_row(name)
            row_idx = self._rows[name]["row"]
            self.table.selectRow(row_idx)
            self.table.scrollToBottom()
            save_config(self.current_cfg())
            self._refresh_status_chips()
            self._append_log(f"Đã thêm Slot mới: {name}", "INFO")

        def _remove_single_slot(self, slot_name: str) -> None:
            self._on_remove_slots(targets=[slot_name])

        def _on_remove_slots(self, targets: list[str] | None = None) -> None:
            if targets is None:
                targets = self._get_target_slots(selected_only=True)
            if not targets:
                QMessageBox.information(self, "Thông báo", "Hãy chọn ít nhất 1 Slot trong bảng để xóa.")
                return
            running_targets = [s for s in targets if s in self._rows and self._rows[s]["it_pid"].text().isdigit()]
            if running_targets:
                ans = QMessageBox.question(
                    self,
                    "Slot đang chạy",
                    f"Có {len(running_targets)} Slot đang chạy trong danh sách xóa.\nBạn vẫn muốn xóa dòng khỏi bảng?",
                )
                if ans != QMessageBox.Yes:
                    return
            for s in targets:
                meta = self._rows.pop(s, None)
                self._slot_accounts.pop(s, None)
                self._slot_spots.pop(s, None)
                self._slot_next_cycle_at.pop(s, None)
                if meta:
                    self.table.removeRow(meta["row"])
                    self._reindex_rows()
            save_config(self.current_cfg())
            self._refresh_all_slot_combos()
            self._refresh_accounts_table()
            self._refresh_status_chips()
            if len(targets) == 1:
                self._append_log(f"Đã xóa Slot: {targets[0]}", "INFO")
            else:
                self._append_log(f"Đã xóa {len(targets)} Slot khỏi bảng.", "INFO")

        def _rename_slot(self, old_name: str) -> None:
            meta = self._rows.get(old_name)
            if not meta:
                return
            if meta["it_pid"].text().isdigit():
                QMessageBox.information(self, "Không thể đổi tên", "Hãy đóng tiến trình đang chạy trước khi đổi tên Slot.")
                return
            new_name, ok = QInputDialog.getText(self, "Đổi tên Slot", "Tên Seed Slot mới:", text=old_name)
            if not ok:
                return
            new_name = new_name.strip()
            if not new_name or new_name == old_name:
                return
            if new_name in self._rows:
                QMessageBox.warning(self, "Trùng tên", f"Slot '{new_name}' đã tồn tại.")
                return
            r = meta["row"]
            was_selected = old_name in self._get_highlighted_slots()
            prev_acc = self._slot_accounts.pop(old_name, "")
            if prev_acc:
                self._slot_accounts[new_name] = prev_acc
            self.table.removeRow(r)
            self._rows.pop(old_name, None)
            self._reindex_rows()
            self._add_slot_row(new_name)
            # Move newly appended row back to index r if needed
            if r < self.table.rowCount() - 1:
                slots_order = self.get_table_slots()
                slots_order.remove(new_name)
                slots_order.insert(r, new_name)
                self._rebuild_slots_order(slots_order)
            if was_selected and new_name in self._rows:
                self.table.selectRow(self._rows[new_name]["row"])
            save_config(self.current_cfg())
            self._refresh_accounts_table()
            self._append_log(f"Đã đổi tên {old_name} -> {new_name}", "INFO")

        def _rebuild_slots_order(self, order: list[str]) -> None:
            self.table.setRowCount(0)
            self._rows.clear()
            for s in order:
                self._add_slot_row(s)
            self._refresh_status_chips()

        def _auto_poll_pids(self) -> None:
            if self._closing:
                return
            changed = False
            for s, meta in list(self._rows.items()):
                p_txt = meta["it_pid"].text()
                if p_txt.isdigit() and not is_pid_alive(int(p_txt)):
                    self._apply_row_patch(s, {"status": "● Đã thoát", "pid": "-", "hwid": "-", "hwid_tooltip": ""})
                    changed = True
            if changed:
                self._refresh_status_chips()

        def closeEvent(self, event) -> None:
            self._closing = True
            try:
                self._pid_timer.stop()
            except Exception:
                pass
            try:
                self._spot_cycle_timer.stop()
            except Exception:
                pass
            super().closeEvent(event)

        def _on_refresh_pids_clicked(self) -> None:
            alive_cnt = 0
            dead_cnt = 0
            for s, meta in list(self._rows.items()):
                p_txt = meta["it_pid"].text()
                if p_txt.isdigit():
                    if is_pid_alive(int(p_txt)):
                        self._apply_row_patch(s, {"status": "● Đang chạy"})
                        alive_cnt += 1
                    else:
                        self._apply_row_patch(s, {"status": "● Đã thoát", "pid": "-", "hwid": "-", "hwid_tooltip": ""})
                        dead_cnt += 1
            self._append_log(f"Kiểm tra PID xong: {alive_cnt} đang chạy, {dead_cnt} đã thoát.", "INFO")

        def _on_check_hwid(self) -> None:
            targets = self._get_target_slots(selected_only=True)
            if not targets:
                targets = self.get_table_slots()
            self._check_hwid_for_slots(targets)

        def _check_hwid_for_slots(self, targets: list[str]) -> None:
            if self._busy_hwid:
                return
            if not targets:
                QMessageBox.information(self, "Thông báo", "Bảng chưa có Slot nào.")
                return
            self._on_refresh_pids_clicked()
            expected_dll = self.ed_dll.text().strip()
            snapshot = []
            for s in targets:
                meta = self._rows.get(s)
                if not meta:
                    continue
                p_txt = meta["it_pid"].text()
                snapshot.append((s, int(p_txt) if p_txt.isdigit() else None))

            self._busy_hwid = True
            self.btn_check_hwid.setEnabled(False)
            self._append_log(f"Đang kiểm tra HWID cho {len(snapshot)} Slot...", "INFO")

            def _worker() -> None:
                seen_seeds: dict[str, list[int]] = {}
                try:
                    for slot_name, pid in snapshot:
                        if pid is not None:
                            info = inspect_process_hwid(pid, expected_dll)
                            if not info["alive"]:
                                self._signals.row_update.emit(slot_name, {"status": "● Đã thoát", "pid": "-", "hwid": "-", "hwid_tooltip": ""})
                                continue
                            seed = info["seed"] or slot_name
                            dll_name = info["dll_name"]
                            seen_seeds.setdefault(seed, []).append(pid)
                            hwid_vals = probe_hwid_values(expected_dll, seed) if info["dll_loaded"] else None
                            if hwid_vals:
                                mg = hwid_vals["machine_guid"]
                                hw_p = hwid_vals["hw_profile_guid"]
                                vol = hwid_vals["volume_serial"]
                                tip = f"Seed: {seed}\nDLL: {dll_name}\nMachineGuid: {mg}\nHwProfileGuid: {hw_p}\nVolumeSerial: {vol}"
                                self._signals.row_update.emit(slot_name, {"hwid": f"{seed} | {mg[:8]}.. | {vol}", "hwid_tooltip": tip})
                                self._signals.log_msg.emit(
                                    f"[HWID] {slot_name} (PID={pid}, DLL={dll_name}): MachineGuid={mg} | HwProfileGuid={hw_p} | VolumeSerial={vol}",
                                    "HWID",
                                )
                            elif info["dll_loaded"]:
                                self._signals.row_update.emit(slot_name, {"hwid": f"OK ({seed} | {dll_name})", "hwid_tooltip": f"Seed: {seed}\nDLL: {dll_name}"})
                                self._signals.log_msg.emit(f"[HWID] {slot_name} (PID={pid}, DLL={dll_name}): HWID_SLOT_SEED={seed}", "OK")
                            else:
                                self._signals.row_update.emit(slot_name, {"hwid": f"THIẾU DLL ({seed})", "hwid_tooltip": f"Seed: {seed} — chưa thấy DLL nạp trong tiến trình"})
                                self._signals.log_msg.emit(f"[HWID] {slot_name} (PID={pid}): CHƯA NẠP DLL | HWID_SLOT_SEED={seed}", "WARN")
                        else:
                            hwid_vals = probe_hwid_values(expected_dll, slot_name)
                            if hwid_vals:
                                mg = hwid_vals["machine_guid"]
                                hw_p = hwid_vals["hw_profile_guid"]
                                vol = hwid_vals["volume_serial"]
                                tip = f"Dự kiến cho {slot_name}:\nMachineGuid: {mg}\nHwProfileGuid: {hw_p}\nVolumeSerial: {vol}"
                                self._signals.row_update.emit(slot_name, {"hwid": f"Dự kiến: {mg[:8]}.. | {vol}", "hwid_tooltip": tip})
                                self._signals.log_msg.emit(
                                    f"[HWID-Dự kiến] {slot_name}: MachineGuid={mg} | HwProfileGuid={hw_p} | VolumeSerial={vol}",
                                    "HWID",
                                )
                            else:
                                self._signals.row_update.emit(slot_name, {"hwid": "-", "hwid_tooltip": ""})

                    dups = {sd: ps for sd, ps in seen_seeds.items() if len(ps) > 1}
                    if dups:
                        self._signals.log_msg.emit(f"Phát hiện Slot Seed bị trùng giữa các PID: {dups}", "WARN")
                except Exception as exc:
                    self._signals.log_msg.emit(f"Lỗi kiểm tra HWID: {exc}", "ERROR")
                finally:
                    self._signals.hwid_finished.emit("")

            threading.Thread(target=_worker, daemon=True).start()

        def _on_hwid_finished(self, _msg: str) -> None:
            self._busy_hwid = False
            self.btn_check_hwid.setEnabled(True)

        def _on_row_toggle(self, slot_name: str) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            if meta["it_pid"].text().isdigit():
                self._on_close_slots([slot_name], confirm_all=False)
            else:
                self._launch_slots([slot_name])

        def _log_autologin_line(self, slot_name: str, msg: str) -> None:
            txt = str(msg or "").strip()
            if not txt:
                return
            lv = "INFO"
            if any(k in txt for k in ("❌", "Lỗi", "thất bại")):
                lv = "ERROR"
            elif "⚠️" in txt or "Bỏ qua" in txt or "Chưa sẵn sàng" in txt:
                lv = "WARN"
            elif any(k in txt for k in ("🎉", "✅", "📋", "⚡")):
                lv = "OK"
            self._signals.log_msg.emit(f"[{slot_name}] {txt}", lv)

        def _get_slot_lock(self, slot_name: str) -> threading.Lock:
            with self._slot_ops_guard:
                lk = self._slot_ops_locks.get(slot_name)
                if lk is None:
                    lk = threading.Lock()
                    self._slot_ops_locks[slot_name] = lk
                return lk

        def _run_autologin_for_pid(
            self,
            slot_name: str,
            pid: int,
            acc: dict,
            force_autospot: bool = False,
            cfg: dict | None = None,
        ) -> None:
            mgr = self._account_mgr
            if mgr is None:
                self._signals.log_msg.emit(f"[{slot_name}] Chưa có AccountManager để Auto Login PID={pid}.", "WARN")
                return
            uname = str(acc.get("username", "") or "")
            srv = int(acc.get("server", 3) or 3)
            self._signals.row_update.emit(slot_name, {"status": "🔑 Đang Login..."})
            self._signals.log_msg.emit(
                f"[{slot_name}] Bắt đầu Auto Login PID={pid} -> {uname} (Sv{srv})...",
                "INFO",
            )
            ok = False
            try:
                ok = bool(
                    mgr.login_existing_pid(
                        int(pid),
                        acc,
                        on_log=lambda m, s=slot_name: self._log_autologin_line(s, m),
                    )
                )
            except Exception as exc:
                self._signals.log_msg.emit(f"[{slot_name}] Lỗi Auto Login PID={pid}: {exc}", "ERROR")
                ok = False

            self._signals.accounts_changed.emit()
            if not is_pid_alive(int(pid)):
                self._signals.row_update.emit(slot_name, {"status": "● Đã thoát", "pid": "-"})
                return
            ch_now = str(acc.get("character", "") or "").strip()
            if ok:
                patch: dict = {"status": "🎉 Trong game"}
                if ch_now:
                    patch["hwid"] = f"OK | {uname} → {ch_now}"
                self._signals.row_update.emit(slot_name, patch)
                cfg_now = dict(self._cfg)
                sp_cfg = self._resolve_spot_cfg_for_account(acc, cfg_now, slot_name=slot_name)
                if (not self._is_slot_paused(slot_name)) and sp_cfg["spot_enabled"]:
                    if sp_cfg["cycle_enabled"]:
                        self._slot_next_cycle_at[slot_name] = time.time() + sp_cfg["cycle_minutes"] * 60.0
                    self._signals.row_update.emit(slot_name, {"spot_refresh": True})
                    self._run_spot_dispatch_for_pid(slot_name, int(pid), acc=acc, cfg=cfg_now)
                else:
                    self._slot_next_cycle_at.pop(slot_name, None)
                    self._signals.row_update.emit(slot_name, {"spot_refresh": True})
                    if self._is_slot_paused(slot_name):
                        self._signals.log_msg.emit(
                            f"[{slot_name}] ⏸ Đang tạm dừng Auto — giữ nguyên nhân vật trong game để thao tác tay.",
                            "INFO",
                        )
            else:
                has_auth = bool(acc.get("password") or acc.get("token"))
                st_fail = "⚠ Cần MK/Token" if not has_auth else "● Đang chạy"
                self._signals.row_update.emit(slot_name, {"status": st_fail})

        def _on_auto_spot_toggled(self, checked: bool) -> None:
            save_config(self.current_cfg())
            if not checked:
                self._slot_next_cycle_at.clear()
                self._slot_offattack_rem.clear()
            self._refresh_all_spot_cells()
            self._append_log(
                f"Đã {'BẬT' if checked else 'TẮT'} tự động ra bãi chỉ định & OffAttack sau Auto Login.",
                "INFO",
            )

        def _is_slot_paused(self, slot_name: str) -> bool:
            return slot_name in self._slot_paused

        def _on_slot_pause_toggled(self, slot_name: str, checked: bool) -> None:
            if checked:
                self._slot_paused.add(slot_name)
                self._slot_offattack_rem.pop(slot_name, None)
            else:
                self._slot_paused.discard(slot_name)
            meta = self._rows.get(slot_name)
            if meta and meta.get("btn_pause") is not None:
                bp = meta["btn_pause"]
                bp.setText("▶" if checked else "⏸")
                bp.setToolTip(
                    "Tiếp tục Auto cho riêng Slot này"
                    if checked
                    else "Tạm dừng / Tiếp tục Auto (Ra bãi, OffAttack, Giữ bãi) cho riêng Slot này"
                )
            if checked:
                self._append_log(
                    f"[{slot_name}] ⏸ ĐÃ TẠM DỪNG Auto riêng cho Slot này — bạn có thể giao dịch hoặc thao tác tay.",
                    "WARN",
                )
                if meta and meta["it_pid"].text().isdigit():
                    pid = int(meta["it_pid"].text())
                    def _stop_one() -> None:
                        try:
                            import meg_direct_engine as mde
                            eng = mde.MegDirectEngine.get_engine(pid)
                            if eng.is_ready:
                                eng.stop_auto_move()
                        except Exception:
                            pass
                    threading.Thread(target=_stop_one, daemon=True).start()
            else:
                self._append_log(f"[{slot_name}] ▶ ĐÃ TIẾP TỤC Auto cho Slot này.", "INFO")
            self._refresh_slot_spot_cell(slot_name)

        def _should_cancel_spot_dispatch(
            self,
            slot_name: str,
            acc: dict | None,
            manual_override: bool = False,
        ) -> bool:
            if self._closing:
                return True
            if manual_override:
                return False
            if self._is_slot_paused(slot_name):
                return True
            sp_live = self._resolve_spot_cfg_for_account(acc, dict(self._cfg), slot_name=slot_name)
            return not bool(sp_live.get("spot_enabled", False))

        def _run_spot_dispatch_for_pid(
            self,
            slot_name: str,
            pid: int,
            acc: dict | None = None,
            cfg: dict | None = None,
            manual_override: bool = False,
        ) -> bool:
            mgr = self._account_mgr
            if mgr is None:
                self._signals.log_msg.emit(f"[{slot_name}] Chưa có AccountManager để ra bãi PID={pid}.", "WARN")
                return False
            c = (cfg if (manual_override and cfg is not None) else dict(self._cfg))
            sp_cfg = self._resolve_spot_cfg_for_account(acc, c, slot_name=slot_name)
            if not manual_override:
                if self._is_slot_paused(slot_name):
                    self._signals.log_msg.emit(f"[{slot_name}] ⏸ Auto đang tạm dừng — bỏ qua tự động ra bãi PID={pid}.", "INFO")
                    return False
                if not sp_cfg.get("spot_enabled"):
                    self._signals.log_msg.emit(f"[{slot_name}] ⏭ Chế độ ra bãi đang tắt — giữ nguyên nhân vật trong game (PID={pid}).", "INFO")
                    return False
            slot_lk = self._get_slot_lock(slot_name)
            if not slot_lk.acquire(blocking=False):
                self._signals.log_msg.emit(f"[{slot_name}] Đang có luồng ra bãi khác chạy cho PID={pid}, bỏ qua trùng lặp.", "INFO")
                return False
            try:
                c = (cfg if (manual_override and cfg is not None) else dict(self._cfg))
                sp_cfg = self._resolve_spot_cfg_for_account(acc, c, slot_name=slot_name)
                m_name = sp_cfg["map"]
                tx = sp_cfg["x"]
                ty = sp_cfg["y"]
                enable_helper = sp_cfg["auto_helper"]
                auto_off = sp_cfg["auto_offattack"]
                off_delay = float(sp_cfg.get("offattack_delay_sec", 60))
                throt = sp_cfg["throttle_fps"]
                tfps = sp_cfg["target_fps"]
                prof_tag = f" [{sp_cfg['profile_name']}]" if sp_cfg.get("profile_name") else ""

                self._signals.row_update.emit(slot_name, {"status": f"🏃 Ra {m_name}..."})
                self._signals.log_msg.emit(
                    f"[{slot_name}]{prof_tag} Bắt đầu đưa PID={pid} ra bãi '{m_name}' ({tx}, {ty})"
                    + (f" + ổn định {int(off_delay)}s → /offattack" if auto_off else "")
                    + "...",
                    "INFO",
                )
                ok = False
                def _on_off_cd(rem_s: int, s=slot_name) -> None:
                    self._slot_offattack_rem[s] = int(rem_s)

                try:
                    dp_kwargs = dict(
                        pid=int(pid),
                        map_name=m_name,
                        target_x=tx,
                        target_y=ty,
                        enable_helper=enable_helper,
                        auto_offattack=auto_off,
                        offattack_delay_sec=off_delay,
                        throttle_fps=throt,
                        target_fps=tfps,
                        on_log=lambda m, s=slot_name: self._log_autologin_line(s, m),
                        on_offattack_countdown=_on_off_cd,
                        cancel_check=lambda s=slot_name, a=acc, m=manual_override: self._should_cancel_spot_dispatch(
                            s, a, manual_override=m
                        ),
                    )
                    try:
                        ok = bool(
                            mgr.dispatch_account_to_spot(
                                **dp_kwargs,
                                auto_pk_report=bool(sp_cfg.get("auto_pk_report", True)),
                                pk_report_town=str(sp_cfg.get("pk_report_town", "auto") or "auto"),
                            )
                        )
                    except TypeError:
                        ok = bool(mgr.dispatch_account_to_spot(**dp_kwargs))
                except Exception as exc:
                    self._signals.log_msg.emit(f"[{slot_name}] Lỗi ra bãi PID={pid}: {exc}", "ERROR")
                    ok = False
                finally:
                    self._slot_offattack_rem.pop(slot_name, None)

                if not is_pid_alive(int(pid)):
                    self._signals.row_update.emit(slot_name, {"status": "● Đã thoát", "pid": "-"})
                    return False
                if not ok and self._should_cancel_spot_dispatch(slot_name, acc, manual_override=manual_override):
                    self._slot_next_cycle_at.pop(slot_name, None)
                    st_cancel = "⏸ Tạm dừng Auto" if self._is_slot_paused(slot_name) else "🎉 Trong game"
                    self._signals.row_update.emit(slot_name, {"status": st_cancel, "spot_refresh": True})
                    return False
                cyc_min = sp_cfg["cycle_minutes"]
                self._slot_next_cycle_at[slot_name] = time.time() + cyc_min * 60.0
                if ok and auto_off and sp_cfg.get("close_on_offattack"):
                    if acc is not None:
                        self._signals.log_msg.emit(
                            f"[{slot_name}] 💤 Đã /offattack — chờ 1.5s rồi đóng cửa sổ game (PID={pid}), hẹn mở lại sau {cyc_min} phút.",
                            "INFO",
                        )
                        time.sleep(1.5)
                        try:
                            import meg_direct_engine as mde
                            eng = mde.MegDirectEngine.get_engine(int(pid))
                            if eng is not None:
                                eng.detach()
                        except Exception:
                            pass
                        close_pid(int(pid), wait_graceful_sec=1.5)
                        self._signals.row_update.emit(
                            slot_name,
                            {
                                "status": "💤 OffAttack (Đã đóng)",
                                "pid": "-",
                                "hwid": "-",
                                "hwid_tooltip": "",
                                "spot_refresh": True,
                            },
                        )
                        return True
                    else:
                        self._signals.log_msg.emit(
                            f"[{slot_name}] 💤 Đã /offattack (slot đăng nhập ngoài chưa gán tài khoản Auto Login nên giữ nguyên cửa sổ game).",
                            "INFO",
                        )
                if ok:
                    st_done = "💤 OffAttack" if auto_off else "⚔ Đang Train"
                    self._signals.row_update.emit(slot_name, {"status": st_done})
                else:
                    self._signals.row_update.emit(slot_name, {"status": "⚠ Lỗi ra bãi"})
                self._signals.row_update.emit(slot_name, {"spot_refresh": True})
                return ok
            finally:
                slot_lk.release()

        def _on_spot_cycle_tick(self) -> None:
            if self._closing or not hasattr(self, "chk_spot_cycle"):
                return
            now = time.time()
            self._refresh_all_spot_cells(now_ts=now)
            if self._busy_launching:
                return
            cfg_now = self.current_cfg()
            if not cfg_now.get("auto_spot_enabled"):
                return
            due_reopen_slots: list[str] = []
            for slot_name, next_at in list(self._slot_next_cycle_at.items()):
                if now < next_at or slot_name in self._slot_cycle_busy or self._is_slot_paused(slot_name):
                    continue
                if slot_name not in self._rows:
                    self._slot_next_cycle_at.pop(slot_name, None)
                    continue
                acc = self._resolve_account_for_slot(slot_name)
                sp_cfg = self._resolve_spot_cfg_for_account(acc, cfg_now, slot_name=slot_name)
                if not sp_cfg["spot_enabled"] or not sp_cfg["cycle_enabled"]:
                    continue
                cyc_min = sp_cfg["cycle_minutes"]
                meta = self._rows[slot_name]
                p_txt = meta["it_pid"].text()
                pid_alive = p_txt.isdigit() and is_pid_alive(int(p_txt))
                self._slot_next_cycle_at[slot_name] = now + cyc_min * 60.0
                if not pid_alive:
                    if acc is None:
                        continue
                    self._append_log(
                        f"[{slot_name}] ⏰ Đến chu kỳ {cyc_min} phút (game đã thoát) — tự mở lại → Login → Ra bãi → OffAttack.",
                        "INFO",
                    )
                    due_reopen_slots.append(slot_name)
                    continue
                pid = int(p_txt)
                self._slot_cycle_busy.add(slot_name)
                threading.Thread(
                    target=self._run_slot_cycle_check,
                    args=(slot_name, pid, acc, cfg_now),
                    daemon=True,
                ).start()
            if due_reopen_slots:
                self._launch_slots(due_reopen_slots, force_autologin=True, force_autospot=True)

            # Continuous 5s PK / Wrong-Map Watchdog for live in-game slots
            if cfg_now.get("auto_spot_enabled") and (now - self._last_pk_guard_ts >= 5.0):
                self._last_pk_guard_ts = now
                for slot_name, meta in list(self._rows.items()):
                    if slot_name in self._slot_cycle_busy or slot_name in self._slot_pk_guard_busy or self._is_slot_paused(slot_name):
                        continue
                    if self._get_slot_lock(slot_name).locked():
                        continue
                    st_txt = meta["it_status"].text()
                    if "OffAttack" in st_txt or "Login" in st_txt or "Đang mở" in st_txt:
                        continue
                    p_txt = meta["it_pid"].text()
                    if not p_txt.isdigit() or not is_pid_alive(int(p_txt)):
                        continue
                    acc = self._resolve_account_for_slot(slot_name)
                    sp_pk = self._resolve_spot_cfg_for_account(acc, cfg_now, slot_name=slot_name)
                    if not sp_pk["spot_enabled"]:
                        continue
                    self._slot_pk_guard_busy.add(slot_name)
                    threading.Thread(
                        target=self._check_slot_pk_or_wrong_map,
                        args=(slot_name, int(p_txt), acc, cfg_now),
                        daemon=True,
                    ).start()

        def _check_slot_pk_or_wrong_map(self, slot_name: str, pid: int, acc: dict | None, cfg: dict) -> None:
            try:
                sp_cfg = self._resolve_spot_cfg_for_account(acc, cfg, slot_name=slot_name)
                m_name = sp_cfg["map"]
                tx = sp_cfg["x"]
                ty = sp_cfg["y"]
                import meg_direct_engine as mde
                from meg_auto_worker import MapResolver
                eng = mde.MegDirectEngine.get_engine(int(pid))
                if not eng.is_ready:
                    return
                sc = eng.get_scene_state() or {}
                if sc.get("type") != 4:
                    return
                info = eng.get_player_info(allow_blocking=False)
                if not info:
                    return
                cur_map = info.get("mapId", -1)
                cx = info.get("x", 0)
                cy = info.get("y", 0)
                hp = info.get("hp", 1)
                max_hp = info.get("maxHp", 1)
                target_map_id = MapResolver.get_instance().expected_map_id(m_name)
                wrong_map = (target_map_id is not None and cur_map >= 0 and cur_map != target_map_id)
                is_dead = (hp == 0 and max_hp > 0)
                dist = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5
                if wrong_map or is_dead or dist > 6.0:
                    if sp_cfg.get("auto_pk_report") and hasattr(eng, "get_pk_report_status"):
                        try:
                            pk_st = eng.get_pk_report_status() or {}
                            killer = str(pk_st.get("killerName", "") or "").strip()
                            if killer:
                                self._signals.row_update.emit(slot_name, {"status": "🚨 Report PK..."})
                                self._signals.log_msg.emit(
                                    f"[{slot_name}] 🚨 Phát hiện bị '{killer}' PK — chạy Auto Report trước khi quay lại '{m_name}' ({tx},{ty})!",
                                    "WARN",
                                )
                                from meg_pk_reporter import execute_pk_report
                                execute_pk_report(
                                    eng,
                                    cfg={
                                        "enabled": True,
                                        "town": str(sp_cfg.get("pk_report_town", "auto") or "auto"),
                                        "only_when_killer_known": True,
                                        "fallback_towns": True,
                                    },
                                    killer_name=killer,
                                    log_cb=lambda m, lv="INFO", s=slot_name: self._signals.log_msg.emit(
                                        f"[{s}] 🚨 {m}", lv if lv in ("INFO", "WARN", "ERROR", "OK") else "INFO"
                                    ),
                                )
                        except Exception as exc_pk:
                            self._signals.log_msg.emit(f"[{slot_name}] Lỗi Auto Report PK: {exc_pk}", "WARN")
                    else:
                        self._signals.log_msg.emit(
                            f"[{slot_name}] ⚔️ Phát hiện bị kill hoặc lệch khỏi bãi (Map {cur_map}, {cx},{cy}) — tự động quay về '{m_name}' ({tx},{ty})!",
                            "WARN",
                        )
                    self._run_spot_dispatch_for_pid(slot_name, int(pid), acc=acc, cfg=cfg)
                elif sp_cfg["auto_helper"] and not eng.is_helper_active():
                    try:
                        eng.start_helper(tx, ty, force_restart=False)
                    except TypeError:
                        eng.start_helper(tx, ty)
            except Exception:
                pass
            finally:
                self._slot_pk_guard_busy.discard(slot_name)

        def _run_slot_cycle_check(self, slot_name: str, pid: int, acc: dict | None, cfg: dict) -> None:
            try:
                sp_cfg = self._resolve_spot_cfg_for_account(acc, cfg, slot_name=slot_name)
                cyc_min = sp_cfg["cycle_minutes"]
                self._signals.log_msg.emit(
                    f"[{slot_name}] ⏰ Đến chu kỳ {cyc_min} phút — kiểm tra Login / Bãi / OffAttack (PID={pid})...",
                    "INFO",
                )
                in_world = False
                try:
                    import meg_direct_engine as mde
                    eng = mde.MegDirectEngine.get_engine(int(pid))
                    if not eng.is_ready:
                        eng.attach()
                    if eng.is_ready:
                        sc = eng.get_scene_state() or {}
                        in_world = (sc.get("type") == 4)
                except Exception:
                    in_world = False

                if not in_world:
                    if acc is not None:
                        self._run_autologin_for_pid(slot_name, int(pid), acc, force_autospot=True, cfg=cfg)
                    else:
                        self._signals.log_msg.emit(
                            f"[{slot_name}] Slot đăng nhập ngoài chưa ở trong game (PID={pid}), bỏ qua Auto Login.",
                            "INFO",
                        )
                else:
                    self._run_spot_dispatch_for_pid(slot_name, int(pid), acc=acc, cfg=cfg)
            finally:
                self._slot_cycle_busy.discard(slot_name)

        def _on_dispatch_spot_selected(self) -> None:
            if not self._account_mgr:
                QMessageBox.warning(self, "Không khả dụng", "Thiếu module AccountManager / Frida.")
                return
            sel = self._get_target_slots(selected_only=True)
            targets = sel if sel else self.get_table_slots()
            running: list[tuple[str, int, dict | None]] = []
            for s in targets:
                meta = self._rows.get(s)
                if not meta:
                    continue
                pid_txt = meta["it_pid"].text()
                if pid_txt.isdigit():
                    running.append((s, int(pid_txt), self._resolve_account_for_slot(s)))
            if not running:
                QMessageBox.information(self, "Thông báo", "Không có Slot nào đang chạy để đưa ra bãi.")
                return
            cfg_now = self.current_cfg()
            save_config(cfg_now)

            def _worker() -> None:
                for slot_name, pid, acc in running:
                    self._run_spot_dispatch_for_pid(slot_name, pid, acc=acc, cfg=cfg_now, manual_override=True)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_slot_login_btn(self, slot_name: str) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            acc = self._resolve_account_for_slot(slot_name)
            if acc is None:
                QMessageBox.information(
                    self,
                    "Chưa chọn tài khoản",
                    f"{slot_name} chưa được gán tài khoản Auto Login.\n"
                    "Hãy chọn tài khoản ở cột 'Tài khoản Auto Login' hoặc mở tab '🔑 Tài khoản Auto Login'.",
                )
                return
            pid_txt = meta["it_pid"].text()
            if pid_txt.isdigit():
                pid = int(pid_txt)
                if not self._account_mgr:
                    QMessageBox.warning(self, "Không khả dụng", "Thiếu module Auto Login (meg_account_manager / frida).")
                    return
                mam = _load_account_manager_module()
                if mam is not None:
                    try:
                        with _AUTOLOGIN_REG_LOCK:
                            mam.configure_megamu_registry_for_server(
                                server=int(acc.get("server", 3) or 3),
                                username=str(acc.get("username", "")),
                                character=str(acc.get("character", "")),
                            )
                    except Exception:
                        pass
                cfg_login = self.current_cfg()
                threading.Thread(
                    target=self._run_autologin_for_pid,
                    args=(slot_name, pid, acc, False, cfg_login),
                    daemon=True,
                ).start()
            else:
                self._launch_slots([slot_name], force_autologin=True)

        def _is_slot_running(self, slot_name: str) -> bool:
            meta = self._rows.get(slot_name)
            if not meta:
                return False
            p_txt = meta["it_pid"].text()
            if p_txt.isdigit():
                if is_pid_alive(int(p_txt)):
                    return True
                self._apply_row_patch(slot_name, {"status": "● Đã thoát", "pid": "-", "hwid": "-", "hwid_tooltip": ""})
                return False
            return "đang mở" in meta["it_status"].text().lower()

        def _launch_slots(self, targets: list[str], force_autologin: bool = False, force_autospot: bool = False) -> None:
            if self._busy_launching:
                return
            if not targets:
                QMessageBox.warning(self, "Chưa chọn Slot", "Vui lòng chọn ít nhất 1 Slot trong bảng (bôi đen dòng hoặc nhấn 'Mở hết').")
                return
            already_running = [s for s in targets if self._is_slot_running(s)]
            targets = [s for s in targets if s not in already_running]
            if already_running:
                self._append_log(
                    f"Bỏ qua {len(already_running)} Slot đang mở (chỉ mở lại khi ở trạng thái đóng): {', '.join(already_running)}",
                    "INFO",
                )
            if not targets:
                return
            try:
                c = self.current_cfg()
                save_config(c)
                launcher = HWIDLauncher(c["tool_path"])
                if not c["exe_path"]:
                    QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng chọn file Target (Game EXE) trong mục Cài đặt.")
                    self.switch_tab(2)
                    return
                if not c["dll_path"]:
                    QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng chọn file HWID DLL (ví dụ HWIDTool_x64.dll) trong mục Cài đặt.")
                    self.switch_tab(2)
                    return
                dll_name = Path(c["dll_path"]).name.lower()
                if "hwidtool" not in dll_name:
                    ans = QMessageBox.question(
                        self,
                        "Cảnh báo file DLL",
                        f"Bạn đang chọn '{Path(c['dll_path']).name}'.\n"
                        "Để tạo HWID riêng cho từng Slot, DLL thường phải là HWIDTool_x64.dll (hoặc HWIDTool_x86.dll).\n\n"
                        "Bạn có muốn tiếp tục không?",
                    )
                    if ans != QMessageBox.Yes:
                        return
            except Exception as exc:
                QMessageBox.critical(self, "Lỗi cấu hình", str(exc))
                return

            use_autologin = bool(force_autologin or c.get("auto_login_enabled", True))
            slot_acc_map: dict[str, dict | None] = {
                s: (self._resolve_account_for_slot(s) if use_autologin else None) for s in targets
            }
            if any(v is not None for v in slot_acc_map.values()):
                ready, ready_msg = _autologin_engine_status()
                if not ready:
                    self._append_log(f"Auto Login chưa sẵn sàng ({ready_msg}) — chỉ mở cửa sổ HWID.", "WARN")

            mam = _load_account_manager_module() if use_autologin else None

            self._busy_launching = True
            self.btn_open_sel.setEnabled(False)
            self.btn_open_all.setEnabled(False)
            self._append_log(f"Bắt đầu mở {len(targets)} Slot: {', '.join(targets)}", "INFO")

            def _worker() -> None:
                try:
                    for idx, seed in enumerate(targets):
                        acc = slot_acc_map.get(seed)
                        self._signals.row_update.emit(seed, {"status": "⏳ Đang mở..."})
                        if acc is not None and mam is not None:
                            try:
                                srv = int(acc.get("server", 3) or 3)
                                with _AUTOLOGIN_REG_LOCK:
                                    reg_ok = mam.configure_megamu_registry_for_server(
                                        server=srv,
                                        username=str(acc.get("username", "") or ""),
                                        character=str(acc.get("character", "") or ""),
                                    )
                                if not reg_ok:
                                    self._signals.log_msg.emit(
                                        f"[{seed}] Không ghi được MEGAMU Registry cho Sv{srv} — tiếp tục mở game.",
                                        "WARN",
                                    )
                            except Exception as exc_reg:
                                self._signals.log_msg.emit(f"[{seed}] Lỗi cấu hình Registry: {exc_reg}", "WARN")

                        res = launcher.launch(
                            exe_path=c["exe_path"],
                            dll_path=c["dll_path"],
                            slot_seed=seed,
                            wait_ms=c["wait_ms"],
                            target_proc_name=c["target_proc_name"] or None,
                            bypass_mutex=c["bypass_mutex"],
                        )
                        out = (res.stdout + res.stderr).strip() or f"[INFO] Exit code: {res.returncode}"
                        patch: dict = {"mutex": "Bật" if c["bypass_mutex"] else "Tắt"}
                        will_autologin = bool(res.success and res.pid and acc is not None and self._account_mgr is not None)
                        if res.success:
                            patch["status"] = "🔑 Đang Login..." if will_autologin else "● Đang chạy"
                            patch["pid"] = str(res.pid) if res.pid else "-"
                            if res.pid:
                                info = inspect_process_hwid(res.pid, c["dll_path"])
                                if info["dll_loaded"] and info["seed"]:
                                    patch["hwid"] = f"OK ({info['seed']} | {info['dll_name']})"
                                elif info["dll_loaded"]:
                                    patch["hwid"] = f"Có DLL ({info['dll_name']})"
                                else:
                                    patch["hwid"] = "Chưa thấy DLL"
                            self._signals.log_msg.emit(out, "OK")
                        else:
                            patch["status"] = "✕ Lỗi"
                            patch["hwid"] = "Lỗi"
                            self._signals.log_msg.emit(out, "ERROR")
                        self._signals.row_update.emit(seed, patch)

                        if will_autologin and res.pid and acc is not None:
                            threading.Thread(
                                target=self._run_autologin_for_pid,
                                args=(seed, int(res.pid), acc, force_autospot, c),
                                daemon=True,
                            ).start()
                        elif res.success and res.pid and acc is None and self._account_mgr is not None:
                            sp_manual = self._resolve_spot_cfg_for_account(None, c, slot_name=seed)
                            if force_autospot or sp_manual["spot_enabled"]:
                                threading.Thread(
                                    target=self._wait_manual_login_and_dispatch,
                                    args=(seed, int(res.pid), c),
                                    daemon=True,
                                ).start()

                        if idx + 1 < len(targets):
                            time.sleep(1.0 if will_autologin else 0.5)
                except Exception as exc:
                    self._signals.log_msg.emit(f"Lỗi khi mở Slot: {exc}", "ERROR")
                finally:
                    self._signals.launch_finished.emit()

            threading.Thread(target=_worker, daemon=True).start()

        def _wait_manual_login_and_dispatch(self, slot_name: str, pid: int, cfg: dict) -> None:
            """Chờ người dùng đăng nhập ngoài xong (scene == 4) rồi tự động ra bãi & OffAttack nếu Slot đó có setup."""
            try:
                import meg_direct_engine as mde
                self._signals.log_msg.emit(
                    f"[{slot_name}] Đang chờ bạn đăng nhập ngoài vào game (PID={pid}) để tự ra bãi...",
                    "INFO",
                )
                deadline = time.time() + 600.0
                entered = False
                while time.time() < deadline and not self._closing and is_pid_alive(int(pid)):
                    try:
                        eng = mde.MegDirectEngine.get_engine(int(pid))
                        if not eng.is_ready:
                            eng.attach()
                        if eng.is_ready:
                            sc = eng.get_scene_state() or {}
                            if sc.get("type") == 4:
                                entered = True
                                break
                    except Exception:
                        pass
                    time.sleep(1.5)
                if entered and is_pid_alive(int(pid)):
                    live_cfg = dict(self._cfg)
                    sp_live = self._resolve_spot_cfg_for_account(None, live_cfg, slot_name=slot_name)
                    if (not self._is_slot_paused(slot_name)) and sp_live["spot_enabled"]:
                        self._run_spot_dispatch_for_pid(slot_name, int(pid), acc=None, cfg=live_cfg)
                    else:
                        self._signals.log_msg.emit(
                            f"[{slot_name}] Đã vào game (PID={pid}); giữ nguyên không ra bãi do Auto đang tắt hoặc tạm dừng.",
                            "INFO",
                        )
            except Exception:
                pass

        def _on_launch_finished(self) -> None:
            self._busy_launching = False
            self.btn_open_sel.setEnabled(True)
            self.btn_open_all.setEnabled(True)
            self._refresh_status_chips()

        def _on_close_slots(self, targets: list[str], confirm_all: bool = False) -> None:
            running = [
                (s, int(self._rows[s]["it_pid"].text()))
                for s in targets
                if s in self._rows and self._rows[s]["it_pid"].text().isdigit()
            ]
            if not running:
                QMessageBox.information(self, "Thông báo", "Không có cửa sổ game nào đang chạy trong vùng đã chọn.")
                return
            if confirm_all:
                ans = QMessageBox.question(
                    self, "Xác nhận đóng", f"Bạn có chắc muốn đóng tất cả {len(running)} cửa sổ game đang chạy?"
                )
                if ans != QMessageBox.Yes:
                    return

            def _worker() -> None:
                for slot_name, pid in running:
                    ok = close_pid(pid)
                    if ok:
                        self._signals.row_update.emit(slot_name, {"status": "● Đã đóng", "pid": "-", "hwid": "-", "hwid_tooltip": ""})
                        self._signals.log_msg.emit(f"Đã đóng {slot_name} (PID={pid}).", "INFO")
                    else:
                        self._signals.log_msg.emit(
                            f"Không thể đóng {slot_name} (PID={pid}) — hãy thử chạy với quyền Admin.", "ERROR"
                        )

            threading.Thread(target=_worker, daemon=True).start()

        def _focus_slot(self, slot_name: str) -> None:
            meta = self._rows.get(slot_name)
            if not meta:
                return
            p_txt = meta["it_pid"].text()
            if not p_txt.isdigit():
                self._append_log(f"Slot {slot_name} hiện chưa có PID đang chạy.", "WARN")
                return
            hwnd_map = find_windows_for_pids([int(p_txt)])
            hwnd = hwnd_map.get(int(p_txt))
            if hwnd:
                focus_window(hwnd)
            else:
                self._append_log(f"Không tìm thấy cửa sổ hiển thị cho {slot_name} (PID={p_txt}).", "WARN")

        def _on_focus_selected(self) -> None:
            targets = self._get_highlighted_slots()
            if targets:
                self._focus_slot(targets[0])

        def _on_table_double_click(self, row: int, col: int) -> None:
            it = self.table.item(row, self.COL_SLOT)
            if not it:
                return
            slot_name = it.text()
            if col == self.COL_SPOT:
                self._on_quick_setup_slot_spot(slot_name)
                return
            meta = self._rows.get(slot_name)
            if meta and meta["it_pid"].text().isdigit():
                self._focus_slot(slot_name)
            else:
                self._check_hwid_for_slots([slot_name])

        def _on_table_context_menu(self, pos) -> None:
            idx = self.table.indexAt(pos)
            if not idx.isValid():
                return
            it = self.table.item(idx.row(), self.COL_SLOT)
            if not it:
                return
            slot_name = it.text()
            meta = self._rows.get(slot_name)
            is_running = bool(meta and meta["it_pid"].text().isdigit())

            menu = QMenu(self)
            act_login = None
            if is_running:
                act_toggle = menu.addAction(f"⏹ Đóng {slot_name}")
                act_login = menu.addAction("🔑 Auto Login lại (PID này)")
                act_focus = menu.addAction("🎯 Focus cửa sổ")
            else:
                act_toggle = menu.addAction(f"▶ Mở {slot_name}")
                act_login = menu.addAction(f"🔑 Mở & Auto Login {slot_name}")
                act_focus = None
            act_hwid = menu.addAction("🔍 Kiểm tra HWID Slot này")
            act_spot_cfg = menu.addAction("🗺 Setup Bãi & Thời gian riêng...")
            menu.addSeparator()
            act_manage_acc = menu.addAction("👤 Mở tab Tài khoản Auto Login")
            act_rename = menu.addAction("✏ Đổi tên Seed Slot")
            act_del = menu.addAction("🗑 Xóa Slot")

            chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
            if chosen is None:
                return
            if chosen == act_toggle:
                self._on_row_toggle(slot_name)
            elif act_login is not None and chosen == act_login:
                self._on_slot_login_btn(slot_name)
            elif act_focus is not None and chosen == act_focus:
                self._focus_slot(slot_name)
            elif chosen == act_hwid:
                self._check_hwid_for_slots([slot_name])
            elif chosen == act_spot_cfg:
                self._on_quick_setup_slot_spot(slot_name)
            elif chosen == act_manage_acc:
                self.switch_tab(1)
            elif chosen == act_rename:
                self._rename_slot(slot_name)
            elif chosen == act_del:
                self._remove_single_slot(slot_name)

        def _on_inject_external_pid(self) -> None:
            dlg = _InjectPidDialog(self.ed_dll.text().strip(), "Slot_01", self.chk_bypass.isChecked(), parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            pid = int(dlg.sp_pid.value())
            seed = dlg.ed_seed.text().strip() or "Slot_01"
            dll_path = dlg.ed_dll.text().strip()
            bypass = dlg.chk_bypass.isChecked()
            try:
                launcher = HWIDLauncher(self.ed_tool.text().strip())
                res = launcher.inject_pid(pid=pid, dll_path=dll_path, slot_seed=seed, bypass_mutex=bypass)
                out = (res.stdout + res.stderr).strip() or f"Exit code: {res.returncode}"
                self._append_log(out, "OK" if res.success else "ERROR")
                if not res.success:
                    QMessageBox.warning(self, "Nạp DLL thất bại", out)
            except Exception as exc:
                QMessageBox.critical(self, "Lỗi nạp PID", str(exc))

        # ------------------------------------------------------------------
        # WINDOW ARRANGEMENT
        # ------------------------------------------------------------------
        def _refresh_monitors(self) -> None:
            cur = self.cb_monitor.currentText()
            self._monitors = get_monitors()
            self.cb_monitor.clear()
            for label, _area in self._monitors:
                self.cb_monitor.addItem(label)
            idx = self.cb_monitor.findText(cur)
            if idx >= 0:
                self.cb_monitor.setCurrentIndex(idx)
            self._append_log(f"Đã làm mới danh sách màn hình ({len(self._monitors)} màn hình).", "INFO")

        def _selected_work_area(self) -> tuple[int, int, int, int]:
            self._monitors = get_monitors()
            cur_label = self.cb_monitor.currentText()
            for m_label, area in self._monitors:
                if m_label == cur_label:
                    return area
            return self._monitors[0][1]

        def _get_running_hwnds(self, selected_only: bool = False) -> list[int]:
            self._auto_poll_pids()
            slots = self._get_target_slots(selected_only=selected_only)
            pids = [
                int(self._rows[s]["it_pid"].text())
                for s in slots
                if s in self._rows and self._rows[s]["it_pid"].text().isdigit()
            ]
            if not pids:
                return []
            hwnd_map = find_windows_for_pids(pids)
            return [hwnd_map[p] for p in pids if p in hwnd_map]

        def _on_preset_grid(self, cols: int, rows: int) -> None:
            self.sp_cols.setValue(cols)
            self.sp_rows.setValue(rows)
            self._on_arrange("grid", (cols, rows))

        def _on_preset_fixed(self, w: int, h: int) -> None:
            self.sp_win_w.setValue(w)
            self.sp_win_h.setValue(h)
            self._on_arrange("fixed")

        def _on_arrange(self, mode: str, grid_shape: tuple[int, int] | None = None) -> None:
            sel_only = bool(self.chk_arrange_selected.isChecked())
            hwnds = self._get_running_hwnds(selected_only=sel_only)
            if not hwnds:
                QMessageBox.information(self, "Thông báo", "Chưa có cửa sổ game nào đang chạy phù hợp.")
                return
            area = self._selected_work_area()
            fixed = None
            if mode == "fixed":
                fixed = (int(self.sp_win_w.value()), int(self.sp_win_h.value()))
            elif mode == "custom_grid":
                grid_shape = (int(self.sp_cols.value()), int(self.sp_rows.value()))
                mode = "grid"
            cnt = arrange_windows(hwnds, area, mode=mode, fixed_size=fixed, grid_shape=grid_shape)
            label = f"{grid_shape[0]}x{grid_shape[1]}" if grid_shape else mode
            self._append_log(f"Đã sắp xếp {cnt} cửa sổ theo chế độ '{label}'.", "OK")

        def _on_win_state(self, minimize: bool) -> None:
            sel_only = bool(self.chk_arrange_selected.isChecked())
            hwnds = self._get_running_hwnds(selected_only=sel_only)
            if not hwnds:
                QMessageBox.information(self, "Thông báo", "Chưa có cửa sổ game nào đang chạy phù hợp.")
                return
            cnt = set_windows_state(hwnds, minimize=minimize)
            self._append_log(f"Đã {'thu gọn' if minimize else 'hiện lại'} {cnt} cửa sổ.", "INFO")

        def _on_admin(self) -> None:
            if HWIDLauncher.relaunch_as_admin():
                self.close()
            else:
                QMessageBox.critical(self, "Lỗi", "Không thể mở lại với quyền Administrator.")

    app = existing_app or QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(_build_dark_palette())
    app.setStyleSheet(HWID_DARK_QSS)
    win = HWIDLauncherWindow(
        initial_cfg=initial_cfg,
        initial_monitors=initial_monitors,
        initial_account_mgr=initial_account_mgr,
    )
    return app, win


def _install_sigint_quit_handler(app, win) -> object | None:
    """Cho phép Ctrl+C thoát app Qt6 êm ái thay vì kẹt KeyboardInterrupt trong QTimer."""
    if threading.current_thread() is not threading.main_thread():
        return None
    from PySide6.QtCore import QTimer

    sig_state = {"stop": False}

    def _on_sigint(_signum, _frame):
        sig_state["stop"] = True

    try:
        prev = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _on_sigint)
        # Timer nhẹ 200ms giúp vòng lặp Qt C++ nhường Python kiểm tra Ctrl+C tức thì và thoát sạch
        sig_timer = QTimer(win)
        sig_timer.setInterval(200)

        def _poll_sigint():
            if sig_state["stop"]:
                sig_timer.stop()
                win.close()
                app.quit()

        sig_timer.timeout.connect(_poll_sigint)
        sig_timer.start()
        return prev
    except Exception:
        return None


def run_gui() -> int:
    enable_dpi_awareness()
    app, win = _build_hwid_window_and_app()
    prev_sig = _install_sigint_quit_handler(app, win)
    win.show()
    try:
        return int(app.exec())
    except KeyboardInterrupt:
        win.close()
        return 0
    finally:
        if prev_sig is not None:
            try:
                signal.signal(signal.SIGINT, prev_sig)
            except Exception:
                pass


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
