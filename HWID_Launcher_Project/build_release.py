#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build script hoàn chỉnh cho HWID_Launcher_Project:
1) Biên dịch tĩnh src/hihi.cpp -> bin/HWIDTool.exe (g++ -static)
2) Đóng gói GUI Python hwid_launcher.py -> HWID_Launcher.exe (PyInstaller, uac_admin=True)
3) Tạo bản Portable (thư mục + file .zip) và bộ cài Windows Setup .exe (Inno Setup 6)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APP_VERSION = "1.7.2"
PROJ_DIR = Path(__file__).resolve().parent
BIN_DIR = PROJ_DIR / "bin"
BUILD_WORK_DIR = PROJ_DIR / "build_pyi"
DIST_PYI_DIR = PROJ_DIR / "dist_pyi"
RELEASE_ROOT = PROJ_DIR / "release"
PORTABLE_DIR = RELEASE_ROOT / f"HWID_Launcher_v{APP_VERSION}"
ZIP_PATH = RELEASE_ROOT / f"HWID_Launcher_v{APP_VERSION}_Portable.zip"


def find_gpp() -> str | None:
    found = shutil.which("g++")
    if found:
        return found
    for d in (
        r"C:\msys64\ucrt64\bin",
        r"C:\msys64\mingw64\bin",
        r"C:\msys64\clang64\bin",
        r"C:\mingw64\bin",
        r"C:\MinGW\bin",
    ):
        cand = Path(d) / "g++.exe"
        if cand.is_file():
            return str(cand)
    return None


def find_iscc() -> Path | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    for cand in (
        local_app / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ):
        if cand.is_file():
            return cand
    found = shutil.which("iscc")
    return Path(found) if found else None


def step_build_cpp() -> None:
    src = PROJ_DIR / "src" / "hihi.cpp"
    out_exe = BIN_DIR / "HWIDTool.exe"
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    gpp = find_gpp()
    if not gpp:
        if out_exe.is_file():
            print(f"[WARN] Không tìm thấy g++, dùng lại {out_exe} hiện có.")
            return
        raise RuntimeError("Không tìm thấy g++ để biên dịch src/hihi.cpp!")

    env = os.environ.copy()
    gpp_dir = str(Path(gpp).parent)
    env["PATH"] = gpp_dir + os.pathsep + env.get("PATH", "")

    cmd = [
        gpp,
        "-std=c++17",
        "-O2",
        "-Wall",
        "-Wextra",
        "-static",
        str(src),
        "-o",
        str(out_exe),
    ]
    print(f"[1/4] Biên dịch C++ Injector: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(PROJ_DIR), env=env, check=True)
    print(f"      -> OK: {out_exe} ({out_exe.stat().st_size / 1024:.1f} KB)")


def step_build_pyinstaller() -> Path:
    spec_path = PROJ_DIR / "hwid_launcher.spec"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--workpath",
        str(BUILD_WORK_DIR),
        "--distpath",
        str(DIST_PYI_DIR),
        str(spec_path),
    ]
    print(f"[2/4] Đóng gói HWID_Launcher.exe bằng PyInstaller...")
    subprocess.run(cmd, cwd=str(PROJ_DIR), check=True)
    exe_path = DIST_PYI_DIR / "HWID_Launcher.exe"
    if not exe_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file đầu ra PyInstaller: {exe_path}")
    print(f"      -> OK: {exe_path} ({exe_path.stat().st_size / (1024 * 1024):.2f} MB)")
    return exe_path


def step_stage_portable(exe_path: Path) -> None:
    print(f"[3/4] Tạo bản Portable tại {PORTABLE_DIR}...")
    if PORTABLE_DIR.exists():
        shutil.rmtree(PORTABLE_DIR)
    (PORTABLE_DIR / "bin").mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_path, PORTABLE_DIR / "HWID_Launcher.exe")
    for fname in ("HWIDTool.exe", "HWIDTool_x64.dll", "HWIDTool_x86.dll"):
        src_f = BIN_DIR / fname
        if not src_f.is_file():
            raise FileNotFoundError(f"Thiếu file bắt buộc: {src_f}")
        shutil.copy2(src_f, PORTABLE_DIR / "bin" / fname)

    readme = PROJ_DIR / "README.md"
    if readme.is_file():
        shutil.copy2(readme, PORTABLE_DIR / "README.md")

    # Clean portable default config (tự dò bin\HWIDTool.exe & bin\HWIDTool_x64.dll khi mở trên bất kỳ máy nào)
    default_cfg = {
        "tool_path": "",
        "exe_path": "",
        "dll_path": "",
        "wait_ms": 200,
        "target_proc_name": "",
        "bypass_mutex": True,
        "slots": ["Slot_01", "Slot_02", "Slot_03", "Slot_04", "Slot_05"],
    }
    (PORTABLE_DIR / "hwid_config.json").write_text(
        json.dumps(default_cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for f in sorted(PORTABLE_DIR.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(PORTABLE_DIR.parent))
    print(f"      -> OK Portable ZIP: {ZIP_PATH} ({ZIP_PATH.stat().st_size / (1024 * 1024):.2f} MB)")


def step_build_installer() -> Path | None:
    iscc = find_iscc()
    if not iscc:
        print("[WARN] Không tìm thấy Inno Setup 6 (ISCC.exe), bỏ qua bước tạo bộ cài Setup.")
        return None
    iss_path = PROJ_DIR / "installer_hwid.iss"
    out_base = f"HWID_Launcher_Setup_v{APP_VERSION}"
    cmd = [
        str(iscc),
        f"/DMyAppVersion={APP_VERSION}",
        f"/DSourceDir={PORTABLE_DIR}",
        f"/DOutputDir={RELEASE_ROOT}",
        f"/DOutputFileName={out_base}",
        str(iss_path),
    ]
    print(f"[4/4] Tạo bộ cài Windows Setup bằng Inno Setup 6...")
    subprocess.run(cmd, cwd=str(PROJ_DIR), check=True)
    setup_exe = RELEASE_ROOT / f"{out_base}.exe"
    print(f"      -> OK Setup EXE: {setup_exe} ({setup_exe.stat().st_size / (1024 * 1024):.2f} MB)")
    return setup_exe


def main() -> int:
    step_build_cpp()
    exe_path = step_build_pyinstaller()
    step_stage_portable(exe_path)
    step_build_installer()
    print("\n[DONE] Hoàn tất tạo bản build HWID_Launcher_Project!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
