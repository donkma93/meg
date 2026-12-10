#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build script đóng gói bản cài đặt Windows cho MEGAMU Auto Train Dashboard (meg_gui_qt.py)
- Chạy Cổng Kiểm Duyệt Rò Rỉ Offset (Zero-Offset Leak Gate) + đồng bộ _embedded_bridge.py
- Đóng gói PyInstaller Onefile qua build_meg_optimized.spec
- Đóng gói Inno Setup 6 qua installer.iss -> dist_installer/MEGAMU_AutoTrain_Setup_v<VER>.exe
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent


def read_app_version() -> str:
    src = (BASE_DIR / "meg_gui_qt.py").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'APP_VERSION\s*=\s*["\']v?([^"\']+)["\']', src)
    return m.group(1).strip() if m else "1.7.0"


def find_iscc() -> Path:
    candidates = [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    w = shutil.which("iscc")
    if w:
        candidates.insert(0, Path(w))
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("Không tìm thấy Inno Setup 6 (ISCC.exe).")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def clean_dir(path: Path) -> None:
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except PermissionError:
        for p in sorted(path.rglob("*"), reverse=True):
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
                elif p.is_dir():
                    p.rmdir()
            except OSError:
                pass


def main() -> int:
    import build_secure_release

    version = read_app_version()
    print(f"[BUILD] MEGAMU Auto Train Dashboard (meg_gui_qt) v{version}", flush=True)

    # 1. Sync embedded bridge + Zero-Offset Leak Gate
    dll_path = BASE_DIR / "meg_license_bridge.dll"
    if not dll_path.exists():
        if not build_secure_release.build_native_dll():
            raise RuntimeError("Không thể biên dịch meg_license_bridge.dll")
    else:
        if not build_secure_release.regenerate_embedded_bridge(dll_path):
            raise RuntimeError("Lỗi đồng bộ _embedded_bridge.py")

    if not build_secure_release.audit_zero_offset_leaks():
        raise RuntimeError("Cổng kiểm duyệt Zero-Offset Leak Gate không đạt!")

    # 2. Build standalone EXE via PyInstaller
    spec_path = BASE_DIR / "build_meg_optimized.spec"
    dist_dir = BASE_DIR / "dist_meg_qt"
    work_dir = BASE_DIR / "build_meg_qt"
    clean_dir(dist_dir)
    clean_dir(work_dir)

    cmd_pyi = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        str(spec_path),
    ]
    print("[PYINSTALLER]", " ".join(cmd_pyi), flush=True)
    subprocess.run(cmd_pyi, cwd=str(BASE_DIR), check=True)

    exe_path = dist_dir / "MEGAMU Auto Train Dashboard.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"Build thất bại, không thấy {exe_path}")
    print(f"[PYINSTALLER] OK: {exe_path} ({exe_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)

    # 3. Prepare clean staging directory (strictly no personal configs or offsets)
    staging_dir = BASE_DIR / "installer_staging"
    clean_dir(staging_dir)
    (staging_dir / "config").mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_path, staging_dir / "MEGAMU Auto Train Dashboard.exe")
    shutil.copy2(dll_path, staging_dir / "meg_license_bridge.dll")
    shutil.copy2(BASE_DIR / "megamu_dashboard_icon.ico", staging_dir / "megamu_dashboard_icon.ico")
    shutil.copy2(BASE_DIR / "megamu_dashboard_logo.png", staging_dir / "megamu_dashboard_logo.png")
    shutil.copy2(BASE_DIR / "map_commands.json", staging_dir / "map_commands.json")

    for cfg_name in ("maps.ini", "map_commands.json", "world_gates_cache.json", "license_settings.json"):
        src_cfg = BASE_DIR / "config" / cfg_name
        if src_cfg.exists():
            shutil.copy2(src_cfg, staging_dir / "config" / cfg_name)

    # 4. Compile Inno Setup 6 installer
    iscc = find_iscc()
    out_dir = BASE_DIR / "dist_installer"
    out_dir.mkdir(parents=True, exist_ok=True)
    iss_path = BASE_DIR / "installer.iss"
    out_base = f"MEGAMU_AutoTrain_Setup_v{version}"

    cmd_iscc = [
        str(iscc),
        f"/DMyAppVersion={version}",
        f"/DSourceDir={staging_dir}",
        f"/DOutputDir={out_dir}",
        f"/DOutputFileName={out_base}",
        str(iss_path),
    ]
    print("[INNO]", " ".join(cmd_iscc), flush=True)
    subprocess.run(cmd_iscc, cwd=str(BASE_DIR), check=True)

    setup_exe = out_dir / f"{out_base}.exe"
    if not setup_exe.exists():
        raise FileNotFoundError(f"Inno Setup không tạo ra {setup_exe}")

    size_mb = setup_exe.stat().st_size / (1024 * 1024)
    digest = sha256_file(setup_exe)
    print(f"[SUCCESS] Installer ready: {setup_exe} ({size_mb:.2f} MB)", flush=True)
    print(f"[SHA256]  {digest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
