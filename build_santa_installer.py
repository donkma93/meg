#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build script đóng gói bản cài đặt Windows cho MEGAMU Santa Auto (PyInstaller + Inno Setup 6).
Kết quả: dist_installer/MEGAMU_Santa_Auto_Setup_v1.0.exe
"""

from __future__ import annotations

import hashlib
import json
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
    src = (BASE_DIR / "meg_santa_rea_gui.py").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'APP_VERSION\s*=\s*["\']v?([^"\']+)["\']', src)
    return m.group(1).strip() if m else "1.0"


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


def main() -> int:
    version = read_app_version()
    print(f"[BUILD] MEGAMU Santa Auto v{version}", flush=True)

    # 1. Build standalone EXE via PyInstaller
    spec_path = BASE_DIR / "meg_santa.spec"
    dist_dir = BASE_DIR / "dist_santa"
    work_dir = BASE_DIR / "build_santa"
    if dist_dir.exists():
        shutil.rmtree(dist_dir)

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

    exe_path = dist_dir / "MEGAMU_Santa_Auto.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"Build thất bại, không thấy {exe_path}")
    print(f"[PYINSTALLER] OK: {exe_path} ({exe_path.stat().st_size / (1024*1024):.2f} MB)", flush=True)

    # 2. Prepare clean staging directory
    staging_dir = BASE_DIR / "installer_staging_santa"
    if staging_dir.exists():
        try:
            shutil.rmtree(staging_dir)
        except PermissionError:
            # OneDrive có thể khóa thư mục con khi rmtree; xóa file bên trong tại chỗ
            for p in sorted(staging_dir.rglob("*"), reverse=True):
                try:
                    if p.is_file() or p.is_symlink():
                        p.unlink()
                    elif p.is_dir():
                        p.rmdir()
                except OSError:
                    pass
    (staging_dir / "config").mkdir(parents=True, exist_ok=True)

    shutil.copy2(exe_path, staging_dir / "MEGAMU_Santa_Auto.exe")
    shutil.copy2(BASE_DIR / "megamu_dashboard_icon.ico", staging_dir / "megamu_dashboard_icon.ico")
    shutil.copy2(BASE_DIR / "config" / "megamu_offsets.json", staging_dir / "config" / "megamu_offsets.json")

    # Clean default snowman_santa_config.json (no personal per-account overrides)
    default_cfg = {
        "auto_move_ev": True,
        "ev_cmd_index": 0,
        "auto_confirm_yes": True,
        "retry_ms": 1200,
        "enable_santa_dest": True,
        "hold_santa_dest": True,
        "auto_helper_in_santa": True,
        "santa_dest_x": 205,
        "santa_dest_y": 25,
        "santa_tolerance": 2,
        "per_account_dest": {},
        "auto_reset_cycle": True,
        "reset_level_mode": "auto_table",
        "reset_level": 400,
        "per_account_reset_level": {},
        "return_santa_level": 10,
        "lorencia_x": 70,
        "lorencia_y": 147,
        "lorencia_tolerance": 3,
        "auto_add_point": True,
        "min_add_points": 5,
        "stat_mode": "auto_class",
        "stat_ratio": {"str": 40, "agi": 40, "vit": 10, "ene": 10, "cmd": 0},
        "auto_pt_enabled": True,
        "auto_pt_scope": "santa_only",
        "auto_pt_leader": "",
        "auto_pt_only_own": True,
        "auto_pt_max_dist": 16,
        "party_groups": [],
        "eco_fps_enabled": True,
        "eco_fps_limit": 15,
        "eco_ram_trim_enabled": True,
        "eco_ram_trim_sec": 60,
    }
    (staging_dir / "config" / "snowman_santa_config.json").write_text(
        json.dumps(default_cfg, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 3. Compile Inno Setup 6 installer
    iscc = find_iscc()
    out_dir = BASE_DIR / "dist_installer"
    out_dir.mkdir(parents=True, exist_ok=True)
    iss_path = BASE_DIR / "installer_santa.iss"
    out_base = f"MEGAMU_Santa_Auto_Setup_v{version}"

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
