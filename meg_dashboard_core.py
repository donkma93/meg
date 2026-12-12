#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MEGAMU Auto Train Dashboard - v1.6.1
====================================
Giao diện hoàn chỉnh và thuật toán chuẩn 100% khớp MEGAMU Auto Train Dashboard gốc:
- Giao diện 3 tab: 10 Tài khoản | Cấu hình | Nhật ký
- Lưu & đọc toàn bộ cấu hình TRỰC TIẾP từ file JSON (Zero RAM-loss):
  + autotrain_profiles.json (Cấu hình các chặng min/max, map, x, y, delay của Config 1..10)
  + autotrain_megamu_config.json (Config mặc định đồng bộ Config 1)
  + slot_assignments.json (Lưu cấu hình gán từng dòng 01..10)
  + ui_settings.json (Ngôn ngữ VI/EN/PT-BR)
- Kết nối native không chiếm chuột, không click tọa độ (Zero-Mouse Direct Engine).
- Tự động quét tiến trình MEGAMU.exe, tự gán PID, gán Team 5, kết nối và bật/tắt Auto hàng loạt.
"""

import os
import sys
import json
import time
from datetime import datetime, timedelta
import math
import heapq
import ctypes
import threading
from typing import Optional, List, Dict, Tuple, Any, Callable
from pathlib import Path

# Đảm bảo nhận diện môi trường binary khi biên dịch bằng Nuitka hoặc PyInstaller
if "__compiled__" in globals():
    sys.frozen = True

# Đảm bảo UTF-8 và High-Resolution Timer (1.0ms) trên Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("megamu.auto.dashboard.v2")
    except Exception:
        pass

import psutil
import webbrowser

try:
    from test_entity_radar import MemoryScanner
except ImportError:
    MemoryScanner = None

# Core Engines
try:
    from meg_direct_engine import MegDirectEngine
except ImportError:
    MegDirectEngine = None

try:
    from meg_auto_worker import AutoTrainWorker, MapResolver
except ImportError:
    AutoTrainWorker = None
    MapResolver = None

try:
    import license_client
except ImportError:
    license_client = None

try:
    import updater
except ImportError:
    updater = None

try:
    from meg_account_manager import AccountManager, find_megamu_exe_path
except ImportError:
    AccountManager = None
    find_megamu_exe_path = None

try:
    from telegram_notifier import (
        TelegramConfig,
        MirrorTelegramNotifier,
        send_telegram_raw,
        test_telegram_connection,
    )
except ImportError:
    TelegramConfig = None
    MirrorTelegramNotifier = None
    send_telegram_raw = None
    test_telegram_connection = None


# ==============================================================================
# HẰNG SỐ & ĐƯỜNG DẪN TỆP
# ==============================================================================
APP_NAME = "MEGAMU Auto Train Dashboard"
APP_VERSION = "v1.7.0"
DEFAULT_SLOTS = 5
MAX_SLOTS = 50
ENABLE_AUTOLOGIN = False
CURRENT_LICENSE = "Dùng thử"

def app_dir() -> Path:
    # 1. Nếu chạy trực tiếp từ mã nguồn Python (.py), luôn dùng thư mục chứa script
    if not getattr(sys, "frozen", False) and "__compiled__" not in globals():
        return Path(__file__).resolve().parent
    # 1. Nuitka compiled binary: __compiled__.containing_dir trỏ chính xác vào thư mục chứa file .exe gốc
    try:
        compiled_info = globals().get("__compiled__") or getattr(sys.modules.get("__main__"), "__compiled__", None)
        if compiled_info and hasattr(compiled_info, "containing_dir") and compiled_info.containing_dir:
            c_dir = Path(compiled_info.containing_dir).resolve()
            if c_dir.is_dir():
                return c_dir
    except Exception:
        pass
    # 2. Nuitka onefile đặt đường dẫn thư mục chứa file .exe gốc tại NUITKA_ONEFILE_DIRECTORY
    onefile_dir = os.environ.get("NUITKA_ONEFILE_DIRECTORY")
    if onefile_dir and Path(onefile_dir).is_dir():
        return Path(onefile_dir).resolve()
    # 3. Hoặc lấy qua sys.argv[0] nếu không nằm trong thư mục Temp
    if sys.argv and sys.argv[0]:
        try:
            cand = Path(sys.argv[0]).resolve().parent
            if cand.is_dir() and "temp" not in str(cand).lower():
                return cand
        except Exception:
            pass
    # 4. Fallback
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        cand = Path(sys.executable).resolve().parent
        if "temp" not in str(cand).lower():
            return cand
    return Path(__file__).resolve().parent

def resource_path(name: str) -> Path:
    # 1. Thư mục thật của app (nơi đặt file .exe)
    p = BASE_DIR / name
    if p.exists():
        return p
    # 2. Thư mục giải nén tạm của Nuitka Onefile
    p = Path(sys.executable).resolve().parent / name
    if p.exists():
        return p
    # 3. Pyinstaller _MEIPASS
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / name
        if p.exists():
            return p
    return Path(__file__).resolve().parent / name

BASE_DIR = app_dir()
CONFIG_DIR = BASE_DIR / "config"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
AUTO_STOP_LOG_FILE = BASE_DIR / "auto_stop_events.log"

try:
    from meg_crash_tracer import (
        log_crash_trace,
        log_thread_exception,
        install_global_exception_hooks,
        register_ui_exception_callback,
        traced_thread_scope,
        traced_thread
    )
except ImportError:
    def log_crash_trace(*args, **kwargs): pass

def record_auto_stop_log(
    slot_idx: int,
    pid: Optional[int],
    char_name: str,
    trigger_type: str,
    reason: str,
    coords: str = "--,--",
    level: str = "---"
):
    """
    Ghi nhật ký chi tiết mỗi khi một tài khoản Auto dừng lại (Persistent Audit Trace Log).
    Phân loại rõ ràng:
    - MANUAL: Do con người (người dùng) chủ động bấm dừng / thao tác giao diện.
    - SYSTEM: Do hệ thống / game tự ngắt (crash, mất PID, mất bản quyền, lỗi chặng...).
    Đồng bộ vào auto_stop_events.log và auto_crash_trace.log để truy vết sự cố 24/7.
    """
    try:
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        tag = trigger_type.upper()
        line = (
            f"[{now_str}] [{tag:<6}] [Slot {slot_idx:02d}] "
            f"[PID: {pid if pid else 'N/A'}] [Nhân vật: {char_name or 'N/A'}] [Cấp: {level}] [Tọa độ: {coords}] "
            f"-> Lý do: {reason}\n"
        )
        with open(AUTO_STOP_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line)
        
        log_crash_trace(
            source="DASHBOARD_AUDIT",
            event=tag,
            details=f"Slot {slot_idx:02d} | Reason: {reason} | Coords: {coords} | Level: {level}",
            pid=pid,
            char_name=char_name,
            level="WARN" if tag == "SYSTEM" else "INFO"
        )
    except Exception:
        pass

def extract_bundled_resources():
    """Tự động trích xuất các tài nguyên nhúng (C++ DLL, config mẫu, icons) nếu chưa có bên ngoài."""
    bundle_candidates = [
        Path(sys.executable).resolve().parent,
        Path(__file__).resolve().parent,
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundle_candidates.insert(0, Path(meipass))

    base_bundle = None
    for cand in bundle_candidates:
        if cand and cand.is_dir() and (cand / "meg_license_bridge.dll").exists():
            base_bundle = cand
            break
    if not base_bundle:
        for cand in bundle_candidates:
            if cand and cand.is_dir():
                base_bundle = cand
                break
    if not base_bundle:
        return

    # 1. Trích xuất meg_license_bridge.dll ra thư mục chạy thật nếu chưa có
    target_dll = BASE_DIR / "meg_license_bridge.dll"
    if not target_dll.exists():
        try:
            import _embedded_bridge
            _embedded_bridge.extract_to(target_dll)
        except Exception:
            pass
    if base_bundle:
        source_dll = base_bundle / "meg_license_bridge.dll"
        if not target_dll.exists() and source_dll.exists():
            try:
                import shutil
                shutil.copy2(str(source_dll), str(target_dll))
            except Exception:
                pass

    # 2. Trích xuất icon, logo và map commands
    for asset in ["megamu_dashboard_icon.ico", "megamu_dashboard_logo.png", "map_commands.json"]:
        t_asset = BASE_DIR / asset
        s_asset = base_bundle / asset
        if not t_asset.exists() and s_asset.exists():
            try:
                import shutil
                shutil.copy2(str(s_asset), str(t_asset))
            except Exception:
                pass

    # 3. Trích xuất các config mẫu nếu chưa có
    for cfg in [
        "autotrain_profiles.json", "autotrain_megamu_config.json",
        "slot_assignments.json", "ui_settings.json",
        "moss_slots_config.json", "mirror_schedule_config.json",
        "event_slots_config.json",
        "maps.ini", "map_commands.json", "license_settings.json"
    ]:
        t_cfg = CONFIG_DIR / cfg
        s_cfg = base_bundle / "config" / cfg
        if not s_cfg.exists():
            s_cfg = base_bundle / cfg
        if not t_cfg.exists() and s_cfg.exists():
            try:
                import shutil
                shutil.copy2(str(s_cfg), str(t_cfg))
            except Exception:
                pass

try:
    extract_bundled_resources()
except Exception:
    pass

LOGO_FILE = resource_path("megamu_dashboard_logo.png")
ICON_FILE = resource_path("megamu_dashboard_icon.ico")

PROFILE_FILE = CONFIG_DIR / "autotrain_profiles.json"
DEFAULT_CONFIG_FILE = CONFIG_DIR / "autotrain_megamu_config.json"
SLOT_ASSIGNMENTS_FILE = CONFIG_DIR / "slot_assignments.json"
UI_SETTINGS_FILE = CONFIG_DIR / "ui_settings.json"
MAP_COMMANDS_FILE = CONFIG_DIR / "map_commands.json"
MOSS_CONFIG_FILE = CONFIG_DIR / "moss_slots_config.json"
MIRROR_CONFIG_FILE = CONFIG_DIR / "mirror_schedule_config.json"
TELEGRAM_CONFIG_FILE = CONFIG_DIR / "telegram_config.json"
EVENT_CONFIG_FILE = CONFIG_DIR / "event_slots_config.json"
CLASS_STAT_PROFILES_FILE = CONFIG_DIR / "class_stat_profiles.json"

CLASS_ID_TO_CODE = {
    0: "DW", 1: "DK", 2: "FE", 3: "MG", 4: "DL", 5: "SU", 6: "RF", 7: "GL",
    8: "RW", 9: "SL", 10: "GC", 11: "KM", 12: "LM", 13: "IK", 14: "AL", 15: "CR"
}
CLASS_CODE_TO_NAME = {
    "DW": "Dark Wizard (Phù Thủy)",
    "DK": "Dark Knight (Chiến Binh)",
    "FE": "Fairy Elf (Tiên Nữ)",
    "MG": "Magic Gladiator (Đấu Sĩ)",
    "DL": "Dark Lord (Chúa Tể)",
    "SU": "Summoner (Thuật Sĩ)",
    "RF": "Rage Fighter (Thiết Binh)",
    "GL": "Grow Lancer (Thương Thủ)",
    "RW": "Rune Wizard (Phù Thủy Rune)",
    "SL": "Slayer (Sát Thủ)",
    "GC": "Gun Crusher (Pháo Thủ)",
    "KM": "Kundun Mephis",
    "LM": "Lemuria",
    "IK": "Illusion Knight (Huyễn Ảnh)",
    "AL": "Alchemist (Giả Kim)",
    "CR": "Crusher"
}

PROFILE_NAMES = [f"Config {i}" for i in range(1, 11)]
 

# ==============================================================================
# BẢNG DỊCH NGÔN NGỮ (I18N)
# ==============================================================================
I18N = {
    "vi": {
        "characters": "Tài khoản",
        "configuration": "Cấu hình",
        "logs": "Nhật ký",
        "text_config": "Mở thư mục",
        "connect_all": "Kết nối tất cả",
        "assign_team5": "Gán toàn bộ",
        "refresh_games": "Làm mới Game",
        "add": "Thêm",
        "remove": "Xóa",
        "col_no": "STT",
        "col_char_pid": "Nhân vật / PID",
        "col_route_preset": "Cấu hình & Cấp độ",
        "col_coordinates": "Tọa độ",
        "col_status": "Trạng thái",
        "col_actions": "Thao tác",
        "edit_profile": "Sửa cấu hình:",
        "pk_delay": "Thời gian chờ ra bãi (giây):",
        "reload": "Tải lại",
        "save_profile": "Lưu cấu hình",
        "team_note": "Team mặc định: 1-5=C1, 6-10=C2, ... 46-50=C10. Có thể chọn cấu hình khác cho từng dòng.",
        "show": "Hiện:",
        "clear_view": "Xóa hiển thị",
        "all": "Tất cả",
        "stage_min": "Min",
        "stage_max": "Max",
        "stage_map": "Map",
        "stage_x": "X",
        "stage_y": "Y",
        "status_running": "Đang chạy",
        "status_moving": "Di chuyển",
        "status_disconnected": "Mất kết nối",
        "status_stopped": "Đã dừng",
        "status_idle": "Chờ",
        "status_connected": "Đã kết nối",
        "connected_status": "Đã kết nối",
        "total_accounts": "Tổng số tài khoản: {n}",
        "connected": "Đã kết nối",
        "license": "Bản quyền",
        "expiry_label": "Hạn",
        "header_stats": "Game: {games} | Đã kết nối: {conn}/{slots} | Auto: {auto} | Bản quyền: {license}",
        "footer_stats": "Tổng số: {slots} Tài khoản | Đã kết nối: {conn} | Đang chạy: {auto}",
        "lang_changed": "Đã chuyển đổi ngôn ngữ sang: {lang}",
        "moss_merchant": "Moss Merchant",
        "moss_title": "🎰 MEGAMU MOSS THE GAMBLER • AUTO ROLL PRO",
        "moss_subtitle": "Quay đồ may rủi tự động tại NPC Moss (Elbeland) • Hỗ trợ mở giao diện ngầm & quay đồ Zero-Focus",
        "moss_slot": "Chọn Slot / Nhân vật:",
        "moss_category": "Danh mục vật phẩm:",
        "moss_delay": "Delay mỗi lượt (ms):",
        "moss_max_rolls": "Giới hạn số lượt (0 = Vô hạn):",
        "moss_btn_open": "Mở Giao Diện NPC",
        "moss_btn_roll_once": "Quay Thử 1 Lần",
        "moss_btn_start": "BẮT ĐẦU AUTO QUAY",
        "moss_btn_stop": "DỪNG AUTO QUAY",
        "moss_kpi_total": "TỔNG ĐÃ QUAY",
        "moss_kpi_status": "TRẠNG THÁI",
        "moss_kpi_cat": "DANH MỤC",
        "moss_kpi_target": "NHÂN VẬT ĐANG CHỌN",
        "mirror_event": "Double Goer (Mirror)",
        "mirror_title": "🪞 MEGAMU DOUBLE GOER • MIRROR OF DIMENSIONS",
        "mirror_subtitle": "Tự động tham gia sự kiện Gương Không Gian (Doppelganger) • Vào cửa Native & Auto Move tới NPC Lugard",
        "mirror_btn_enter": "Vào Cửa Mirror (Native)",
        "mirror_btn_npc": "Mở Đối Thoại NPC Lugard",
        "mirror_btn_move": "Chạy Tới Lugard (Elbeland)",
        "mirror_btn_start": "BẮT ĐẦU AUTO MIRROR",
        "mirror_btn_stop": "DỪNG AUTO MIRROR"
    },
    "en": {
        "characters": "Characters",
        "configuration": "Configuration",
        "logs": "Logs",
        "text_config": "Text config",
        "connect_all": "Connect All",
        "assign_team5": "Assign All",
        "refresh_games": "Refresh Game",
        "add": "Add",
        "remove": "Remove",
        "col_no": "No.",
        "col_char_pid": "Character / PID",
        "col_route_preset": "Target Route Preset",
        "col_coordinates": "Coordinates",
        "col_status": "Status",
        "col_actions": "Actions",
        "edit_profile": "Edit profile:",
        "pk_delay": "PK/Respawn delay:",
        "reload": "Reload",
        "save_profile": "Save Profile",
        "team_note": "Default teams: 1-5=C1, 6-10=C2, ... 46-50=C10. You can also choose a different profile per row.",
        "show": "Show:",
        "clear_view": "Clear View",
        "all": "All",
        "stage_min": "Min",
        "stage_max": "Max",
        "stage_map": "Map",
        "stage_x": "X",
        "stage_y": "Y",
        "status_running": "Running",
        "status_moving": "Moving",
        "status_disconnected": "Disconnected",
        "status_stopped": "Stopped",
        "status_idle": "Idle",
        "status_connected": "Connected",
        "connected_status": "Connected",
        "total_accounts": "Total accounts: {n}",
        "connected": "Connected",
        "license": "License",
        "expiry_label": "Exp",
        "header_stats": "Games: {games} | Connected: {conn}/{slots} | Auto: {auto} | License: {license}",
        "footer_stats": "Total: {slots} Accounts | Connected: {conn} | Running: {auto}",
        "lang_changed": "Language switched to: {lang}",
        "moss_merchant": "Moss Merchant",
        "moss_title": "🎰 MEGAMU MOSS THE GAMBLER • AUTO ROLL PRO",
        "moss_subtitle": "Auto Gamble Item Roll at NPC Moss (Elbeland) • Zero-Focus Native Packet Dispatch",
        "moss_slot": "Select Slot / Character:",
        "moss_category": "Item Category:",
        "moss_delay": "Delay per roll (ms):",
        "moss_max_rolls": "Max Rolls (0 = Unlimited):",
        "moss_btn_open": "Open NPC Window",
        "moss_btn_roll_once": "Roll Once",
        "moss_btn_start": "START AUTO ROLL",
        "moss_btn_stop": "STOP AUTO ROLL",
        "moss_kpi_total": "TOTAL ROLLS",
        "moss_kpi_status": "STATUS",
        "moss_kpi_cat": "CATEGORY",
        "moss_kpi_target": "TARGET CHARACTER",
        "mirror_event": "Double Goer (Mirror)",
        "mirror_title": "🪞 MEGAMU DOUBLE GOER • MIRROR OF DIMENSIONS",
        "mirror_subtitle": "Auto Double Goer / Doppelganger Event • Zero-Focus Native Packet & Auto Move to NPC Lugard",
        "mirror_btn_enter": "Enter Event (Native)",
        "mirror_btn_npc": "Talk to NPC Lugard",
        "mirror_btn_move": "Move to Lugard (Elbeland)",
        "mirror_btn_start": "START AUTO MIRROR",
        "mirror_btn_stop": "STOP AUTO MIRROR"
    },
    "pt-BR": {
        "characters": "Personagens",
        "configuration": "Configurações",
        "logs": "Registros",
        "text_config": "Arquivos config",
        "connect_all": "Conectar Todos",
        "assign_team5": "Atribuir Todos",
        "refresh_games": "Atualizar Jogos",
        "add": "Adicionar",
        "remove": "Remover",
        "col_no": "Nº",
        "col_char_pid": "Personagem / PID",
        "col_route_preset": "Rota / Perfil",
        "col_coordinates": "Coordenadas",
        "col_status": "Status",
        "col_actions": "Ações",
        "edit_profile": "Editar perfil:",
        "pk_delay": "Espera PK/Respawn:",
        "reload": "Recarregar",
        "save_profile": "Salvar Perfil",
        "team_note": "Times padrão: 1-5=C1, 6-10=C2, ... 46-50=C10. Você có pode escolher outro perfil por linha.",
        "show": "Mostrar:",
        "clear_view": "Limpar Visão",
        "all": "Todos",
        "stage_min": "Mín",
        "stage_max": "Máx",
        "stage_map": "Mapa",
        "stage_x": "X",
        "stage_y": "Y",
        "status_running": "Executando",
        "status_moving": "Movendo",
        "status_disconnected": "Desconectado",
        "status_stopped": "Parado",
        "status_idle": "Aguardando",
        "status_connected": "Conectado",
        "connected_status": "Conectado",
        "total_accounts": "Total de contas: {n}",
        "connected": "Conectados",
        "license": "Licença",
        "expiry_label": "Val",
        "header_stats": "Jogos: {games} | Conectados: {conn}/{slots} | Auto: {auto} | Licença: {license}",
        "footer_stats": "Total: {slots} Contas | Conectados: {conn} | Executando: {auto}",
        "lang_changed": "Idioma alterado para: {lang}",
        "moss_merchant": "Moss Merchant",
        "moss_title": "🎰 MEGAMU MOSS THE GAMBLER • AUTO ROLL PRO",
        "moss_subtitle": "Giro Automático no NPC Moss (Elbeland) • Disparo Nativo Zero-Focus",
        "moss_slot": "Selecionar Slot / Personagem:",
        "moss_category": "Categoria de Item:",
        "moss_delay": "Espera por giro (ms):",
        "moss_max_rolls": "Limite de Giros (0 = Infinito):",
        "moss_btn_open": "Abrir Janela do NPC",
        "moss_btn_roll_once": "Girar 1 Vez",
        "moss_btn_start": "INICIAR AUTO GIRO",
        "moss_btn_stop": "PARAR AUTO GIRO",
        "moss_kpi_total": "TOTAL DE GIROS",
        "moss_kpi_status": "STATUS",
        "moss_kpi_cat": "CATEGORIA",
        "moss_kpi_target": "PERSONAGEM ALVO",
        "mirror_event": "Double Goer (Mirror)",
        "mirror_title": "🪞 MEGAMU DOUBLE GOER • MIRROR OF DIMENSIONS",
        "mirror_subtitle": "Evento Automático Double Goer (Doppelganger) • Entrada Nativa e Auto Mover para NPC Lugard",
        "mirror_btn_enter": "Entrar no Evento (Nativo)",
        "mirror_btn_npc": "Falar com NPC Lugard",
        "mirror_btn_move": "Mover para Lugard (Elbeland)",
        "mirror_btn_start": "INICIAR AUTO MIRROR",
        "mirror_btn_stop": "PARAR AUTO MIRROR"
    }
}

CURRENT_LANG = "vi"

def load_language_preference() -> str:
    global CURRENT_LANG
    try:
        if UI_SETTINGS_FILE.exists():
            data = json.loads(UI_SETTINGS_FILE.read_text(encoding="utf-8"))
            lang = str(data.get("language", "vi")).strip().lower()
            for k in I18N.keys():
                if k.lower() == lang:
                    CURRENT_LANG = k
                    return CURRENT_LANG
    except Exception:
        pass
    CURRENT_LANG = "vi"
    return CURRENT_LANG

def save_language_preference(lang: str):
    global CURRENT_LANG
    for k in I18N.keys():
        if k.lower() == lang.lower():
            CURRENT_LANG = k
            break
    try:
        data = {"language": CURRENT_LANG}
        UI_SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

def tr(key: str, **kwargs) -> str:
    lang_dict = None
    for k, v in I18N.items():
        if k.lower() == CURRENT_LANG.lower():
            lang_dict = v
            break
    if not lang_dict:
        lang_dict = I18N.get("vi", {})
    text = lang_dict.get(key, I18N.get("vi", {}).get(key, key))
    try:
        return text.format(**kwargs)
    except Exception:
        return text

# ==============================================================================
# QUẢN LÝ TIẾN TRÌNH & TIÊU ĐỀ CỬA SỔ
# ==============================================================================
user32 = ctypes.windll.user32

def character_name_from_window_title(title: str) -> str:
    if not title:
        return ""
    title = str(title).strip()
    if "MEGAMU" not in title.upper():
        return ""
    import re
    # Mẫu 1: Diradira (660/51rr) - MEGAMU Sv41 hoặc Diradira (660) - MEGAMU...
    m1 = re.match(r"^(?P<name>[^(\-\[\]]+?)\s*(?:\([^)]+\))?\s*[-–—]\s*MEGAMU", title, re.IGNORECASE)
    if m1:
        name = m1.group("name").strip()
        if name and not name.upper().startswith("MEGAMU"):
            return name
    # Mẫu 2: MEGAMU - Diradira (660/51rr)...
    m2 = re.match(r"^MEGAMU\s*[-–—]\s*(?P<name>[^(\-\[\]]+)", title, re.IGNORECASE)
    if m2:
        name = m2.group("name").strip()
        if name and not name.upper().startswith("MEGAMU"):
            return name
    # Mẫu 3: Cắt theo - MEGAMU
    parts = re.split(r"\s*[-–—]\s*MEGAMU", title, flags=re.IGNORECASE)
    if parts and parts[0]:
        head = parts[0].strip()
        if " (" in head:
            head = head.split(" (")[0].strip()
        if head and not head.upper().startswith("MEGAMU"):
            return head
    return ""

def server_from_window_title(title: str) -> Optional[int]:
    """Trích xuất chính xác số Server từ tiêu đề cửa sổ MEGAMU.
    Hỗ trợ các định dạng:
      - 'codedao (660/51rr) - MEGAMU Sv3' -> 3
      - 'Diradira (660/51rr) - MEGAMU Sv41' -> 41
      - 'MEGAMU Sv3' -> 3
      - 'MEGAMU Server 5' -> 5
      - 'MEGAMU - Sv2' -> 2
      - 'test (400) - MEGAMU Server 8' -> 8
      - 'Sv3 - MEGAMU' -> 3
      - 'codedao - Sv3' -> 3
    """
    if not title:
        return None
    import re
    # 1. Tìm mẫu Sv<số> hoặc Server <số> hoặc Sub <số> trực tiếp
    m = re.search(r"(?:Sv|Server|Sub)\.?\s*(\d+)", title, re.IGNORECASE)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            pass
    # 2. Tìm số sau từ khóa MEGAMU
    parts = re.split(r"MEGAMU", title, flags=re.IGNORECASE)
    if len(parts) > 1:
        m2 = re.search(r"(\d+)", parts[1])
        if m2:
            try:
                return int(m2.group(1))
            except Exception:
                pass
    return None

def enumerate_megamu_processes() -> Dict[int, str]:
    """Tìm tất cả tiến trình MEGAMU.exe thực sự đang chạy bằng Win32 Toolhelp32Snapshot (~6ms thay vì ~1300ms)."""
    try:
        from ui.engine_sync import enumerate_megamu_processes as _fast_enum
        return _fast_enum()
    except Exception:
        pass
    pids = set()
    for p in psutil.process_iter(['pid', 'name', 'status']):
        try:
            if p.info['name'] and p.info['name'].lower() == 'megamu.exe':
                if p.info.get('status') in (getattr(psutil, 'STATUS_ZOMBIE', 'zombie'), getattr(psutil, 'STATUS_DEAD', 'dead')):
                    continue
                try:
                    # Bỏ qua tiến trình MEGAMU bị treo khởi động / không có bộ nhớ thực tế (< 15MB)
                    mem = p.memory_info().rss
                    if mem < 15 * 1024 * 1024:
                        continue
                except Exception:
                    pass
                pids.add(p.info['pid'])
        except Exception:
            pass

    pid_to_title = {pid: "" for pid in pids}

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def enum_cb(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            title = buf.value
            if "megamu" in title.lower():
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                p_val = pid.value
                if p_val in pid_to_title and not pid_to_title[p_val]:
                    pid_to_title[p_val] = title
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    except Exception:
        pass

    return pid_to_title

# ==============================================================================
# QUẢN LÝ SẮP XẾP & CHIA LƯỚI CỬA SỔ (MEGAMU WINDOW ARRANGER & GRID TILING)
# ==============================================================================
from ctypes import wintypes

RECT = wintypes.RECT

class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]

try:
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
except Exception:
    pass

class MEGAMUWindowManager:
    """
    Quản lý tự động sắp xếp và chia lưới (Window Arrangement / Tiling)
    cho tất cả các cửa sổ game MEGAMU theo độ phân giải màn hình và tỷ lệ tùy biến.
    """
    @staticmethod
    def get_monitors() -> List[Dict[str, Any]]:
        """Lấy danh sách tất cả các màn hình hiển thị trên hệ thống (kèm diện tích làm việc trừ Taskbar)."""
        monitors = []
        try:
            MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
            def mon_cb(hmon, hdc, lprect, lparam):
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    rw = mi.rcWork
                    monitors.append({
                        "handle": hmon,
                        "work": (rw.left, rw.top, rw.right - rw.left, rw.bottom - rw.top),
                        "is_primary": bool(mi.dwFlags & 1)
                    })
                return True
            user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(mon_cb), 0)
        except Exception:
            pass

        if not monitors:
            rect = wintypes.RECT()
            user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 0 or h <= 0:
                w = user32.GetSystemMetrics(0) or 1920
                h = user32.GetSystemMetrics(1) or 1080
            monitors.append({
                "handle": 0,
                "work": (rect.left, rect.top, w, h),
                "is_primary": True
            })

        monitors.sort(key=lambda m: 0 if m.get("is_primary") else 1)
        for idx, m in enumerate(monitors):
            w, h = m["work"][2], m["work"][3]
            m["index"] = idx
            m["name"] = f"Màn hình {idx + 1}" + (" (Chính)" if m.get("is_primary") else "") + f" - {w}x{h}"
        return monitors

    @staticmethod
    def get_active_game_windows(controllers=None) -> List[Dict[str, Any]]:
        """Lấy tất cả các cửa sổ game MEGAMU đang mở và ánh xạ theo thứ tự Slot 1..N."""
        megamu_pids = set()
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] and p.info['name'].lower() == 'megamu.exe':
                    megamu_pids.add(p.info['pid'])
            except Exception:
                pass

        pid_to_slot = {}
        if controllers:
            for ctrl in controllers:
                pid = getattr(ctrl, "assigned_pid", None)
                if pid and pid > 0:
                    try:
                        if psutil.pid_exists(pid):
                            megamu_pids.add(pid)
                    except Exception:
                        pass
                    pid_to_slot[pid] = {
                        "slot_idx": getattr(ctrl, "slot_idx", 999),
                        "char_name": getattr(ctrl, "char_name", "") or ""
                    }

        pid_best_window = {}

        def enum_cb(hwnd, lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True

                lp_pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(lp_pid))
                p_val = lp_pid.value

                class_buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, class_buf, 256)
                c_name = class_buf.value.lower()

                title_buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, title_buf, 512)
                title = title_buf.value
                t_lower = title.lower()

                is_target_pid = (p_val in megamu_pids)
                is_unity = (c_name == "unitywndclass")
                is_megamu_title = ("megamu" in t_lower and "dashboard" not in t_lower and "launcher" not in t_lower)

                if (is_target_pid and (is_unity or is_megamu_title or not megamu_pids)) or (is_unity and is_megamu_title):
                    rect = wintypes.RECT()
                    w, h = 800, 600
                    try:
                        user32.GetClientRect(hwnd, ctypes.byref(rect))
                        w = rect.right - rect.left
                        h = rect.bottom - rect.top
                    except Exception:
                        pass

                    if w < 100 and h < 100 and not (hasattr(user32, "IsIconic") and user32.IsIconic(hwnd)):
                        return True

                    score = (10000000 if is_unity else 0) + (w * h)
                    if p_val not in pid_best_window or score > pid_best_window[p_val]["score"]:
                        pid_best_window[p_val] = {
                            "score": score,
                            "hwnd": hwnd,
                            "pid": p_val,
                            "title": title,
                            "rect": (w, h)
                        }
            except Exception:
                pass
            return True

        try:
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            cb = WNDENUMPROC(enum_cb)
            user32.EnumWindows(cb, 0)
        except Exception:
            pass

        windows = []
        for p_val, item in pid_best_window.items():
            slot_info = pid_to_slot.get(p_val, {})
            s_idx = slot_info.get("slot_idx", 9000 + len(windows))
            c_name = slot_info.get("char_name", "") or character_name_from_window_title(item["title"])
            windows.append({
                "hwnd": item["hwnd"],
                "pid": p_val,
                "title": item["title"],
                "slot_idx": s_idx,
                "char_name": c_name,
                "rect": item["rect"]
            })

        windows.sort(key=lambda item: (item["slot_idx"], item["pid"]))
        return windows

    @classmethod
    def calculate_grid(cls, n_windows: int, layout: str = "auto", custom_cols: int = 2, custom_rows: int = 2) -> Tuple[int, int]:
        """Tính toán số cột (Cols) và số hàng (Rows) từ layout và số lượng cửa sổ."""
        layout_norm = str(layout).lower().strip()
        if "auto" in layout_norm or "tự động" in layout_norm or "tu dong" in layout_norm:
            if n_windows <= 1:
                return (1, 1)
            elif n_windows == 2:
                return (2, 1)
            elif n_windows <= 4:
                return (2, 2)
            elif n_windows <= 6:
                return (3, 2)
            elif n_windows <= 8:
                return (4, 2)
            elif n_windows == 9:
                return (3, 3)
            elif n_windows <= 12:
                return (4, 3)
            elif n_windows <= 16:
                return (4, 4)
            else:
                c = math.ceil(math.sqrt(n_windows))
                r = math.ceil(n_windows / c)
                return (c, r)

        presets = {
            "2x2": (2, 2),
            "3x2": (3, 2),
            "3x3": (3, 3),
            "4x2": (4, 2),
            "4x3": (4, 3),
            "5x2": (5, 2),
            "2x1": (2, 1),
            "1x2": (1, 2),
            "1x1": (1, 1),
        }
        for k, v in presets.items():
            if k in layout_norm:
                return v

        cols = max(1, min(12, int(custom_cols or 2)))
        rows = max(1, min(12, int(custom_rows or 2)))
        return (cols, rows)

    @classmethod
    def arrange_windows(
        cls,
        layout: str = "auto",
        custom_cols: int = 2,
        custom_rows: int = 2,
        monitor_idx: int = 0,
        margin: int = 0,
        controllers=None
    ) -> Dict[str, Any]:
        """Thực thi sắp xếp tất cả cửa sổ game MEGAMU theo lưới chuẩn."""
        windows = cls.get_active_game_windows(controllers=controllers)
        if not windows:
            return {
                "ok": False,
                "count": 0,
                "msg": "Không tìm thấy cửa sổ MEGAMU nào đang mở để sắp xếp!"
            }

        monitors = cls.get_monitors()
        m_idx = max(0, min(len(monitors) - 1, int(monitor_idx or 0)))
        mon = monitors[m_idx]
        work_x, work_y, work_w, work_h = mon["work"]

        n_wins = len(windows)
        cols, rows = cls.calculate_grid(n_wins, layout=layout, custom_cols=custom_cols, custom_rows=custom_rows)

        margin = max(0, min(30, int(margin or 0)))
        total_margin_x = margin * (cols - 1)
        total_margin_y = margin * (rows - 1)
        cell_w = max(200, (work_w - total_margin_x) // cols)
        cell_h = max(150, (work_h - total_margin_y) // rows)

        arranged_count = 0
        SW_RESTORE = 9
        SWP_NOZORDER = 0x0004
        SWP_SHOWWINDOW = 0x0040
        SWP_FRAMECHANGED = 0x0020
        flags = SWP_NOZORDER | SWP_SHOWWINDOW | SWP_FRAMECHANGED

        for idx, win in enumerate(windows):
            hwnd = win["hwnd"]
            c = idx % cols
            r = (idx // cols) % rows
            cycle = (idx // (cols * rows))
            offset_x = cycle * 24
            offset_y = cycle * 24

            x = work_x + c * (cell_w + margin) + offset_x
            y = work_y + r * (cell_h + margin) + offset_y

            if cycle == 0:
                w = cell_w if c < cols - 1 else max(100, work_x + work_w - x)
                h = cell_h if r < rows - 1 else max(100, work_y + work_h - y)
            else:
                w = cell_w
                h = cell_h

            try:
                # Nếu cửa sổ đang bị thu nhỏ (minimized/iconic), khôi phục trước khi resize
                if hasattr(user32, "IsIconic") and user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetWindowPos(hwnd, 0, int(x), int(y), int(w), int(h), flags)
                user32.BringWindowToTop(hwnd)
                arranged_count += 1
            except Exception:
                pass

        return {
            "ok": True,
            "count": arranged_count,
            "grid": f"{cols}x{rows}",
            "cell_size": (cell_w, cell_h),
            "monitor": mon["name"],
            "msg": f"Đã sắp xếp {arranged_count} cửa sổ MEGAMU theo lưới {cols}x{rows} (Ô: {cell_w}x{cell_h}px) trên {mon['name']} thành công!"
        }

    @staticmethod
    def close_game_window(pid: int, hwnd: Optional[int] = None, force: bool = True, timeout: float = 0.5) -> bool:
        """
        Đóng cửa sổ game MEGAMU theo PID và HWND một cách an toàn và dứt điểm:
        1. Gửi thông điệp WM_CLOSE (0x0010) qua Win32 API để game lưu dữ liệu và thoát hợp lệ.
        2. Chờ timeout (mặc định 0.5s).
        3. Nếu tiến trình vẫn chưa thoát, gọi psutil terminate/kill để giải phóng RAM triệt để.
        """
        if not pid or not psutil.pid_exists(pid):
            return True

        if not hwnd:
            found_hwnds = []
            def _find_hwnd(h, lp):
                try:
                    lp_p = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(lp_p))
                    if lp_p.value == pid:
                        found_hwnds.append(h)
                except Exception:
                    pass
                return True
            try:
                cb = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(_find_hwnd)
                user32.EnumWindows(cb, 0)
            except Exception:
                pass
            hwnd = found_hwnds[0] if found_hwnds else None

        if hwnd:
            try:
                WM_CLOSE = 0x0010
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

        try:
            p = psutil.Process(pid)
            try:
                p.wait(timeout=timeout)
                return True
            except psutil.TimeoutExpired:
                if force:
                    try:
                        p.terminate()
                        p.wait(timeout=0.3)
                    except Exception:
                        pass
                    if psutil.pid_exists(pid):
                        try:
                            p.kill()
                        except Exception:
                            pass
        except Exception:
            pass

        return not psutil.pid_exists(pid)

    @classmethod
    def close_all_game_windows(cls, pids: Optional[List[int]] = None, controllers=None) -> int:
        """
        Đóng toàn bộ hoặc một danh sách cụ thể các cửa sổ MEGAMU.
        Trả về số lượng tiến trình game đã đóng thành công.
        """
        target_pids = set()
        if pids:
            for p in pids:
                if p and psutil.pid_exists(p):
                    target_pids.add(p)
        else:
            for p in psutil.process_iter(['pid', 'name']):
                try:
                    p_name = p.info.get('name')
                    if p_name and p_name.lower() == 'megamu.exe':
                        target_pids.add(p.info['pid'])
                except Exception:
                    pass
            if controllers:
                for c in controllers:
                    pid = getattr(c, "assigned_pid", None)
                    if pid and psutil.pid_exists(pid):
                        target_pids.add(pid)

        closed_count = 0
        for pid in list(target_pids):
            try:
                if cls.close_game_window(pid, force=True):
                    closed_count += 1
            except Exception:
                pass

        return closed_count

# ==============================================================================
# QUẢN LÝ CẤU HÌNH TRỰC TIẾP TỪ FILE (ZERO-RAM LOSS PERSISTENCE)
# ==============================================================================
class ConfigPersistenceManager:
    """
    Đảm bảo 100% tất cả các cấu hình được đọc và ghi TRỰC TIẾP từ file đĩa JSON.
    Không lưu tạm trong RAM - Khi đóng và mở lại, mọi thiết lập đều được khôi phục nguyên vẹn.
    """
    _lock = threading.RLock()

    @staticmethod
    def get_fallback_config() -> Dict[str, Any]:
        return {
            "glide_speed": 3.5,
            "respawn_delay": 15,
            "map_load_delay": 1.8,
            "level1_delay": 4.0,
            "arrive_distance": 2.0,
            "respawn_distance": 12.0,
            "stuck_retry_delay": 3.5,
            "helper_native_timeout": 4.0,
            "helper_direct_fallback": True,
            "stages": [
                {"min_level": 1, "max_level": 39, "map_name": "Lorencia", "x": 70, "y": 147},
                {"min_level": 40, "max_level": 59, "map_name": "Dungeon 2", "x": 217, "y": 115},
                {"min_level": 60, "max_level": 159, "map_name": "Lost Tower 5", "x": 110, "y": 56},
                {"min_level": 160, "max_level": 399, "map_name": "Aida 1", "x": 135, "y": 150}
            ],
            "poll_interval": 0.55,
            "reset_confirm_seconds": 1.5,
            "map_command_retry_delay": 4.5,
            "map_verify_unknown_timeout": 6.0,
            "evade_on_kill": True,
            "evade_safe_map": "lorencia",
            "evade_cooldown_minutes": 10.0
        }

    @classmethod
    def load_profiles_store(cls) -> Dict[str, Any]:
        """Đọc autotrain_profiles.json trực tiếp từ ổ cứng."""
        with cls._lock:
            store = {}
            if PROFILE_FILE.exists():
                try:
                    store = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
                except Exception:
                    store = {}
            
            if not isinstance(store, dict):
                store = {}
            if not isinstance(store.get("profiles"), dict):
                store["profiles"] = {}
            store["version"] = 2

            # Đảm bảo đủ Config 1..10
            fallback = cls.get_fallback_config()
            for idx in range(1, 11):
                s_idx = str(idx)
                item = store["profiles"].get(s_idx)
                if not isinstance(item, dict) or not isinstance(item.get("config"), dict):
                    store["profiles"][s_idx] = {
                        "name": f"Config {idx}",
                        "config": json.loads(json.dumps(fallback))
                    }

            # Tự động đồng bộ nếu autotrain_megamu_config.json được chỉnh sửa mới hơn
            root_single = Path("autotrain_megamu_config.json")
            single_candidates = [f for f in [root_single, DEFAULT_CONFIG_FILE] if f.exists()]
            if single_candidates:
                latest_single = max(single_candidates, key=lambda f: f.stat().st_mtime)
                try:
                    p_mtime = PROFILE_FILE.stat().st_mtime if PROFILE_FILE.exists() else 0.0
                    if latest_single.stat().st_mtime > p_mtime:
                        s_data = json.loads(latest_single.read_text(encoding="utf-8"))
                        if isinstance(s_data, dict) and s_data.get("stages"):
                            store["profiles"]["1"]["config"] = s_data
                            tmp_p = PROFILE_FILE.with_suffix(".tmp")
                            tmp_p.write_text(json.dumps(store, indent=4, ensure_ascii=False), encoding="utf-8")
                            tmp_p.replace(PROFILE_FILE)
                except Exception:
                    pass

            return store

    @classmethod
    def load_single_profile(cls, profile_idx: int) -> Dict[str, Any]:
        """Đọc riêng lẻ 1 Profile từ file autotrain_profiles.json."""
        p_idx = max(1, min(10, int(profile_idx)))
        store = cls.load_profiles_store()
        cfg = store.get("profiles", {}).get(str(p_idx), {}).get("config")
        if not cfg or not isinstance(cfg, dict):
            cfg = cls.get_fallback_config()
        return json.loads(json.dumps(cfg))

    @classmethod
    def save_single_profile(cls, profile_idx: int, cfg: Dict[str, Any]):
        """Ghi trực tiếp Profile vào file autotrain_profiles.json."""
        p_idx = max(1, min(10, int(profile_idx)))
        with cls._lock:
            store = cls.load_profiles_store()
            store["profiles"][str(p_idx)] = {
                "name": f"Config {p_idx}",
                "config": json.loads(json.dumps(cfg))
            }
            # Ghi an toàn vào PROFILE_FILE
            tmp_path = PROFILE_FILE.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(store, indent=4, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(PROFILE_FILE)

            # Nếu là Config 1, đồng bộ luôn autotrain_megamu_config.json
            if p_idx == 1:
                tmp_def = DEFAULT_CONFIG_FILE.with_suffix(".tmp")
                tmp_def.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp_def.replace(DEFAULT_CONFIG_FILE)

    @classmethod
    def get_max_license_slots(cls) -> int:
        try:
            if license_client:
                is_valid = license_client.is_license_valid()
                lic_data = license_client.load_license_data() or {}
                if is_valid:
                    return max(5, int(lic_data.get("max_slots", 10)))
        except Exception:
            pass
        return 5

    @classmethod
    def load_slot_assignments(cls, min_slots: int = 5) -> Dict[int, int]:
        """
        Đọc cấu hình gán từng dòng Slot từ slot_assignments.json.
        Mặc định 5 tài khoản ban đầu; chỉ mở rộng khi người dùng thêm và trong giới hạn License.
        """
        with cls._lock:
            assignments = {}
            if SLOT_ASSIGNMENTS_FILE.exists():
                try:
                    data = json.loads(SLOT_ASSIGNMENTS_FILE.read_text(encoding="utf-8"))
                    slots_data = data.get("slots", {})
                    for s_str, conf in slots_data.items():
                        try:
                            s_int = int(s_str)
                            p_val = int(conf.get("profile", 1))
                            if s_int >= 1 and 1 <= p_val <= 10:
                                assignments[s_int] = p_val
                        except Exception:
                            pass
                except Exception:
                    pass

            max_allowed = cls.get_max_license_slots()
            filtered_assignments = {}
            target_count = max(min_slots, min(len(assignments), max_allowed) if assignments else min_slots)
            target_count = min(target_count, max_allowed)
            for s in range(1, target_count + 1):
                filtered_assignments[s] = assignments.get(s, 1 if s <= 5 else 2)

            return filtered_assignments

    @classmethod
    def save_slot_assignment(cls, slot_idx: int, profile_idx: int):
        """Ghi ngay lập tức gán Config của dòng slot_idx vào file."""
        with cls._lock:
            current = cls.load_slot_assignments()
            current[slot_idx] = max(1, min(10, int(profile_idx)))
            cls._write_slot_file(current)

    @classmethod
    def save_all_slot_assignments(cls, assignments: Dict[int, int]):
        with cls._lock:
            cls._write_slot_file(assignments)

    @classmethod
    def _write_slot_file(cls, assignments: Dict[int, int]):
        data = {
            "version": 1,
            "description": "Lưu trữ lựa chọn cấu hình Config 1..10 cho từng Slot",
            "slots": {str(k): {"profile": v} for k, v in sorted(assignments.items(), key=lambda x: int(x[0]))}
        }
        tmp_slot = SLOT_ASSIGNMENTS_FILE.with_suffix(".tmp")
        tmp_slot.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_slot.replace(SLOT_ASSIGNMENTS_FILE)

    @classmethod
    def load_moss_configs(cls) -> Dict[int, Dict[str, Any]]:
        """Đọc cấu hình Auto Moss của từng Slot từ moss_slots_config.json."""
        with cls._lock:
            res = {}
            if MOSS_CONFIG_FILE.exists():
                try:
                    data = json.loads(MOSS_CONFIG_FILE.read_text(encoding="utf-8"))
                    slots_data = data.get("slots", {})
                    for s_str, conf in slots_data.items():
                        try:
                            s_int = int(s_str)
                            res[s_int] = {
                                "category": int(conf.get("category", 0)),
                                "delay_ms": int(conf.get("delay_ms", 1000)),
                                "max_rolls": int(conf.get("max_rolls", 0)),
                                "auto_clean": bool(conf.get("auto_clean", True)),
                                "clean_equipment_trash": bool(conf.get("clean_equipment_trash", True)),
                                "sell_excellent": bool(conf.get("sell_excellent", True)),
                            }
                        except Exception:
                            pass
                except Exception:
                    pass
            return res

    @classmethod
    def save_moss_config(cls, slot_idx: int, cat: int, delay_ms: int = 1000, max_rolls: int = 0, auto_clean: bool = True, clean_equipment_trash: bool = True, sell_excellent: Optional[bool] = None):
        """Lưu cấu hình Auto Moss của riêng Slot slot_idx."""
        with cls._lock:
            cur = cls.load_moss_configs()
            prev_sell_exc = bool(cur.get(slot_idx, {}).get("sell_excellent", True))
            cur[slot_idx] = {
                "category": int(cat),
                "delay_ms": int(delay_ms),
                "max_rolls": int(max_rolls),
                "auto_clean": bool(auto_clean),
                "clean_equipment_trash": bool(clean_equipment_trash),
                "sell_excellent": prev_sell_exc if sell_excellent is None else bool(sell_excellent),
            }
            try:
                store = {}
                if MOSS_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MOSS_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        store = {}
                store["slots"] = {str(k): v for k, v in sorted(cur.items(), key=lambda x: int(x[0]))}
                tmp = MOSS_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MOSS_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def save_all_moss_configs(cls, configs: Dict[int, Dict[str, Any]]):
        """Lưu toàn bộ cấu hình Auto Moss của tất cả các Slot."""
        with cls._lock:
            try:
                store = {}
                if MOSS_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MOSS_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        pass
                store["slots"] = {str(k): v for k, v in sorted(configs.items(), key=lambda x: int(x[0]))}
                tmp = MOSS_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MOSS_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def load_moss_schedule_config(cls) -> Dict[str, Any]:
        """Đọc cấu hình Lịch Trình Auto Moss (00:15, 06:15, 12:15, 18:15)."""
        with cls._lock:
            if MOSS_CONFIG_FILE.exists():
                try:
                    data = json.loads(MOSS_CONFIG_FILE.read_text(encoding="utf-8"))
                    sched = data.get("schedule", {})
                    sel = data.get("selected_slots", None)
                    return {
                        "auto_schedule": bool(sched.get("auto_schedule", True)),
                        "auto_move_before": bool(sched.get("auto_move_before", True)),
                        "selected_slots": sel
                    }
                except Exception:
                    pass
            return {"auto_schedule": True, "auto_move_before": True, "selected_slots": None}

    @classmethod
    def save_moss_schedule_config(cls, auto_schedule: bool = True, auto_move_before: bool = True, selected_slots: Optional[List[int]] = None):
        """Lưu cấu hình Lịch Trình Auto Moss kèm danh sách tài khoản được chọn."""
        with cls._lock:
            try:
                store = {}
                if MOSS_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MOSS_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        pass
                store["schedule"] = {
                    "auto_schedule": bool(auto_schedule),
                    "auto_move_before": bool(auto_move_before),
                    "times": ["00:15", "06:15", "12:15", "18:15"]
                }
                if selected_slots is not None:
                    store["selected_slots"] = [int(s) for s in selected_slots]
                tmp = MOSS_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MOSS_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def load_mirror_schedule_config(cls) -> Dict[str, Any]:
        """Đọc cấu hình Lịch Trình Auto Double Goer / Mirror (2 tiếng 1 lần từ 00:15, chuẩn bị trước 5 phút)."""
        with cls._lock:
            if MIRROR_CONFIG_FILE.exists():
                try:
                    data = json.loads(MIRROR_CONFIG_FILE.read_text(encoding="utf-8"))
                    sched = data.get("schedule", {})
                    sel = data.get("selected_slots", None)
                    raw_pf = float(sched.get("prefire_sec", 2.0))
                    raw_int_val = sched.get("interval_ms", sched.get("snipe_interval_ms", 10))
                    raw_int = int(raw_int_val) if raw_int_val is not None else 10
                    raw_dur = float(sched.get("max_duration_s", 15.0) or 15.0)
                    raw_stag_val = sched.get("stagger_ms", 0)
                    raw_stag = int(raw_stag_val) if raw_stag_val is not None else 0
                    raw_offset_val = sched.get("clock_offset_ms", 0.0)
                    raw_offset = float(raw_offset_val) if raw_offset_val is not None else 0.0
                    return {
                        "auto_schedule": bool(sched.get("auto_schedule", True)),
                        "auto_prep_before": bool(sched.get("auto_prep_before", True)),
                        "auto_lifecycle": bool(sched.get("auto_lifecycle", True)),
                        "auto_gremory": bool(sched.get("auto_gremory", True)),
                        "zero_confirm": bool(sched.get("zero_confirm", True)),
                        "prefire_sec": raw_pf,
                        "interval_ms": raw_int,
                        "snipe_interval_ms": raw_int,
                        "stagger_ms": raw_stag,
                        "clock_offset_ms": raw_offset,
                        "max_duration_s": raw_dur,
                        "selected_slots": sel
                    }
                except Exception:
                    pass
            return {
                "auto_schedule": True,
                "auto_prep_before": True,
                "auto_lifecycle": True,
                "auto_gremory": True,
                "zero_confirm": True,
                "prefire_sec": 2.0,
                "interval_ms": 10,
                "snipe_interval_ms": 10,
                "stagger_ms": 0,
                "clock_offset_ms": 0.0,
                "max_duration_s": 15.0,
                "selected_slots": None
            }

    @classmethod
    def save_mirror_schedule_config(
        cls,
        auto_schedule: Any = True,
        auto_prep_before: bool = True,
        prefire_sec: float = 2.0,
        auto_lifecycle: bool = True,
        auto_gremory: bool = True,
        selected_slots: Optional[List[int]] = None,
        interval_ms: Optional[int] = None,
        max_duration_s: float = 15.0,
        zero_confirm: bool = True,
        stagger_ms: Optional[int] = None,
        clock_offset_ms: Optional[float] = None,
    ):
        """Lưu cấu hình Lịch Trình Auto Double Goer / Mirror kèm danh sách tài khoản được chọn.
        Giữ nguyên stagger_ms và clock_offset_ms đã học nếu người gọi không truyền đè."""
        if isinstance(auto_schedule, dict):
            cfg_dict = auto_schedule
            auto_prep_before = cfg_dict.get("auto_prep_before", True)
            prefire_sec = cfg_dict.get("prefire_sec", 2.0)
            auto_lifecycle = cfg_dict.get("auto_lifecycle", True)
            auto_gremory = cfg_dict.get("auto_gremory", True)
            zero_confirm = cfg_dict.get("zero_confirm", True)
            iv_val = cfg_dict.get("interval_ms", cfg_dict.get("snipe_interval_ms", 10))
            interval_ms = int(iv_val) if iv_val is not None else 10
            max_duration_s = cfg_dict.get("max_duration_s", 15.0)
            if "stagger_ms" in cfg_dict and cfg_dict["stagger_ms"] is not None:
                stagger_ms = int(cfg_dict["stagger_ms"])
            if "clock_offset_ms" in cfg_dict and cfg_dict["clock_offset_ms"] is not None:
                clock_offset_ms = float(cfg_dict["clock_offset_ms"])
            if selected_slots is None and "selected_slots" in cfg_dict:
                selected_slots = cfg_dict["selected_slots"]
            auto_schedule = cfg_dict.get("auto_schedule", True)
        if interval_ms is None:
            interval_ms = 10
        with cls._lock:
            try:
                store = {}
                if MIRROR_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MIRROR_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        pass
                prev_sched = store.get("schedule") if isinstance(store.get("schedule"), dict) else {}
                eff_stagger = int(prev_sched.get("stagger_ms", -1)) if stagger_ms is None else int(stagger_ms)
                eff_offset = float(prev_sched.get("clock_offset_ms", 0.0)) if clock_offset_ms is None else float(clock_offset_ms)
                store["schedule"] = {
                    "auto_schedule": bool(auto_schedule),
                    "auto_prep_before": bool(auto_prep_before),
                    "auto_lifecycle": bool(auto_lifecycle),
                    "auto_gremory": bool(auto_gremory),
                    "zero_confirm": bool(zero_confirm),
                    "prefire_sec": float(prefire_sec),
                    "interval_ms": int(interval_ms),
                    "snipe_interval_ms": int(interval_ms),
                    "stagger_ms": eff_stagger,
                    "clock_offset_ms": eff_offset,
                    "max_duration_s": float(max_duration_s),
                    "interval_hours": 2,
                    "prep_minutes_before": 5,
                    "times": [f"{h:02d}:15" for h in range(0, 24, 2)]
                }
                if selected_slots is not None:
                    store["selected_slots"] = [int(s) for s in selected_slots]
                tmp = MIRROR_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MIRROR_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def update_mirror_clock_offset(cls, clock_offset_ms: float):
        """Lưu riêng clock_offset_ms đã học vào file mirror_schedule_config.json mà không ghi đè các mục khác."""
        with cls._lock:
            try:
                store = {}
                if MIRROR_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MIRROR_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        store = {}
                sched = store.get("schedule")
                if not isinstance(sched, dict):
                    sched = {}
                    store["schedule"] = sched
                sched["clock_offset_ms"] = round(float(clock_offset_ms), 1)
                tmp = MIRROR_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MIRROR_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def load_devil_config(cls) -> Dict[str, Any]:
        """Đọc cấu hình Devil Square dùng chung từ config/devil_config.json."""
        defaults = {
            "enabled": False,
            "min_level": 1,
            "max_level": 400,
            "spot_x": 136,
            "spot_y": 91,
        }
        devil_file = CONFIG_DIR / "devil_config.json"
        with cls._lock:
            if devil_file.exists():
                try:
                    data = json.loads(devil_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        defaults.update(data)
                except Exception:
                    pass
        return defaults

    @classmethod
    def save_devil_config(cls, cfg: Dict[str, Any]) -> bool:
        """Lưu cấu hình Devil Square dùng chung ra config/devil_config.json."""
        devil_file = CONFIG_DIR / "devil_config.json"
        with cls._lock:
            try:
                devil_file.parent.mkdir(parents=True, exist_ok=True)
                data = {
                    "enabled": bool(cfg.get("enabled", False)),
                    "min_level": int(cfg.get("min_level", 1) or 1),
                    "max_level": int(cfg.get("max_level", 400) or 400),
                    "spot_x": int(cfg.get("spot_x", 136) or 136),
                    "spot_y": int(cfg.get("spot_y", 91) or 91),
                }
                tmp = devil_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(devil_file)
                return True
            except Exception:
                return False

    @classmethod
    def load_mirror_combat_spots(cls) -> Dict[str, List[int]]:
        """Đọc danh sách vị trí cắm chốt Double Goer đã lưu của từng nhân vật/slot."""
        with cls._lock:
            if MIRROR_CONFIG_FILE.exists():
                try:
                    data = json.loads(MIRROR_CONFIG_FILE.read_text(encoding="utf-8"))
                    return data.get("combat_spots", {})
                except Exception:
                    pass
            return {}

    @classmethod
    def save_mirror_combat_spot(cls, key: str, x: int, y: int):
        """Lưu vị trí cắm chốt Double Goer (x, y) cho nhân vật/slot."""
        with cls._lock:
            try:
                store = {}
                if MIRROR_CONFIG_FILE.exists():
                    try:
                        store = json.loads(MIRROR_CONFIG_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        pass
                if "combat_spots" not in store:
                    store["combat_spots"] = {}
                store["combat_spots"][str(key)] = [int(x), int(y)]
                tmp = MIRROR_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(MIRROR_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def load_class_stat_profiles(cls) -> Dict[str, Any]:
        """Đọc bảng cấu hình chỉ số Point của tất cả 16 Class từ class_stat_profiles.json."""
        with cls._lock:
            if CLASS_STAT_PROFILES_FILE.exists():
                try:
                    return json.loads(CLASS_STAT_PROFILES_FILE.read_text(encoding="utf-8"))
                except Exception:
                    pass
            # Fallback nếu file chưa tồn tại
            return {
                "DW": {"name": "Dark Wizard (Phù Thủy)", "class_id": 0, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "DK": {"name": "Dark Knight (Chiến Binh)", "class_id": 1, "stat_ratio": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0}},
                "FE": {"name": "Fairy Elf (Tiên Nữ)", "class_id": 2, "stat_ratio": {"str": 0.15, "agi": 0.75, "vit": 0.1, "ene": 0.0, "cmd": 0.0}},
                "MG": {"name": "Magic Gladiator (Đấu Sĩ)", "class_id": 3, "stat_ratio": {"str": 0.45, "agi": 0.35, "vit": 0.0, "ene": 0.2, "cmd": 0.0}},
                "DL": {"name": "Dark Lord (Chúa Tể)", "class_id": 4, "stat_ratio": {"str": 0.3, "agi": 0.3, "vit": 0.0, "ene": 0.1, "cmd": 0.3}},
                "SU": {"name": "Summoner (Thuật Sĩ)", "class_id": 5, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "RF": {"name": "Rage Fighter (Thiết Binh)", "class_id": 6, "stat_ratio": {"str": 0.5, "agi": 0.2, "vit": 0.3, "ene": 0.0, "cmd": 0.0}},
                "GL": {"name": "Grow Lancer (Thương Thủ)", "class_id": 7, "stat_ratio": {"str": 0.55, "agi": 0.35, "vit": 0.1, "ene": 0.0, "cmd": 0.0}},
                "RW": {"name": "Rune Wizard (Phù Thủy Rune)", "class_id": 8, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "SL": {"name": "Slayer (Sát Thủ)", "class_id": 9, "stat_ratio": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0}},
                "GC": {"name": "Gun Crusher (Pháo Thủ)", "class_id": 10, "stat_ratio": {"str": 0.1, "agi": 0.5, "vit": 0.1, "ene": 0.3, "cmd": 0.0}},
                "KM": {"name": "Kundun Mephis", "class_id": 11, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "LM": {"name": "Lemuria", "class_id": 12, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "IK": {"name": "Illusion Knight (Huyễn Ảnh)", "class_id": 13, "stat_ratio": {"str": 0.4, "agi": 0.5, "vit": 0.1, "ene": 0.0, "cmd": 0.0}},
                "AL": {"name": "Alchemist (Giả Kim)", "class_id": 14, "stat_ratio": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0}},
                "CR": {"name": "Crusher", "class_id": 15, "stat_ratio": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0}}
            }

    @classmethod
    def save_class_stat_profile(cls, class_code: str, ratio: Dict[str, float]):
        """Lưu lại tỷ lệ Point tùy biến cho 1 Class cụ thể."""
        with cls._lock:
            profiles = cls.load_class_stat_profiles()
            c_code = class_code.upper().strip()
            if c_code in profiles:
                profiles[c_code]["stat_ratio"] = ratio
            else:
                profiles[c_code] = {
                    "name": CLASS_CODE_TO_NAME.get(c_code, c_code),
                    "stat_ratio": ratio
                }
            try:
                tmp = CLASS_STAT_PROFILES_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(CLASS_STAT_PROFILES_FILE)
            except Exception:
                pass

    @classmethod
    def load_event_configs(cls) -> Dict[int, Dict[str, Any]]:
        """Đọc cấu hình Auto Devil Square, Auto Reset & Point của từng Slot từ event_slots_config.json."""
        with cls._lock:
            res = {}
            if EVENT_CONFIG_FILE.exists():
                try:
                    data = json.loads(EVENT_CONFIG_FILE.read_text(encoding="utf-8"))
                    slots_data = data.get("slots", {})
                    for s_str, conf in slots_data.items():
                        try:
                            s_int = int(s_str)
                            res[s_int] = {
                                "auto_devil": bool(conf.get("auto_devil", False)),
                                "devil_min_resets": int(conf.get("devil_min_resets", 0)),
                                "devil_max_resets": int(conf.get("devil_max_resets", 9999)),
                                "devil_ticket_type": str(conf.get("devil_ticket_type", "auto")),
                                "auto_reset": bool(conf.get("auto_reset", False)),
                                "auto_add_point": bool(conf.get("auto_add_point", False)),
                                "reset_level": int(conf.get("reset_level", 400)),
                                "stat_mode": str(conf.get("stat_mode", "auto_class")),
                                "custom_class": str(conf.get("custom_class", "")),
                                "stat_ratio": conf.get("stat_ratio", {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0}),
                                "respawn_delay": float(conf.get("respawn_delay", 15.0))
                            }
                        except Exception:
                            pass
                except Exception:
                    pass
            return res

    @classmethod
    def save_event_config(
        cls,
        slot_idx: int,
        auto_devil: bool = False,
        devil_min_resets: int = 0,
        devil_max_resets: int = 9999,
        devil_ticket_type: str = "auto",
        auto_reset: bool = False,
        auto_add_point: bool = False,
        reset_level: int = 400,
        stat_mode: str = "auto_class",
        custom_class: str = "",
        stat_ratio: Optional[Dict[str, float]] = None,
        respawn_delay: Optional[float] = None
    ):
        """Lưu cấu hình Auto Devil, Reset & Cộng Point của riêng Slot slot_idx."""
        with cls._lock:
            cur = cls.load_event_configs()
            if stat_ratio is None:
                stat_ratio = cur.get(slot_idx, {}).get("stat_ratio", {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0})
            if respawn_delay is None:
                respawn_delay = cur.get(slot_idx, {}).get("respawn_delay", 15.0)
            cur[slot_idx] = {
                "auto_devil": bool(auto_devil),
                "devil_min_resets": int(devil_min_resets),
                "devil_max_resets": int(devil_max_resets if int(devil_max_resets) > 0 else 9999),
                "devil_ticket_type": str(devil_ticket_type or "auto"),
                "auto_reset": bool(auto_reset),
                "auto_add_point": bool(auto_add_point),
                "reset_level": int(reset_level),
                "stat_mode": str(stat_mode or "auto_class"),
                "custom_class": str(custom_class or ""),
                "stat_ratio": stat_ratio,
                "respawn_delay": float(respawn_delay)
            }
            try:
                store = {"slots": {str(k): v for k, v in sorted(cur.items(), key=lambda x: int(x[0]))}}
                tmp = EVENT_CONFIG_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(EVENT_CONFIG_FILE)
            except Exception:
                pass

    @classmethod
    def save_slot_point_config(
        cls,
        slot_idx: int,
        auto_add_point: bool,
        stat_ratio: Optional[Dict[str, float]] = None,
        stat_mode: Optional[str] = None,
        custom_class: Optional[str] = None,
    ):
        """Lưu cấu hình Cộng Point riêng cho 1 Slot mà không ghi đè các cấu hình Devil/Reset khác."""
        with cls._lock:
            existing = cls.load_event_configs().get(int(slot_idx), {})
            norm_ratio = existing.get("stat_ratio", {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0})
            if isinstance(stat_ratio, dict):
                cleaned = {
                    k: max(0.0, float(stat_ratio.get(k, 0.0) or 0.0))
                    for k in ("str", "agi", "vit", "ene", "cmd")
                }
                total = sum(cleaned.values())
                if total > 0.0:
                    norm_ratio = {k: round(v / total, 4) for k, v in cleaned.items()}
            cls.save_event_config(
                slot_idx=int(slot_idx),
                auto_devil=bool(existing.get("auto_devil", False)),
                devil_min_resets=int(existing.get("devil_min_resets", 0)),
                devil_max_resets=int(existing.get("devil_max_resets", 9999)),
                devil_ticket_type=str(existing.get("devil_ticket_type", "auto")),
                auto_reset=bool(existing.get("auto_reset", False)),
                auto_add_point=bool(auto_add_point),
                reset_level=int(existing.get("reset_level", 400)),
                stat_mode=str(stat_mode if stat_mode is not None else existing.get("stat_mode", "auto_class")),
                custom_class=str(custom_class if custom_class is not None else existing.get("custom_class", "")),
                stat_ratio=norm_ratio,
                respawn_delay=float(existing.get("respawn_delay", 15.0)),
            )

    @classmethod
    def load_window_arrangement_config(cls) -> Dict[str, Any]:
        """Đọc cấu hình sắp xếp lưới màn hình từ ui_settings.json."""
        with cls._lock:
            default_cfg = {
                "layout": "2x2",
                "custom_cols": 2,
                "custom_rows": 2,
                "monitor_idx": 0,
                "margin": 0
            }
            try:
                if UI_SETTINGS_FILE.exists():
                    data = json.loads(UI_SETTINGS_FILE.read_text(encoding="utf-8"))
                    cfg = data.get("window_arrangement", {})
                    if isinstance(cfg, dict):
                        default_cfg.update(cfg)
            except Exception:
                pass
            return default_cfg

    @classmethod
    def save_window_arrangement_config(cls, cfg: Dict[str, Any]):
        """Lưu cấu hình sắp xếp lưới màn hình vào ui_settings.json."""
        with cls._lock:
            try:
                data = {}
                if UI_SETTINGS_FILE.exists():
                    try:
                        data = json.loads(UI_SETTINGS_FILE.read_text(encoding="utf-8"))
                    except Exception:
                        data = {}
                data["window_arrangement"] = cfg
                tmp = UI_SETTINGS_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(UI_SETTINGS_FILE)
            except Exception:
                pass


# ==============================================================================
# CONTROLLER QUẢN LÝ TỪNG DÒNG TÀI KHOẢN (SLOT CONTROLLER)
# ==============================================================================
class SlotController:
    """Điều khiển logic và trạng thái của từng dòng trong danh sách 10 tài khoản."""

    def __init__(self, slot_idx: int, app: 'DashboardApp', default_profile: int = 1):
        self.slot_idx = slot_idx
        self.app = app
        self.profile_index = default_profile

        self.assigned_pid: Optional[int] = None
        self.char_name = "---"
        self.last_known_char_name = ""
        self.server_num: Optional[int] = None
        self.server_name: str = "---"
        self.level = "---"
        self.coords = "--,--"
        self.status = tr("idle")
        self.auto_requested = False

        self.engine: Optional[MegDirectEngine] = None
        self.worker: Optional[AutoTrainWorker] = None
        self.last_sync_time = 0.0

        # Cấu hình Moss Merchant riêng cho Slot này
        self.moss_enabled: bool = True
        self.moss_category: int = 0
        self.moss_delay_ms: int = 1000
        self.moss_max_rolls: int = 0
        self.moss_max_junk_level: int = 6
        self.moss_ignore_junk_type: bool = False
        self.moss_auto_clean: bool = True
        self.moss_clean_equipment_trash: bool = True
        self.moss_sell_excellent: bool = True
        self._moss_last_sell_fallback_ts: float = 0.0
        self._moss_last_sell_had_progress: bool = True
        self._moss_resume_train_on_exit: bool = True
        self._moss_moving_to_npc: bool = False
        self._moss_start_lock = threading.Lock()
        self.moss_rolls_count: int = 0
        self.moss_running: bool = False
        self.moss_worker_thread: Optional[threading.Thread] = None
        self.moss_paused_worker: bool = False
        self.moss_initial_slots: set = set()
        self.moss_rolled_slots: set = set()

        # Cấu hình Double Goer (Mirror) riêng cho Slot này
        self.mirror_enabled: bool = True
        self.mirror_running: bool = False
        self.mirror_worker_thread: Optional[threading.Thread] = None
        self.mirror_sniping: bool = False
        self.mirror_snipe_thread: Optional[threading.Thread] = None
        self._mirror_lock = threading.Lock()
        self.resume_auto_train_after_mirror: bool = False
        self._mirror_dungeon_running: bool = False

        # Điểm Point & Master Point đọc từ RAM/Engine
        self.points: int = 0
        self.master_points: int = 0
        self.class_id: int = -1
        self.class_code: str = ""

        # Cấu hình Devil Square & Auto Reset & Point riêng cho Slot này
        self.auto_devil: bool = False
        self.devil_min_resets: int = 0
        self.devil_max_resets: int = 9999
        self.devil_ticket_type: str = "auto"
        self.current_resets: int = 0
        self.auto_reset: bool = False
        self.auto_add_point: bool = False
        self.reset_level: int = 400
        self.stat_mode: str = "auto_class"
        self.custom_class: str = ""
        self.stat_ratio: Dict[str, float] = {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0}
        self.spot_map: str = "Lorencia"
        self.current_map: str = "---"
        self.spot_x: int = 125
        self.spot_y: int = 125
        self.auto_repair: bool = True
        self.auto_clean_trash: bool = True

        try:
            evt_cfgs = ConfigPersistenceManager.load_event_configs()
            if self.slot_idx in evt_cfgs:
                s_evt = evt_cfgs[self.slot_idx]
                self.auto_devil = bool(s_evt.get("auto_devil", False))
                self.devil_min_resets = int(s_evt.get("devil_min_resets", 0))
                self.devil_max_resets = int(s_evt.get("devil_max_resets", 9999))
                if self.devil_max_resets <= 0:
                    self.devil_max_resets = 9999
                self.devil_ticket_type = str(s_evt.get("devil_ticket_type", "auto"))
                self.auto_reset = bool(s_evt.get("auto_reset", False))
                self.auto_add_point = bool(s_evt.get("auto_add_point", False))
                self.reset_level = int(s_evt.get("reset_level", 400))
                self.stat_mode = str(s_evt.get("stat_mode", "auto_class"))
                self.custom_class = str(s_evt.get("custom_class", ""))
                if isinstance(s_evt.get("stat_ratio"), dict):
                    self.stat_ratio = s_evt["stat_ratio"]
                if "respawn_delay" in s_evt:
                    self.respawn_delay = max(3.0, float(s_evt["respawn_delay"]))
        except Exception:
            pass

        if not hasattr(self, "respawn_delay"):
            self.respawn_delay = 15.0
            try:
                p_cfg = ConfigPersistenceManager.load_single_profile(self.profile_index)
                if "respawn_delay" in p_cfg:
                    self.respawn_delay = max(3.0, float(p_cfg["respawn_delay"]))
            except Exception:
                pass

    def set_profile(self, profile_idx: int):
        """Thay đổi Profile và lưu ngay vào file JSON."""
        old_idx = self.profile_index
        new_idx = max(1, min(10, int(profile_idx)))
        if old_idx == new_idx:
            return
        self.profile_index = new_idx
        ConfigPersistenceManager.save_slot_assignment(self.slot_idx, self.profile_index)
        cfg = ConfigPersistenceManager.load_single_profile(self.profile_index)
        if "respawn_delay" in cfg:
            self.respawn_delay = max(3.0, float(cfg["respawn_delay"]))

        # Nếu đang chạy Auto, nạp config mới từ file và update worker trực tiếp
        if self.worker and self.worker.running:
            if hasattr(self.worker, 'update_config'):
                self.worker.update_config(cfg)
            self.app.log_message(
                f"[Slot {self.slot_idx:02d}] Chuyển cấu hình trực tiếp: C{old_idx} -> C{self.profile_index}. Re-routing ngay!",
                "SUCCESS"
            )
            self.set_status(tr("running", n=self.profile_index))

    def is_auto_running(self) -> bool:
        """Kiểm tra slot này có đang chạy Auto hay không."""
        return bool((self.worker and self.worker.running) or self.auto_requested)

    def attach_pid(self, pid: int, auto_attach: bool = True) -> bool:
        """Kết nối tới Game PID."""
        if not pid or not psutil.pid_exists(pid):
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Tiến trình MEGAMU (PID {pid}) không tồn tại hoặc đã đóng!", "WARNING")
            self.set_status(tr("game_closed"))
            return False

        # Nếu đang gán PID khác thì dọn dẹp PID cũ
        if self.assigned_pid and self.assigned_pid != pid:
            old_p = self.assigned_pid
            if MegDirectEngine:
                MegDirectEngine.release_engine(old_p)
            self.engine = None

        self.assigned_pid = pid

        # Nạp tức thì tên nhân vật và level từ tiêu đề cửa sổ / RAM để hiển thị ngay lập tức
        title = self.app.detected_games.get(pid, "")
        t_name = character_name_from_window_title(title)
        if not t_name:
            try:
                from meg_navigator import ProcessMemoryReader
                t_name = ProcessMemoryReader.read_character_name(pid) or ""
            except Exception:
                pass
        if t_name:
            self.char_name = t_name
            self.last_known_char_name = t_name

        t_srv = server_from_window_title(title)
        if not t_srv:
            try:
                from meg_navigator import ProcessMemoryReader
                if hasattr(ProcessMemoryReader, "read_character_server"):
                    t_srv = ProcessMemoryReader.read_character_server(pid)
            except Exception:
                pass
        if t_srv:
            self.server_num = t_srv
            self.server_name = f"Sv{t_srv}"

        try:
            from meg_navigator import ProcessMemoryReader, MAP_CATALOG
            t_lvl = ProcessMemoryReader._fallback_level_from_title(pid) or ProcessMemoryReader.read_character_level(pid)
            if t_lvl:
                self.level = str(t_lvl)
            live = ProcessMemoryReader.read_live_state(pid)
            if live:
                if live[1] and live[1] != "Unknown":
                    self.current_map = live[1]
                elif live[0] is not None and live[0] >= 0:
                    self.current_map = MAP_CATALOG.get(live[0], f"World {live[0]}")
                if live[2] is not None and live[3] is not None and (live[2] > 0 or live[3] > 0):
                    self.coords = f"{live[2]},{live[3]}"
        except Exception:
            pass

        self.app.update_slot_ui_telemetry(self.slot_idx, self.char_name, self.level, self.coords, server=self.server_name)

        if MegDirectEngine:
            self.engine = MegDirectEngine.get_engine(pid)
            if auto_attach and not self.engine.is_ready:
                def _bg_attach():
                    try:
                        ok = self.engine.attach()
                        if ok:
                            self.set_status(tr("status_connected"))
                            self.app.log_message(f"[Slot {self.slot_idx:02d}] Kết nối thành công MEGAMU (PID {pid}).", "SUCCESS")
                        else:
                            self.set_status(tr("status_connected"))
                            self.app.log_message(f"[Slot {self.slot_idx:02d}] Kết nối MEGAMU (PID {pid}) qua chế độ RAM telemetry.", "INFO")
                    except Exception:
                        pass
                threading.Thread(target=_bg_attach, daemon=True).start()
            elif self.engine.is_ready:
                self.set_status(tr("status_connected"))
            else:
                self.set_status("⏳ Khởi tạo...")
        else:
            self.set_status(tr("status_connected"))
        return True

    def reconnect_game(self) -> bool:
        """
        Kết nối lại thông minh cho Slot khi bị mất kết nối hoặc game mở lại:
        1. Quét mới tiến trình qua self.app.refresh_games().
        2. Nếu self.assigned_pid còn tồn tại trên Windows -> Kết nối lại PID này.
        3. Nếu self.assigned_pid đã chết hoặc chưa gán:
           - Dọn dẹp engine cũ của PID chết.
           - Tìm trong các PID chưa được gán cho slot khác:
             + Tìm theo tên nhân vật (self.last_known_char_name hoặc self.char_name).
             + Nếu không có tên trùng khớp, lấy PID trống đầu tiên.
           - Gán PID mới, attach, cập nhật UI và dropdown.
        """
        self.app.refresh_games()
        living_games = self.app.detected_games

        # Trường hợp 1: PID hiện tại vẫn còn sống
        if self.assigned_pid and psutil.pid_exists(self.assigned_pid):
            if MegDirectEngine:
                if self.engine:
                    ok = self.engine.reconnect()
                else:
                    self.engine = MegDirectEngine.get_engine(self.assigned_pid)
                    ok = self.engine.attach()
            else:
                ok = True

            self.sync_telemetry()
            self.set_status(tr("status_connected"))
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Đã kết nối lại thành công MEGAMU (PID {self.assigned_pid}).", "SUCCESS")
            return True

        # Trường hợp 2: PID hiện tại đã chết hoặc rỗng -> Tìm kiếm PID mới
        old_pid = self.assigned_pid
        if old_pid and MegDirectEngine:
            MegDirectEngine.release_engine(old_pid)
        self.engine = None
        self.assigned_pid = None

        # Lấy danh sách PID đã được các slot khác gán (chỉ tính PID còn sống)
        other_assigned_pids = {
            c.assigned_pid for c in self.app.controllers
            if c != self and c.assigned_pid and psutil.pid_exists(c.assigned_pid)
        }
        available_pids = [p for p in living_games.keys() if p not in other_assigned_pids]

        if not available_pids:
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Không tìm thấy tiến trình MEGAMU mới nào đang chạy để kết nối lại.", "WARNING")
            self.set_status(tr("game_closed"))
            return False

        # Tìm kiếm theo tên nhân vật trước đó
        target_name = (self.last_known_char_name or (self.char_name if self.char_name != "---" else "")).strip().lower()
        matched_pid = None

        if target_name:
            for cand_pid in available_pids:
                cand_title = living_games.get(cand_pid, "")
                cand_name = character_name_from_window_title(cand_title)
                if not cand_name:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        cand_name = ProcessMemoryReader.read_character_name(cand_pid) or ""
                    except Exception:
                        pass
                if cand_name and cand_name.strip().lower() == target_name:
                    matched_pid = cand_pid
                    break

        if matched_pid is None:
            matched_pid = available_pids[0]

        ok = self.attach_pid(matched_pid)
        if ok:
            el = self.app.slot_ui_elements.get(self.slot_idx)
            if el and el.get("proc_var"):
                title = living_games.get(matched_pid, "")
                cname = character_name_from_window_title(title) or self.char_name
                disp = f"{cname} ({matched_pid})" if (cname and cname != "---") else f"MEGAMU ({matched_pid})"
                el["proc_var"].set(disp)

            self.app.update_header_stats()
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Tự động nhận diện và kết nối lại MEGAMU (PID {matched_pid}) thành công!", "SUCCESS")
            return True
        return False

    reconnect_if_needed = reconnect_game

    def send_auto_login(self, server: int = 1, account: str = "", character: str = "", password: str = "") -> bool:
        """Gửi lệnh AutoLogin native vào client MEGAMU được gán cho Slot này."""
        if not self.engine or not self.engine.is_ready:
            if self.assigned_pid and psutil.pid_exists(self.assigned_pid):
                self.attach_pid(self.assigned_pid)
        if self.engine and self.engine.is_ready:
            res = self.engine.auto_login(server=server, account=account, character=character, password=password)
            if res.get("ok"):
                self.app.log_message(f"[Slot {self.slot_idx:02d}] Đã gửi AutoLogin thành công: Server {server}, Acc '{account}', NV '{character}'", "SUCCESS")
                return True
            else:
                self.app.log_message(f"[Slot {self.slot_idx:02d}] AutoLogin thất bại: {res}", "WARNING")
        return False

    def detach(self):
        """Ngắt kết nối."""
        self.stop_moss(resume_train=False)
        if hasattr(self, "stop_mirror_auto"):
            self.stop_mirror_auto()
        if hasattr(self, "stop_mirror_turbo_sniping"):
            self.stop_mirror_turbo_sniping()
        self.stop_auto(reason="Người dùng ngắt kết nối slot hoặc đổi gán game", trigger_by="MANUAL")
        old_pid = self.assigned_pid
        self.assigned_pid = None
        self.char_name = "---"
        self.level = "---"
        self.coords = "--,--"
        self.server_name = "---"
        self.server_num = None
        self._last_synced_telemetry = None
        self.set_status(tr("idle"))
        if MegDirectEngine and old_pid:
            MegDirectEngine.release_engine(old_pid)
        self.engine = None

    def start_auto(self) -> bool:
        if getattr(self.app, "is_update_mandatory", False):
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Không thể chạy: Có bản cập nhật mới bắt buộc! Vui lòng cập nhật chương trình.", "ERROR")
            self.set_auto(False)
            self.app.open_update_dialog()
            return False

        if license_client and not license_client.is_license_valid():
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Không thể chạy: Bản quyền chưa kích hoạt hoặc đã hết hạn!", "ERROR")
            self.set_auto(False)
            return False

        if license_client and not license_client.has_license_module("train"):
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Không thể chạy: Bản quyền chưa kích hoạt Module Train Auto!", "ERROR")
            self.set_auto(False)
            return False

        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            # Tự động thử kết nối lại nếu có game đang mở
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Game đang mất kết nối. Đang tự động kết nối lại...", "INFO")
            ok_reconn = self.reconnect_game()
            if not ok_reconn:
                self.set_status(tr("game_closed"))
                self.set_auto(False)
                return False

        # Tự động đồng bộ nếu người dùng vừa sửa ở Tab Editor
        if hasattr(self.app, 'save_editor_to_file'):
            try:
                self.app.save_editor_to_file(silent=True)
            except Exception:
                pass

        # Đọc cấu hình tươi mới 100% từ file đĩa JSON!
        cfg = ConfigPersistenceManager.load_single_profile(self.profile_index)
        cfg["auto_devil"] = self.auto_devil
        cfg["devil_min_resets"] = self.devil_min_resets
        cfg["devil_max_resets"] = self.devil_max_resets
        cfg["devil_ticket_type"] = getattr(self, "devil_ticket_type", "auto")
        cfg["resets"] = self.current_resets
        cfg["auto_reset"] = self.auto_reset
        cfg["auto_add_point"] = self.auto_add_point
        cfg["reset_level"] = self.reset_level
        cfg["stat_mode"] = self.stat_mode
        cfg["custom_class"] = self.custom_class
        cfg["stat_ratio"] = self.stat_ratio
        cfg["respawn_delay"] = getattr(self, "respawn_delay", cfg.get("respawn_delay", 15.0))
        cfg["class_profiles"] = ConfigPersistenceManager.load_class_stat_profiles()
        stages = cfg.get("stages", [])
        if not stages:
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Config {self.profile_index} chưa thiết lập chặng!", "ERROR")
            self.set_auto(False)
            return False

        stage_summary = "; ".join([
            f"C{i+1}:Lv{s.get('min_level')}-{s.get('max_level')} {s.get('map_name')}({s.get('x')},{s.get('y')})"
            for i, s in enumerate(stages)
        ])
        self.app.log_message(
            f"[Slot {self.slot_idx:02d}] BẬT AUTO C{self.profile_index} ({len(stages)} chặng): {stage_summary}",
            "SUCCESS"
        )

        def worker_log(msg, lvl="INFO"):
            self.app.log_message(f"[Slot {self.slot_idx:02d}] {msg}", lvl)

        def worker_progress(st, _):
            self.set_status(st)

        self.worker = AutoTrainWorker(
            pid=self.assigned_pid,
            stages=stages,
            log_callback=worker_log,
            progress_callback=worker_progress,
            coords_callback=lambda px, py: self.on_worker_coords(px, py),
            config=cfg,
            slot_idx=self.slot_idx
        )
        self.worker.start()
        self.auto_requested = True
        self.set_auto(True)
        self.set_status(tr("running", n=self.profile_index))
        return True

    def stop_auto(self, reason: str = "Người dùng chủ động tắt Auto", trigger_by: str = "MANUAL"):
        worker = self.worker
        self.worker = None
        was_auto = self.auto_requested
        self.auto_requested = False
        self.set_auto(False)

        if self.assigned_pid and psutil.pid_exists(self.assigned_pid):
            self.set_status(tr("status_connected"))
        else:
            self.set_status(tr("idle"))

        # Ghi log chi tiết nếu slot thực sự đang chạy auto
        if was_auto or worker:
            record_auto_stop_log(
                slot_idx=self.slot_idx,
                pid=self.assigned_pid,
                char_name=self.char_name,
                trigger_type=trigger_by,
                reason=reason,
                coords=self.coords,
                level=str(self.level)
            )

            prefix = "🛑 [NGƯỜI DÙNG DỪNG]" if trigger_by.upper() == "MANUAL" else "⚠️ [HỆ THỐNG TỰ DỪNG]"
            log_level = "WARNING" if trigger_by.upper() == "MANUAL" else "ERROR"
            self.app.log_message(
                f"[Slot {self.slot_idx:02d}] {prefix} {reason} (NV: '{self.char_name}', PID: {self.assigned_pid or 'N/A'}).",
                log_level
            )

        # Chạy dọn dẹp worker thread và engine trong background để KHÔNG BAO GIỜ làm đơ (Not Responding) giao diện UI!
        def _stop_cleanup():
            if worker:
                try:
                    worker.stop(reason=reason)
                except Exception:
                    pass
            eng = self.engine
            if eng and getattr(eng, "is_ready", False):
                try:
                    eng.stop_helper()
                    eng.cancel_move()
                except Exception:
                    pass

        threading.Thread(target=_stop_cleanup, daemon=True).start()

    def is_in_mirror_or_entered_current_event(self, check_engine: bool = True) -> bool:
        """Kiểm tra Slot đang snipe/đánh Mirror hoặc đã vào được Mirror trong khung giờ hiện tại (:10-:25)."""
        if getattr(self, "_mirror_dungeon_running", False) or getattr(self, "mirror_sniping", False):
            return True
        now = datetime.now()
        cur_hour_key = now.strftime("%Y-%m-%d_%H")
        if getattr(self, "_last_mirror_entered_hour_key", "") == cur_hour_key and now.minute < 25:
            return True
        if check_engine and self.assigned_pid and psutil.pid_exists(self.assigned_pid):
            try:
                eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
                if eng and eng.is_ready and eng.is_mirror_event_map():
                    self._last_mirror_entered_hour_key = cur_hour_key
                    return True
            except Exception:
                pass
        return False

    def _pause_train_for_mirror(self, reason: str = ""):
        """Tạm dừng AutoTrain cho Slot khi sự kiện Mirror bắt đầu."""
        with self._mirror_lock:
            if self.auto_requested or (self.worker and self.worker.running):
                self.resume_auto_train_after_mirror = True
                if self.worker and hasattr(self.worker, "pause_for_event"):
                    self.worker.pause_for_event(reason)

    def _resume_train_after_mirror(self, reason: str = ""):
        """Khôi phục AutoTrain cho Slot sau khi sự kiện Mirror kết thúc hoặc hết thời gian chờ."""
        with self._mirror_lock:
            if self.resume_auto_train_after_mirror:
                self.resume_auto_train_after_mirror = False
                if self.worker and hasattr(self.worker, "resume_from_event"):
                    self.worker.resume_from_event(reason)
                if hasattr(self, "start_auto") and not (self.worker and getattr(self.worker, "running", False)):
                    threading.Thread(target=self.start_auto, daemon=True).start()

    def toggle_auto(self):
        if self.auto_requested or (self.worker and self.worker.running):
            self.stop_auto(reason="Người dùng bấm nút Tắt Auto trên dòng tài khoản", trigger_by="MANUAL")
        else:
            threading.Thread(target=self.start_auto, daemon=True).start()

    def set_status(self, text: str):
        self.status = text
        self.app.update_slot_ui_status(self.slot_idx, text)

    def set_auto(self, is_on: bool):
        self.auto_requested = is_on
        self.app.update_slot_ui_auto(self.slot_idx, is_on)

    def on_worker_coords(self, px: int, py: int):
        """Nhận tọa độ trực tiếp từ worker luồng di chuyển và stream ngay lên UI in-place (Zero-Lag)."""
        c_str = f"{px},{py}"
        if self.coords != c_str:
            self.coords = c_str
            self.app.stream_slot_coords(self.slot_idx, c_str, self.server_name)

    def sync_telemetry(self):
        """Đọc RAM thông tin nhân vật hiển thị lên bảng."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            if self.assigned_pid:
                p_closed = self.assigned_pid
                c_closed = self.char_name
                if self.char_name and self.char_name != "---":
                    self.last_known_char_name = self.char_name
                self.set_status(tr("game_closed"))
                self.char_name = "---"
                self.level = "---"
                self.coords = "--,--"
                self.server_name = "---"
                self.server_num = None
                self.current_map = "---"
                self._last_synced_telemetry = None
                self.app.update_slot_ui_telemetry(self.slot_idx, "---", "---", "--,--", points=0, class_code="", server="---")
                if MegDirectEngine:
                    MegDirectEngine.release_engine(p_closed)
                self.engine = None
                if self.auto_requested or self.worker:
                    self.stop_auto(
                        reason=f"Tiến trình game MEGAMU.exe (PID {p_closed} - {c_closed}) đã bị đóng hoặc bị văng/crash!",
                        trigger_by="SYSTEM"
                    )
            return

        p_info = None
        if self.engine:
            try:
                p_info = self.engine.get_player_info(max_age=1.5, allow_blocking=False)
            except Exception:
                pass

        # Fallback đọc trực tiếp RAM nếu engine chưa có thông tin
        if not p_info:
            try:
                from meg_navigator import ProcessMemoryReader
                live = ProcessMemoryReader.read_live_state(self.assigned_pid)
                lvl = ProcessMemoryReader.read_character_level(self.assigned_pid)
                p_info = {
                    "level": lvl or 0,
                    "tileX": live[2] if live and live[2] is not None else 0,
                    "tileY": live[3] if live and live[3] is not None else 0,
                    "mapId": live[0] if live and live[0] is not None else -1,
                    "mapName": live[1] if live and live[1] else "",
                }
            except Exception:
                pass

        # Lấy tên nhân vật và server từ window title hoặc ProcessMemoryReader / Engine
        # Tối ưu hóa chống giật: Chỉ quét sâu khi chưa có tên hoặc chưa có server
        need_name = (self.char_name == "---" or not self.char_name)
        need_server = (self.server_name == "---" or not self.server_name or not self.server_num)

        t_name = ""
        if need_name or need_server:
            title = self.app.detected_games.get(self.assigned_pid, "")
            if not title:
                try:
                    from meg_navigator import WindowHelper
                    for p, _, t, _, _ in WindowHelper.get_unity_windows():
                        if p == self.assigned_pid and t:
                            title = t
                            self.app.detected_games[p] = t
                            break
                except Exception:
                    pass

            if need_name:
                t_name = character_name_from_window_title(title)
                if not t_name:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        t_name = ProcessMemoryReader.read_character_name(self.assigned_pid) or ""
                    except Exception:
                        pass
                if t_name:
                    self.char_name = t_name

            if need_server:
                t_srv = server_from_window_title(title)
                if not t_srv and self.engine and hasattr(self.engine, "get_server_code"):
                    try:
                        t_srv = self.engine.get_server_code() or None
                    except Exception:
                        pass
                if not t_srv:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        if hasattr(ProcessMemoryReader, "read_character_server"):
                            t_srv = ProcessMemoryReader.read_character_server(self.assigned_pid)
                    except Exception:
                        pass
                if t_srv:
                    self.server_num = t_srv
                    self.server_name = f"Sv{t_srv}"

        if p_info:
            p_name = p_info.get("name", "")
            p_lvl = p_info.get("level", 0)
            px = p_info.get("tileX", p_info.get("x", 0))
            py = p_info.get("tileY", p_info.get("y", 0))

            if px == 0 and py == 0:
                try:
                    from meg_navigator import ProcessMemoryReader
                    live = ProcessMemoryReader.read_live_state(self.assigned_pid)
                    if live and live[2] is not None and live[3] is not None and (live[2] > 0 or live[3] > 0):
                        px, py = live[2], live[3]
                        p_info["tileX"] = px
                        p_info["tileY"] = py
                except Exception:
                    pass

            if p_name:
                self.char_name = p_name
            elif t_name:
                self.char_name = t_name

            if p_lvl > 0:
                self.level = str(p_lvl)
            elif self.level == "---":
                try:
                    from meg_navigator import ProcessMemoryReader
                    t_lvl = ProcessMemoryReader._fallback_level_from_title(self.assigned_pid)
                    if t_lvl:
                        self.level = str(t_lvl)
                except Exception:
                    pass

            if px > 0 or py > 0:
                c_str = f"{px},{py}"
                if self.coords != c_str:
                    self.coords = c_str
                    self.app.stream_slot_coords(self.slot_idx, c_str, self.server_name)

            # Cập nhật bản đồ thực tế nhân vật đang đứng
            p_map_id = p_info.get("mapId", -1)
            p_map_name = p_info.get("mapName", "")
            if p_map_name and p_map_name != "Unknown":
                self.current_map = p_map_name
            elif p_map_id is not None and p_map_id >= 0:
                try:
                    from meg_navigator import MAP_CATALOG
                    self.current_map = MAP_CATALOG.get(int(p_map_id), f"World {p_map_id}")
                except Exception:
                    pass
            else:
                try:
                    from meg_navigator import ProcessMemoryReader, MAP_CATALOG
                    live = ProcessMemoryReader.read_live_state(self.assigned_pid)
                    if live:
                        if live[1] and live[1] != "Unknown":
                            self.current_map = live[1]
                        elif live[0] is not None and live[0] >= 0:
                            self.current_map = MAP_CATALOG.get(live[0], f"World {live[0]}")
                except Exception:
                    pass

            if "points" in p_info:
                try:
                    self.points = int(p_info.get("points", 0))
                except Exception:
                    pass
            if "masterPoints" in p_info:
                try:
                    self.master_points = int(p_info.get("masterPoints", 0))
                except Exception:
                    pass
            if "classId" in p_info:
                try:
                    cid = int(p_info.get("classId", -1))
                    if cid >= 0:
                        self.class_id = cid
                        self.class_code = CLASS_ID_TO_CODE.get(cid, "")
                except Exception:
                    pass
            if "resets" in p_info:
                try:
                    r_val = int(p_info.get("resets", 0))
                    if r_val > 0:
                        self.current_resets = r_val
                except Exception:
                    pass
            else:
                self._reset_check_tick = getattr(self, "_reset_check_tick", 0) + 1
                if getattr(self, "current_resets", 0) <= 0 and self._reset_check_tick % 20 == 0:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        if hasattr(ProcessMemoryReader, "read_character_resets"):
                            rs_cnt = ProcessMemoryReader.read_character_resets(self.assigned_pid) or 0
                            if rs_cnt > 0:
                                self.current_resets = rs_cnt
                    except Exception:
                        pass

        # Chống lag UI (State Diffing / Cache): Chỉ cập nhật GUI khi dữ liệu thực sự thay đổi!
        telemetry_tuple = (
            self.char_name,
            self.level,
            self.coords,
            self.current_map,
            self.points,
            self.master_points,
            self.class_code,
            self.server_name,
            getattr(self, "current_resets", 0)
        )
        if telemetry_tuple != getattr(self, "_last_synced_telemetry", None):
            self._last_synced_telemetry = telemetry_tuple
            self.app.update_slot_ui_telemetry(
                self.slot_idx,
                self.char_name,
                self.level,
                self.coords,
                points=self.points,
                class_code=self.class_code,
                server=self.server_name,
                resets=getattr(self, "current_resets", 0)
            )

    def start_moss(self) -> bool:
        """Kích hoạt Auto Quay Moss cho riêng slot này theo cấu hình đã cài đặt (non-blocking, an toàn luồng)."""
        lock = getattr(self, "_moss_start_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._moss_start_lock = lock

        with lock:
            if self.moss_running:
                return True

            if self.is_in_mirror_or_entered_current_event():
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🛡️ Đã vào sự kiện Mirror khung giờ này — bỏ qua quay Moss để tiếp tục Auto Train."
                ))
                return False

            if license_client and not license_client.has_license_module("moss"):
                self.app.after(0, lambda s=self.slot_idx: self.app.append_moss_log(
                    f"[Slot {s:02d}] ❌ Bản quyền chưa kích hoạt Module Moss Merchant!"
                ))
                return False

            if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                self.app.after(0, lambda s=self.slot_idx: self.app.append_moss_log(
                    f"[Slot {s:02d}] ⚠️ Chưa kết nối Game hoặc Game đã thoát!"
                ))
                return False

            eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
            if not eng:
                self.app.after(0, lambda s=self.slot_idx: self.app.append_moss_log(
                    f"[Slot {s:02d}] ❌ Không tìm thấy Direct Engine!"
                ))
                return False

            self.moss_running = True
            self._moss_sell_escalated = False
            self._moss_last_sell_fallback_ts = 0.0
            self._moss_last_sell_had_progress = True
            self._moss_resume_train_on_exit = True

        self.app.after(0, lambda s=self.slot_idx: self.app.update_moss_slot_ui_state(s, is_running=True))
        cat_name = self.app.get_moss_cat_name(self.moss_category)
        self.app.after(0, lambda s=self.slot_idx, c=self.char_name, cn=cat_name, d=self.moss_delay_ms: self.app.append_moss_log(
            f"[Slot {s:02d} - {c}] ▶️ BẮT ĐẦU AUTO QUAY: {cn} | Delay {d}ms"
        ))

        def _worker():
            try:
                # 0. Nếu luồng move_to_moss_elbeland (chạy trước giờ mở 15-30s) đang di chuyển -> chờ tối đa 8s để tránh 2 luồng đè nhau
                if getattr(self, "_moss_moving_to_npc", False):
                    t_wait_mv = time.time()
                    while self.moss_running and getattr(self, "_moss_moving_to_npc", False) and (time.time() - t_wait_mv < 8.0):
                        time.sleep(0.2)
                    if not self.moss_running:
                        return

                if not eng.is_ready:
                    eng.attach()

                if self.is_in_mirror_or_entered_current_event():
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] 🛡️ Đang/đã vào Mirror khung giờ này — không di chuyển tới Moss."
                    ))
                    return

                # 1. Tạm dừng Auto Train nếu đang chạy để tránh xung đột di chuyển / giữ bãi
                if self.worker or self.auto_requested:
                    self.moss_paused_worker = True
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⏸️ Tạm dừng Auto Train để quay Moss..."
                    ))
                    self.stop_auto("Tạm dừng Auto Train để quay Moss", trigger_by="EVENT")
                    time.sleep(0.3)

                # 2. Tắt MuHelper nếu đang bật để không gây gián đoạn
                if eng.is_ready and eng.is_helper_active(force_refresh=True):
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚔️ Đang tạm tắt MuHelper..."
                    ))
                    eng.stop_helper()
                    time.sleep(0.2)

                _run_moss_loop()
            except Exception as e_worker:
                self.app.after(0, lambda s=self.slot_idx, err=e_worker: self.app.append_moss_log(
                    f"[Slot {s:02d}] ❌ Lỗi ngoài dự kiến trong vòng lặp Auto Moss: {err}"
                ))
            finally:
                self.moss_running = False
                if eng and eng.is_ready:
                    try:
                        eng.reset_moss_ui(self.moss_category)
                        eng.close_moss()
                        eng.unlock_character_and_inventory()
                    except Exception:
                        pass
                self.app.after(0, lambda s=self.slot_idx: self.app.update_moss_slot_ui_state(s, is_running=False))

                # Khôi phục Auto Train DUY NHẤT sau khi _run_moss_loop() (và mọi phiên bán NPC) đã thoát hoàn toàn
                if getattr(self, "moss_paused_worker", False):
                    self.moss_paused_worker = False
                    should_resume = bool(getattr(self, "_moss_resume_train_on_exit", True))
                    if should_resume and self.assigned_pid and getattr(self.app, "running", True):
                        def _resume_train():
                            if not self.assigned_pid or not getattr(self.app, "running", True):
                                return
                            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔄 Tự động khôi phục Auto Train quay lại bãi train...")
                            self.start_auto()
                        self.app.after(600, _resume_train)

        def _run_moss_loop():
            consecutive_fails = 0

            # 0. Kiểm tra nếu bảng Moss đã được người dùng mở sẵn thủ công trong game -> Nhận diện ngay lập tức!
            if eng and eng.is_moss_open() and eng.is_moss_ready():
                c_str = self.app.get_moss_cat_name(self.moss_category)
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, cs=c_str: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🎯 Phát hiện bảng Moss ({cs}) ĐÃ MỞ SẴN trên màn hình! Bỏ qua tương tác NPC, bắt đầu quay..."
                ))
                try:
                    eng.reset_moss_ui(self.moss_category)
                except Exception:
                    pass
                npc_ready = True
            else:
                # 1. Quét chờ NPC Moss xuất hiện thực tế quanh Elbeland (22, 225) trước khi mở bảng
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🔍 Đang quét tìm NPC Moss thực tế tại Elbeland (22, 225)..."
                ))

                npc_ready = False
                wait_ticks = 0
                while self.moss_running:
                    if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                        self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Game MEGAMU đã thoát! Dừng quay."))
                        break

                    # Nếu trong lúc chờ, Server đã mở bảng Moss thật (hoặc người chơi mở sẵn)
                    if eng and eng.is_moss_open() and eng.is_moss_ready():
                        c_str = self.app.get_moss_cat_name(self.moss_category)
                        self.app.after(0, lambda s=self.slot_idx, c=self.char_name, cs=c_str: self.app.append_moss_log(
                            f"[Slot {s:02d} - {c}] 🎯 Bảng Moss ({cs}) đã được mở từ Server! Bắt đầu quay..."
                        ))
                        try:
                            eng.reset_moss_ui(self.moss_category)
                        except Exception:
                            pass
                        npc_ready = True
                        break

                    npc_info = eng.find_moss_npc() if eng else None
                    if npc_info and npc_info.get("found"):
                        # Bảo đảm nhân vật đứng sát NPC Moss (<= 3 ô) trước khi gửi lệnh C1:30
                        self._ensure_near_moss_npc(eng, npc_info=npc_info, max_dist=3.0)
                        if not self.moss_running:
                            break
                        # Tự động tương tác NPC Moss thật để Server mở bảng Moss và nạp Category
                        interact_res = eng.interact_moss_npc(self.moss_category) if eng else None
                        if interact_res and interact_res.get("success"):
                            n_name = interact_res.get("name", "Moss The Gambler")
                            n_idx = interact_res.get("index", "?")
                            n_x = interact_res.get("x", 22)
                            n_y = interact_res.get("y", 225)
                            c_str = self.app.get_moss_cat_name(self.moss_category)
                            # Chờ Server phản hồi gói C2:30 và hoàn tất nạp danh sách Category (tối đa 2.5s)
                            opened_by_server = False
                            for _ in range(25):
                                if not self.moss_running:
                                    break
                                if eng and eng.is_moss_ready():
                                    opened_by_server = True
                                    break
                                time.sleep(0.1)
                            if opened_by_server:
                                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=n_name, i=n_idx, x=n_x, y=n_y, cs=c_str: self.app.append_moss_log(
                                    f"[Slot {s:02d} - {c}] 🎯 NPC {n} tại ({x},{y}, ID: {i}) đã mở bảng Moss ({cs}) từ Server! Bắt đầu quay..."
                                ))
                                npc_ready = True
                                time.sleep(0.25)
                                break
                            else:
                                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=n_name, x=n_x, y=n_y: self.app.append_moss_log(
                                    f"[Slot {s:02d} - {c}] ⚠️ Đã gửi lệnh mở NPC {n} ({x},{y}) nhưng Server chưa mở bảng Moss, đang tiến lại gần & thử lại..."
                                ))
                        else:
                            err_msg = interact_res.get("error", "Unknown") if interact_res else "None"
                            self.app.after(0, lambda s=self.slot_idx, err=err_msg: self.app.append_moss_log(
                                f"[Slot {s:02d}] ⚠️ Đã phát hiện NPC Moss nhưng click tương tác chưa thành công ({err}), đang thử lại..."
                            ))
                    else:
                        # Kiểm tra bản đồ & khoảng cách tới Elbeland (22, 225) ở lần đầu và định kỳ mỗi 12 ticks (~6s)
                        if (wait_ticks == 0 or wait_ticks % 12 == 0) and eng:
                            try:
                                self._ensure_near_moss_npc(eng, npc_info=None, max_dist=3.0)
                            except Exception:
                                pass

                        wait_ticks += 1
                        if wait_ticks % 10 == 0:
                            self.app.after(0, lambda s=self.slot_idx: self.app.append_moss_log(
                                f"[Slot {s:02d}] ⏳ NPC Moss chưa xuất hiện. Vẫn đang tiếp tục chờ NPC spawn để tự mở bảng..."
                            ))

                    time.sleep(0.5)

            if not self.moss_running or not npc_ready:
                self.moss_running = False
                self.app.after(0, lambda s=self.slot_idx: self.app.update_moss_slot_ui_state(s, is_running=False))
                return

            # Snapshot các ô đồ đang có sẵn trước khi bắt đầu quay để bảo vệ tuyệt đối
            self.moss_initial_slots = set()
            self.moss_rolled_slots = set()
            if eng and eng.is_ready:
                try:
                    clean_equip = bool(getattr(self, "moss_clean_equipment_trash", True))
                    # Nếu clean_equipment_trash bật: dùng category=-1 để các ô rác quần áo/vũ khí không bị lock vào protected_slots
                    snap_cat = -1 if clean_equip else self.moss_category
                    init_inv = eng.get_inventory_summary(
                        category=snap_cat,
                        max_junk_level=int(getattr(self, "moss_max_junk_level", 6) or 6),
                        clean_equipment_trash=clean_equip
                    )
                    if init_inv and not init_inv.get("error"):
                        all_initial_items = init_inv.get("keptSlots", []) + init_inv.get("junkSlots", [])
                        for item in all_initial_items:
                            s_num = item.get("slot")
                            if s_num is not None:
                                self.moss_initial_slots.add(int(s_num))
                        if self.moss_initial_slots:
                            self.app.after(0, lambda s=self.slot_idx, n=len(self.moss_initial_slots): self.app.append_moss_log(
                                f"[Slot {s:02d} - {self.char_name}] 🛡️ Đã kích hoạt vùng bảo vệ an toàn: {n} món đồ có sẵn trong hòm đồ sẽ KHÔNG BAO GIỜ bị xóa/bán!"
                            ))
                except Exception:
                    pass

            while self.moss_running:
                if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Game MEGAMU đã thoát! Dừng quay."))
                    break

                # Xác định dung lượng ô tối thiểu theo danh mục (Cung/Kiếm/Gậy/Chùy/Trượng: 8 ô; Khiên/Giáp: 6 ô; Trang sức: 2 ô)
                cat = int(getattr(self, "moss_category", 0) or 0)
                min_slots_needed = 8 if cat in [0, 1, 2, 3, 4] else (6 if cat in [6, 8] else 2)

                # 1. Proactive auto-clean: Kiểm tra hòm đồ trước khi quay (tái sử dụng làm inv_before để giảm quét RAM)
                inv_reusable_before = None
                clean_equip = bool(getattr(self, "moss_clean_equipment_trash", True))
                sell_exc = bool(getattr(self, "moss_sell_excellent", True))
                eff_cat_clean = -1 if clean_equip else self.moss_category
                eff_max_lvl = 7 if sell_exc else int(getattr(self, "moss_max_junk_level", 6) or 6)

                if self.moss_auto_clean and eng and eng.is_ready:
                    try:
                        inv = eng.get_inventory_summary(
                            category=eff_cat_clean,
                            max_junk_level=eff_max_lvl,
                            clean_equipment_trash=clean_equip,
                            allow_excellent=sell_exc,
                        )
                        if inv and not inv.get("error"):
                            inv_reusable_before = inv
                            eff_free = self._effective_moss_free_slots(inv)
                            actionable_slots = self._extract_actionable_moss_slots(inv)

                            # Nếu Hòm Chính (hoặc tổng hòm) sắp hết chỗ và có đồ rác thực sự mới quay (đã trừ moss_initial_slots)
                            if eff_free < (min_slots_needed + 4) and len(actionable_slots) > 0:
                                inv_reusable_before = None
                                in_safe_elbeland = self._is_moss_safe_zone(eng)
                                if in_safe_elbeland:
                                    # Đứng ở Elbeland safe-zone (NPC Moss) -> bỏ qua thử vứt C1:23 (luôn bị server chặn), đi thẳng ra NPC Rhea/Silvia bán sạch!
                                    self.app.after(0, lambda s=self.slot_idx, f=eff_free, cnt=len(actionable_slots): self.app.append_moss_log(
                                        f"[Slot {s:02d} - {self.char_name}] 💰 Hòm chính sắp đầy (còn {f} ô, {cnt} món rác Moss) -> chạy thẳng ra NPC Rhea bán sạch..."
                                    ))
                                    if self._moss_try_sell_fallback(eng, force_wait_cooldown=True):
                                        time.sleep(0.25)
                                else:
                                    equip_tag = " (kèm quần áo/vũ khí rác)" if clean_equip else ""
                                    self.app.after(0, lambda s=self.slot_idx, f=eff_free, j=len(actionable_slots), eq=equip_tag: self.app.append_moss_log(
                                        f"[Slot {s:02d} - {self.char_name}] 🧹 Hòm đồ sắp đầy (còn {f} ô). Tự động dọn {j} món đồ rác Moss{eq}..."
                                    ))
                                    c_res = eng.clean_inventory_junk(
                                        "auto",
                                        protected_slots=list(self.moss_initial_slots),
                                        category=eff_cat_clean,
                                        include_extended=True,
                                        max_junk_level=eff_max_lvl,
                                        ignore_type_heuristics=bool(getattr(self, "moss_ignore_junk_type", False)),
                                        clean_equipment_trash=clean_equip,
                                        allow_excellent=sell_exc,
                                    )
                                    cleaned = int(c_res.get("cleaned", 0) or 0)
                                    reason = str(c_res.get("reason", "") or "")
                                    dropped_n = int(c_res.get("dropped", 0) or 0)
                                    sold_n = int(c_res.get("sold", 0) or 0)
                                    equip_log = " (+ quần áo, vũ khí rác)" if clean_equip else ""
                                    self.app.after(0, lambda s=self.slot_idx, c=cleaned, d=dropped_n, sl=sold_n, r=reason, eq=equip_log: self.app.append_moss_log(
                                        f"[Slot {s:02d} - {self.char_name}] 🗑️ Đã dọn {c} món rác Moss{eq} (vứt {d}, bán {sl}, kết quả: {r})."
                                    ))
                                    if cleaned == 0 and reason in ("drop_blocked", "merchant_closed", "server_rejected", "send_failed", "no_candidates"):
                                        if reason != "no_candidates":
                                            self._moss_log_disposal_failure(c_res)
                                        self._moss_try_sell_fallback(eng, force_wait_cooldown=True)
                                    time.sleep(0.25)

                                # Quét lại 1 lần duy nhất sau khi dọn/bán và kiểm tra CHỐT CHẶN sạch 100% rác
                                inv = eng.get_inventory_summary(
                                    category=eff_cat_clean,
                                    max_junk_level=eff_max_lvl,
                                    clean_equipment_trash=clean_equip,
                                    allow_excellent=sell_exc,
                                )
                                if inv and not inv.get("error"):
                                    inv_reusable_before = inv
                                    eff_free = self._effective_moss_free_slots(inv)
                                    actionable_slots = self._extract_actionable_moss_slots(inv)

                                # CHỐT CHẶN NGHIÊM NGẶT: Đã đi bán nhưng vẫn còn đồ rác chưa bán sạch -> TUYỆT ĐỐI KHÔNG quay tiếp!
                                if len(actionable_slots) > 0:
                                    self.app.after(0, lambda s=self.slot_idx, rem=len(actionable_slots): self.app.append_moss_log(
                                        f"[Slot {s:02d} - {self.char_name}] ⛔ Vẫn còn {rem} món đồ rác chưa bán sạch hết -> DỪNG quay an toàn (không quay lại NPC Moss khi chưa sạch rác)!"
                                    ))
                                    break

                            # Nếu hòm đồ đã đầy các vật phẩm quý giá (không còn rác bán được) -> Dừng an toàn
                            if eff_free < min_slots_needed and len(actionable_slots) == 0:
                                self.app.after(0, lambda s=self.slot_idx, f=eff_free, req=min_slots_needed, c=cat: self.app.append_moss_log(
                                    f"[Slot {s:02d} - {self.char_name}] ⚠️ Hòm chính chỉ còn {f} ô lẻ và không còn rác Moss bán được (cần tối thiểu {req} ô cho {self.app.get_moss_cat_name(c)}). Tự động dừng quay an toàn!"
                                ))
                                break
                    except Exception:
                        pass

                if eng and not (eng.is_moss_open() and eng.is_moss_ready()):
                    # Bảng Moss chưa mở thật từ Server (hoặc vừa bị đóng) -> tiến gần & tương tác lại NPC Moss thật
                    time.sleep(0.35)
                    if not self.moss_running:
                        break
                    reopened = False
                    try:
                        npc_chk = eng.find_moss_npc()
                        if npc_chk and npc_chk.get("found"):
                            self._ensure_near_moss_npc(eng, npc_info=npc_chk, max_dist=3.0)
                            if not self.moss_running:
                                break
                            eng.interact_moss_npc(self.moss_category, force_reopen=True)
                            for _ in range(25):
                                if not self.moss_running:
                                    break
                                if eng.is_moss_ready():
                                    try:
                                        eng.reset_moss_ui(self.moss_category)
                                    except Exception:
                                        pass
                                    reopened = True
                                    break
                                time.sleep(0.1)
                        else:
                            self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                                f"[Slot {s:02d} - {c}] 🛑 Không còn thấy NPC Moss tại Elbeland (22, 225). Tự động dừng quay an toàn!"
                            ))
                            break
                    except Exception:
                        pass
                    if not reopened:
                        consecutive_fails += 1
                        if consecutive_fails >= 4:
                            self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                                f"[Slot {s:02d} - {c}] ⚠️ Không thể mở lại bảng Moss từ Server sau {consecutive_fails} lần thử. Dừng quay an toàn."
                            ))
                            break
                        time.sleep(0.5)
                        continue

                # Kiểm tra Zen thực tế từ RAM trước khi bấm quay (chỉ áp dụng cho nhóm quay bằng Zen 0 -> 5)
                zen_before = -1
                if eng and eng.is_ready:
                    try:
                        zen_before = eng.get_player_zen()
                    except Exception:
                        zen_before = -1

                if self.moss_category < 6 and zen_before >= 0 and zen_before < 1_000_000:
                    self.app.after(0, lambda s=self.slot_idx, z=zen_before: self.app.append_moss_log(
                        f"[Slot {s:02d} - {self.char_name}] ❌ Không đủ Zen để quay Moss! Hiện có: {z:,} Zen (Cần tối thiểu 1.000.000 Zen). Dừng quay an toàn."
                    ))
                    break

                # Tái sử dụng inv_before từ bước Proactive Clean (chỉ quét mới nếu chưa có) để giảm tải IL2CPP
                inv_before = inv_reusable_before
                if inv_before is None and eng and eng.is_ready:
                    try:
                        inv_before = eng.get_inventory_summary(
                            category=eff_cat_clean,
                            max_junk_level=eff_max_lvl,
                            clean_equipment_trash=clean_equip,
                            allow_excellent=sell_exc,
                        )
                    except Exception:
                        pass

                ok = eng.roll_moss(self.moss_category) if eng else False
                if ok:
                    # Multi-channel Polling tối ưu: ưu tiên đọc Zen (<0.1ms) & RewardStorage trước,
                    # chỉ gọi get_inventory_summary() 1 lần khi đã xác nhận hoặc định kỳ fallback để tăng tốc quay trong 5 phút!
                    roll_verified = False
                    new_item_desc = ""

                    def _inspect_new_moss_item():
                        nonlocal roll_verified, new_item_desc
                        if not (eng and eng.is_ready and inv_before):
                            return False
                        try:
                            inv_after = eng.get_inventory_summary(
                                category=eff_cat_clean,
                                max_junk_level=eff_max_lvl,
                                clean_equipment_trash=clean_equip,
                                allow_excellent=sell_exc,
                            )
                            if inv_after and not inv_after.get("error"):
                                b_kept = {item.get("slot"): item for item in inv_before.get("keptSlots", [])}
                                a_kept = {item.get("slot"): item for item in inv_after.get("keptSlots", [])}
                                b_junk = {item.get("slot"): item for item in inv_before.get("junkSlots", [])}
                                a_junk = {item.get("slot"): item for item in inv_after.get("junkSlots", [])}

                                b_all_s = set(b_kept.keys()) | set(b_junk.keys())
                                a_all_s = set(a_kept.keys()) | set(a_junk.keys())
                                found_new = False
                                for ns in (a_all_s - b_all_s):
                                    found_new = True
                                    if ns not in self.moss_initial_slots:
                                        self.moss_rolled_slots.add(ns)

                                for s_idx, itm in a_kept.items():
                                    if s_idx not in b_kept:
                                        roll_verified = True
                                        it_name = itm.get("name", "Vật phẩm")
                                        it_lvl = itm.get("level", 0)
                                        is_sp = itm.get("isSpecial", False)
                                        is_exc = itm.get("exc", 0) > 0
                                        is_anc = itm.get("anc", 0) > 0
                                        is_luck = itm.get("luck", 0) > 0
                                        tag = "⭐ DIVINE / SET RỒNG!" if is_sp else ("💎 HOÀN HẢO!" if is_exc else ("👑 ĐỒ THẦN!" if is_anc else ("🍀 MAY MẮN!" if is_luck else f"+{it_lvl}")))
                                        new_item_desc = f" -> 🎁 Trúng: {it_name} ({tag})"
                                        return True

                                if not new_item_desc:
                                    for s_idx, itm in a_junk.items():
                                        if s_idx not in b_junk:
                                            roll_verified = True
                                            it_name = itm.get("name", "Vật phẩm")
                                            it_lvl = itm.get("level", 0)
                                            new_item_desc = f" -> 🗑️ Nhận: {it_name} (+{it_lvl})"
                                            return True
                                return found_new
                        except Exception:
                            pass
                        return False

                    poll_start = time.time()
                    last_inv_poll_t = poll_start
                    while time.time() - poll_start < 1.5:
                        time.sleep(0.15)
                        if not self.moss_running:
                            break

                        # Kênh 1: Kiểm tra Zen trừ (<0.1ms, cho danh mục Zen 0..5)
                        zen_confirmed = False
                        if self.moss_category < 6 and zen_before > 0:
                            try:
                                zen_now = eng.get_player_zen()
                                if zen_now >= 0 and (zen_before - zen_now) >= 500_000:
                                    roll_verified = True
                                    zen_confirmed = True
                            except Exception:
                                pass

                        # Kênh 3 (nhẹ): Kiểm tra RewardStorage
                        if not roll_verified:
                            try:
                                st = eng.get_moss_roll_status()
                                if st.get("hasReward") or st.get("itemCount", 0) > 0:
                                    roll_verified = True
                            except Exception:
                                pass

                        # Kênh 2: Quét hòm đồ ĐÚNG LÚC (khi Zen/Reward vừa xác nhận hoặc định kỳ mỗi 0.3s)
                        now_p = time.time()
                        if roll_verified:
                            if not _inspect_new_moss_item() and zen_confirmed and self.moss_running:
                                # Gói trừ Zen đôi khi về trước gói vật phẩm ~80-120ms -> đọc lại 1 lần để ghi nhận tên & moss_rolled_slots
                                time.sleep(0.12)
                                if self.moss_running:
                                    _inspect_new_moss_item()
                            break
                        elif (self.moss_category >= 6 and (now_p - last_inv_poll_t) >= 0.25) or ((now_p - poll_start) >= 0.45 and (now_p - last_inv_poll_t) >= 0.30):
                            last_inv_poll_t = now_p
                            if _inspect_new_moss_item():
                                break

                    if roll_verified:
                        consecutive_fails = 0
                        self.moss_rolls_count += 1
                        r_num = self.moss_rolls_count

                        def _update_ui(s=self.slot_idx, r=r_num, c=self.moss_category, desc=new_item_desc):
                            self.app.update_moss_slot_rolls(s, r)
                            c_str = self.app.get_moss_cat_name(c)
                            self.app.append_moss_log(f"[Slot {s:02d} - {self.char_name}] 🎰 Đã quay #{r}: {c_str}{desc}")
                        self.app.after(0, _update_ui)
                    else:
                        consecutive_fails += 1
                        # Giải phóng LoadingImage ngay lập tức trên game client
                        try:
                            if eng and eng.is_ready:
                                eng.reset_moss_ui(self.moss_category)
                        except Exception:
                            pass

                        # Thử dọn/bán rác an toàn nếu được bật (tránh vứt C1:23 vô ích ở Elbeland safe-zone và loại bỏ moss_initial_slots)
                        last_fail_inv = None
                        if self.moss_auto_clean and eng and eng.is_ready:
                            try:
                                inv_chk = eng.get_inventory_summary(
                                    category=eff_cat_clean,
                                    max_junk_level=eff_max_lvl,
                                    clean_equipment_trash=clean_equip,
                                    allow_excellent=sell_exc,
                                )
                                last_fail_inv = inv_chk if (inv_chk and not inv_chk.get("error")) else None
                                actionable_fail = self._extract_actionable_moss_slots(last_fail_inv)
                                if len(actionable_fail) > 0:
                                    sold_all_ok = False
                                    if self._is_moss_safe_zone(eng):
                                        sold_all_ok = self._moss_try_sell_fallback(eng, force_wait_cooldown=True)
                                    else:
                                        c_res = eng.clean_inventory_junk(
                                            "auto",
                                            protected_slots=list(getattr(self, "moss_initial_slots", None) or []),
                                            category=eff_cat_clean,
                                            include_extended=True,
                                            max_junk_level=eff_max_lvl,
                                            ignore_type_heuristics=bool(getattr(self, "moss_ignore_junk_type", False)),
                                            clean_equipment_trash=clean_equip,
                                            allow_excellent=sell_exc,
                                        )
                                        cleaned_items = int(c_res.get("cleaned", 0) or 0)
                                        if cleaned_items > 0:
                                            equip_log = " (kèm quần áo/vũ khí rác)" if clean_equip else ""
                                            self.app.after(0, lambda s=self.slot_idx, c=cleaned_items, eq=equip_log: self.app.append_moss_log(
                                                f"[Slot {s:02d} - {self.char_name}] 🗑️ Đã dọn {c} món rác Moss{eq} khi bị đầy (an toàn)."
                                            ))
                                            time.sleep(0.3)
                                            inv_post = eng.get_inventory_summary(
                                                category=eff_cat_clean,
                                                max_junk_level=eff_max_lvl,
                                                clean_equipment_trash=clean_equip,
                                                allow_excellent=sell_exc,
                                            )
                                            rem_post = self._extract_actionable_moss_slots(inv_post)
                                            if len(rem_post) == 0:
                                                sold_all_ok = True
                                            else:
                                                sold_all_ok = self._moss_try_sell_fallback(eng, force_wait_cooldown=True)
                                        else:
                                            reason = str(c_res.get("reason", "") or "")
                                            if reason in ("drop_blocked", "merchant_closed", "server_rejected", "send_failed", "no_candidates"):
                                                if reason != "no_candidates":
                                                    self._moss_log_disposal_failure(c_res)
                                                sold_all_ok = self._moss_try_sell_fallback(eng, force_wait_cooldown=True)

                                    if sold_all_ok:
                                        consecutive_fails = 0
                                        continue

                                    # Kiểm tra lại: nếu vẫn còn đồ rác chưa bán sạch -> DỪNG, tuyệt đối không quay lại NPC Moss!
                                    inv_rem_fail = eng.get_inventory_summary(
                                        category=eff_cat_clean,
                                        max_junk_level=eff_max_lvl,
                                        clean_equipment_trash=clean_equip,
                                        allow_excellent=sell_exc,
                                    )
                                    rem_fail_slots = self._extract_actionable_moss_slots(inv_rem_fail)
                                    if len(rem_fail_slots) > 0:
                                        self.app.after(0, lambda s=self.slot_idx, rem=len(rem_fail_slots): self.app.append_moss_log(
                                            f"[Slot {s:02d} - {self.char_name}] ⛔ Vẫn còn {rem} món đồ rác chưa bán sạch hết -> DỪNG quay an toàn (không quay lại NPC Moss khi chưa sạch rác)!"
                                        ))
                                        break
                            except Exception:
                                pass

                        # Chẩn đoán chính xác nguyên nhân thay vì đoán mò
                        actual_zen = -1
                        if eng and eng.is_ready:
                            try:
                                actual_zen = eng.get_player_zen()
                            except Exception:
                                actual_zen = -1

                        if self.moss_category < 6 and actual_zen >= 0 and actual_zen < 1_000_000:
                            self.app.after(0, lambda s=self.slot_idx, z=actual_zen: self.app.append_moss_log(
                                f"[Slot {s:02d} - {self.char_name}] ❌ Hết Zen (Hiện có: {z:,} Zen, cần tối thiểu 1.000.000 Zen). Tự động dừng quay!"
                            ))
                            break

                        if consecutive_fails >= 4:
                            if self.moss_category >= 6:
                                jc = (last_fail_inv or {}).get("jewelCounts") or {}
                                j_note = f" | Ngọc trong hòm: Soul={jc.get('Soul', 0)}, Bless={jc.get('Bless', 0)}, Chaos={jc.get('Chaos', 0)}" if jc else ""
                                self.app.after(0, lambda s=self.slot_idx, c=cat, jn=j_note: self.app.append_moss_log(
                                    f"[Slot {s:02d} - {self.char_name}] ⚠️ Server không trả vật phẩm sau {consecutive_fails} lần thử cho danh mục Ngọc ({self.app.get_moss_cat_name(c)}). "
                                    f"Hòm chính không đủ khối trống 4x4 hoặc không đủ Ngọc yêu cầu{jn}. Tự động dừng quay an toàn!"
                                ))
                            else:
                                self.app.after(0, lambda s=self.slot_idx, c=cat, z=actual_zen: self.app.append_moss_log(
                                    f"[Slot {s:02d} - {self.char_name}] ⚠️ Server không trả vật phẩm sau {consecutive_fails} lần thử. "
                                    f"Hòm đồ không có đủ khối trống 4x4 (16 ô liền kề) theo cơ chế client CheckFreeBlock(4,4) "
                                    f"(Zen còn: {z:,} Zen). Tự động dừng quay an toàn!"
                                ))
                            break
                        else:
                            # Nếu phiên đối thoại Moss đã đóng hoặc bị lệch phiên Server (vd vừa đi bán đồ về) -> ép mở lại phiên NPC Moss thật
                            if eng and (not eng.is_moss_ready() or consecutive_fails >= 1):
                                try:
                                    npc_retry = eng.find_moss_npc()
                                    if npc_retry and npc_retry.get("found"):
                                        self._ensure_near_moss_npc(eng, npc_info=npc_retry, max_dist=3.0)
                                        eng.interact_moss_npc(self.moss_category, force_reopen=True)
                                        for _ in range(25):
                                            if not self.moss_running or eng.is_moss_ready():
                                                break
                                            time.sleep(0.1)
                                        if eng.is_moss_ready():
                                            try:
                                                eng.reset_moss_ui(self.moss_category)
                                            except Exception:
                                                pass
                                            time.sleep(0.2)
                                except Exception:
                                    pass
                            self.app.after(0, lambda s=self.slot_idx, cf=consecutive_fails: self.app.append_moss_log(
                                f"[Slot {s:02d} - {self.char_name}] ⚠️ Lượt quay chưa nhận được vật phẩm (Lần thử {cf}/4, đang kiểm tra lại hòm đồ và giải phóng giao diện)..."
                            ))
                            time.sleep(0.5)
                else:
                    consecutive_fails += 1
                    # Nếu quay không thành công, giải phóng giao diện
                    try:
                        if eng and eng.is_ready:
                            eng.reset_moss_ui(self.moss_category)
                    except Exception:
                        pass

                    # Kiểm tra xem NPC Moss còn xuất hiện trong thế giới hay đã biến mất (hết giờ sự kiện)
                    npc_check = eng.find_moss_npc() if eng else None
                    if not npc_check or not npc_check.get("found"):
                        self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                            f"[Slot {s:02d} - {c}] 🛑 NPC Moss đã biến mất khỏi game (hết thời gian sự kiện). Tự động dừng quay an toàn!"
                        ))
                        break

                    # Nếu NPC vẫn còn, thử click lại vào NPC để khôi phục phiên giao dịch Server
                    try:
                        eng.interact_moss_npc(self.moss_category)
                        time.sleep(0.3)
                    except Exception:
                        pass

                    if consecutive_fails >= 4:
                        self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Gửi packet quay không thành công 4 lần liên tiếp (Hòm đầy không còn rác, không đủ Zen, hoặc nhân vật chưa đứng gần NPC Moss)."))
                        time.sleep(1.0)
                    else:
                        self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Gửi packet quay không thành công (Hòm đầy, không đủ Zen, hoặc phiên NPC bị ngắt)."))

                if self.moss_max_rolls > 0 and self.moss_rolls_count >= self.moss_max_rolls:
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] 🏁 Đã hoàn thành đủ {self.moss_max_rolls} lượt."))
                    break

                # Sleep an toàn chia nhỏ
                slept = 0
                step = 0.05
                target = max(0.4, self.moss_delay_ms / 1000.0)
                while self.moss_running and slept < target:
                    time.sleep(step)
                    slept += step

            self.moss_running = False
            if eng and eng.is_ready:
                try:
                    eng.reset_moss_ui(self.moss_category)
                except Exception:
                    pass
            self.app.after(0, lambda: self.app.update_moss_slot_ui_state(self.slot_idx, is_running=False))
            # (Việc khôi phục Auto Train kèm đóng bảng Moss an toàn được xử lý thống nhất trong finally của _worker)

        self.moss_worker_thread = threading.Thread(target=_worker, daemon=True, name=f"Slot{self.slot_idx:02d}_MossWorker")
        self.moss_worker_thread.start()
        return True

    def stop_moss(self, resume_train: bool = True):
        """Dừng Auto Quay Moss cho riêng slot này và đóng cửa sổ giải phóng tài nguyên (không chồng lấn luồng khôi phục Auto Train)."""
        self._moss_resume_train_on_exit = bool(resume_train)
        if self.moss_running:
            self.moss_running = False
            worker_alive = bool(self.moss_worker_thread and self.moss_worker_thread.is_alive())
            if not worker_alive:
                eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if (MegDirectEngine and self.assigned_pid) else None)
                if eng and eng.is_ready:
                    try:
                        eng.reset_moss_ui(self.moss_category)
                        eng.close_moss()
                        eng.unlock_character_and_inventory()
                    except Exception:
                        pass
            self.app.update_moss_slot_ui_state(self.slot_idx, is_running=False)
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏹️ Đã dừng Auto Quay Moss và đóng giao diện an toàn.")

            # Nếu luồng _worker còn sống (vd đang dở tay đóng shop Rhea), để finally của _worker tự khôi phục Auto Train sau khi thoát sạch.
            # Chỉ tự khôi phục ngay khi không có luồng _worker đang chạy.
            if not worker_alive and getattr(self, "moss_paused_worker", False):
                self.moss_paused_worker = False
                if resume_train and self.assigned_pid:
                    def _resume_train_stop():
                        if not self.assigned_pid or not getattr(self.app, "running", True):
                            return
                        self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔄 Tự động khôi phục Auto Train quay lại bãi train...")
                        self.start_auto()
                    self.app.after(600, _resume_train_stop)

    def enter_devil_square(self) -> bool:
        """Gửi lệnh vào Devil Square ngay cho slot này qua MegDirectEngine.enter_devil."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not getattr(eng, "is_ready", False):
            try:
                eng.attach()
            except Exception:
                return False
        try:
            res = eng.enter_devil(ticket_preference=getattr(self, "devil_ticket_type", "auto")) or {}
            ok = bool(res.get("ok") or res.get("success"))
            self.app.log_message(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔥 Vào Devil Square: "
                + ("Đã gửi lệnh vào DS ✓" if ok else f"Chưa vào được ({res.get('error') or res.get('message') or 'không có vé / chưa mở cổng'})"),
                "SUCCESS" if ok else "WARNING",
            )
            return ok
        except Exception as e:
            self.app.log_message(f"[Slot {self.slot_idx:02d}] Lỗi vào Devil Square: {e}", "ERROR")
            return False

    def _moss_log_disposal_failure(self, res: dict):
        """Ghi log chẩn đoán chi tiết khi không dọn được rác (thường do đang ở safe-zone)."""
        res = res or {}
        reason = str(res.get("reason", "") or "")
        coord = res.get("coord") or {}
        x = coord.get("x", "?")
        y = coord.get("y", "?")
        total = res.get("total", 0)
        merchant = res.get("merchantOpen", False)
        gs = res.get("gsOk", False)
        srv_rej = int(res.get("serverRejected", 0) or 0)
        send_err = str(res.get("sendError", "") or "")
        rej_tag = f" [Server C1:23 từ chối {srv_rej} lần]" if srv_rej > 0 else ""
        err_tag = f" [Lỗi gửi: {send_err}]" if send_err else ""
        if reason == "drop_blocked":
            msg = (
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Server KHÔNG cho rơi đồ tại ({x},{y}){rej_tag} "
                f"— khu vực này là safe-zone (làng/Elbeland) hoặc ô đứng bị chặn. Cần bật bán cho Merchant hoặc di chuyển ra ngoài làng."
            )
        elif reason == "merchant_closed":
            msg = (
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Chưa mở cửa sổ Merchant nên không bán được, "
                f"và rơi đồ tại chỗ cũng bị chặn{rej_tag}. Hãy mở shop hoặc dùng '💰 Bán Silvia'."
            )
        elif reason == "no_gs_connection":
            msg = f"[Slot {self.slot_idx:02d} - {self.char_name}] ❌ Mất kết nối GameServer (GS), không gửi được lệnh dọn."
        elif reason == "send_failed":
            msg = f"[Slot {self.slot_idx:02d} - {self.char_name}] ❌ Gửi gói tin dọn rác thất bại{err_tag} (engine chưa sẵn sàng)."
        elif reason == "no_candidates":
            msg = f"[Slot {self.slot_idx:02d} - {self.char_name}] ℹ️ Không có món rác nào đủ điều kiện để dọn an toàn."
        else:
            msg = (
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Không dọn được {total} món rác "
                f"(lý do: {reason or 'unknown'}{rej_tag}{err_tag}, toạ độ {x},{y}, merchant={merchant}, gs={gs})."
            )
        self.app.after(0, lambda m=msg: self.app.append_moss_log(m))

    def _is_moss_safe_zone(self, eng) -> bool:
        """Trả về True khi nhân vật đang ở Elbeland (map 51 - safe-zone cấm rơi C1:23) và chưa mở cửa sổ Merchant."""
        try:
            if eng and hasattr(eng, "is_merchant_open") and eng.is_merchant_open():
                return False
            pi = eng.get_player_info() if eng else None
            if pi:
                cmap = int(pi.get("mapId", -1) if pi.get("mapId") is not None else -1)
                if cmap == 51:
                    return True
        except Exception:
            pass
        return False

    def _extract_actionable_moss_slots(self, inv: Optional[dict]) -> List[int]:
        """Lọc danh sách các ô đồ rác thực sự bán/dọn được (đã loại bỏ các ô có sẵn trong moss_initial_slots)."""
        if not isinstance(inv, dict) or inv.get("error"):
            return []
        init_set = getattr(self, "moss_initial_slots", None) or set()
        seen = set()
        out: List[int] = []
        for it in (inv.get("junkSlots") or []) + (inv.get("mossPlusSlots") or []):
            sl = it.get("slot")
            if sl is None:
                continue
            sl_i = int(sl)
            if sl_i not in init_set and sl_i not in seen:
                seen.add(sl_i)
                out.append(sl_i)
        return out

    def _effective_moss_free_slots(self, inv: Optional[dict]) -> int:
        """Tính số ô trống hiệu dụng cho Moss: ưu tiên lấy min(mainFree, free) vì client yêu cầu khối trống trong Hòm Chính."""
        if not isinstance(inv, dict):
            return 64
        total_free = int(inv.get("free", 64) if inv.get("free") is not None else 64)
        if "mainFree" in inv and inv.get("mainFree") is not None:
            return min(total_free, int(inv.get("mainFree")))
        return total_free

    def _moss_try_sell_fallback(self, eng, force_wait_cooldown: bool = False) -> bool:
        """Khi không thể vứt (safe-zone) hoặc hòm đầy đồ +5..+7 / Exce (trừ Set Rồng), tự đi bán SẠCH 100% rác cho Merchant.
        Cooldown linh hoạt: 4s nếu lần trước bán được sạch (có thể chờ nốt nếu force_wait_cooldown=True), 20s nếu lần trước thất bại."""
        now_ts = time.time()
        last_ts = float(getattr(self, "_moss_last_sell_fallback_ts", 0.0) or 0.0)
        had_progress = bool(getattr(self, "_moss_last_sell_had_progress", True))
        cooldown_s = 4.0 if had_progress else 20.0
        if last_ts > 0 and (now_ts - last_ts) < cooldown_s:
            if force_wait_cooldown and had_progress:
                wait_rem = cooldown_s - (now_ts - last_ts)
                t_end = time.time() + max(0.0, min(wait_rem, 4.5))
                while time.time() < t_end and getattr(self, "moss_running", True):
                    time.sleep(0.15)
                if not getattr(self, "moss_running", True):
                    return False
                now_ts = time.time()
            else:
                return False
        if not getattr(self, "moss_auto_clean", True):
            return False
        try:
            self._moss_last_sell_fallback_ts = now_ts
            self.app.after(0, lambda: self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] 💰 Chuyển sang bán đồ rác (+0..+7 / Exce trừ Set Rồng) tại NPC Rhea (30, 235)..."
            ))
            ok = bool(self.sell_moss_items_at_merchant(eng))
            self._moss_last_sell_had_progress = ok
            self._moss_last_sell_fallback_ts = time.time()
            self.app.after(0, lambda o=ok: self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] "
                + ("✅ Đã bán rác xong, tiếp tục quay Moss." if o else "⚠️ Không bán thêm được món rác nào tại Shop (tạm nghỉ 20s trước khi thử lại).")
            ))
            return ok
        except Exception as e:
            self._moss_last_sell_had_progress = False
            self.app.after(0, lambda err=e: self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d}] ❌ Lỗi bán rác fallback: {err}"
            ))
            return False

    def _ensure_near_moss_npc(self, eng, npc_info: Optional[Dict[str, Any]] = None, max_dist: float = 3.0) -> bool:
        """Bảo đảm nhân vật đang ở Elbeland và đứng sát NPC Moss (<= max_dist ô) trước khi gọi C1:30."""
        if not eng or not eng.is_ready:
            return False
        try:
            tx, ty = 22, 225
            if npc_info and isinstance(npc_info, dict):
                nx = int(npc_info.get("x", -1) or -1)
                ny = int(npc_info.get("y", -1) or -1)
                if 15 <= nx <= 32 and 218 <= ny <= 232:
                    tx, ty = nx, ny

            pos = eng.get_player_info()
            if not pos:
                return False
            cmap = int(pos.get("mapId", -1) if pos.get("mapId") is not None else -1)
            cx = int(pos.get("tileX", pos.get("x", 0)) or 0)
            cy = int(pos.get("tileY", pos.get("y", 0)) or 0)
            cheb_dist = max(abs(cx - tx), abs(cy - ty))

            # Nếu khác map Elbeland (51) hoặc đứng quá xa (> 15 ô) -> warp/di chuyển về Elbeland (22, 225)
            if (cmap >= 0 and cmap != 51) or ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5 > 15:
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, x=cx, y=cy: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 📍 Nhân vật ở xa ({x},{y}), tự động di chuyển về Elbeland (22, 225)..."
                ))
                return self._sync_move_to_moss_elbeland(eng)

            # Đã ở Elbeland nhưng đứng cách NPC Moss > max_dist ô (ví dụ 4..14 ô) -> bước sát lại gần
            if cheb_dist > max_dist:
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, x=cx, y=cy, gx=tx, gy=ty: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🚶 Bước lại gần NPC Moss từ ({x},{y}) tới ({gx},{gy})..."
                ))
                eng.start_auto_move(tx, ty, helper=False)
                t0 = time.time()
                while time.time() - t0 < 6.0:
                    time.sleep(0.25)
                    p2 = eng.get_player_info()
                    if p2:
                        px = int(p2.get("tileX", p2.get("x", 0)) or 0)
                        py = int(p2.get("tileY", p2.get("y", 0)) or 0)
                        if max(abs(px - tx), abs(py - ty)) <= max_dist:
                            break
                eng.stop_auto_move()
                time.sleep(0.25)
            return True
        except Exception:
            return False

    def _sync_move_to_moss_elbeland(self, eng) -> bool:
        """Đồng bộ di chuyển tới Elbeland (22, 225) nếu nhân vật đang ở xa NPC Moss."""
        try:
            # 1. Tạm dừng Auto Train nếu đang chạy
            if self.worker or self.auto_requested:
                self.moss_paused_worker = True
                self.stop_auto("Tạm dừng Auto Train tham gia sự kiện Moss Merchant", trigger_by="EVENT")
                time.sleep(0.3)

            # 2. Tắt MuHelper trước khi chuyển map nếu đang chạy (MEGAMU cấm warp khi Helper đang đánh)
            if eng.is_helper_active(force_refresh=True):
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⚔️ Tạm tắt MuHelper để chuyển map về Elbeland..."
                ))
                eng.stop_helper()
                time.sleep(0.3)

            need_warp = True
            try:
                pinfo = eng.get_player_info()
                if pinfo and int(pinfo.get("mapId", -1) if pinfo.get("mapId") is not None else -1) == 51:
                    need_warp = False
            except Exception:
                pass

            if need_warp:
                # Đóng bảng Moss/Merchant và mở khóa trước khi warp để tránh server từ chối /m Elbeland
                try:
                    eng.close_moss()
                    eng.unlock_character_and_inventory()
                except Exception:
                    pass
                warped_ok = False
                for warp_try in range(3):
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name, wt=warp_try+1: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] 🚶 Đang chuyển map về Elbeland (lần {wt}/3)..."
                    ))
                    eng.send_chat("/m Elbeland")
                    w_t0 = time.time()
                    while time.time() - w_t0 < 5.0:
                        time.sleep(0.3)
                        if not getattr(self, "moss_running", True) and not getattr(self, "_manual_selling", False):
                            return False
                        pi_w = eng.get_player_info()
                        if pi_w and int(pi_w.get("mapId", -1) if pi_w.get("mapId") is not None else -1) == 51:
                            warped_ok = True
                            break
                    if warped_ok:
                        time.sleep(0.4)
                        break
                if not warped_ok:
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚠️ Chưa chuyển được về Elbeland (map 51) sau 3 lần thử /m Elbeland!"
                    ))
                    return False

            self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                f"[Slot {s:02d} - {c}] 📍 Đang tự động bước tới tọa độ NPC Moss (22, 225)..."
            ))
            eng.start_auto_move(22, 225, helper=False)
            t0 = time.time()
            while time.time() - t0 < 10.0:
                time.sleep(0.35)
                pinfo = eng.get_player_info()
                if pinfo:
                    px = int(pinfo.get("tileX", pinfo.get("x", 0)) or 0)
                    py = int(pinfo.get("tileY", pinfo.get("y", 0)) or 0)
                    if px > 0 and py > 0 and max(abs(px - 22), abs(py - 225)) <= 3:
                        break
            eng.stop_auto_move()
            time.sleep(0.25)
            return True
        except Exception:
            return False

    def roll_moss_once(self) -> bool:
        """Quay thử 1 lần cho riêng slot này (Yêu cầu phải có NPC Moss xuất hiện)."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()

        # 0. Kiểm tra nếu chưa mở bảng Moss thật từ Server thì tự tìm NPC & mở bảng
        if not (eng.is_moss_open() and eng.is_moss_ready()):
            npc_info = eng.find_moss_npc()
            if not npc_info or not npc_info.get("found"):
                self._ensure_near_moss_npc(eng, npc_info=None, max_dist=3.0)
                time.sleep(0.5)
                npc_info = eng.find_moss_npc()

            if not npc_info or not npc_info.get("found"):
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Chưa thấy NPC Moss xuất hiện tại Elbeland (22, 225)! Không thể quay thử.")
                return False

            self._ensure_near_moss_npc(eng, npc_info=npc_info, max_dist=3.0)
            opened = False
            for _attempt in range(2):
                try:
                    eng.interact_moss_npc(self.moss_category)
                    for _ in range(25):
                        time.sleep(0.1)
                        if eng.is_moss_ready():
                            opened = True
                            break
                    if opened:
                        break
                except Exception:
                    pass
            if not opened:
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Đã click NPC Moss nhưng Server chưa mở bảng. Hãy kiểm tra nhân vật đứng gần (22, 225) và thử lại.")
                return False

        # Kiểm tra Zen trước khi quay
        try:
            cur_zen = eng.get_player_zen()
            if self.moss_category < 6 and cur_zen >= 0 and cur_zen < 1_000_000:
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ❌ Không đủ Zen để quay Moss! Hiện có: {cur_zen:,} Zen (Cần tối thiểu 1.000.000 Zen).")
                return False
        except Exception:
            pass

        ok = eng.roll_moss(self.moss_category)
        if ok:
            self.moss_rolls_count += 1
            self.app.update_moss_slot_rolls(self.slot_idx, self.moss_rolls_count)
            c_str = self.app.get_moss_cat_name(self.moss_category)
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 🎲 Đã gửi lệnh quay 1 lần: {c_str} (Lượt #{self.moss_rolls_count})")
            return True
        else:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ❌ Gửi lệnh quay 1 lần thất bại.")
            return False

    def open_moss_npc(self) -> bool:
        """Tương tác/click vào NPC Moss thực tế trong thế giới game để mở bảng Moss từ Server."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()

        # 0. Nếu bảng Moss đã mở sẵn từ Server trong game -> nhận diện ngay và sẵn sàng!
        if eng.is_moss_open() and eng.is_moss_ready():
            c_str = self.app.get_moss_cat_name(self.moss_category)
            try:
                eng.reset_moss_ui(self.moss_category)
            except Exception:
                pass
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] 🎯 Bảng Moss ({c_str}) đã mở sẵn trên màn hình game, sẵn sàng quay!"
            )
            return True

        # 1. Quét tìm NPC Moss thực tế xuất hiện quanh Elbeland (22, 225)
        npc_info = eng.find_moss_npc()
        if not npc_info or not npc_info.get("found"):
            self._ensure_near_moss_npc(eng, npc_info=None, max_dist=3.0)
            time.sleep(0.5)
            npc_info = eng.find_moss_npc()

        if not npc_info or not npc_info.get("found"):
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Chưa thấy NPC Moss xuất hiện tại Elbeland (22, 225). Phải có NPC Moss xuất hiện mới mở bảng!"
            )
            return False

        # 2. Bước sát NPC Moss (<= 3 ô) và gửi C1:30 để Server mở bảng Moss thật (thử tối đa 3 lần)
        self._ensure_near_moss_npc(eng, npc_info=npc_info, max_dist=3.0)
        c_str = self.app.get_moss_cat_name(self.moss_category)
        last_err = "Unknown"
        for attempt in range(3):
            res = eng.interact_moss_npc(self.moss_category)
            if res and res.get("success"):
                n_name = res.get("name", "Moss The Gambler")
                n_x = res.get("x", 22)
                n_y = res.get("y", 225)
                ready = False
                for _ in range(20):
                    time.sleep(0.1)
                    if eng.is_moss_ready():
                        ready = True
                        break
                if ready:
                    self.app.append_moss_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] 🎯 Đã tự động mở bảng Moss ({c_str}) từ NPC {n_name} ({n_x},{n_y}) thành công!"
                    )
                    return True
                last_err = f"Server chưa phản hồi mở bảng sau lần thử {attempt + 1}/3"
            else:
                last_err = res.get("error", "Unknown") if res else "Failed"
            time.sleep(0.35)

        self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ❌ Tự động mở bảng NPC Moss chưa thành công: {last_err}")
        return False

    def close_moss_dialog(self) -> bool:
        """Đóng bảng NPC Moss và thoát phiên đối thoại để mở khóa thùng đồ."""
        if self.moss_running:
            self.stop_moss()
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()
        try:
            try:
                eng.reset_moss_ui(self.moss_category)
            except Exception:
                pass
            eng.close_moss()
            eng.unlock_character_and_inventory()
            time.sleep(0.15)
            if hasattr(eng, "is_moss_open") and eng.is_moss_open():
                eng.close_moss()
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] 🚪 Đã đóng bảng Moss & mở khóa thùng đồ (phím V/I/Esc)."
            )
            return True
        except Exception as e:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Lỗi đóng Moss: {e}")
            return False

    def unlock_inventory(self) -> bool:
        """Mở khóa và giải phóng toàn bộ trạng thái kẹt/treo của thùng đồ và nhân vật."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()
        try:
            ok = eng.unlock_character_and_inventory()
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔓 Đã mở khóa và giải phóng toàn bộ thùng đồ & nhân vật thành công!")
            return bool(ok)
        except Exception as e:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Lỗi mở khóa thùng đồ: {e}")
            return False

    def unlock_and_close_inventory(self) -> bool:
        """Mở khóa và đóng ngay thùng đồ + bảng Moss nếu đang bị treo/kẹt."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()
        try:
            eng.unlock_character_and_inventory()
            eng.close_inventory()
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔓 Đã giải phóng toàn bộ treo/kẹt & đóng thùng đồ + Moss thành công!")
            return True
        except Exception as e:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Lỗi giải phóng thùng đồ: {e}")
            return False

    def clean_moss_inventory(self, method: str = "trash", category: int = -1, run_in_thread: bool = False, force_clean: bool = True) -> int:
        """Dọn dẹp / ném tại chỗ các món đồ rác trong hòm đồ chính của riêng slot này."""
        def _runner() -> int:
            if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
                return 0
            eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
            if not eng:
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Không tìm thấy Direct Engine!")
                return 0
            if not eng.is_ready:
                eng.attach()
            try:
                # 1. Chỉ đóng bảng Moss nếu đang mở & mở khóa thùng đồ / nhân vật (không gửi ESC thừa làm mở bảng Setting)
                if hasattr(eng, "is_moss_open") and eng.is_moss_open():
                    eng.close_moss()
                    time.sleep(0.2)
                eng.unlock_character_and_inventory()

                # 2. Thực hiện ném đồ rác tại chỗ (category=-1 nghĩa là dọn sạch mọi đồ rác thường +0..+6 trong hòm đồ)
                # (bảo vệ tuyệt đối đồ Divine/Rồng/Exc/Socket/Set/Ngọc/Đồ >= +7)
                clean_equip = bool(getattr(self, "moss_clean_equipment_trash", True))
                max_lvl = int(getattr(self, "moss_max_junk_level", 6) or 6)
                prot_slots = [] if force_clean else list(getattr(self, "moss_initial_slots", None) or [])
                ign_type = bool(getattr(self, "moss_ignore_junk_type", False))

                c_res = eng.clean_inventory_junk(
                    str(method),
                    protected_slots=prot_slots,
                    category=category,
                    include_extended=True,
                    max_junk_level=max_lvl,
                    ignore_type_heuristics=ign_type,
                    clean_equipment_trash=clean_equip,
                )
                cleaned = int(c_res.get("cleaned", 0)) if isinstance(c_res, dict) else 0
                total_junk = int(c_res.get("total", c_res.get("totalJunk", 0)) or 0) if isinstance(c_res, dict) else 0
                failed = int(c_res.get("failed", 0)) if isinstance(c_res, dict) else 0
                dropped_n = int(c_res.get("dropped", 0) or 0) if isinstance(c_res, dict) else 0
                sold_n = int(c_res.get("sold", 0) or 0) if isinstance(c_res, dict) else 0
                reason = str(c_res.get("reason", "") or "") if isinstance(c_res, dict) else ""
                err_msg = c_res.get("error", "") if isinstance(c_res, dict) else ""

                # Nếu dọn được một phần (reason == "partial" / failed > 0 do trùng ô đất) hoặc đầy batch >= 80
                # -> tự động chạy thêm tối đa 2 lượt vét sạch toàn bộ đồ rác còn sót trong túi chính & túi mở rộng!
                for _extra_round in range(2):
                    if cleaned <= 0 or (failed <= 0 and reason != "partial" and total_junk < 80):
                        break
                    time.sleep(0.35)
                    extra_res = eng.clean_inventory_junk(
                        str(method),
                        protected_slots=prot_slots,
                        category=category,
                        include_extended=True,
                        max_junk_level=max_lvl,
                        ignore_type_heuristics=ign_type,
                        clean_equipment_trash=clean_equip,
                    )
                    if not isinstance(extra_res, dict):
                        break
                    ex_cleaned = int(extra_res.get("cleaned", 0) or 0)
                    ex_failed = int(extra_res.get("failed", 0) or 0)
                    ex_reason = str(extra_res.get("reason", "") or "")
                    cleaned += ex_cleaned
                    dropped_n += int(extra_res.get("dropped", 0) or 0)
                    sold_n += int(extra_res.get("sold", 0) or 0)
                    failed = ex_failed
                    reason = ex_reason
                    c_res = extra_res
                    if ex_cleaned <= 0:
                        break

                # Nếu vứt không được mà Merchant đang MỞ SẴN -> bán luôn tại chỗ (không cần di chuyển).
                if cleaned == 0 and total_junk > 0 and isinstance(c_res, dict) and c_res.get("merchantOpen"):
                    self.app.append_moss_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] 💰 Không vứt được ({reason}) nhưng Merchant đang mở → bán rác..."
                    )
                    sell_res = eng.clean_inventory_junk(
                        "sell",
                        protected_slots=prot_slots,
                        category=category,
                        include_extended=True,
                        max_junk_level=max_lvl,
                        ignore_type_heuristics=ign_type,
                        clean_equipment_trash=clean_equip,
                    )
                    if isinstance(sell_res, dict) and int(sell_res.get("cleaned", 0) or 0) > 0:
                        c_res = sell_res
                        cleaned = int(sell_res.get("cleaned", 0) or 0)
                        dropped_n = int(sell_res.get("dropped", 0) or 0)
                        sold_n = int(sell_res.get("sold", 0) or 0)
                        total_junk = int(sell_res.get("total", total_junk) or total_junk)
                        reason = str(sell_res.get("reason", "") or "")

                if cleaned > 0:
                    rem_tag = f" (còn {failed} món bị chặn)" if failed > 0 else ""
                    self.app.append_moss_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] 🗑️ Đã dọn {cleaned}/{max(total_junk, cleaned)} món rác{rem_tag} "
                        f"(vứt {dropped_n}, bán {sold_n}). Bảo tồn: Divine/Rồng/Exc/Socket/Set/Ngọc/Đồ >= +7 (đồ rác +7 dùng '💰 Bán Silvia')."
                    )
                elif total_junk > 0:
                    self._moss_log_disposal_failure(c_res)
                elif err_msg:
                    self.app.append_moss_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Lỗi ném đồ: {err_msg}"
                    )
                else:
                    self.app.append_moss_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] ℹ️ Thùng đồ không có món đồ rác nào cần ném (hoặc đã sạch)."
                    )
                return cleaned
            except Exception as e:
                self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Lỗi ném đồ tại chỗ: {e}")
                return 0
            finally:
                try:
                    eng.unlock_character_and_inventory()
                except Exception:
                    pass

        if run_in_thread:
            threading.Thread(target=_runner, daemon=True).start()
            return 0
        else:
            return _runner()

    JUNK_REASON_LABELS = {
        "dragon_item": "Set giáp Rồng (Dragon)",
        "divine_or_dragon": "Divine/Set Rồng",
        "excellent": "Hoàn Hảo (Exc)",
        "ancient": "Thần/Set (Ancient)",
        "socket": "Socket/380",
        "harmony": "Harmony",
        "level_over_max": "cấp + vượt ngưỡng",
        "jewel_section": "ngọc/vé/cánh (sec 12-15)",
        "wrong_moss_category": "khác danh mục Moss",
        "preexisting_snapshot": "đã có trước khi quay",
        "unknown_item": "không đọc được item",
    }

    def analyze_junk(self, max_items: int = 12) -> dict:
        """Phân tích hòm đồ: món nào dọn được, món nào bị giữ và VÌ SAO."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!")
            return {}
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Không tìm thấy Direct Engine!")
            return {}
        if not eng.is_ready:
            eng.attach()
        try:
            clean_equip = bool(getattr(self, "moss_clean_equipment_trash", True))
            sell_exc = bool(getattr(self, "moss_sell_excellent", True))
            res = eng.analyze_junk_inventory(
                category=-1,
                max_junk_level=7 if sell_exc else int(getattr(self, "moss_max_junk_level", 6) or 6),
                protected_slots=[],
                ignore_type_heuristics=bool(getattr(self, "moss_ignore_junk_type", False)),
                clean_equipment_trash=clean_equip,
                allow_excellent=sell_exc,
            )
        except Exception as e:
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Lỗi phân tích hòm đồ: {e}")
            return {}
        if not isinstance(res, dict) or not res.get("ok"):
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d}] ❌ Không phân tích được hòm đồ (lý do: {(res or {}).get('reason', 'unknown')})."
            )
            return res or {}
        coord = res.get("coord") or {}
        self.app.append_moss_log(
            f"[Slot {self.slot_idx:02d} - {self.char_name}] 🔍 HÒM ĐỒ: {res.get('occupied', 0)} món | "
            f"dọn được {res.get('junk', 0)} | bị giữ {res.get('protected', 0)} | "
            f"toạ độ ({coord.get('x', '?')},{coord.get('y', '?')}) | "
            f"Merchant {'MỞ' if res.get('merchantOpen') else 'ĐÓNG'}"
        )
        by_reason = res.get("byReason") or {}
        if by_reason:
            parts = [f"{self.JUNK_REASON_LABELS.get(k, k)}: {v}"
                     for k, v in sorted(by_reason.items(), key=lambda kv: -kv[1])]
            self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] 🛡️ Bị giữ → " + " · ".join(parts))
        shown = 0
        for it in (res.get("slots") or []):
            if it.get("status") != "junk":
                continue
            if shown >= max_items:
                break
            shown += 1
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d}]   ✔ slot {int(it.get('slot', 0)):>3}  "
                f"{it.get('name') or ('Item #' + str(it.get('index')))} +{it.get('level', 0)} (sec {it.get('section')})"
            )
        if res.get("junk", 0) == 0:
            self.app.append_moss_log(
                f"[Slot {self.slot_idx:02d}] ⚠️ Không có món nào đủ điều kiện dọn. Xem danh sách 'Bị giữ' ở trên: "
                f"nếu toàn là 'cấp + vượt ngưỡng' thì đồ của bạn đang trên +{res.get('maxJunkLevel', 6)}, "
                f"hãy dùng '💰 Bán Silvia' hoặc nâng ngưỡng dọn."
            )
        return res

    def sell_moss_items_at_merchant(self, eng=None) -> bool:
        """
        Tự động di chuyển ra NPC Rhea (30, 235 Elbeland — đứng tại 29, 236 ngay gần Moss;
        tự động dự phòng sang Silvia 44, 229 nếu không thấy Rhea) bán đồ Moss khi thùng đồ bị đầy,
        sau đó quay lại bệ NPC Moss (22, 225) và mở lại bảng tiếp tục quay.
        CHỈ BÁN: Đồ rác (+0..+7, và đồ Exce trừ Rồng nếu bật).
        BẢO VỆ TUYỆT ĐỐI: Đồ ban đầu trong rương (khi auto), Đồ Divine/Archangel, Đồ Rồng (Dragon), Socket, Set Thần, Harmony/380, Ngọc/Vé/Cánh/Sách, Đồ >= +8.
        """
        if not eng:
            if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                return False
            eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng or not eng.is_ready:
            return False

        moved_back_to_moss = False
        try:
            # Đóng bảng Moss & mở khóa nhân vật trước khi di chuyển để tránh kẹt trạng thái giao diện
            eng.close_moss()
            eng.unlock_character_and_inventory()
            time.sleep(0.4)
            if hasattr(eng, "is_moss_open") and eng.is_moss_open():
                eng.close_moss()
                time.sleep(0.2)

            # Đảm bảo đang ở đúng Elbeland (map 51) trước khi bước tới Rhea/Silvia
            p_cur = eng.get_player_info()
            if p_cur:
                cur_map_m = int(p_cur.get("mapId", -1) if p_cur.get("mapId") is not None else -1)
                if cur_map_m >= 0 and cur_map_m != 51:
                    if eng.is_helper_active(force_refresh=True):
                        eng.stop_helper()
                        time.sleep(0.3)
                    warped_m = False
                    for wt in range(3):
                        self.app.after(0, lambda s=self.slot_idx, c=self.char_name, a=wt+1: self.app.append_moss_log(
                            f"[Slot {s:02d} - {c}] 📍 Nhân vật chưa ở Elbeland -> gửi /m Elbeland để ra Shop Rhea (lần {a}/3)..."
                        ))
                        eng.send_chat("/m Elbeland")
                        t_w = time.time()
                        while time.time() - t_w < 5.0:
                            time.sleep(0.3)
                            pi_m = eng.get_player_info()
                            if pi_m and int(pi_m.get("mapId", -1) if pi_m.get("mapId") is not None else -1) == 51:
                                warped_m = True
                                break
                        if warped_m:
                            time.sleep(0.4)
                            break
                    if not warped_m:
                        self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                            f"[Slot {s:02d} - {c}] ⚠️ Không thể chuyển về Elbeland để ra Shop Rhea."
                        ))
                        return False
                    p_cur = eng.get_player_info()

            # Điểm đích mặc định trước mặt NPC Rhea: ô (30, 235) Elbeland (Rhea đứng tại 29, 236, chỉ cách Moss 22,225 ~11 ô)
            # Lưu ý: KHÔNG đụng Priest James (32, 239 - class 725 Ruud Store). Dự phòng Silvia (44, 229) nếu không tìm thấy Rhea.
            target_merch_x, target_merch_y = 30, 235
            target_label = "Rhea"

            # Nếu nhân vật đang đứng sẵn ngay cạnh Silvia (44, 229) thì bán tại Silvia luôn không cần đi ngược về
            if p_cur:
                cpx = p_cur.get("x", 0) or p_cur.get("tileX", 0)
                cpy = p_cur.get("y", 0) or p_cur.get("tileY", 0)
                if cpx > 0 and cpy > 0 and max(abs(cpx - 44), abs(cpy - 229)) <= 4:
                    target_merch_x, target_merch_y = 44, 229
                    target_label = "Silvia"

            def _walk_to_merchant(tx, ty, label):
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, lb=label, x=tx, y=ty: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🚶 Bắt đầu di chuyển ra NPC {lb} ({x}, {y}) để dọn bán đồ rác Moss..."
                ))
                reached = False
                for attempt in range(2):
                    eng.start_auto_move(tx, ty, helper=False)
                    start_t = time.time()
                    while time.time() - start_t < 10.0:
                        time.sleep(0.35)
                        if not getattr(self, "moss_running", True) and not getattr(self, "_manual_selling", False):
                            eng.stop_auto_move()
                            return None
                        pi = eng.get_player_info()
                        if pi:
                            px_i = pi.get("x", 0) or pi.get("tileX", 0)
                            py_i = pi.get("y", 0) or pi.get("tileY", 0)
                            if px_i > 0 and py_i > 0:
                                # Đứng sát NPC trong bán kính <= 2 ô để đảm bảo phạm vi mở Shop
                                if max(abs(px_i - tx), abs(py_i - ty)) <= 2:
                                    reached = True
                                    break
                    if reached:
                        break
                    else:
                        self.app.after(0, lambda s=self.slot_idx, c=self.char_name, lb=label, a=attempt+1: self.app.append_moss_log(
                            f"[Slot {s:02d} - {c}] ⏳ Chưa tới được {lb} (lần {a}/2), đang tiếp tục bước tới..."
                        ))
                eng.stop_auto_move()
                time.sleep(0.4)
                return reached

            # BƯỚC 1: Di chuyển tới NPC Rhea (30, 235) — hoặc Silvia nếu đang đứng ngay cạnh Silvia
            walk_res = _walk_to_merchant(target_merch_x, target_merch_y, target_label)
            if walk_res is None:
                return False

            p_info = eng.get_player_info()
            px = p_info.get("x", 0) if p_info else 0
            py = p_info.get("y", 0) if p_info else 0

            # BƯỚC 2: Tìm và tương tác với NPC thương nhân (Rhea tại 29,236; dự phòng Silvia tại 44,229 nếu không thấy)
            npc_found = eng.find_merchant_npc()
            if (not npc_found or not npc_found.get("found")) and target_label == "Rhea":
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⚠️ Không thấy NPC Rhea quanh (30, 235), chuyển dự phòng sang Silvia (44, 229)..."
                ))
                walk_fb = _walk_to_merchant(44, 229, "Silvia")
                if walk_fb is None:
                    return False
                npc_found = eng.find_merchant_npc()
                target_label = "Silvia"
                p_info = eng.get_player_info()
                px = p_info.get("x", 0) if p_info else 0
                py = p_info.get("y", 0) if p_info else 0

            npc_name = f"Merchant {target_label}"
            if npc_found and npc_found.get("found"):
                npc_name = npc_found.get("name", npc_name)
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=npc_name, nx=npc_found.get('x'), ny=npc_found.get('y'): self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🎯 Đã tiếp cận NPC {n} tại ({nx}, {ny}). Đang mở giao dịch bán đồ..."
                ))
            else:
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, lb=target_label: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🤝 Đang mở đối thoại với NPC {lb} tại ({px}, {py})..."
                ))

            def _open_merchant_shop_here(label_name: str) -> bool:
                for _open_attempt in range(3):
                    if not getattr(self, "moss_running", True) and not getattr(self, "_manual_selling", False):
                        return False
                    eng.interact_merchant_npc()
                    poll_start = time.time()
                    while time.time() - poll_start < 2.5:
                        if eng.is_merchant_open():
                            return True
                        time.sleep(0.15)
                    time.sleep(0.3)
                return bool(eng.is_merchant_open())

            # Gọi tương tác NPC và poll kiểm tra is_merchant_open(); nếu Rhea không mở -> tự động sang Silvia (44, 229)
            tried_silvia = (target_label == "Silvia")
            shop_opened = _open_merchant_shop_here(npc_name)

            if not shop_opened and not tried_silvia:
                tried_silvia = True
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=npc_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⚠️ Cửa sổ Shop {n} chưa mở sau 3 lần thử -> chuyển dự phòng sang NPC Silvia (44, 229) để bán sạch rác..."
                ))
                eng.close_merchant_npc()
                eng.unlock_character_and_inventory()
                time.sleep(0.25)
                walk_fb2 = _walk_to_merchant(44, 229, "Silvia")
                if walk_fb2 is None:
                    return False
                npc_found = eng.find_merchant_npc()
                target_label = "Silvia"
                npc_name = npc_found.get("name", "Merchant Silvia") if (npc_found and npc_found.get("found")) else "Merchant Silvia"
                shop_opened = _open_merchant_shop_here(npc_name)

            if not shop_opened:
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=npc_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⛔ Không mở được cửa sổ Shop ({n}) sau khi thử cả Rhea & Silvia. KHÔNG quay lại NPC Moss khi chưa bán sạch rác!"
                ))
                eng.close_merchant_npc()
                eng.unlock_character_and_inventory()
                return False

            # Đợi 0.4s để GameServer và Client đồng bộ hoàn toàn trạng thái phiên giao dịch Shop
            time.sleep(0.4)

            # BƯỚC 3: Lọc & bán ĐẾN KHI SẠCH 100% đồ rác Moss tại chỗ trước khi đóng Shop quay lại NPC Moss
            # (+0..+7, gồm +5..+7, và đồ Exce nếu bật — LUÔN bảo vệ Set giáp Rồng, Divine/Archangel, Ancient, Socket, Harmony/380, Ngọc/+8+)
            clean_equip = bool(getattr(self, "moss_clean_equipment_trash", True))
            sell_exc = bool(getattr(self, "moss_sell_excellent", True))
            effective_cat = -1 if clean_equip else self.moss_category
            is_manual = getattr(self, "_manual_selling", False)
            ignore_type = bool(getattr(self, "moss_ignore_junk_type", False))

            def _scan_moss_sell_slots():
                """Quét CHÍNH XÁC các ô đồ rác thực sự bán được trong RAM (không tính nhầm đồ bảo vệ Divine/Set Rồng/+8)."""
                seen_s = set()
                out_slots = []
                try:
                    inv_sum = eng.get_inventory_summary(
                        category=effective_cat,
                        max_junk_level=7,
                        clean_equipment_trash=clean_equip,
                        allow_excellent=sell_exc,
                    )
                    if inv_sum and not inv_sum.get("error"):
                        cand_items = (inv_sum.get("junkSlots", []) or []) + (inv_sum.get("mossPlusSlots", []) or [])
                        for it in cand_items:
                            sl = it.get("slot")
                            if sl is not None:
                                sl_i = int(sl)
                                if sl_i not in seen_s and (is_manual or sl_i not in self.moss_initial_slots):
                                    seen_s.add(sl_i)
                                    out_slots.append(sl_i)
                        # Dọn gọn moss_rolled_slots cho các ô đã trống khỏi hòm
                        occupied_now = set()
                        for it_all in (inv_sum.get("keptSlots", []) or []) + cand_items:
                            sl_a = it_all.get("slot")
                            if sl_a is not None:
                                occupied_now.add(int(sl_a))
                        if hasattr(self, "moss_rolled_slots") and isinstance(self.moss_rolled_slots, set):
                            self.moss_rolled_slots.intersection_update(occupied_now)
                except Exception:
                    pass
                return out_slots

            def _reopen_merchant_in_place() -> bool:
                for _ro in range(3):
                    if eng.is_merchant_open():
                        return True
                    eng.interact_merchant_npc()
                    t_ro = time.time()
                    while time.time() - t_ro < 2.5:
                        if eng.is_merchant_open():
                            time.sleep(0.35)
                            return True
                        time.sleep(0.15)
                    time.sleep(0.3)
                return eng.is_merchant_open()

            total_sold = 0
            all_sold_items = []
            last_err = None
            last_cand = 0
            last_remaining = 0
            zero_progress_rounds = 0
            MAX_SELL_ROUNDS = 12
            sell_deadline = time.time() + 90.0

            # Bán liên tục cho tới khi remaining == 0 (sạch 100% đồ rác Moss mới được phép quay về NPC Moss!)
            for sell_round in range(1, MAX_SELL_ROUNDS + 1):
                if time.time() > sell_deadline:
                    break
                if not getattr(self, "moss_running", True) and not is_manual:
                    break

                allowed_slots = _scan_moss_sell_slots()
                if not allowed_slots:
                    last_remaining = 0
                    break

                if not eng.is_merchant_open():
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name, n=npc_name, r=sell_round, mr=MAX_SELL_ROUNDS: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] 🔄 Cửa sổ {n} vừa đóng giữa chừng -> mở lại ngay tại chỗ để bán nốt (lượt {r}/{mr})..."
                    ))
                    if not _reopen_merchant_in_place():
                        if not tried_silvia:
                            tried_silvia = True
                            self.app.after(0, lambda s=self.slot_idx, c=self.char_name, rem=len(allowed_slots): self.app.append_moss_log(
                                f"[Slot {s:02d} - {c}] ⚠️ Không mở lại được Rhea khi vẫn còn {rem} món rác -> sang Silvia (44, 229) bán nốt..."
                            ))
                            eng.close_merchant_npc()
                            eng.unlock_character_and_inventory()
                            time.sleep(0.25)
                            if _walk_to_merchant(44, 229, "Silvia") is None:
                                return False
                            npc_found = eng.find_merchant_npc()
                            target_label = "Silvia"
                            npc_name = npc_found.get("name", "Merchant Silvia") if (npc_found and npc_found.get("found")) else "Merchant Silvia"
                            if _open_merchant_shop_here(npc_name):
                                time.sleep(0.35)
                                zero_progress_rounds = 0
                                continue
                        last_err = "merchant_not_open"
                        last_remaining = len(allowed_slots)
                        break

                s_res = eng.sell_moss_plus_items(
                    max_junk_level=7,
                    ignore_type_heuristics=ignore_type,
                    allowed_slots=allowed_slots,
                    category=effective_cat,
                    clean_equipment_trash=clean_equip,
                    sell_excellent=sell_exc,
                )
                r_sold = int(s_res.get("sold", 0) or 0) if isinstance(s_res, dict) else 0
                r_items = (s_res.get("items", []) or []) if isinstance(s_res, dict) else []
                r_rem = int(s_res.get("remaining", 0) or 0) if isinstance(s_res, dict) else 0
                last_cand = max(last_cand, int(s_res.get("candidates", 0) or 0) if isinstance(s_res, dict) else 0)
                last_err = s_res.get("error") if isinstance(s_res, dict) else None

                if r_sold > 0:
                    total_sold += r_sold
                    all_sold_items.extend(r_items)
                    zero_progress_rounds = 0
                    for it in r_items:
                        s_sold = it.get("slot")
                        if s_sold in self.moss_rolled_slots:
                            self.moss_rolled_slots.discard(s_sold)
                else:
                    zero_progress_rounds += 1

                # Chờ 0.40s để RAM đồng bộ hoàn toàn rồi kiểm tra lại còn đồ rác Moss nào chưa bán không
                time.sleep(0.40)
                still_left = _scan_moss_sell_slots()
                last_remaining = max(r_rem, len(still_left)) if last_err in ("merchant_not_open", "merchant_closed_midway") else len(still_left)

                if last_remaining <= 0:
                    break

                if last_err in ("merchant_not_open", "merchant_closed_midway"):
                    # Thử mở lại shop ngay tại chỗ ở vòng tiếp theo
                    zero_progress_rounds = 0
                    time.sleep(0.4)
                    continue

                if zero_progress_rounds >= 2 and not tried_silvia:
                    # 2 lượt không bán thêm được ở Rhea -> thử chuyển sang Silvia (44, 229) bán nốt
                    tried_silvia = True
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name, rem=last_remaining: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚠️ Còn {rem} món rác chưa bán được tại Rhea -> chuyển sang NPC Silvia (44, 229) để bán nốt..."
                    ))
                    eng.close_merchant_npc()
                    eng.unlock_character_and_inventory()
                    time.sleep(0.3)
                    if _walk_to_merchant(44, 229, "Silvia") is None:
                        return False
                    npc_found = eng.find_merchant_npc()
                    target_label = "Silvia"
                    npc_name = npc_found.get("name", "Merchant Silvia") if (npc_found and npc_found.get("found")) else "Merchant Silvia"
                    if _open_merchant_shop_here(npc_name):
                        time.sleep(0.35)
                        zero_progress_rounds = 0
                        continue
                    break

                if zero_progress_rounds >= 3:
                    # 3 lượt liên tiếp không bán thêm được món nào (đồ khóa shop/server từ chối) -> dừng bán & KHÔNG quay lại Moss
                    break

                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, rem=last_remaining, r=sell_round, mr=MAX_SELL_ROUNDS, n=npc_name: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⏳ Còn {rem} món đồ rác Moss chưa bán hết -> tiếp tục bán tại {n} (lượt {r+1}/{mr})..."
                ))
                time.sleep(0.50)

            # Kiểm tra xác minh cuối cùng sau khi đồng bộ RAM: CHỈ được phép quay lại NPC Moss khi sạch 100% rác bán được!
            time.sleep(0.45)
            final_left = _scan_moss_sell_slots()
            last_remaining = len(final_left)

            if total_sold > 0:
                summary_names = [
                    f"{'[Exc] ' if it.get('exc', 0) > 0 else ''}{it.get('name', 'Item')}+{it.get('level', 0)}"
                    for it in all_sold_items[:6]
                ]
                sum_text = ", ".join(summary_names)
                if len(all_sold_items) > 6:
                    sum_text += f" ... (+{len(all_sold_items)-6} món khác)"
                rem_note = f" (⛔ vẫn còn {last_remaining} món rác chưa bán hết!)" if last_remaining > 0 else " — đã bán sạch 100% đồ rác Moss!"
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, cnt=total_sold, st=sum_text, rn=rem_note: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] 💰 Đã bán thành công {cnt} món đồ rác Moss ({st}){rn}"
                ))
            else:
                if last_err == "merchant_not_open":
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚠️ Shop thương nhân chưa mở sẵn sàng. Sẽ thử lại ở lượt sau."
                    ))
                elif last_err == "server_not_confirm":
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name, cc=last_cand: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚠️ Phát hiện {cc} món đồ rác nhưng Server chưa phản hồi giao dịch bán đồ."
                    ))
                elif last_remaining == 0:
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ℹ️ Không phát hiện món đồ rác Moss nào cần bán (hòm đã sạch)."
                    ))

            # Đóng phiên giao dịch Shop tại Rhea/Silvia (gửi C1:31 và dọn WindowHandler)
            # CHÚ Ý: Phải chờ unlock_character_and_inventory() xử lý xong TRƯỚC khi quay lại mở Moss,
            # tuyệt đối không gọi unlock (C1:31) sau khi _move_back_to_moss() đã mở bảng Moss!
            eng.close_merchant_npc()
            eng.unlock_character_and_inventory()
            t_close = time.time()
            while time.time() - t_close < 1.5:
                if not eng.is_merchant_open():
                    break
                time.sleep(0.1)
            time.sleep(0.35)

            # CHỐT CHẶN NGHIÊM NGẶT: Còn bất kỳ món đồ rác bán được nào -> TUYỆT ĐỐI KHÔNG quay lại NPC Moss để quay tiếp!
            if last_remaining > 0:
                rem_preview = ", ".join(str(x) for x in final_left[:8])
                self.app.after(0, lambda s=self.slot_idx, c=self.char_name, rem=last_remaining, rp=rem_preview: self.app.append_moss_log(
                    f"[Slot {s:02d} - {c}] ⛔ Vẫn còn {rem} món đồ rác chưa bán sạch (ô: {rp}). KHÔNG di chuyển về NPC Moss để tránh quay khi chưa sạch rác!"
                ))
                return False

            # BƯỚC 4: Đã xác minh bán sạch 100% rác (last_remaining == 0) -> quay lại bệ NPC Moss (22, 225) và mở lại bảng
            moved_back_to_moss = True
            self._move_back_to_moss(eng)
            return bool(total_sold > 0)
        except Exception as e:
            self.app.after(0, lambda s=self.slot_idx, c=self.char_name, err=str(e): self.app.append_moss_log(
                f"[Slot {s:02d} - {c}] ⚠️ Lỗi trong quá trình tự động đi bán đồ Moss: {err}"
            ))
            return False
        finally:
            if not moved_back_to_moss:
                try:
                    eng.unlock_character_and_inventory()
                except Exception:
                    pass

    def sell_moss_inventory(self):
        """Kích hoạt thủ công tiến trình đi bán đồ Moss +5..+7 tại NPC Silvia trên luồng riêng."""
        self._manual_selling = True
        def _run():
            try:
                self.sell_moss_items_at_merchant()
            finally:
                self._manual_selling = False
        threading.Thread(target=_run, daemon=True).start()

    def _move_back_to_moss(self, eng) -> bool:
        """Di chuyển quay trở lại tọa độ NPC Moss (22, 225) và mở lại bảng quay."""
        if not eng or not eng.is_ready:
            return False

        self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
            f"[Slot {s:02d} - {c}] 🚶 Đang quay trở lại bệ NPC Moss (22, 225)..."
        ))

        reached_moss = False
        for attempt in range(2):
            eng.start_auto_move(22, 225, helper=False)
            start_t = time.time()
            while time.time() - start_t < 12.0:
                time.sleep(0.4)
                if not getattr(self, "moss_running", True) and not getattr(self, "_manual_selling", False):
                    eng.stop_auto_move()
                    return False

                p_info = eng.get_player_info()
                if p_info:
                    px = p_info.get("x", 0) or p_info.get("tileX", 0)
                    py = p_info.get("y", 0) or p_info.get("tileY", 0)
                    if px > 0 and py > 0 and max(abs(px - 22), abs(py - 225)) <= 3:
                        reached_moss = True
                        break

            if reached_moss:
                break

        eng.stop_auto_move()
        time.sleep(0.45)

        # Bảo đảm đứng sát đúng NPC Moss thực tế (<= 3 ô) và mở lại phiên quay thưởng từ Server
        if getattr(self, "moss_running", True):
            try:
                npc_moss = eng.find_moss_npc()
                if npc_moss and npc_moss.get("found"):
                    self._ensure_near_moss_npc(eng, npc_info=npc_moss, max_dist=3.0)

                reopened = False
                for _attempt in range(3):
                    if not getattr(self, "moss_running", True):
                        break
                    res_open = eng.interact_moss_npc(self.moss_category, force_reopen=True)
                    if not res_open or not res_open.get("success"):
                        self._ensure_near_moss_npc(eng, npc_info=None, max_dist=3.0)
                    for _ in range(25):
                        if not getattr(self, "moss_running", True):
                            break
                        if eng.is_moss_ready():
                            reopened = True
                            break
                        time.sleep(0.1)
                    if reopened:
                        try:
                            eng.reset_moss_ui(self.moss_category)
                        except Exception:
                            pass
                        time.sleep(0.25)
                        break
                    time.sleep(0.35)
                if reopened:
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] 🎰 Đã tự động mở lại bảng NPC Moss (22, 225) từ Server. Tiếp tục chu trình quay thưởng!"
                    ))
                else:
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] ⚠️ Đã quay lại bệ Moss nhưng Server chưa mở lại bảng, vòng lặp sẽ tự thử lại..."
                    ))
            except Exception:
                pass
        return reached_moss

    def move_to_moss_elbeland(self) -> bool:
        """Tự động chuyển map Elbeland và di chuyển tới tọa độ NPC Moss Merchant (22, 225) (chống chồng lấn với start_moss)."""
        if getattr(self, "_moss_moving_to_npc", False):
            return True

        def _exec():
            self._moss_moving_to_npc = True
            eng = None
            try:
                if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game!"))
                    return
                eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
                if not eng:
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d}] ❌ Không tìm thấy Direct Engine!"))
                    return
                if not eng.is_ready:
                    eng.attach()

                if self.is_in_mirror_or_entered_current_event():
                    self.app.after(0, lambda s=self.slot_idx, c=self.char_name: self.app.append_moss_log(
                        f"[Slot {s:02d} - {c}] 🛡️ Đang/đã vào Mirror khung giờ này — không di chuyển tới Moss."
                    ))
                    return

                # 1. Tạm dừng Auto Train nếu đang chạy để tránh xung đột di chuyển / giữ bãi
                if self.worker or self.auto_requested:
                    self.moss_paused_worker = True
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏸️ Tạm dừng Auto Train để tham gia sự kiện Moss..."))
                    self.stop_auto("Tạm dừng Auto Train tham gia sự kiện Moss Merchant", trigger_by="EVENT")
                    time.sleep(0.3)

                # 2. Tắt MuHelper trước khi chuyển map nếu đang chạy (MEGAMU cấm warp khi Helper đang đánh)
                if eng.is_helper_active(force_refresh=True):
                    self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚔️ Tạm tắt MuHelper để chuyển map về Elbeland..."))
                    eng.stop_helper()
                    time.sleep(0.3)

                # 3. Kiểm tra xem nhân vật đã ở Elbeland (map 51) chưa
                pinfo = eng.get_player_info()
                need_warp = True
                if pinfo:
                    cmap = pinfo.get("mapId", -1)
                    cx = pinfo.get("tileX", pinfo.get("x", 0))
                    cy = pinfo.get("tileY", pinfo.get("y", 0))
                    # Map 51: Elbeland
                    if cmap == 51:
                        dist = ((cx - 22) ** 2 + (cy - 225) ** 2) ** 0.5
                        if dist <= 3:
                            self.app.after(0, lambda: self.app.append_moss_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] 📍 Đã đứng sẵn tại NPC Moss (22, 225) ở Elbeland."
                            ))
                            return
                        # Đã ở trong Elbeland nhưng chưa tới sát bệ Moss -> Chỉ cần bước đi, không cần warp
                        need_warp = False

                if need_warp:
                    try:
                        eng.close_moss()
                        eng.unlock_character_and_inventory()
                    except Exception:
                        pass
                    warped_mv = False
                    for wt in range(3):
                        self.app.after(0, lambda a=wt+1: self.app.append_moss_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] 🚶 Đang chuyển map về Elbeland (lần {a}/3)..."
                        ))
                        eng.send_chat("/m Elbeland")
                        t_mv = time.time()
                        while time.time() - t_mv < 5.0:
                            time.sleep(0.3)
                            pi_mv = eng.get_player_info()
                            if pi_mv and int(pi_mv.get("mapId", -1) if pi_mv.get("mapId") is not None else -1) == 51:
                                warped_mv = True
                                break
                        if warped_mv:
                            time.sleep(0.4)
                            break
                    if not warped_mv:
                        self.app.after(0, lambda: self.app.append_moss_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Không thể chuyển về Elbeland sau 3 lần thử!"
                        ))
                        return

                self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 📍 Đang tự động bước tới tọa độ NPC Moss (22, 225)..."))
                eng.start_auto_move(22, 225, helper=False)

                # Chờ thông minh tối đa 8s xem nhân vật đã tới gần (22, 225) chưa
                start_walk = time.time()
                while time.time() - start_walk < 8.0:
                    time.sleep(0.4)
                    cur_info = eng.get_player_info()
                    if cur_info:
                        cx = cur_info.get("tileX", cur_info.get("x", 0))
                        cy = cur_info.get("tileY", cur_info.get("y", 0))
                        if ((cx - 22) ** 2 + (cy - 225) ** 2) ** 0.5 <= 3.5:
                            break
                try:
                    eng.stop_auto_move()
                except Exception:
                    pass

                self.app.after(0, lambda: self.app.append_moss_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] 📍 Đã đến tọa độ (22, 225). Sẵn sàng chờ NPC Moss xuất hiện để click mở bảng..."))
            finally:
                self._moss_moving_to_npc = False

        threading.Thread(target=_exec, daemon=True).start()
        return True

    def auto_stack_jewels(self) -> Dict[str, Any]:
        """Tự động gom gọn các ô ngọc lẻ trong hòm đồ cho Slot này."""
        if getattr(self, "_stacking_running", False):
            return {"ok": False, "error": "already_running"}
        self._stacking_running = True
        try:
            if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                return {"ok": False, "error": "not_connected"}
            eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
            if not eng:
                return {"ok": False, "error": "no_engine"}
            if not eng.is_ready:
                eng.attach()
            if eng.is_ready:
                self.engine = eng

            res = eng.auto_stack_jewels()
            if not res.get("ok", False):
                err_msg = res.get("error", "Unknown")
                self.app.after(0, lambda: self.app.append_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Lỗi gom ngọc: {err_msg}"
                ))
                return res

            moved = res.get("moved", 0)
            details = res.get("details", [])
            total_jewels = res.get("total_jewels", 0)
            counts = res.get("counts", {})
            if moved > 0:
                names = set(d.get("name") for d in details if d.get("name"))
                names_str = f" ({', '.join(names)})" if names else ""
                self.app.after(0, lambda: self.app.append_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 💎 ĐÃ SẮP XẾP & DỒN GỌN {moved} VIÊN NGỌC{names_str} VÀO CÁC Ô TRỐNG LIỀN KỀ (Bảo toàn 100% ngọc)!"
                ))
            elif total_jewels > 0:
                self.app.after(0, lambda: self.app.append_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 💎 {total_jewels} viên ngọc trong hòm đồ đã nằm ở vị trí liền kề gọn gàng, không cần dồn thêm."
                ))
            else:
                self.app.after(0, lambda: self.app.append_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 💎 Hòm đồ không có ngọc lẻ."
                ))
            return res
        finally:
            self._stacking_running = False

    def auto_distribute_points(self) -> Dict[str, Any]:
        """Thực hiện cộng toàn bộ điểm Point dư hiện có cho Slot này ngay lập tức."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return {"ok": False, "error": "not_connected", "points": 0}
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return {"ok": False, "error": "no_engine", "points": 0}
        if not eng.is_ready:
            eng.attach()
        if not eng.is_ready:
            self.app.log_message(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Direct Engine chưa sẵn sàng để cộng Point.",
                "WARNING",
            )
            return {"ok": False, "error": "engine_not_ready", "points": 0}
        self.engine = eng

        info = eng.get_player_info(max_age=0.0) or {}
        pts = int(info.get("points", 0) or 0)
        if pts <= 0:
            self.app.log_message(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⭐ Hiện tại không có điểm Point dư (0 pts).",
                "INFO",
            )
            return {"ok": True, "points": 0, "distributed": False}

        class_id = int(info.get("classId", self.class_id if self.class_id is not None else -1))
        class_code = CLASS_ID_TO_CODE.get(class_id, self.class_code or "DK")
        stat_mode = str(getattr(self, "stat_mode", "auto_class") or "auto_class")
        raw_ratio = None
        if stat_mode == "custom" and isinstance(getattr(self, "stat_ratio", None), dict):
            raw_ratio = self.stat_ratio
            class_code = getattr(self, "custom_class", "") or class_code
        else:
            profiles = ConfigPersistenceManager.load_class_stat_profiles()
            if profiles and class_code in profiles and isinstance(profiles[class_code].get("stat_ratio"), dict):
                raw_ratio = profiles[class_code]["stat_ratio"]

        ratio = {
            k: max(0.0, float((raw_ratio or {}).get(k, 0.0) or 0.0))
            for k in ("str", "agi", "vit", "ene", "cmd")
        }
        ratio_sum = sum(ratio.values())
        if ratio_sum <= 0.0:
            ratio = {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0}
            ratio_sum = 1.0
        ratio = {k: v / ratio_sum for k, v in ratio.items()}

        p_str = int(pts * ratio["str"])
        p_agi = int(pts * ratio["agi"])
        p_vit = int(pts * ratio["vit"])
        p_ene = int(pts * ratio["ene"])
        p_cmd = int(pts * ratio["cmd"])

        rem = pts - (p_str + p_agi + p_vit + p_ene + p_cmd)
        if rem > 0:
            top_stat = max(ratio.items(), key=lambda x: x[1])[0]
            if top_stat == "str": p_str += rem
            elif top_stat == "agi": p_agi += rem
            elif top_stat == "vit": p_vit += rem
            elif top_stat == "ene": p_ene += rem
            elif top_stat == "cmd": p_cmd += rem

        ok = bool(eng.add_stats(p_str, p_agi, p_vit, p_ene, p_cmd))
        stat_parts = []
        if p_str > 0: stat_parts.append(f"Str +{p_str}")
        if p_agi > 0: stat_parts.append(f"Agi +{p_agi}")
        if p_vit > 0: stat_parts.append(f"Vit +{p_vit}")
        if p_ene > 0: stat_parts.append(f"Ene +{p_ene}")
        if p_cmd > 0: stat_parts.append(f"Cmd +{p_cmd}")
        stat_desc = ", ".join(stat_parts) if stat_parts else "0"
        if ok:
            self.app.log_message(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⭐ Đã cộng +{pts} Point [{class_code}]: {stat_desc}",
                "SUCCESS",
            )
        else:
            self.app.log_message(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Gửi lệnh cộng +{pts} Point thất bại.",
                "WARNING",
            )
        return {
            "ok": ok,
            "points": pts,
            "distributed": ok,
            "class_code": class_code,
            "stats": {"str": p_str, "agi": p_agi, "vit": p_vit, "ene": p_ene, "cmd": p_cmd},
        }

    def check_mirror_ticket(self) -> Dict[str, Any]:
        """Kiểm tra xem slot này có vé Mirror of Dimensions (item 7279) trong hòm đồ không."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return {"hasTicket": False, "count": 0, "slots": [], "error": "not_connected"}
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return {"hasTicket": False, "count": 0, "slots": [], "error": "no_engine"}
        if not eng.is_ready:
            eng.attach()
        info = eng.get_mirror_ticket_info()
        self.cached_mirror_ticket_info = info
        if info.get("hasTicket") and info.get("slots"):
            self.cached_mirror_ticket_slot = int(info["slots"][0])
        return info

    def prepare_mirror_event(self) -> bool:
        """Giai đoạn chuẩn bị trước 5 phút: Tắt helper, chuyển về Event Map / Lugard, và kiểm tra vé."""
        def _exec():
            if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                return
            if not getattr(self, "mirror_enabled", True):
                return
            if hasattr(self.app, "cb_mirror_auto_prep_before") and self.app.cb_mirror_auto_prep_before.get() != 1:
                return
            eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
            if not eng:
                return
            if not eng.is_ready:
                eng.attach()

            # 1. Tạm dừng AutoTrain & Auto Helper / đánh quái ngoài bãi
            self._pause_train_for_mirror("Tạm dừng AutoTrain để chuẩn bị sự kiện Double Goer")
            try:
                if eng.is_helper_active():
                    eng.stop_helper()
            except Exception:
                pass

            # 2. Dịch chuyển về Event Map & di chuyển sát chân Lugard (229, 22)
            if not getattr(self, "mirror_enabled", True) or (hasattr(self.app, "cb_mirror_auto_prep_before") and self.app.cb_mirror_auto_prep_before.get() != 1):
                return
            self.move_to_event_map()
            time.sleep(0.3)
            if not getattr(self, "mirror_enabled", True) or (hasattr(self.app, "cb_mirror_auto_prep_before") and self.app.cb_mirror_auto_prep_before.get() != 1):
                if hasattr(eng, "cancel_move"):
                    eng.cancel_move()
                return
            self.move_to_lugard()

            # 3. Chờ client ổn định sau chuyển map rồi kiểm tra vé trong túi đồ (poll tối đa 3.5s)
            t_info = {}
            for _ in range(7):
                time.sleep(0.5)
                t_info = eng.get_mirror_ticket_info()
                if t_info.get("hasTicket") or t_info.get("hasOnlySign"):
                    break
            if t_info.get("hasTicket"):
                if t_info.get("slots"):
                    self.cached_mirror_ticket_slot = int(t_info["slots"][0])
                details = t_info.get("details", [])
                main_slots = [d["slot"] for d in details if not d.get("isExtended")]
                ext_slots = [d["slot"] for d in details if d.get("isExtended")]
                loc_parts = []
                if main_slots:
                    loc_parts.append(f"Hòm chính ô [{', '.join(str(s) for s in main_slots)}]")
                if ext_slots:
                    loc_parts.append(f"Ba lô phụ ô [{', '.join(str(s) for s in ext_slots)}]")
                loc_str = " • ".join(loc_parts) if loc_parts else f"ô [{', '.join(str(s) for s in t_info.get('slots', []))}]"
                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ✅ Đã sẵn sàng {t_info.get('count')} vé Mirror ({loc_str})!"
                ))
            elif t_info.get("hasOnlySign"):
                signs_str = ", ".join(str(s) for s in t_info.get("signs", []))
                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ CHÚ Ý: Tìm thấy Mảnh Vé Sign of Dimensions tại ô [{signs_str}], chưa ghép thành vé Mirror hoàn chỉnh!"
                ))
            else:
                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ CẢNH BÁO: Chưa tìm thấy vé Mirror of Dimensions (Item 7279) trong hòm đồ (đã quét ô 12-203)!"
                ))

        threading.Thread(target=_exec, daemon=True).start()
        return True

    def move_to_lugard(self) -> bool:
        """Di chuyển nhân vật đến sát vị trí NPC Lugard (229, 22 tại Event Square hoặc 49, 216 tại Elbeland)."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng or not eng.is_ready:
            return False
        try:
            pinfo = eng.get_player_info()
            if pinfo:
                cmap = pinfo.get("mapId", -1)
                # Map 53: Event Square, Map 40: Event Square VIP
                if cmap in (53, 40):
                    return eng.move_to(229, 22)
                elif cmap == 51: # Elbeland
                    return eng.move_to(49, 216)
                else:
                    eng.send_chat("/m ev")
                    time.sleep(0.5)
                    return eng.move_to(229, 22)
        except Exception:
            pass
        return True

    def move_to_event_map(self) -> bool:
        """Chuyển sang bản đồ Event Square (/m ev) nếu nhân vật đang ở map khác."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng or not eng.is_ready:
            return False
        try:
            pinfo = eng.get_player_info()
            if pinfo:
                cmap = pinfo.get("mapId", -1)
                # Map 53: Event Square, Map 40: Event Square VIP/Alt, Map 82-90: Double Goer (chuẩn PAGCDNAAHMO)
                if (cmap in (53, 40)) or (82 <= cmap <= 90):
                    return True
            eng.send_chat("/m ev")
            time.sleep(0.4)
            return True
        except Exception:
            return False

    move_to_lugard_elbeland = move_to_lugard

    def click_mirror_npc(self) -> bool:
        """Kích hoạt đối thoại NPC Lugard trong Game thật tại vị trí hiện tại (đứng yên, không di chuyển)."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()

        if hasattr(eng, "cancel_move"):
            try:
                eng.cancel_move()
            except Exception:
                pass
        if hasattr(eng, "stop_auto_move"):
            try:
                eng.stop_auto_move()
            except Exception:
                pass

        return eng.click_mirror_npc()

    def run_mirror_in_dungeon_lifecycle(self, force: bool = False):
        """
        Chu trình tự động hoàn chỉnh bên trong Map Double Goer (Map 65-68):
        - Giai đoạn 1: Khi vừa vào cổng (khung :10 - :15), đứng yên trong vùng an toàn (Safe Zone), KHÔNG bật Helper.
        - Giai đoạn 2: Đến phút thứ :16 trở đi, tự động bước ra khỏi vùng an toàn (Step-Out 6-7 bước), sau đó mới bật Helper.
        - Giai đoạn 3: Trong suốt trận đấu, Radar liên tục quét thực thể mặt đất, ƯU TIÊN TUYỆT ĐỐI nhặt 3 rương:
          + 2 "Reward Chest"
          + 1 "Final Reward Chest"
          (Bỏ qua mọi vật phẩm rác khác).
        - Giai đoạn 4: Khi hết sự kiện (bị đá về thành), tự động khôi phục Auto Train và quay lại bãi train ban đầu.
        """
        if getattr(self, "_mirror_dungeon_running", False):
            return

        # KIỂM TRA BẬT/TẮT: Nếu slot hoặc tính năng ra bãi bị tắt thì tuyệt đối không chạy
        if not getattr(self, "mirror_enabled", True) and not force:
            return
        if hasattr(self.app, "cb_mirror_auto_lifecycle") and (self.app.cb_mirror_auto_lifecycle.get() != 1) and not force:
            return

        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return
        if not getattr(eng, "is_ready", False):
            try:
                eng.attach()
            except Exception:
                pass

        is_in_mirror = eng.is_mirror_event_map()
        if not is_in_mirror and not force:
            # Rate-limit thông báo "chưa vào map" để tránh spam/trùng log
            now_ts = time.time()
            last_info = float(getattr(self, "_last_mirror_outside_log_ts", 0.0) or 0.0)
            if now_ts - last_info >= 8.0:
                self._last_mirror_outside_log_ts = now_ts
                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ℹ️ Nhân vật hiện ở map ngoài, chưa vào Double Goer. Tự ra bãi :16 sẽ chạy khi vào cổng."
                ))
            return

        def _dungeon_worker():
            with self._mirror_lock:
                if self._mirror_dungeon_running:
                    return
                # force=True từ nút UI: nếu chưa trong map thì không chạy (tránh mở lifecycle giả)
                if not eng.is_mirror_event_map():
                    if force:
                        self.app.after(0, lambda: self.app.append_mirror_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Chưa vào Double Goer — lifecycle sẽ tự chạy sau khi vào cổng."
                        ))
                    return
                self._mirror_dungeon_running = True
                self._last_mirror_entered_hour_key = datetime.now().strftime("%Y-%m-%d_%H")

            try:
                self._pause_train_for_mirror("Đang trong sự kiện Double Goer")
                self.app.after(0, lambda: self.app.update_mirror_slot_status(self.slot_idx, "⏳ Chờ :16 xuất kích", text_color="#f59e0b"))
                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ ĐÃ VÀO DOUBLE GOER! Đang đứng yên trong vùng an toàn (5 phút), chờ đúng phút thứ :16 mới bước ra bãi..."
                ))

                # Đảm bảo đứng yên tuyệt đối trong vùng an toàn và tắt Helper trong thời gian chờ trước phút :16
                now_init = datetime.now()
                if 10 <= now_init.minute < 16:
                    try:
                        if hasattr(eng, "cancel_move"):
                            eng.cancel_move()
                        if hasattr(eng, "stop_auto_move"):
                            eng.stop_auto_move()
                        if hasattr(eng, "is_helper_active") and eng.is_helper_active(force_refresh=True):
                            eng.stop_helper()
                    except Exception:
                        pass

                scanner = None
                if MemoryScanner and self.assigned_pid:
                    try:
                        scanner = MemoryScanner(self.assigned_pid)
                    except Exception:
                        scanner = None

                spawn_x, spawn_y = -1, -1
                if scanner and scanner.base_addr:
                    try:
                        p_data = scanner.scan_radar(radius=6.0)
                        if p_data and "player" in p_data:
                            spawn_x = p_data["player"].get("x", -1)
                            spawn_y = p_data["player"].get("y", -1)
                    except Exception:
                        pass
                if (spawn_x <= 0 or spawn_y <= 0) and eng:
                    try:
                        tele = eng.get_player_info()
                        if tele:
                            spawn_x = tele.get("x", -1)
                            spawn_y = tele.get("y", -1)
                    except Exception:
                        pass

                has_stepped_out = False
                looted_chests = 0
                opened_chest_keys = set()
                chest_attempt_counts = {}
                chest_seen_times = {}
                helper_disabled_for_exit = False
                stand_x, stand_y = -1, -1

                def _read_cur_xy():
                    cx, cy = -1, -1
                    try:
                        t_info = eng.get_player_info(max_age=0.05) if hasattr(eng, "get_player_info") else None
                        if not t_info and self.engine and hasattr(self.engine, "read_player_info_via_ram"):
                            t_info = self.engine.read_player_info_via_ram()
                        if t_info:
                            cx = int(t_info.get("x", t_info.get("tileX", -1)))
                            cy = int(t_info.get("y", t_info.get("tileY", -1)))
                    except Exception:
                        pass
                    if (cx <= 0 or cy <= 0) and scanner and scanner.base_addr:
                        try:
                            rd = scanner.scan_radar(radius=8.0)
                            cp = rd.get("player", {})
                            cx = int(cp.get("x", cx))
                            cy = int(cp.get("y", cy))
                        except Exception:
                            pass
                    return cx, cy

                def _read_cur_map_id() -> int:
                    mid = -1
                    try:
                        t_info = eng.get_player_info(max_age=0.2) if hasattr(eng, "get_player_info") else None
                        if not t_info and self.engine and hasattr(self.engine, "read_player_info_via_ram"):
                            t_info = self.engine.read_player_info_via_ram()
                        if t_info:
                            mid = int(t_info.get("mapId", -1))
                    except Exception:
                        pass
                    return mid

                # Bảng tọa độ cố định tại 4 cửa Double Goer theo phân tích thực tế:
                # - Cửa 1 (Tây-Nam / SW - Map ID 65, vùng x < 127, y < 127): Safe Zone quanh (55, 61) -> Đứng cố định tại (75, 66)
                # - Cửa 2 (Đông-Nam / SE - Map ID 66, vùng x >= 127, y < 127): Safe Zone quanh (193, 57) -> Đứng cố định tại (188, 70)
                # - Cửa 3 (Đông-Bắc / NE - Map ID 67, vùng x >= 127, y >= 127): Safe Zone quanh (203, 194) -> Đứng cố định tại (185, 187)
                # - Cửa 4 (Tây-Bắc / NW - Map ID 68, vùng x < 127, y >= 127): Safe Zone quanh (62, 202) -> Đứng cố định tại (68, 180)
                MIRROR_FIXED_GATES = {
                    "SW": {
                        "map_ids": (65, 82, 86),
                        "label": "Cửa 1 - Tây Nam (Map 65)",
                        "safe_rect": (50, 65, 55, 65),
                        "target": (75, 66),
                        "waypoints": [(63, 65), (69, 66), (75, 66)],
                    },
                    "SE": {
                        "map_ids": (66, 83, 87),
                        "label": "Cửa 2 - Đông Nam (Map 66)",
                        "safe_rect": (189, 199, 51, 64),
                        "target": (188, 70),
                        "waypoints": [(188, 64), (188, 70)],
                    },
                    "NE": {
                        "map_ids": (67, 84, 88),
                        "label": "Cửa 3 - Đông Bắc (Map 67)",
                        "safe_rect": (193, 208, 189, 200),
                        "target": (185, 187),
                        "waypoints": [(195, 188), (190, 187), (185, 187)],
                    },
                    "NW": {
                        "map_ids": (68, 85, 89, 90),
                        "label": "Cửa 4 - Tây Bắc (Map 68)",
                        "safe_rect": (56, 70, 190, 207),
                        "target": (68, 180),
                        "waypoints": [(68, 194), (68, 187), (68, 180)],
                    },
                }

                def _get_quadrant_info(ref_x: int = -1, ref_y: int = -1, ref_map_id: int = -1):
                    rx = ref_x if ref_x > 0 else spawn_x
                    ry = ref_y if ref_y > 0 else spawn_y
                    if rx <= 0 or ry <= 0:
                        rx, ry = _read_cur_xy()
                    # 1. Xác định chính xác cửa dựa trên vùng tọa độ thực tế trên bản đồ 256x256
                    if rx > 0 and ry > 0:
                        if rx < 127 and ry < 127:
                            g = MIRROR_FIXED_GATES["SW"]
                            return "SW", g["safe_rect"], g["target"], g["waypoints"], g["label"]
                        if rx >= 127 and ry < 127:
                            g = MIRROR_FIXED_GATES["SE"]
                            return "SE", g["safe_rect"], g["target"], g["waypoints"], g["label"]
                        if rx >= 127 and ry >= 127:
                            g = MIRROR_FIXED_GATES["NE"]
                            return "NE", g["safe_rect"], g["target"], g["waypoints"], g["label"]
                        if rx < 127 and ry >= 127:
                            g = MIRROR_FIXED_GATES["NW"]
                            return "NW", g["safe_rect"], g["target"], g["waypoints"], g["label"]
                    # 2. Nếu chưa đọc được tọa độ, tra cứu trực tiếp theo ID Map (65, 66, 67, 68 / 82..90)
                    mid = ref_map_id if ref_map_id > 0 else _read_cur_map_id()
                    for q_key, g in MIRROR_FIXED_GATES.items():
                        if mid in g["map_ids"]:
                            return q_key, g["safe_rect"], g["target"], g["waypoints"], g["label"]
                    g_def = MIRROR_FIXED_GATES["SW"]
                    return "SW", g_def["safe_rect"], g_def["target"], g_def["waypoints"], g_def["label"]

                def _is_in_safe_zone(chk_x: int, chk_y: int) -> bool:
                    if chk_x <= 0 or chk_y <= 0:
                        return False
                    # 4 tọa độ chiến đấu cố định (75,66), (188,70), (185,187), (68,180) tuyệt đối KHÔNG phải Safe Zone
                    for g in MIRROR_FIXED_GATES.values():
                        tx, ty = g["target"]
                        if math.hypot(chk_x - tx, chk_y - ty) <= 4.0:
                            return False
                    _, (x1, x2, y1, y2), _, _, _ = _get_quadrant_info(chk_x, chk_y)
                    if (x1 <= chk_x <= x2) and (y1 <= chk_y <= y2):
                        return True
                    if (122 <= chk_x <= 133) and (121 <= chk_y <= 131):
                        return True
                    return False

                def _dist_from_safe_zone(chk_x: int, chk_y: int) -> float:
                    if chk_x <= 0 or chk_y <= 0:
                        return 999.0
                    _, (x1, x2, y1, y2), _, _, _ = _get_quadrant_info(chk_x, chk_y)
                    dx = max(0, x1 - chk_x, chk_x - x2)
                    dy = max(0, y1 - chk_y, chk_y - y2)
                    return math.hypot(dx, dy)

                def _stop_movement_immediately():
                    if hasattr(eng, "cancel_move"):
                        try: eng.cancel_move()
                        except Exception: pass
                    if hasattr(eng, "stop_auto_move"):
                        try: eng.stop_auto_move()
                        except Exception: pass
                    if scanner and hasattr(scanner, "stop_player_movement"):
                        try: scanner.stop_player_movement()
                        except Exception: pass

                def _is_valid_live_monster(m: dict) -> bool:
                    if not m or m.get("is_scout"):
                        return False
                    cid = int(m.get("classId", m.get("class_id", -1)))
                    if cid in (540, 541, 542, 528, 723, 45):
                        return False
                    if not (529 <= cid <= 539):
                        if m.get("is_npc"):
                            return False
                        sub_t = str(m.get("sub_type") or "").lower()
                        if sub_t.startswith("npc"):
                            return False
                    n_low = str(m.get("name") or "").lower()
                    if any(k in n_low for k in ("lugard", "sartigan", "chest", "baú", "bau", "tesouro", "caixa", "coffer", "rương", "guard", "statue")):
                        return False
                    mx, my = int(m.get("x", -1)), int(m.get("y", -1))
                    if mx <= 0 or my <= 0 or _is_in_safe_zone(mx, my):
                        return False
                    return True

                def _is_valid_mirror_chest(ch: dict) -> bool:
                    if not ch or ch.get("is_scout"):
                        return False
                    cid = int(ch.get("classId", ch.get("class_id", -1)))
                    # Loại trừ tuyệt đối NPC Lugard (540, 723, 45) và toàn bộ Quái/Boss Double Goer (529..539)
                    if cid in (540, 723, 45) or (529 <= cid <= 539):
                        return False
                    n_low = str(ch.get("name") or "").lower()
                    if any(k in n_low for k in ("lugard", "sartigan", "monster #", "butcher", "walker", "mammoth", "larva", "doppelganger")):
                        return False
                    cx, cy = int(ch.get("x", -1)), int(ch.get("y", -1))
                    if cx <= 0 or cy <= 0 or _is_in_safe_zone(cx, cy):
                        return False
                    cdist = float(ch.get("distance", ch.get("dist", 999)))
                    # Mở rộng ô quét rương khi đánh boss rơi ra (lên 30.0 ô để không bao giờ bị sót rương quà)
                    if cdist > 30.0:
                        return False
                    # Đảm bảo rương thuộc hành lang nhánh cửa hiện tại (cách chốt cố định <= 32.0 ô)
                    if stand_x > 0 and stand_y > 0 and math.hypot(cx - stand_x, cy - stand_y) > 32.0:
                        return False
                    is_chest_id = cid in (541, 542, 528)
                    is_chest_kw = any(k in n_low for k in ("reward chest", "final reward", "chest", "baú", "bau", "tesouro", "caixa", "coffer", "rương"))
                    return is_chest_id or is_chest_kw

                def _walk_back_to_fixed_spot():
                    """Di chuyển nhân vật quay về trọn vẹn tọa độ cố định (stand_x, stand_y) rồi mới dừng và bật lại Helper."""
                    if stand_x <= 0 or stand_y <= 0 or not hasattr(eng, "move_to"):
                        return
                    c_px, c_py = _read_cur_xy()
                    if c_px > 0 and c_py > 0 and math.hypot(c_px - stand_x, c_py - stand_y) <= 2.0:
                        return
                    try:
                        if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                            eng.stop_helper()
                            time.sleep(0.12)
                    except Exception:
                        pass
                    eng.move_to(stand_x, stand_y)
                    for _bstep in range(26):
                        if not getattr(self, "_mirror_dungeon_running", False) or (not force and (not getattr(self, "mirror_enabled", True) or (hasattr(self.app, "cb_mirror_auto_lifecycle") and self.app.cb_mirror_auto_lifecycle.get() != 1))):
                            break
                        time.sleep(0.30)
                        bx, by = _read_cur_xy()
                        if bx > 0 and by > 0:
                            if math.hypot(bx - stand_x, by - stand_y) <= 2.0:
                                break
                            if _bstep % 3 == 2:
                                eng.move_to(stand_x, stand_y)
                    _stop_movement_immediately()
                    time.sleep(0.15)

                # Xác định sẵn tọa độ cố định của cửa hiện tại ngay khi vào map Double Goer
                spot_key = str(self.char_name).strip() if getattr(self, "char_name", None) else f"slot_{self.slot_idx}"
                init_map_id = _read_cur_map_id()
                cur_quad, _, fixed_gate_xy, _, cur_gate_label = _get_quadrant_info(spawn_x, spawn_y, init_map_id)
                stand_x, stand_y = int(fixed_gate_xy[0]), int(fixed_gate_xy[1])

                while eng and eng.is_mirror_event_map():
                    # KIỂM TRA BẬT/TẮT: Nếu chạy tự động mà người dùng bỏ tích slot hoặc tính năng ra bãi -> Dừng ngay
                    # (Nếu bấm tay nút '⚔️ Ra bãi' force=True thì vẫn chạy hết chu trình cho tới khi ra khỏi map hoặc bấm Dừng)
                    is_slot_on = force or getattr(self, "mirror_enabled", True)
                    is_life_on = force or (hasattr(self.app, "cb_mirror_auto_lifecycle") and (self.app.cb_mirror_auto_lifecycle.get() == 1))
                    if not is_slot_on or not is_life_on or not getattr(self, "_mirror_dungeon_running", False):
                        if hasattr(eng, "cancel_move"):
                            try: eng.cancel_move()
                            except Exception: pass
                        if hasattr(eng, "stop_auto_move"):
                            try: eng.stop_auto_move()
                            except Exception: pass
                        break

                    now = datetime.now()

                    # TỰ ĐỘNG TẮT MUHELPER TỪ PHÚT THỨ :26 ĐỂ CHUẨN BỊ VỀ THÀNH AN TOÀN (CHỐNG LỖI/POPUP CỦA GAME)
                    is_helper_allowed = (now.minute < 26)
                    if not is_helper_allowed:
                        if not helper_disabled_for_exit:
                            helper_disabled_for_exit = True
                            try:
                                if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                                    eng.stop_helper()
                            except Exception:
                                pass
                            self.app.after(0, lambda: self.app.append_mirror_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏱️ ĐÃ ĐẾN PHÚT THỨ :26! Tự động tắt MuHelper để chuẩn bị về thành an toàn (tránh lỗi popup)..."
                            ))
                        else:
                            try:
                                if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                                    eng.stop_helper()
                            except Exception:
                                pass

                    # BƯỚC 1: ĐỨNG YÊN TRONG VÙNG AN TOÀN (:10 -> :15:59), ĐẾN ĐÚNG PHÚT :16 KIỂM TRA MAP/CỬA VÀ DI CHUYỂN RA TỌA ĐỘ FIX CỐ ĐỊNH
                    if not has_stepped_out:
                        if 16 <= now.minute <= 32:
                            px, py = spawn_x, spawn_y
                            cur_x, cur_y = _read_cur_xy()
                            if cur_x > 0 and cur_y > 0:
                                px, py = cur_x, cur_y
                            cur_map_id = _read_cur_map_id()

                            quad_id, _, fixed_target, gate_waypoints, gate_label = _get_quadrant_info(px, py, cur_map_id)
                            target_x, target_y = int(fixed_target[0]), int(fixed_target[1])
                            stand_x, stand_y = target_x, target_y

                            self.app.after(0, lambda gl=gate_label, mid=cur_map_id, cx=px, cy=py, tx=target_x, ty=target_y: self.app.append_mirror_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚔️ ĐÃ ĐẾN PHÚT THỨ :16! Phát hiện {gl} (MapID={mid}, tọa độ hiện tại=({cx}, {cy})) -> Di chuyển ra tọa độ cố định ({tx}, {ty})..."
                            ))

                            # Di chuyển nhân vật ra thẳng tọa độ cố định của cửa (75,66) / (188,70) / (185,187) / (68,180)
                            if hasattr(eng, "move_to") and (px <= 0 or py <= 0 or math.hypot(px - target_x, py - target_y) > 2.0):
                                wp_idx = 0
                                last_px, last_py = px, py
                                stall_count = 0
                                for _step in range(22):
                                    if not getattr(self, "_mirror_dungeon_running", False) or (not force and (not getattr(self, "mirror_enabled", True) or (hasattr(self.app, "cb_mirror_auto_lifecycle") and self.app.cb_mirror_auto_lifecycle.get() != 1))):
                                        _stop_movement_immediately()
                                        break
                                    try:
                                        # Nếu nhân vật bị kẹt ở khúc cua hành lang (> 2 nhịp chưa nhích), dẫn qua waypoint trung gian rồi tiến thẳng tới (target_x, target_y)
                                        if stall_count >= 2 and wp_idx < len(gate_waypoints):
                                            wx, wy = gate_waypoints[wp_idx]
                                            wp_idx += 1
                                            eng.move_to(wx, wy)
                                            stall_count = 0
                                        elif _step == 0 or _step % 3 == 0 or stall_count >= 2:
                                            eng.move_to(target_x, target_y)
                                        time.sleep(0.45)
                                        nx, ny = _read_cur_xy()
                                        if nx > 0 and ny > 0:
                                            if last_px > 0 and last_py > 0 and math.hypot(nx - last_px, ny - last_py) < 1.0:
                                                stall_count += 1
                                            else:
                                                stall_count = 0
                                            last_px, last_py = nx, ny
                                            px, py = nx, ny
                                            if math.hypot(px - target_x, py - target_y) <= 2.0:
                                                break
                                    except Exception as eMove:
                                        print(f"Error moving to fixed gate ({target_x}, {target_y}): {eMove}")

                            # Dừng di chuyển ngay khi đã tới tọa độ cố định
                            _stop_movement_immediately()
                            time.sleep(0.25)

                            # Kích hoạt Mu Helper tại tọa độ cố định (target_x, target_y) (chỉ khi trước phút :26)
                            helper_started = False
                            if is_helper_allowed:
                                for attempt in range(1, 4):
                                    try:
                                        if not eng.is_helper_active(force_refresh=True):
                                            eng.start_helper(target_x=target_x, target_y=target_y, force_restart=True)
                                            time.sleep(0.65)
                                        if eng.is_helper_active(force_refresh=True):
                                            helper_started = True
                                            has_stepped_out = True
                                            stand_x, stand_y = target_x, target_y
                                            ConfigPersistenceManager.save_mirror_combat_spot(spot_key, stand_x, stand_y)
                                            ConfigPersistenceManager.save_mirror_combat_spot(f"{spot_key}_{quad_id}", stand_x, stand_y)
                                            self.app.after(0, lambda: self.app.update_mirror_slot_status(self.slot_idx, "⚔️ Trong Double Goer", text_color="#10b981"))
                                            self.app.after(0, lambda sx=stand_x, sy=stand_y, gl=gate_label: self.app.append_mirror_log(
                                                f"[Slot {self.slot_idx:02d} - {self.char_name}] ✅ ĐÃ ĐỨNG TẠI TỌA ĐỘ CỐ ĐỊNH ({sx}, {sy}) [{gl}] & BẬT HELPER THÀNH CÔNG!"
                                            ))
                                            break
                                        else:
                                            if hasattr(eng, "move_to"):
                                                eng.move_to(target_x, target_y)
                                                time.sleep(0.6)
                                                nx3, ny3 = _read_cur_xy()
                                                if nx3 > 0 and ny3 > 0:
                                                    px, py = nx3, ny3
                                                _stop_movement_immediately()
                                                time.sleep(0.2)
                                    except Exception as e:
                                        print(f"Error starting helper at fixed coord attempt {attempt}: {e}")

                            # Nếu nhân vật đã đứng đúng tại tọa độ cố định (cách <= 3 ô) thì khóa chốt luôn để duy trì chiến đấu
                            if not helper_started:
                                nx_chk, ny_chk = _read_cur_xy()
                                if nx_chk > 0 and ny_chk > 0 and math.hypot(nx_chk - target_x, ny_chk - target_y) <= 3.0:
                                    has_stepped_out = True
                                    stand_x, stand_y = target_x, target_y
                                    self.app.after(0, lambda sx=stand_x, sy=stand_y: self.app.append_mirror_log(
                                        f"[Slot {self.slot_idx:02d} - {self.char_name}] 📌 Đã vào đúng tọa độ cố định ({sx}, {sy}), tiếp tục duy trì bật Helper..."
                                    ))
                                else:
                                    self.app.after(0, lambda tx=target_x, ty=target_y: self.app.append_mirror_log(
                                        f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Đang tiếp tục di chuyển tới tọa độ cố định ({tx}, {ty}) ở nhịp kế tiếp..."
                                    ))
                        else:
                            # Đang chờ đến phút thứ :16
                            rem_s = (16 - now.minute) * 60 - now.second
                            if rem_s > 0 and rem_s % 15 == 0:
                                self.app.after(0, lambda rs=rem_s, tx=stand_x, ty=stand_y: self.app.append_mirror_log(
                                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Còn {rs}s nữa tới phút :16 để di chuyển ra tọa độ cố định ({tx}, {ty})..."
                                ))
                            time.sleep(1.0)
                            continue

                    # BƯỚC 2: KHI ĐÃ CHIẾN ĐẤU - ĐỨNG CỐ ĐỊNH TẠI (stand_x, stand_y), QUÉT RƯƠNG (541/542) & NHẶT VẬT PHẨM RƠI TẠI CHỖ
                    if has_stepped_out:
                        try:
                            chest_targets = []
                            ground_loot = []
                            m_monsters = []
                            seen_ptrs = set()

                            # 2.1. Quét trực tiếp từ Frida Viewport.ObjectList (chỉ nhận Rương thật 541/542/528, loại trừ mọi quái 529..539)
                            frida_scan_ok = False
                            if hasattr(eng, "scan_mirror_loot"):
                                try:
                                    m_loot = eng.scan_mirror_loot() or {}
                                    if m_loot.get("ok"):
                                        frida_scan_ok = True
                                        m_monsters.extend(m_loot.get("monsters", []) or [])
                                        for ch_obj in m_loot.get("chests", []) or []:
                                            if not _is_valid_mirror_chest(ch_obj):
                                                continue
                                            cx, cy = int(ch_obj.get("x", -1)), int(ch_obj.get("y", -1))
                                            c_idx = ch_obj.get("index", -1)
                                            c_ptr_str = str(ch_obj.get("ptr", "0"))
                                            c_key = f"chest_{c_idx}_{c_ptr_str}_{cx}_{cy}"
                                            if c_key in opened_chest_keys or c_key in seen_ptrs:
                                                continue
                                            seen_ptrs.add(c_key)
                                            ch_obj["chest_key"] = c_key
                                            chest_targets.append(ch_obj)
                                        for gi_obj in m_loot.get("items", []) or []:
                                            if float(gi_obj.get("distance", 999)) <= 4.0:
                                                ground_loot.append(gi_obj)
                                except Exception:
                                    pass

                            # 2.2. Chỉ fallback MemoryScanner (ReadProcessMemory) khi Frida không sẵn sàng
                            if not frida_scan_ok and scanner and scanner.base_addr:
                                try:
                                    it_data = scanner.scan_radar(radius=35.0) or {}
                                    m_monsters.extend(it_data.get("monsters", []) or [])
                                    candidates = []
                                    candidates.extend(it_data.get("npcs", []))
                                    candidates.extend(it_data.get("monsters", []))
                                    candidates.extend(it_data.get("entities", []))

                                    for it in candidates:
                                        if not _is_valid_mirror_chest(it):
                                            continue
                                        cx, cy = int(it.get("x", -1)), int(it.get("y", -1))
                                        c_idx = it.get("index", -1)
                                        c_ptr_str = str(it.get("ptr", "0"))
                                        c_key = f"chest_{c_idx}_{c_ptr_str}_{cx}_{cy}"
                                        if c_key in opened_chest_keys or c_key in seen_ptrs:
                                            continue
                                        seen_ptrs.add(c_key)
                                        it["chest_key"] = c_key
                                        it["distance"] = float(it.get("distance", it.get("dist", 999)))
                                        chest_targets.append(it)

                                    if not ground_loot:
                                        for gi in it_data.get("ground_items", []) or []:
                                            if float(gi.get("distance", 999)) <= 4.0:
                                                ground_loot.append(gi)
                                except Exception:
                                    pass

                            # 2.3. XỬ LÝ MỞ RƯƠNG SỰ KIỆN THẬT (541 SILVER CHEST / 542 GOLDEN CHEST)
                            if chest_targets:
                                target_chest = sorted(chest_targets, key=lambda x: float(x.get("distance", 999)))[0]
                                cx, cy = int(target_chest["x"]), int(target_chest["y"])
                                cname = target_chest.get("name", "Reward Chest")
                                cdist = float(target_chest.get("distance", 0))
                                c_ptr = target_chest.get("ptr", 0)
                                c_idx = int(target_chest.get("index", -1))
                                c_key = target_chest.get("chest_key", f"{c_idx}_{cx}_{cy}")

                                # Kiểm tra xem quanh nhân vật có quái đang áp sát cận chiến (<= 4.5 ô) không
                                seen_m_keys = set()
                                near_monsters = []
                                for m in m_monsters:
                                    if not _is_valid_live_monster(m):
                                        continue
                                    mx, my = int(m.get("x", -1)), int(m.get("y", -1))
                                    mid = m.get("index", f"{mx}_{my}")
                                    m_k = f"{mid}_{mx}_{my}"
                                    if m_k in seen_m_keys:
                                        continue
                                    seen_m_keys.add(m_k)
                                    m_d = float(m.get("distance", m.get("dist", 999)))
                                    # Chỉ chặn khi quái thực sự áp sát cận chiến <= 4.5 ô
                                    if m_d <= 4.5:
                                        near_monsters.append(m)

                                # Đánh dấu thời điểm phát hiện rương
                                now_ts = time.time()
                                if c_key not in chest_seen_times:
                                    chest_seen_times[c_key] = now_ts
                                chest_wait_duration = now_ts - chest_seen_times[c_key]

                                # ƯU TIÊN ĐÁNH QUÁI THÔNG MINH: Nếu có quái áp sát cận chiến (<= 4.5 ô) VÀ rương chưa chờ quá 6.0s
                                # Nếu rương đã nằm trên đất quá 6s: ưu tiên chạy ra nhặt ngay để chống biến mất (despawn) hoặc hết giờ trận đấu!
                                if near_monsters and chest_wait_duration < 6.0:
                                    if is_helper_allowed and hasattr(eng, "is_helper_active") and not eng.is_helper_active():
                                        eng.start_helper(target_x=stand_x, target_y=stand_y)
                                    time.sleep(0.35)
                                    continue

                                self.app.after(0, lambda cn=cname, x=cx, y=cy, d=cdist: self.app.append_mirror_log(
                                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 🎁 ĐANG TIẾN TỚI MỞ RƯƠNG: '{cn}' tại ({x}, {y}) cách {d:.1f} ô..."
                                ))

                                # Tạm dừng Helper và di chuyển khi rương cách > 3.0 ô
                                if cdist > 3.0:
                                    try:
                                        if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                                            eng.stop_helper()
                                            time.sleep(0.10)
                                    except Exception:
                                        pass
                                    if hasattr(eng, "move_to"):
                                        eng.move_to(cx, cy)
                                        max_steps = int(min(28, max(4, round(cdist * 1.2))))
                                        for _step in range(max_steps):
                                            if not getattr(self, "_mirror_dungeon_running", False) or (not force and (not getattr(self, "mirror_enabled", True) or (hasattr(self.app, "cb_mirror_auto_lifecycle") and self.app.cb_mirror_auto_lifecycle.get() != 1))):
                                                _stop_movement_immediately()
                                                break
                                            time.sleep(0.25)
                                            try:
                                                px_now, py_now = _read_cur_xy()
                                                if px_now > 0 and py_now > 0:
                                                    if math.hypot(cx - px_now, cy - py_now) <= 2.0:
                                                        break
                                                    if _step % 3 == 2:
                                                        eng.move_to(cx, cy)
                                            except Exception:
                                                pass
                                        _stop_movement_immediately()

                                # THAO TÁC 1 (CHUẨN NATIVE): Gọi NpcManager.GEBGEGOEFAD gửi C3:30 mở rương tại chỗ
                                if hasattr(eng, "open_and_loot_mirror"):
                                    try:
                                        eng.open_and_loot_mirror(chest_ptr=c_ptr, chest_index=c_idx, radius=6.0)
                                    except Exception:
                                        pass

                                # THAO TÁC 2 (FALLBACK CLICK): Click chuột Isometric vào rương
                                hwnd = eng.get_hwnd() if hasattr(eng, "get_hwnd") else None
                                if hwnd:
                                    cw, ch = 1024, 768
                                    try:
                                        rect = ctypes.wintypes.RECT()
                                        if ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect)):
                                            cw = max(800, rect.right - rect.left)
                                            ch = max(600, rect.bottom - rect.top)
                                    except Exception:
                                        pass

                                    p_now = eng.get_player_info(max_age=0.05) or {}
                                    cur_px = p_now.get("x", cx)
                                    cur_py = p_now.get("y", cy)

                                    try:
                                        from meg_rea_hunter import calc_monster_hitbox_pixel
                                        sx, sy = calc_monster_hitbox_pixel(cur_px, cur_py, cx, cy, cw, ch)
                                        for _ in range(2):
                                            MegDirectEngine.send_background_click(hwnd, sx, sy, duration_ms=45)
                                            time.sleep(0.10)
                                    except Exception as e_click:
                                        print(f"Error clicking chest: {e_click}")

                                # Chờ 0.75s để rương hoàn tất bung toàn bộ vật phẩm ra đất
                                time.sleep(0.75)

                                # VÒNG LẶP NHẶT SẠCH TOÀN BỘ QUÀ TRÊN ĐẤT (Packet C1:22 + Phím SPACE):
                                if hasattr(eng, "open_and_loot_mirror"):
                                    try:
                                        for _round_pick in range(3):
                                            eng.open_and_loot_mirror(chest_ptr=0, chest_index=-1, radius=6.0)
                                            if hwnd:
                                                MegDirectEngine.send_background_key(hwnd, 0x20, 0.05) # Phím SPACE nhặt đồ
                                            time.sleep(0.20)
                                    except Exception:
                                        pass

                                # Ghi nhận rương đã mở thành công
                                chest_attempt_counts[c_key] = chest_attempt_counts.get(c_key, 0) + 1
                                opened_chest_keys.add(c_key)
                                looted_chests += 1
                                self.app.after(0, lambda cn=cname, lc=looted_chests: self.app.append_mirror_log(
                                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏆 ĐÃ MỞ & NHẶT RƯƠNG THÀNH CÔNG #{lc}: {cn}! Quay về tọa độ cố định ({stand_x}, {stand_y})..."
                                ))

                                # TUYỆT ĐỐI KHÔNG ĐỨNG LẠI Ở ĐIỂM NHẶT RƯƠNG: Di chuyển trọn vẹn về lại tọa độ cố định (stand_x, stand_y) rồi mới bật lại Helper (nếu trước phút 26)
                                _walk_back_to_fixed_spot()
                                if is_helper_allowed and hasattr(eng, "is_helper_active") and not eng.is_helper_active():
                                    eng.start_helper(target_x=stand_x, target_y=stand_y)

                            # 2.4. NHẶT VẬT PHẨM RƠI TRÊN ĐẤT (VIEWPORTITEM) TẠI CHỖ BẰNG PACKET C1:22 (TUYỆT ĐỐI KHÔNG DI CHUYỂN NHÂN VẬT!)
                            elif ground_loot:
                                if hasattr(eng, "open_and_loot_mirror"):
                                    try:
                                        eng.open_and_loot_mirror(chest_ptr=0, chest_index=-1, radius=4.0)
                                    except Exception:
                                        pass
                                if is_helper_allowed and hasattr(eng, "is_helper_active") and not eng.is_helper_active() and stand_x > 0 and stand_y > 0:
                                    eng.start_helper(target_x=stand_x, target_y=stand_y)
                        except Exception as e:
                            print(f"Error looting chest in Double Goer: {e}")

                    # Duy trì nhân vật đứng yên tại vị trí cố định (stand_x, stand_y) và đảm bảo Helper luôn bật (nếu trước phút 26)
                    if has_stepped_out and (now.second % 3 == 0):
                        try:
                            cpx, cpy = _read_cur_xy()
                            if cpx > 0 and cpy > 0 and stand_x > 0 and stand_y > 0:
                                drift_d = math.hypot(cpx - stand_x, cpy - stand_y)
                                if _is_in_safe_zone(cpx, cpy) or drift_d > 6.0:
                                    # Chỉ khi nhân vật bị đẩy vào Safe Zone hoặc drift quá xa (> 6.0 ô) mới kéo về chốt
                                    _walk_back_to_fixed_spot()
                            if is_helper_allowed:
                                if hasattr(eng, "is_helper_active") and not eng.is_helper_active():
                                    eng.start_helper(target_x=stand_x, target_y=stand_y)
                            else:
                                if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                                    eng.stop_helper()
                        except Exception:
                            pass

                    time.sleep(0.45)

                # BƯỚC 3: SỰ KIỆN KẾT THÚC (Rời khỏi map Double Goer) - ĐẢM BẢO TẮT SẠCH MUHELPER TRÁNH POPUP BÁO LỖI VỀ THÀNH
                try:
                    if hasattr(eng, "is_helper_active") and eng.is_helper_active():
                        eng.stop_helper()
                except Exception:
                    pass

                self.app.after(0, lambda: self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏁 SỰ KIỆN DOUBLE GOER KẾT THÚC! (Đã nhặt {looted_chests} rương). Khôi phục Auto Train..."
                ))

                # TỰ ĐỘNG LÔI QUÀ PHÍM "K" — CHỈ KHI ĐÃ RA NGOÀI MAP DOUBLE GOER
                try:
                    is_gremory_enabled = hasattr(self.app, "cb_mirror_auto_gremory") and (self.app.cb_mirror_auto_gremory.get() == 1)
                    if is_gremory_enabled:
                        # Chờ/xác nhận đã rời map Mirror trước khi mở hộp K
                        left_map = False
                        for _wait in range(40):  # tối đa ~20s
                            try:
                                if not eng.is_mirror_event_map():
                                    left_map = True
                                    break
                            except Exception:
                                left_map = True
                                break
                            time.sleep(0.5)

                        if not left_map:
                            self.app.after(0, lambda: self.app.append_mirror_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏳ Bỏ qua lôi quà K: nhân vật vẫn còn trong Double Goer."
                            ))
                        else:
                            time.sleep(0.8)
                            self.app.after(0, lambda: self.app.append_mirror_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] 🎁 ĐÃ RA NGOÀI MAP — bắt đầu lôi quà phím 'K' (Gremory Case)..."
                            ))
                            res_claim = eng.claim_gremory_case_items() if hasattr(eng, "claim_gremory_case_items") else {"claimed": 0}
                            c_count = int((res_claim or {}).get("claimed", 0) or 0)
                            if c_count > 0:
                                self.app.after(0, lambda c=c_count: self.app.append_mirror_log(
                                    f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏆 ĐÃ LÔI THÀNH CÔNG {c} MÓN QUÀ TỪ PHÍM 'K'!"
                                ))
                            else:
                                self.app.after(0, lambda: self.app.append_mirror_log(
                                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ℹ️ Hộp Quà Phím 'K' hiện không còn quà chờ nhận."
                                ))
                except Exception as e_k:
                    print(f"Error auto claiming Gremory gifts: {e_k}")
                self.app.after(0, lambda: self.app.update_mirror_slot_status(self.slot_idx, "Hoàn tất"))
                self._resume_train_after_mirror("Sự kiện Double Goer hoàn tất")

            except Exception as e:
                log_thread_exception(
                    source=f"Slot{self.slot_idx:02d}.MirrorDungeonWorker",
                    exc=e,
                    thread_name=f"Slot{self.slot_idx:02d}_MirrorDungeonWorker",
                    details=f"Char: {self.char_name}"
                )
            finally:
                with self._mirror_lock:
                    self._mirror_dungeon_running = False

        threading.Thread(target=_dungeon_worker, daemon=True, name=f"Slot{self.slot_idx:02d}_MirrorDungeonWorker").start()

    def probe_mirror_gate(self) -> Dict[str, Any]:
        """Gửi 1 probe packet tới GameServer để đo RTT thực và làm nóng socket."""
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return {"success": False, "error": "not_running"}
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return {"success": False, "error": "no_engine"}
        if not eng.is_ready:
            eng.attach()
        slot = getattr(self, "cached_mirror_ticket_slot", -1)
        res = eng.probe_mirror_gate(slot if slot >= 0 else None)
        try:
            stats = eng.get_mirror_timing_stats()
            rtt = float(stats.get("rttMs", -1) or -1)
            if rtt > 0:
                from services.time_sync_service import get_time_sync
                get_time_sync().record_game_rtt(rtt)
        except Exception:
            pass
        return res

    def enter_mirror(self) -> bool:
        """
        ĐỨNG YÊN VỊ TRÍ VÀ GỬI PACKET ĐỂ VÀO CỔNG - TUYỆT ĐỐI KHÔNG DI CHUYỂN!
        Gửi trực tiếp lệnh đối thoại Lugard và packet vào cửa tới Game.
        Nếu chưa vào được (do chưa tới giờ mở cổng hoặc chưa có vé), chính Game sẽ trực tiếp hiển thị thông báo.
        """
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()

        # Nếu đã ở trong map Double Goer (Map 65-68)
        if hasattr(eng, "is_mirror_event_map") and eng.is_mirror_event_map():
            self.run_mirror_in_dungeon_lifecycle()
            return True

        # ĐẢM BẢO ĐỨNG YÊN HOÀN TOÀN TẠI VỊ TRÍ HIỆN TẠI, KHÔNG DI CHUYỂN
        if hasattr(eng, "cancel_move"):
            try:
                eng.cancel_move()
            except Exception:
                pass
        if hasattr(eng, "stop_auto_move"):
            try:
                eng.stop_auto_move()
            except Exception:
                pass

        # GỬI PACKET VÀO CỔNG TẠI CHỖ:
        # 1. Gọi tương tác Lugard trong Game để Game phát thông báo nếu chưa có vé / chưa mở cổng
        try:
            eng.click_mirror_npc()
            time.sleep(0.04)
        except Exception:
            pass

        # 2. Quét slot vé (nếu có trong túi đồ)
        ticket_slot = None
        try:
            t_info = eng.get_mirror_ticket_info()
            if t_info and t_info.get("slots"):
                ticket_slot = int(t_info["slots"][0])
        except Exception:
            pass

        # 3. Gửi packet vào cửa trực tiếp tới GameServer
        res = eng.enter_mirror(ticket_slot)

        # 4. Kiểm tra xác nhận vào map trong game
        def _verify_entry():
            entered = False
            for _ in range(12):
                time.sleep(0.4)
                if eng and eng.is_mirror_event_map():
                    entered = True
                    break

            if entered:
                self.run_mirror_in_dungeon_lifecycle()

        threading.Thread(target=_verify_entry, daemon=True).start()
        return True

    def start_mirror_auto(self) -> bool:
        """Bắt đầu chạy Auto Double Goer cho slot này (có kiểm tra vé, lịch giờ mở cổng và di chuyển tới Lugard)."""
        if license_client and not license_client.has_license_module("mirror"):
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d}] ❌ Bản quyền chưa kích hoạt Module Mirror of Dimensions!")
            return False

        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game! Không thể bật Auto Mirror.")
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            return False
        if not eng.is_ready:
            eng.attach()

        self.mirror_running = True
        self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=True)
        self.app.append_mirror_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ▶️ BẮT ĐẦU AUTO DOUBLE GOER (MIRROR)")

        def _worker():
            while self.mirror_running:
                if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                    self.app.after(0, lambda: self.app.append_mirror_log(f"[Slot {self.slot_idx:02d}] ⚠️ Game MEGAMU đã thoát! Dừng Auto Mirror."))
                    break

                # 1. Nếu đã ở trong map Double Goer
                if eng and eng.is_mirror_event_map():
                    self.run_mirror_in_dungeon_lifecycle()
                    time.sleep(3.0)
                    continue

                # 2. Kiểm tra vé và lịch giờ mở cổng
                now = datetime.now()
                valid_hours = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22]
                is_gate_open = (now.hour in valid_hours and 10 <= now.minute < 15)

                next_gate_open = None
                for h in valid_hours:
                    cand_gate = now.replace(hour=h, minute=10, second=0, microsecond=0)
                    if cand_gate > now:
                        next_gate_open = cand_gate
                        break
                if not next_gate_open:
                    tomorrow = now + timedelta(days=1)
                    next_gate_open = tomorrow.replace(hour=0, minute=10, second=0, microsecond=0)
                # Bỏ qua kiểm tra thời gian trên app theo yêu cầu, luôn gửi lệnh vào cửa trực tiếp xuống game:
                # Nếu chưa tới giờ mở cổng, game sẽ hiển thị popup chuẩn:
                # "DOPPELGANGER: You can't enter at the moment. Try at next time."
                self.enter_mirror()
                time.sleep(3.0)

            self.mirror_running = False
            self.app.after(0, lambda: self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False))
            self.app.after(0, lambda: self.app.update_mirror_slot_status(self.slot_idx, "Đã dừng"))

            # Khôi phục AutoTrain nếu trước đó bị tạm dừng bởi sự kiện Mirror
            self._resume_train_after_mirror("Sự kiện Double Goer hoàn tất")

        self.mirror_worker_thread = threading.Thread(target=_worker, daemon=True, name=f"Slot{self.slot_idx:02d}_MirrorWorker")
        self.mirror_worker_thread.start()
        return True

    def stop_mirror_activity(self, async_rpc: bool = True, emit_ui: bool = True) -> bool:
        """Dừng khẩn cấp toàn bộ các hành động Double Goer (Chuẩn bị, Cướp cổng, Xuất kích ra bãi, Săn rương).
        KHÔNG block UI thread: lật cờ ngay lập tức và đẩy toàn bộ RPC dừng engine sang luồng nền."""
        was_active = bool(
            getattr(self, "mirror_running", False)
            or getattr(self, "mirror_sniping", False)
            or getattr(self, "_mirror_dungeon_running", False)
        )
        self.mirror_running = False
        self.mirror_sniping = False
        self._mirror_dungeon_running = False

        pid = self.assigned_pid
        cached_eng = self.engine

        def _stop_engine_rpc():
            eng = cached_eng
            if eng is None and MegDirectEngine and pid:
                try:
                    eng = MegDirectEngine.get_engine(pid)
                except Exception:
                    eng = None
            if not eng:
                return
            try:
                if hasattr(eng, "stop_native_mirror_turbo"):
                    eng.stop_native_mirror_turbo()
            except Exception:
                pass
            # Chỉ gọi stop_auto_move() (đã bao gồm cancel_move bên trong) khi slot thực sự đang chạy Mirror,
            # tránh gọi trùng cancel_move + stop_auto_move và tránh làm gián đoạn Auto Train ở các slot khác!
            if was_active:
                try:
                    if hasattr(eng, "stop_auto_move"):
                        eng.stop_auto_move()
                except Exception:
                    pass

        if pid or cached_eng:
            if async_rpc:
                threading.Thread(
                    target=_stop_engine_rpc,
                    name=f"Slot{self.slot_idx:02d}_MirrorStopRPC",
                    daemon=True,
                ).start()
            else:
                _stop_engine_rpc()

        if emit_ui:
            self.app.after(0, lambda s=self.slot_idx: self.app.update_mirror_slot_ui_state(s, is_running=False))
            self.app.after(0, lambda s=self.slot_idx: self.app.update_mirror_slot_status(s, "Đã tắt", text_color="#94a3b8"))
        return was_active

    def stop_mirror_auto(self, async_rpc: bool = True, emit_log: bool = True, emit_ui: bool = True) -> bool:
        """Dừng Auto Double Goer cho slot này (non-blocking)."""
        was_active = self.stop_mirror_activity(async_rpc=async_rpc, emit_ui=emit_ui)
        if emit_log:
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏹️ Đã dừng Auto Double Goer.")
        return was_active

    def start_mirror_turbo_sniping(
        self,
        interval_ms: int = 10,
        max_duration_s: float = 15.0,
        barrier: Optional[threading.Barrier] = None,
        start_at_epoch_ms: int = 0,
        stagger_ms: int = 0,
        zero_confirm: bool = True,
        target_open_epoch_ms: int = 0,
        one_way_latency_ms: float = 0.0,
        target_fps: Optional[int] = None,
        clock_calibrated: Optional[bool] = None,
    ) -> bool:
        """Kích hoạt chế độ Turbo Sniping (Bắn liên tiếp Direct Socket + Zero-Confirm bỏ qua toàn bộ popup) để cướp cổng Double Goer."""
        if license_client and not license_client.has_license_module("mirror"):
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d}] ❌ Bản quyền chưa kích hoạt Module Mirror of Dimensions!")
            if barrier:
                try:
                    barrier.abort()
                except Exception:
                    pass
            return False
        if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d}] ⚠️ Chưa kết nối Game! Không thể Turbo Snipe.")
            if barrier:
                try:
                    barrier.abort()
                except Exception:
                    pass
            return False
        eng = self.engine or (MegDirectEngine.get_engine(self.assigned_pid) if MegDirectEngine else None)
        if not eng:
            if barrier:
                try:
                    barrier.abort()
                except Exception:
                    pass
            return False
        if not eng.is_ready:
            eng.attach()

        # ĐẢM BẢO ĐỨNG YÊN HOÀN TOÀN TẠI VỊ TRÍ HIỆN TẠI, TUYỆT ĐỐI KHÔNG DI CHUYỂN
        if hasattr(eng, "cancel_move"):
            try:
                eng.cancel_move()
            except Exception:
                pass
        if hasattr(eng, "stop_auto_move"):
            try:
                eng.stop_auto_move()
            except Exception:
                pass

        # 1. Kiểm tra cache vé trước: nếu slot đã cache từ trước thì dùng ngay lập tức (0ms delay)
        cached_slot = getattr(self, "cached_mirror_ticket_slot", -1)
        t_info = {}
        if cached_slot < 0:
            for _try in range(2):
                try:
                    t_info = eng.get_mirror_ticket_info()
                    if t_info.get("hasTicket") and t_info.get("slots"):
                        cached_slot = int(t_info["slots"][0])
                        self.cached_mirror_ticket_slot = cached_slot
                        break
                    if t_info.get("hasOnlySign"):
                        break
                except Exception:
                    pass
                time.sleep(0.02)

        if self.mirror_sniping:
            if barrier:
                try:
                    barrier.wait(timeout=2.0)
                except Exception:
                    pass
            return True

        # ĐỒNG BỘ BARRIER TRƯỚC KHI BẮN:
        # Toàn bộ khâu kiểm tra vé, kết nối PID, dừng di chuyển đã hoàn tất 100%.
        # Tất cả các luồng đồng bộ tại vạch xuất phát Barrier để phát lệnh bắn cùng lúc.
        if barrier:
            try:
                barrier.wait(timeout=3.0)
            except (threading.BrokenBarrierError, Exception):
                pass

        self.mirror_sniping = True
        self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=True)
        zc_tag = " · Zero-Confirm" if zero_confirm else ""
        self.app.update_mirror_slot_status(self.slot_idx, f"⚡ Turbo ({interval_ms}ms{zc_tag})", text_color="#c084fc")

        # 1. Kích hoạt Native In-Process Turbo Sniping (0ms IPC, Direct Socket + TCP_NODELAY + Zero-Confirm chạy trực tiếp trong RAM Game)
        native_started = False
        turbo_opts = {
            "directSocket": True,
            "ackPaced": True,
            "continuousBurst": True,
            "zeroConfirm": bool(zero_confirm),
            "suppressDialogs": bool(zero_confirm),
            "staggerMs": int(stagger_ms or 0),
        }
        if target_open_epoch_ms and int(target_open_epoch_ms) > 0:
            turbo_opts["targetOpenEpochMs"] = int(target_open_epoch_ms)
        if one_way_latency_ms and float(one_way_latency_ms) > 0:
            turbo_opts["oneWayLatencyMs"] = round(float(one_way_latency_ms), 1)
        if target_fps is not None:
            turbo_opts["targetFps"] = int(target_fps)
        if clock_calibrated is not None:
            turbo_opts["clockCalibrated"] = bool(clock_calibrated)
        now_ms_py = int(time.time() * 1000)
        use_arm = bool(start_at_epoch_ms and int(start_at_epoch_ms) > (now_ms_py + 10) and hasattr(eng, "arm_native_mirror_turbo"))

        _RCODE_LABELS = {
            0: "R=0 CHẤP NHẬN VÀO MAP",
            1: "R=1 Thiếu vé / sai ô vé",
            2: "R=2 Cổng chưa mở / phòng đầy (chưa thể vào)",
            3: "R=3 PK không được vào",
            4: "R=4 Không thể vào lúc này",
            5: "R=5 Không thể vào lúc này",
            6: "R=6 Cổng chưa mở",
            7: "R=7 Cần đủ Party 5 người",
            8: "R=8 Sai khoảng Level Party",
        }

        if hasattr(eng, "start_native_mirror_turbo") or use_arm:
            def _on_native_event(payload):
                p_type = payload.get("type")
                if p_type == "mirror_enter_recv":
                    r_code = int(payload.get("rCode", -1))
                    rtt_ms = float(payload.get("rttMs", -1) or -1)
                    srv_open = payload.get("serverOpenEpochMs", None)
                    trans_tag = str(payload.get("transition", "") or "")
                    if hasattr(self.app, "record_mirror_net_telemetry"):
                        try:
                            self.app.record_mirror_net_telemetry(
                                r_code=r_code,
                                rtt_ms=rtt_ms if rtt_ms > 0 else 0.0,
                                server_open_epoch_ms=srv_open if (r_code in (0, 2) and srv_open) else None,
                                transition=trans_tag,
                            )
                        except Exception:
                            pass
                    now_r = time.time()
                    if r_code == 0 or (r_code != 6) or (now_r - getattr(self, "_mirror_last_r6_log_ts", 0.0) >= 3.0):
                        if r_code == 6:
                            self._mirror_last_r6_log_ts = now_r
                        r_lbl = _RCODE_LABELS.get(r_code, f"R={r_code}")
                        rtt_txt = f" | RTT={rtt_ms:.0f}ms" if rtt_ms > 0 else ""
                        off_txt = ""
                        if r_code in (0, 2) and srv_open and trans_tag:
                            cur_off = float(getattr(self.app, "_mirror_clock_offset_ms", 0.0) or 0.0)
                            off_txt = f" | Calib[{trans_tag}] Offset={cur_off:+.0f}ms"
                        self.app.after(0, lambda lbl=r_lbl, rt=rtt_txt, ot=off_txt: self.app.append_mirror_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] 📡 Server phản hồi: {lbl}{rt}{ot}"
                        ))
                elif p_type == "mirror_turbo_entered":
                    pkts = payload.get("packets", 0)
                    dur_ms = payload.get("elapsed", 0)
                    ds_hits = payload.get("directSocketHits", 0)
                    fb_hits = payload.get("fallbackHits", 0)
                    ds_err = payload.get("directSocketErrors", 0)
                    rtt_ms = payload.get("rttMs", -1)
                    nd_tag = " · NoDelay" if payload.get("tcpNoDelayEnabled") else ""
                    sup_d = payload.get("suppressedDialogs", 0)
                    sup_c = payload.get("suppressedConfirms", 0)
                    sup_txt = f" | Bỏ qua {sup_d + sup_c} popup" if (sup_d + sup_c) > 0 else ""
                    rtt_txt = f" | RTT={rtt_ms}ms" if isinstance(rtt_ms, (int, float)) and rtt_ms > 0 else ""
                    self.mirror_sniping = False
                    self.cached_mirror_ticket_slot = -1
                    self.app.after(0, lambda: self.app.append_mirror_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏆 CƯỚP CỔNG THÀNH CÔNG! Đã vào map Double Goer sau {pkts} packets (Direct:{ds_hits}/FB:{fb_hits}/Err:{ds_err}{nd_tag}, {dur_ms}ms{rtt_txt}{sup_txt})!"
                    ))
                    self.app.after(0, lambda: self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False))
                    # Kích hoạt ngay chu trình tự động trong map Double Goer (đợi hết giờ chuẩn bị -> bước ra khỏi Safe Zone -> bật Helper -> săn 3 rương)
                    self.run_mirror_in_dungeon_lifecycle(force=True)
                elif p_type == "mirror_turbo_timeout":
                    pkts = payload.get("packets", 0)
                    ds_hits = payload.get("directSocketHits", 0)
                    fb_hits = payload.get("fallbackHits", 0)
                    ds_err = payload.get("directSocketErrors", 0)
                    rtt_ms = payload.get("rttMs", -1)
                    rc_map = payload.get("rCodeCounts") or {}
                    rc_txt = (" | Phản hồi: " + ", ".join(f"R{k}×{v}" for k, v in rc_map.items())) if rc_map else ""
                    rtt_txt = f" | RTT={rtt_ms}ms" if isinstance(rtt_ms, (int, float)) and rtt_ms > 0 else ""
                    sup_d = payload.get("suppressedDialogs", 0)
                    sup_c = payload.get("suppressedConfirms", 0)
                    sup_txt = f" | Bỏ qua {sup_d + sup_c} popup" if (sup_d + sup_c) > 0 else ""
                    self.mirror_sniping = False
                    self.cached_mirror_ticket_slot = -1
                    self.app.after(0, lambda: self.app.append_mirror_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏱️ Hết thời gian Turbo Sniping ({max_duration_s:.0f}s). Đã bắn {pkts} packets (Direct:{ds_hits}/FB:{fb_hits}/Err:{ds_err}{rtt_txt}{rc_txt}{sup_txt})."
                    ))
                    self.app.after(0, lambda: self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False))
            eng.on_mirror_turbo_event = _on_native_event

            if use_arm:
                res_nat = eng.arm_native_mirror_turbo(
                    slot=cached_slot,
                    interval_ms=interval_ms,
                    max_duration_ms=int(max_duration_s * 1000),
                    start_at_epoch_ms=int(start_at_epoch_ms),
                    options=turbo_opts,
                )
            else:
                res_nat = eng.start_native_mirror_turbo(
                    slot=cached_slot,
                    interval_ms=interval_ms,
                    max_duration_ms=int(max_duration_s * 1000),
                    options=turbo_opts,
                )
            if res_nat.get("success"):
                native_started = True
                zc_desc = "Zero-Confirm BẬT (bỏ qua mọi thông báo)" if zero_confirm else "Zero-Confirm TẮT"
                self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚡ BẮT ĐẦU NATIVE TURBO LIÊN TIẾP (DirectSocket 0ms IPC, Vé ô {cached_slot}, Chu kỳ: {interval_ms}ms, {zc_desc}, Tối đa: {max_duration_s:.0f}s)"
                )
            elif res_nat.get("error") == "no_ticket":
                self.mirror_sniping = False
                self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False)
                self.app.update_mirror_slot_status(self.slot_idx, "Thiếu vé")
                self.app.append_mirror_log(
                    f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Không tìm thấy vé Mirror of Dimensions (ID 7279) trong hòm đồ (ô 12-203)! Hãy chuẩn bị vé trước khi bật Turbo."
                )
                return False

        if not native_started:
            if hasattr(eng, "set_mirror_zero_confirm"):
                try:
                    eng.set_mirror_zero_confirm(bool(zero_confirm))
                except Exception:
                    pass
            self.app.append_mirror_log(
                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚡ BẮT ĐẦU TURBO LIÊN TIẾP (Fallback RPC, Vé ô {cached_slot}, Chu kỳ: {interval_ms}ms, Zero-Confirm={'BẬT' if zero_confirm else 'TẮT'}, Tối đa: {max_duration_s:.0f}s)"
            )

        def _sniper():
            start_t = time.time()
            if native_started:
                # Native In-Process đang tự bắn liên thanh 0ms IPC bên trong RAM game.
                # Luồng Python chỉ giám sát fast_state trong RAM Python (Zero GIL/RPC contention)!
                wait_limit = max_duration_s + 0.5
                if use_arm and start_at_epoch_ms:
                    wait_limit += max(0.0, (int(start_at_epoch_ms) - now_ms_py) / 1000.0)
                while self.mirror_sniping:
                    time.sleep(0.2)
                    now = time.time()
                    if (now - start_t) > wait_limit:
                        break
                    if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                        break
                    fast = getattr(eng, "last_fast_state", None) or {}
                    map_id = fast.get("mapId", -1)
                    is_in_dg = (fast.get("inDoubleGoer") is True) if ("inDoubleGoer" in fast) else (82 <= map_id <= 90)
                    if is_in_dg:
                        self.mirror_sniping = False
                        self.cached_mirror_ticket_slot = -1
                        self.app.after(0, lambda: self.app.append_mirror_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏆 CƯỚP CỔNG THÀNH CÔNG! Đã vào map Double Goer ({time.time() - start_t:.2f}s)!"
                        ))
                        self.run_mirror_in_dungeon_lifecycle()
                        break
                self.mirror_sniping = False
                self.cached_mirror_ticket_slot = -1
                if hasattr(eng, "stop_native_mirror_turbo"):
                    try:
                        eng.stop_native_mirror_turbo()
                    except Exception:
                        pass
                self.app.after(0, lambda: self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False))
                return

            # Fallback Python High-Speed Loop (nếu native in-process chưa khả dụng)
            base_sleep = max(0.005, interval_ms / 1000.0)
            packets_sent = 0
            check_interval = 4
            iter_cnt = 0
            fail_no_ticket_cnt = 0
            active_slot = cached_slot

            while self.mirror_sniping:
                now = time.time()
                elapsed = now - start_t
                if elapsed > max_duration_s:
                    self.app.after(0, lambda: self.app.append_mirror_log(
                        f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏱️ Hết thời gian Turbo Sniping ({max_duration_s:.0f}s). Đã bắn {packets_sent} packets."
                    ))
                    break

                if not self.assigned_pid or not psutil.pid_exists(self.assigned_pid):
                    break

                res = eng.enter_mirror(slot=active_slot if active_slot >= 0 else None)
                packets_sent += 1
                iter_cnt += 1

                if not res.get("success") and res.get("error") in ("no_ticket", "only_signs"):
                    fail_no_ticket_cnt += 1
                    if fail_no_ticket_cnt >= 3:
                        fresh_info = eng.get_mirror_ticket_info()
                        if fresh_info.get("hasTicket") and fresh_info.get("slots"):
                            active_slot = int(fresh_info["slots"][0])
                            fail_no_ticket_cnt = 0
                        else:
                            self.app.after(0, lambda: self.app.append_mirror_log(
                                f"[Slot {self.slot_idx:02d} - {self.char_name}] ⚠️ Hủy Turbo Snipe: Vé Mirror đã hết hoặc không còn trong hòm đồ!"
                            ))
                            break

                if iter_cnt >= check_interval:
                    iter_cnt = 0
                    if eng.is_mirror_event_map():
                        elapsed = time.time() - start_t
                        self.app.after(0, lambda: self.app.append_mirror_log(
                            f"[Slot {self.slot_idx:02d} - {self.char_name}] 🏆 CƯỚP CỔNG THÀNH CÔNG! Đã vào map Double Goer sau {packets_sent} packets ({elapsed:.2f}s)!"
                        ))
                        self.run_mirror_in_dungeon_lifecycle()
                        break

                time.sleep(base_sleep)

            self.mirror_sniping = False
            self.cached_mirror_ticket_slot = -1
            self.app.after(0, lambda: self.app.update_mirror_slot_ui_state(self.slot_idx, is_running=False))

        self.mirror_snipe_thread = threading.Thread(target=_sniper, daemon=True, name=f"Slot{self.slot_idx:02d}_MirrorSniper")
        self.mirror_snipe_thread.start()
        return True

    def stop_mirror_turbo_sniping(self, async_rpc: bool = True, emit_log: bool = True, emit_ui: bool = True) -> bool:
        """Dừng chế độ Turbo Sniping (non-blocking, không làm đơ UI)."""
        was_sniping = bool(getattr(self, "mirror_sniping", False))
        if not was_sniping:
            return False
        self.mirror_sniping = False
        pid = self.assigned_pid
        cached_eng = self.engine

        def _stop_turbo_rpc():
            eng = cached_eng
            if eng is None and MegDirectEngine and pid:
                try:
                    eng = MegDirectEngine.get_engine(pid)
                except Exception:
                    eng = None
            if eng and hasattr(eng, "stop_native_mirror_turbo"):
                try:
                    eng.stop_native_mirror_turbo()
                except Exception:
                    pass

        if pid or cached_eng:
            if async_rpc:
                threading.Thread(
                    target=_stop_turbo_rpc,
                    name=f"Slot{self.slot_idx:02d}_MirrorTurboStopRPC",
                    daemon=True,
                ).start()
            else:
                _stop_turbo_rpc()

        if emit_ui:
            self.app.after(0, lambda s=self.slot_idx: self.app.update_mirror_slot_ui_state(s, is_running=False))
            self.app.after(0, lambda s=self.slot_idx: self.app.update_mirror_slot_status(s, "Đã dừng", text_color="#94a3b8"))
        if emit_log:
            self.app.append_mirror_log(f"[Slot {self.slot_idx:02d} - {self.char_name}] ⏹️ Đã dừng Turbo Sniping.")
        return True


# ==============================================================================
# HEADLESS SCHEDULER & EVENT MIXIN (DÙNG TRỰC TIẾP CHO DashboardAppQt)
# ==============================================================================
class DashboardHeadlessMixin:
    """Chứa toàn bộ vòng lặp lập lịch và tác vụ sự kiện thuần headless (không dùng Tkinter)."""

    def get_mirror_snipe_delay(self) -> int:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv is not None and hasattr(mv, "get_snipe_delay"):
                v = mv.get_snipe_delay()
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return max(0, min(1000, int(v)))
            ent = getattr(self, "mirror_snipe_delay_entry", None)
            if ent is not None:
                return max(0, min(1000, int(str(ent.get()).strip() or "10")))
        except Exception:
            pass
        return 10

    def get_mirror_stagger_ms(self) -> int:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv is not None and hasattr(mv, "get_stagger_ms"):
                v = mv.get_stagger_ms()
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return max(-1, min(100, int(v)))
            ent = getattr(self, "mirror_stagger_ms_entry", None)
            if ent is not None:
                raw = str(ent.get()).strip().lower()
                if raw in ("", "auto", "-1"):
                    return -1
                return max(-1, min(100, int(raw)))
        except Exception:
            pass
        return -1

    def get_mirror_clock_offset_ms(self) -> float:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv and hasattr(mv, "get_clock_offset_ms"):
                return float(mv.get_clock_offset_ms())
            return max(-8000.0, min(8000.0, float(getattr(self, "_mirror_clock_offset_ms", 0.0) or 0.0)))
        except Exception:
            return 0.0

    def get_mirror_zero_confirm(self) -> bool:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv and hasattr(mv, "get_zero_confirm"):
                return bool(mv.get_zero_confirm())
            cb = getattr(self, "cb_mirror_zero_confirm", None)
            if cb is not None:
                return bool(cb.get())
        except Exception:
            pass
        return True

    def get_mirror_snipe_dur(self) -> float:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv and hasattr(mv, "get_snipe_dur"):
                return float(mv.get_snipe_dur())
            ent = getattr(self, "mirror_snipe_dur_entry", None)
            if ent is not None:
                return max(3.0, min(120.0, float(str(ent.get()).strip() or "15")))
        except Exception:
            pass
        return 15.0

    def get_mirror_prefire_sec(self) -> float:
        try:
            mv = getattr(self, "mirror_view", None)
            if mv and hasattr(mv, "get_prefire_sec"):
                return float(mv.get_prefire_sec())
            ent = getattr(self, "mirror_prefire_sec_entry", None)
            if ent is not None:
                return max(0.0, min(30.0, float(str(ent.get()).strip() or "5.0")))
        except Exception:
            pass
        return 5.0

    def start_all_moss_auto(self):
        """Kích hoạt Auto Quay Moss ĐỒNG THỜI (Parallel) cho các tài khoản ĐÃ TÍCH CHỌN đang kết nối."""
        selected_ctrls = []
        for ctrl in self.controllers:
            if not (getattr(ctrl, "moss_enabled", True) and ctrl.assigned_pid and psutil.pid_exists(ctrl.assigned_pid)):
                continue
            if ctrl.is_in_mirror_or_entered_current_event():
                self.after(0, lambda s=ctrl.slot_idx, c=ctrl.char_name: self.append_moss_log(
                    f"[Slot {s:02d} - {c}] 🛡️ Đã vào Mirror — bỏ qua đợt Moss này."
                ))
                continue
            selected_ctrls.append(ctrl)
        if not selected_ctrls:
            self.after(0, lambda: self.append_moss_log("⚠️ Không có tài khoản đã chọn nào hợp lệ (hoặc đang ưu tiên Mirror) để chạy Auto Moss!"))
            return

        cnt = len(selected_ctrls)
        self.after(0, lambda c=cnt: self.append_moss_log(f"🚀 [Đồng thời] Kích hoạt Auto Moss song song cho {c} tài khoản đã chọn!"))
        for ctrl in selected_ctrls:
            threading.Thread(target=ctrl.start_moss, name=f"MossStartSlot_{ctrl.slot_idx}", daemon=True).start()

    def stop_all_moss_auto(self):
        """Dừng Auto Quay Moss trên các tài khoản và khôi phục Auto Train nếu đã bị tạm dừng trước đó."""
        for ctrl in self.controllers:
            was_running = bool(getattr(ctrl, "moss_running", False))
            ctrl.stop_moss()
            if not was_running and getattr(ctrl, "moss_paused_worker", False) and not ctrl.is_in_mirror_or_entered_current_event(check_engine=False):
                ctrl.moss_paused_worker = False
                if ctrl.assigned_pid and getattr(self, "running", True):
                    threading.Thread(target=ctrl.start_auto, daemon=True).start()
        self.append_moss_log("⏹️ Đã dừng Auto Moss trên toàn bộ tài khoản.")

    def _periodic_moss_scheduler(self):
        """Vòng lặp định kỳ 1 giây: Tính toán đếm ngược và tự động kích hoạt quay theo lịch (00:15, 06:15, 12:15, 18:15) - Mở trong 5 phút."""
        if not self.running:
            return

        try:
            from datetime import datetime, timedelta
            now = datetime.now()

            # Các mốc giờ mở Moss hàng ngày: 00:15, 06:15, 12:15, 18:15 (mỗi đợt kéo dài đúng 5 phút = 300 giây)
            schedule_slots = [(0, 15), (6, 15), (12, 15), (18, 15)]
            MOSS_DURATION = 300 # 5 phút

            # 1. Kiểm tra xem hiện tại có đang nằm trong khung 5 phút của bất kỳ đợt nào không
            active_slot = None
            for h, m in schedule_slots:
                for day_offset in [0, -1]:
                    st = (now + timedelta(days=day_offset)).replace(hour=h, minute=m, second=0, microsecond=0)
                    en = st + timedelta(seconds=MOSS_DURATION)
                    if st <= now < en:
                        active_slot = (st, en)
                        break
                if active_slot:
                    break

            if active_slot:
                start_dt, end_dt = active_slot
                rem_sec = int((end_dt - now).total_seconds())
                rem_m = rem_sec // 60
                rem_s = rem_sec % 60

                # Đang trong 5 phút vàng của sự kiện Moss
                if getattr(self, "active_tab", "") == "moss":
                    if hasattr(self, "lbl_moss_next_event") and self.lbl_moss_next_event:
                        self.lbl_moss_next_event.configure(text=f"Đợt này: {start_dt.strftime('%H:%M')} - {end_dt.strftime('%H:%M')}")
                    if hasattr(self, "lbl_moss_countdown") and self.lbl_moss_countdown:
                        self.lbl_moss_countdown.configure(text=f"🔥 ĐANG MỞ: còn {rem_m:02d}:{rem_s:02d}", text_color="#ef4444")
                    if hasattr(self, "lbl_moss_sched_status") and self.lbl_moss_sched_status:
                        self.lbl_moss_sched_status.configure(text="🎲 ĐANG QUAY MOSS", text_color="#38bdf8")

                # Tự động bắt đầu quay khi vừa bước vào đợt mở (ngay giây đầu tiên)
                if hasattr(self, "cb_moss_auto_schedule") and self.cb_moss_auto_schedule.get():
                    trigger_key = start_dt.strftime("%Y-%m-%d %H:%M") + "_roll"
                    if getattr(self, "_last_moss_trigger_key", None) != trigger_key:
                        self._last_moss_trigger_key = trigger_key
                        self.append_moss_log(
                            f"🎰 [LỊCH MOSS] ĐÃ ĐẾN GIỜ MOSS ({start_dt.strftime('%H:%M')})! Mở trong 5 phút -> Tự động bắt đầu Auto Quay cho tất cả tài khoản..."
                        )
                        self.start_all_moss_auto()

            else:
                # 2. Đang ngoài khung giờ mở: Tìm mốc giờ tiếp theo gần nhất
                next_start = None
                for h, m in schedule_slots:
                    cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
                    # Nếu mốc này (kèm 5 phút hoạt động) đã kết thúc thì chuyển sang ngày mai
                    if cand + timedelta(seconds=MOSS_DURATION) <= now:
                        cand += timedelta(days=1)
                    if next_start is None or cand < next_start:
                        next_start = cand

                diff = int((next_start - now).total_seconds())
                next_str = next_start.strftime("%H:%M")

                # Kiểm tra nếu vừa kết thúc đợt mở (trong vòng 5 giây sau khi hết 5 phút) -> Tự động dừng quay an toàn
                if hasattr(self, "cb_moss_auto_schedule") and self.cb_moss_auto_schedule.get():
                    for h, m in schedule_slots:
                        for day_offset in [0, -1]:
                            prev_st = (now + timedelta(days=day_offset)).replace(hour=h, minute=m, second=0, microsecond=0)
                            prev_en = prev_st + timedelta(seconds=MOSS_DURATION)
                            time_since_end = (now - prev_en).total_seconds()
                            if 0 <= time_since_end <= 5:
                                stop_key = prev_en.strftime("%Y-%m-%d %H:%M") + "_stop"
                                if getattr(self, "_last_moss_stop_key", None) != stop_key:
                                    self._last_moss_stop_key = stop_key
                                    self.append_moss_log(
                                        f"🛑 [LỊCH MOSS] ĐÃ HẾT 5 PHÚT MỞ MOSS ({prev_st.strftime('%H:%M')} - {prev_en.strftime('%H:%M')})! Tự động dừng quay tất cả tài khoản để bảo toàn Zen và hòm đồ."
                                    )
                                    self.stop_all_moss_auto()

                # Cập nhật hiển thị Đợt tới & Đếm ngược (chỉ khi đang mở Tab Moss)
                if getattr(self, "active_tab", "") == "moss":
                    if hasattr(self, "lbl_moss_next_event") and self.lbl_moss_next_event:
                        self.lbl_moss_next_event.configure(text=f"Đợt tới: {next_str} (mở 5p)")

                    hh = diff // 3600
                    mm = (diff % 3600) // 60
                    ss = diff % 60
                    countdown_str = f"⏳ Còn: {hh:02d}:{mm:02d}:{ss:02d}"

                    if hasattr(self, "lbl_moss_countdown") and self.lbl_moss_countdown:
                        if diff <= 60:
                            self.lbl_moss_countdown.configure(text=countdown_str, text_color="#ef4444")
                        elif diff <= 300:
                            self.lbl_moss_countdown.configure(text=countdown_str, text_color="#f59e0b")
                        else:
                            self.lbl_moss_countdown.configure(text=countdown_str, text_color="#10b981")

                    if hasattr(self, "lbl_moss_sched_status") and self.lbl_moss_sched_status:
                        if diff <= 10:
                            self.lbl_moss_sched_status.configure(text="🔥 CHUẨN BỊ QUAY!", text_color="#f87171")
                        elif diff <= 60:
                            self.lbl_moss_sched_status.configure(text="⚡ Sắp mở", text_color="#facc15")
                        else:
                            self.lbl_moss_sched_status.configure(text="🟢 Đang chờ", text_color="#94a3b8")

                # Tự động điều hướng nhân vật tới NPC Moss trước 25-30 giây (đủ thời gian dừng train, warp Elbeland & bước tới 22,225)
                if hasattr(self, "cb_moss_auto_move_before") and self.cb_moss_auto_move_before.get():
                    if 15 <= diff <= 30:
                        move_key = next_start.strftime("%Y-%m-%d %H:%M") + "_move"
                        if getattr(self, "_last_moss_move_key", None) != move_key:
                            self._last_moss_move_key = move_key
                            self.append_moss_log(
                                f"🚶 [LỊCH MOSS] Còn {diff}s tới giờ mở Moss ({next_str})! Đang điều hướng các nhân vật ĐÃ CHỌN tới tọa độ NPC Moss (Elbeland 22, 225)..."
                            )
                            self.move_all_to_moss_elbeland()

        except Exception as e:
            log_thread_exception(
                source="DashboardApp._periodic_moss_scheduler",
                exc=e,
                thread_name="MossScheduler",
                details="Lỗi trong chu kỳ lập lịch Moss Merchant"
            )

        self.after(1000, self._periodic_moss_scheduler)

    def record_mirror_net_telemetry(
        self,
        r_code: int,
        rtt_ms: float = 0.0,
        server_open_epoch_ms: Optional[float] = None,
        transition: str = "",
    ):
        """Cập nhật thống kê telemetry mạng RTT và học cộng dồn delta clock offset với server (không dao động, tự lưu JSON)."""
        try:
            rtt_val = float(rtt_ms or 0.0)
            if not hasattr(self, "_mirror_last_rtt_ms") or self._mirror_last_rtt_ms < 0:
                self._mirror_last_rtt_ms = rtt_val
            elif rtt_val > 0:
                self._mirror_last_rtt_ms = self._mirror_last_rtt_ms * 0.6 + rtt_val * 0.4

            if server_open_epoch_ms is not None and int(r_code) in (0, 2):
                srv_ms = float(server_open_epoch_ms)
                d = self.__dict__
                last_sched = float(d.get("_last_scheduled_gate_open_epoch_ms", 0.0) or 0.0)
                sched_ev_key = d.get("_last_scheduled_event_key", None)
                learned_ev_key = d.get("_last_learned_event_key", None)
                already_learned_this_event = bool(sched_ev_key and learned_ev_key == sched_ev_key)
                if last_sched > 0 and not already_learned_this_event:
                    residual = last_sched - srv_ms
                    # Lọc ngoại lai: chỉ học khi sai số dư trong khoảng [-8000ms, +8000ms]
                    if abs(residual) <= 8000.0:
                        base_off = float(
                            d.get(
                                "_last_scheduled_offset_base_ms",
                                d.get("_mirror_clock_offset_ms", 0.0),
                            )
                            or 0.0
                        )
                        if abs(base_off) < 1e-6:
                            # Lần hiệu chuẩn đầu tiên: lấy trực tiếp sai số đo được
                            new_off = residual
                        else:
                            # Các đợt sau: cộng dồn EWMA (60% sai số dư) để hội tụ mượt và KHÔNG dao động về 0!
                            new_off = base_off + residual * 0.6
                        new_off = max(-8000.0, min(8000.0, round(new_off, 1)))
                        self._mirror_clock_offset_ms = new_off
                        self._mirror_clock_calibrated = True
                        if sched_ev_key:
                            self._last_learned_event_key = sched_ev_key
                        # Tự lưu xuống config/mirror_schedule_config.json để giữ qua các lần mở lại app
                        try:
                            ConfigPersistenceManager.update_mirror_clock_offset(new_off)
                        except Exception:
                            pass

            d_ui = self.__dict__
            cur_rtt = float(d_ui.get("_mirror_last_rtt_ms", -1.0) or -1.0)
            cur_off = float(d_ui.get("_mirror_clock_offset_ms", 0.0) or 0.0)
            lbl_calib = d_ui.get("lbl_mirror_net_calib", None)
            if lbl_calib:
                txt = f"RTT: {cur_rtt:.1f}ms | Offset: {cur_off:+.1f}ms"
                try:
                    lbl_calib.configure(text=txt)
                except Exception:
                    pass
            mv = d_ui.get("mirror_view", None)
            if mv and hasattr(mv, "update_net_telemetry"):
                try:
                    if hasattr(self, "after"):
                        self.after(0, lambda r=cur_rtt, o=cur_off: mv.update_net_telemetry(r, o))
                    else:
                        mv.update_net_telemetry(cur_rtt, cur_off)
                except Exception:
                    pass
        except Exception:
            pass

    def _get_current_or_upcoming_mirror_event_key(self) -> Optional[str]:
        """Lấy mã định danh duy nhất cho đợt sự kiện Mirror hiện tại (nếu đang mở cổng hoặc sắp mở trong vòng 60s)."""
        try:
            from services.time_sync_service import get_time_sync
            now = get_time_sync().get_server_now()
        except Exception:
            now = datetime.now()
        valid_hours = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22]
        if now.hour in valid_hours and 10 <= now.minute < 15:
            return now.strftime("%Y%m%d_%H10_event")
        for h in valid_hours:
            cand_gate = now.replace(hour=h, minute=10, second=0, microsecond=0)
            if cand_gate > now:
                if (cand_gate - now).total_seconds() <= 60:
                    return cand_gate.strftime("%Y%m%d_%H10_event")
                return None
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=10, second=0, microsecond=0)
        if (tomorrow - now).total_seconds() <= 60:
            return tomorrow.strftime("%Y%m%d_%H10_event")
        return None

    def manual_snipe_mirror_slot(self, slot_idx: int):
        """Kích hoạt cướp cổng bằng tay cho 1 slot (1 lần duy nhất; bấm lại khi đang chạy sẽ DỪNG)."""
        if slot_idx < 1 or slot_idx > len(self.controllers):
            return
        ctrl = self.controllers[slot_idx - 1]
        if getattr(ctrl, "mirror_sniping", False):
            ctrl.stop_mirror_turbo_sniping()
            return
        self._ensure_mirror_auto_schedule_enabled_from_manual()
        delay_ms = self.get_mirror_snipe_delay()
        dur_s = self.get_mirror_snipe_dur()
        zero_confirm = self.get_mirror_zero_confirm() if hasattr(self, "get_mirror_zero_confirm") else True
        threading.Thread(
            target=ctrl.start_mirror_turbo_sniping,
            kwargs={"interval_ms": delay_ms, "max_duration_s": dur_s, "zero_confirm": zero_confirm},
            daemon=True
        ).start()

    def start_all_mirror_turbo_sniping(
        self,
        from_scheduler: bool = False,
        target_open_epoch_ms: int = 0,
        gate_open_epoch_ms: int = 0,
        one_way_latency_ms: float = 0.0,
        clock_calibrated: Optional[bool] = None,
    ):
        """Kích hoạt Turbo Sniping đồng loạt (bắn liên tiếp + DirectSocket TCP_NODELAY + Zero-Confirm) cho các tài khoản ĐÃ TÍCH CHỌN tham gia Mirror."""
        if not from_scheduler:
            self._ensure_mirror_auto_schedule_enabled_from_manual()
        delay_ms = self.get_mirror_snipe_delay()
        dur_s = self.get_mirror_snipe_dur()
        zero_confirm = self.get_mirror_zero_confirm() if hasattr(self, "get_mirror_zero_confirm") else True

        def _runner():
            selected_connected = [
                c for c in self.controllers
                if getattr(c, "mirror_enabled", True) and c.assigned_pid and psutil.pid_exists(c.assigned_pid)
            ]
            if not selected_connected:
                if not from_scheduler:
                    self.after(0, lambda: self.append_mirror_log(
                        "⚠️ Chưa có tài khoản nào được tích chọn 'Đi' và đang kết nối Game! Hãy gán PID & tích 'Đi' trước khi cướp cổng."
                    ))
                return

            unentered_ctrls = []
            already_sniping = []
            already_entered = []
            for c in selected_connected:
                is_in_map = False
                try:
                    eng = getattr(c, "engine", None) or (MegDirectEngine.get_engine(c.assigned_pid) if MegDirectEngine else None)
                    if eng and (eng.is_mirror_event_map() is True):
                        is_in_map = True
                except Exception:
                    pass
                if is_in_map:
                    already_entered.append(c)
                    continue
                # Nếu cờ _mirror_dungeon_running bị kẹt True dù thực tế nhân vật KHÔNG ở trong map Double Goer -> tự gỡ kẹt
                if getattr(c, "_mirror_dungeon_running", False) is True:
                    c._mirror_dungeon_running = False
                if getattr(c, "mirror_sniping", False) is True:
                    already_sniping.append(c)
                    continue
                unentered_ctrls.append(c)

            if not unentered_ctrls:
                if not from_scheduler:
                    if already_sniping and not already_entered:
                        n_sn = len(already_sniping)
                        self.after(0, lambda n=n_sn: self.append_mirror_log(
                            f"⚡ Đang chạy Turbo Sniping cho {n} tài khoản (chưa vào map). Bấm '⏹ Dừng' nếu muốn bắn lại."
                        ))
                    elif already_entered and len(already_entered) == len(selected_connected):
                        n_en = len(already_entered)
                        self.after(0, lambda n=n_en: self.append_mirror_log(
                            f"🏆 Tất cả {n} tài khoản đã chọn đều đang ở trong map Double Goer (WorldIndex 82-90)!"
                        ))
                    else:
                        n_en, n_sn = len(already_entered), len(already_sniping)
                        self.after(0, lambda e=n_en, s=n_sn: self.append_mirror_log(
                            f"ℹ️ Hiện có {e} tài khoản trong map Double Goer và {s} tài khoản đang chạy cướp cổng."
                        ))
                return

            threads = []
            results = []
            res_lock = threading.Lock()
            n_acc = len(unentered_ctrls)
            barrier = threading.Barrier(n_acc) if n_acc > 1 else None
            stagger_step = self.get_mirror_stagger_ms() if hasattr(self, "get_mirror_stagger_ms") else 0

            # Mức trần FPS thích ứng theo số lượng cửa sổ game đang chạy để tránh nghẽn GPU/CPU gây khựng Game.Update
            if n_acc <= 2:
                adaptive_fps = 240
            elif n_acc <= 5:
                adaptive_fps = 120
            elif n_acc <= 10:
                adaptive_fps = 90
            else:
                adaptive_fps = 60

            def _start_ctrl(c, idx_order):
                if stagger_step < 0 and n_acc >= 2:
                    # Auto Phase-Stagger: trải đều các tài khoản phủ kín 1 chu kỳ interval_ms (ví dụ 6 acc @ 10ms -> 0,2,3,5,7,8ms)
                    stagger_offset = int(round(idx_order * max(delay_ms, 2) / float(n_acc)))
                elif stagger_step > 0:
                    stagger_offset = idx_order * stagger_step
                else:
                    stagger_offset = 0
                slot_target_ms = (int(target_open_epoch_ms) + stagger_offset) if target_open_epoch_ms else 0
                extra_kw = {
                    "target_fps": adaptive_fps,
                }
                if gate_open_epoch_ms and int(gate_open_epoch_ms) > 0:
                    extra_kw["target_open_epoch_ms"] = int(gate_open_epoch_ms) + stagger_offset
                if one_way_latency_ms and float(one_way_latency_ms) > 0:
                    extra_kw["one_way_latency_ms"] = float(one_way_latency_ms)
                if clock_calibrated is not None:
                    extra_kw["clock_calibrated"] = bool(clock_calibrated)
                ok = c.start_mirror_turbo_sniping(
                    interval_ms=delay_ms,
                    max_duration_s=dur_s,
                    barrier=barrier,
                    start_at_epoch_ms=slot_target_ms,
                    stagger_ms=stagger_offset,
                    zero_confirm=zero_confirm,
                    **extra_kw,
                )
                if ok:
                    with res_lock:
                        results.append(c.slot_idx)

            for idx_order, ctrl in enumerate(unentered_ctrls):
                t = threading.Thread(target=_start_ctrl, args=(ctrl, idx_order), daemon=True)
                threads.append(t)
                t.start()

            for t in threads:
                t.join(timeout=dur_s + 4.0)

            started = len(results)
            if started > 0:
                zc_lbl = "Zero-Confirm BẬT" if zero_confirm else "Zero-Confirm TẮT"
                stag_lbl = "Rải pha Auto" if (stagger_step < 0 and n_acc >= 2) else (f"Rải pha {stagger_step}ms" if stagger_step > 0 else "Rải pha 0ms")
                self.after(0, lambda: self.append_mirror_log(
                    f"⚡ ĐÃ KÍCH HOẠT TURBO LIÊN TIẾP CHO {started} TÀI KHOẢN (Chu kỳ {delay_ms}ms · {stag_lbl} · FPS≤{adaptive_fps} · {zc_lbl} · Tối đa {dur_s:.0f}s)!"
                ))
            else:
                self.after(0, lambda: self.append_mirror_log("⚠️ Không kích hoạt được tài khoản nào (thiếu vé hoặc lỗi kết nối)!"))
        threading.Thread(target=_runner, daemon=True).start()

    def click_all_mirror_npc(self):
        """Gửi lệnh tương tác NPC Lugard cho các tài khoản ĐÃ TÍCH CHỌN."""
        def _clicker():
            cnt = 0
            for ctrl in list(self.controllers):
                if not getattr(ctrl, "mirror_enabled", True):
                    continue
                if ctrl.assigned_pid and psutil.pid_exists(ctrl.assigned_pid):
                    try:
                        ctrl.click_mirror_npc()
                        cnt += 1
                    except Exception:
                        pass
            self.after(0, lambda c=cnt: self.append_mirror_log(
                f"👤 Đã gửi lệnh tương tác NPC Lugard cho {c} tài khoản!" if c > 0 else "⚠️ Không có tài khoản Mirror nào đang kết nối để bấm NPC."
            ))
        threading.Thread(target=_clicker, name="MirrorClickAllNPC", daemon=True).start()

    def stop_all_mirror_auto(self):
        """Dừng Auto Double Goer & Turbo Sniping trên toàn bộ tài khoản (<1ms trên UI thread, bắn RPC dừng song song ở nền)."""
        ev_key = self._get_current_or_upcoming_mirror_event_key() if hasattr(self, "_get_current_or_upcoming_mirror_event_key") else None
        if ev_key:
            self._last_mirror_event_snipe_key = ev_key
            self._last_mirror_prefire_key = ev_key.replace("_event", "_prefire")

        active_slots = []
        rpc_targets = []
        for ctrl in self.controllers:
            was_active = bool(
                getattr(ctrl, "mirror_running", False)
                or getattr(ctrl, "mirror_sniping", False)
                or getattr(ctrl, "_mirror_dungeon_running", False)
            )
            ctrl.mirror_running = False
            ctrl.mirror_sniping = False
            ctrl._mirror_dungeon_running = False
            if was_active:
                active_slots.append(ctrl.slot_idx)
            # Chỉ gửi RPC dừng cho các slot đang chạy Mirror hoặc slot Mirror có engine sẵn (bỏ qua slot trống/chưa kết nối)
            if was_active or (getattr(ctrl, "mirror_enabled", True) and (ctrl.engine is not None or ctrl.assigned_pid)):
                rpc_targets.append((ctrl.slot_idx, ctrl.assigned_pid, ctrl.engine, was_active))

        # Gửi lệnh dừng native turbo & auto_move SONG SONG trên các luồng nền — tuyệt đối không chặn Qt Main Thread!
        def _stop_one_engine(slot_idx, pid, cached_eng, was_active):
            eng = cached_eng
            if eng is None and MegDirectEngine and pid:
                try:
                    eng = MegDirectEngine.get_engine(pid)
                except Exception:
                    eng = None
            if not eng or not getattr(eng, "is_ready", False):
                return
            try:
                if hasattr(eng, "stop_native_mirror_turbo"):
                    eng.stop_native_mirror_turbo()
            except Exception:
                pass
            if was_active:
                try:
                    if hasattr(eng, "stop_auto_move"):
                        eng.stop_auto_move()
                except Exception:
                    pass

        for s_idx, pid, cached_eng, was_active in rpc_targets:
            threading.Thread(
                target=_stop_one_engine,
                args=(s_idx, pid, cached_eng, was_active),
                name=f"Slot{s_idx:02d}_MirrorStopAllRPC",
                daemon=True,
            ).start()

        # Cập nhật UI GỘP 1 LẦN DUY NHẤT thay vì spam N lần refresh_rows() + N dòng log!
        mv = getattr(self, "mirror_view", None)
        if mv is not None:
            def _refresh_once(slots=list(active_slots)):
                for s_i in slots:
                    try:
                        mv.set_slot_status(s_i, "Đã dừng", "#94a3b8")
                    except Exception:
                        pass
                try:
                    mv.refresh_rows()
                except Exception:
                    pass
            self.after(0, _refresh_once)
        else:
            for s_i in active_slots:
                self.after(0, lambda s=s_i: self.update_mirror_slot_ui_state(s, is_running=False))
                self.after(0, lambda s=s_i: self.update_mirror_slot_status(s, "Đã dừng", text_color="#94a3b8"))

        cnt_txt = f" ({len(active_slots)} slot đang chạy)" if active_slots else ""
        self.append_mirror_log(
            f"⏹️ Đã dừng Auto Mirror & Turbo Sniping{cnt_txt} (không cướp lại trong đợt này, chờ đợt sự kiện tiếp theo)."
        )

    def prepare_all_mirror_event(self):
        """Kích hoạt giai đoạn chuẩn bị trước 5 phút cho các tài khoản ĐÃ TÍCH CHỌN."""
        def _prep():
            self.after(0, lambda: self.append_mirror_log("🚶 [Giai đoạn Chuẩn Bị] Đang đưa các tài khoản đã chọn về Event Map & kiểm tra vé..."))
            cnt = 0
            for ctrl in self.controllers:
                if not getattr(ctrl, "mirror_enabled", True):
                    continue
                if ctrl.assigned_pid and psutil.pid_exists(ctrl.assigned_pid):
                    cnt += 1
                    try:
                        ctrl._pause_train_for_mirror("Tạm dừng AutoTrain để chuẩn bị sự kiện Double Goer")
                        ctrl.move_to_event_map()
                    except Exception:
                        pass
                    time.sleep(0.15)
                    try:
                        self.refresh_mirror_slot_ticket_display(ctrl.slot_idx)
                    except Exception:
                        pass
                    time.sleep(0.05)
            self.after(0, lambda: self.append_mirror_log(f"✅ Hoàn tất đưa {cnt} tài khoản về Event Map chuẩn bị sự kiện!"))
        threading.Thread(target=_prep, daemon=True).start()

    def _monitor_mirror_telemetry_for_telegram(self):
        """Theo dõi liên tục sự kiện bước vào và thoát ra khỏi Mirror của tất cả các tài khoản."""
        if not hasattr(self, "mirror_telegram_notifier") or not self.mirror_telegram_notifier:
            return
        if not self.mirror_telegram_notifier.is_enabled():
            return

        for ctrl in self.controllers:
            if not ctrl.assigned_pid or not psutil.pid_exists(ctrl.assigned_pid):
                self.mirror_telegram_notifier.record_character_state(
                    char_name=ctrl.char_name or f"Slot {ctrl.slot_idx:02d}",
                    slot_idx=ctrl.slot_idx,
                    is_connected=False,
                    is_in_mirror=False
                )
                continue

            try:
                eng = ctrl.engine or (MegDirectEngine.get_engine(ctrl.assigned_pid) if MegDirectEngine else None)
                is_in = False
                if eng:
                    is_in = bool(eng.is_mirror_event_map())
                c_name = ctrl.char_name or f"Slot {ctrl.slot_idx:02d}"
                self.mirror_telegram_notifier.record_character_state(
                    char_name=c_name,
                    slot_idx=ctrl.slot_idx,
                    is_connected=True,
                    is_in_mirror=is_in
                )
            except Exception:
                pass

        self.mirror_telegram_notifier.check_and_flush(
            log_callback=lambda msg: self.after(0, lambda m=msg: self.append_mirror_log(m))
        )

    def _periodic_mirror_scheduler(self):
        """Vòng lặp tính toán đếm ngược và tự động kích hoạt sự kiện Mirror.
        - Mỗi 2 tiếng một lần: 00:15, 02:15, 04:15, ..., 22:15.
        - CỔNG MỞ TỪ PHÚT :10 ĐẾN :15 (ĐÃ CÓ THỂ VÀO CỬA TỪ LÚC :10).
        - Giai đoạn chuẩn bị (di chuyển về Lugard, check vé) tự động kích hoạt từ phút :08 (trước khi cổng mở 2 phút).
        - PRE-FIRE TURBO SNIPING: Đón đầu từ :09:59 (trước 2 giây) để giật cổng trong tích tắc trước đối thủ!
        - Trong suốt khung :10 - :15: Tự động giữ nhịp Turbo Sniping cho toàn bộ tài khoản có vé đến khi vào map.
        - Khi vào được map Double Goer: Tự động bật MuHelper đánh quái.
        """
        if not self.running:
            return

        poll_interval_ms = 1000

        try:
            from services.time_sync_service import get_time_sync
            time_sync = get_time_sync()
            sched = time_sync.get_mirror_event_schedule()

            now = sched["server_now"]
            is_in_gate_open_window = sched["is_gate_open"]
            next_gate_open = sched["next_gate_dt"]
            diff_to_open_float = sched["diff_to_open_float"]
            diff_to_open = sched["countdown_sec"]
            current_event_hour = now.hour if is_in_gate_open_window else None
            next_event_start = next_gate_open.replace(minute=15, second=0, microsecond=0)

            # Đồng bộ trực tiếp trạng thái checkbox từ View (tránh lệch proxy)
            if hasattr(self, "_sync_event_checkbox_proxies_from_view"):
                try:
                    self._sync_event_checkbox_proxies_from_view()
                except Exception:
                    pass

            has_mirror_mod = license_client.has_license_module("mirror") if license_client else True
            is_auto = has_mirror_mod and hasattr(self, "cb_mirror_auto_schedule") and (self.cb_mirror_auto_schedule.get() == 1)
            mv = getattr(self, "mirror_view", None)
            if mv and hasattr(mv, "var_mirror_auto"):
                try:
                    is_auto = is_auto or (has_mirror_mod and bool(mv.var_mirror_auto.get()))
                except Exception:
                    pass

            is_prep_enabled = has_mirror_mod and hasattr(self, "cb_mirror_auto_prep_before") and (self.cb_mirror_auto_prep_before.get() == 1)
            if mv and hasattr(mv, "var_mirror_prep"):
                try:
                    is_prep_enabled = is_prep_enabled or (has_mirror_mod and bool(mv.var_mirror_prep.get()))
                except Exception:
                    pass

            prefire_sec = self.get_mirror_prefire_sec() if hasattr(self, "get_mirror_prefire_sec") else 2.0

            # 3. ĐIỀU CHỈNH ĐỘ PHÂN GIẢI CLOCK (POLLING INTERVAL):
            if not is_in_gate_open_window and diff_to_open_float <= max(15.0, prefire_sec + 5.0):
                # Dưới ngưỡng trước giờ mở cổng: Chuyển sang nhịp 100ms để bắt chuẩn xác từng mili-giây
                poll_interval_ms = 100
            elif is_in_gate_open_window:
                # Khi cổng đang mở: Polling 500ms để theo dõi sát sao
                poll_interval_ms = 500
            else:
                poll_interval_ms = 1000

            # 3.5. TỰ ĐỘNG PRE-CACHE Ô VÉ VÀO RAM (Tránh quét kho đồ làm trễ mili-giây giờ G)
            if not is_in_gate_open_window and 10 <= diff_to_open <= 90:
                gate_cache_key = next_gate_open.strftime("%Y%m%d_%H%M_precache")
                if getattr(self, "_last_mirror_cache_key", None) != gate_cache_key:
                    self._last_mirror_cache_key = gate_cache_key
                    detected = getattr(self, "detected_games", {})
                    for ctrl in self.controllers:
                        if not getattr(ctrl, "mirror_enabled", True):
                            continue
                        if ctrl.assigned_pid and ctrl.assigned_pid in detected:
                            if getattr(ctrl, "cached_mirror_ticket_slot", -1) < 0:
                                threading.Thread(target=ctrl.check_mirror_ticket, daemon=True).start()

            # 3.55. ÉP ĐỒNG BỘ LẠI NTP NGUYÊN TỬ (T-60s) ĐỂ KHỬ TRÔI ĐỒNG HỒ WINDOWS TRƯỚC GIỜ G
            ntp_pre_key = next_gate_open.strftime("%Y%m%d_%H10_ntpsync")
            if is_auto and not is_in_gate_open_window and 45.0 < diff_to_open_float <= 65.0:
                if getattr(self, "_last_mirror_ntpsync_key", None) != ntp_pre_key:
                    self._last_mirror_ntpsync_key = ntp_pre_key

                    def _do_fresh_ntp():
                        try:
                            ok_ntp = time_sync.sync_ntp(force=True, samples_per_server=3)
                            if ok_ntp:
                                st_msg = time_sync.get_sync_status_text()
                                self.after(0, lambda m=st_msg: self.append_mirror_log(
                                    f"🕒 [NTP T-60s] Đã đồng bộ lại đồng hồ nguyên tử trước giờ G: {m}"
                                ))
                        except Exception:
                            pass

                    threading.Thread(target=_do_fresh_ntp, daemon=True, name="MirrorPreNtpSync").start()

            # 3.6. PRE-STAGE & ĐO MULTI-PROBE RTT THỰC TỪ GAMESERVER (T-15s):
            # Xóa mẫu RTT cũ 2 tiếng trước, ghim buffer byte[5], bật TCP_NODELAY, làm nóng Lugard và bắn 4 gói thăm dò lấy minRTT!
            prestage_key = next_gate_open.strftime("%Y%m%d_%H10_prestage")
            if is_auto and not is_in_gate_open_window and max(prefire_sec + 3.5, 5.0) < diff_to_open_float <= 16.0:
                if getattr(self, "_last_mirror_prestage_key", None) != prestage_key:
                    self._last_mirror_prestage_key = prestage_key

                    def _do_prestage():
                        try:
                            if hasattr(time_sync, "reset_game_rtt_samples"):
                                time_sync.reset_game_rtt_samples()
                        except Exception:
                            pass
                        detected_ps = getattr(self, "detected_games", {})
                        staged = 0
                        probed = False
                        for ctrl in self.controllers:
                            if not getattr(ctrl, "mirror_enabled", True):
                                continue
                            if not ctrl.assigned_pid or (detected_ps and ctrl.assigned_pid not in detected_ps):
                                continue
                            try:
                                eng = ctrl.engine or (MegDirectEngine.get_engine(ctrl.assigned_pid) if MegDirectEngine else None)
                                if not eng or not eng.is_ready:
                                    continue
                                if eng.is_mirror_event_map():
                                    continue
                                slot_id = getattr(ctrl, "cached_mirror_ticket_slot", -1)
                                if hasattr(eng, "pre_stage_mirror_turbo"):
                                    res_ps = eng.pre_stage_mirror_turbo(
                                        slot=slot_id if slot_id >= 0 else None,
                                        measure_probe=(4 if not probed else False),
                                    )
                                    if res_ps.get("success"):
                                        staged += 1
                                        if res_ps.get("slot", -1) >= 0:
                                            ctrl.cached_mirror_ticket_slot = int(res_ps["slot"])
                                        if not probed:
                                            probed = True
                            except Exception:
                                pass
                        if staged > 0:
                            self.after(0, lambda n=staged: self.append_mirror_log(
                                f"🔧 [PRE-STAGE T-15s] Đã ghim buffer, bật TCP_NODELAY & bắn 4 mẫu probe đo minRTT mới cho {n} tài khoản!"
                            ))

                    threading.Thread(target=_do_prestage, daemon=True, name="MirrorPreStage").start()

            # 4. PRECISION IN-PROCESS EPOCH ARMING + ONE-SHOT PRE-FIRE TURBO SNIPING:
            # Chỉ kích hoạt ĐÚNG 1 LẦN DUY NHẤT cho mỗi đợt sự kiện tại mốc cài đặt trước giờ mở cổng.
            # Sau khi chạy xong hoặc người dùng bấm Dừng, tuyệt đối KHÔNG chạy lại cho tới đợt sự kiện tiếp theo!
            prefire_key = next_gate_open.strftime("%Y%m%d_%H10_prefire")
            event_key = next_gate_open.strftime("%Y%m%d_%H10_event")
            arm_window_sec = prefire_sec + 2.5
            if is_auto and not is_in_gate_open_window and diff_to_open_float <= (arm_window_sec + 0.05):
                already_used_this_event = (
                    getattr(self, "_last_mirror_prefire_key", None) == prefire_key
                    or getattr(self, "_last_mirror_event_snipe_key", None) == event_key
                )
                if not already_used_this_event:
                    self._last_mirror_prefire_key = prefire_key
                    self._last_mirror_event_snipe_key = event_key
                    ntp_off_sec = float(sched.get("ntp_offset_sec", 0.0) or 0.0)
                    learned_off_ms = float(getattr(self, "_mirror_clock_offset_ms", 0.0) or 0.0)
                    is_clock_calib = bool(getattr(self, "_mirror_clock_calibrated", False) or abs(learned_off_ms) > 0.5)
                    one_way_ms = float(sched.get("one_way_latency_sec", 0.14) or 0.14) * 1000.0
                    # Quy đổi mốc mở cổng giờ Server sang Local PC epoch ms (khớp Date.now() trong Frida JS)
                    gate_open_local_ms = int((next_gate_open.timestamp() - ntp_off_sec) * 1000.0 - learned_off_ms)
                    arm_start_ms = int(gate_open_local_ms - one_way_ms - prefire_sec * 1000.0)
                    self._last_scheduled_gate_open_epoch_ms = float(gate_open_local_ms)
                    self._last_scheduled_offset_base_ms = learned_off_ms
                    self._last_scheduled_event_key = event_key
                    self._last_learned_event_key = None
                    now_local_ms = int(time.time() * 1000)

                    if arm_start_ms > now_local_ms + 50:
                        wait_s = (arm_start_ms - now_local_ms) / 1000.0
                        calib_tag = "Calib OK" if is_clock_calib else "Chưa calib (nới critical 1.2s)"
                        self.append_mirror_log(
                            f"🎯 [ARM CƯỚP CỔNG] Đã nạp mốc bắn In-Process (còn {diff_to_open_float:.2f}s tới {next_gate_open.strftime('%H:%M')} · khai hỏa sau {wait_s:.2f}s · 1-way RTT={one_way_ms:.0f}ms · Offset={learned_off_ms:+.0f}ms · {calib_tag})!"
                        )
                        self.start_all_mirror_turbo_sniping(
                            from_scheduler=True,
                            target_open_epoch_ms=arm_start_ms,
                            gate_open_epoch_ms=gate_open_local_ms,
                            one_way_latency_ms=one_way_ms,
                            clock_calibrated=is_clock_calib,
                        )
                    else:
                        self.append_mirror_log(
                            f"⚡ [TỰ ĐỘNG CƯỚP CỔNG] Còn {diff_to_open_float:.2f}s tới giờ mở cổng ({next_gate_open.strftime('%H:%M')})! Kích hoạt đón đầu đồng loạt (bắn trước {prefire_sec:.1f}s · 1-way RTT={one_way_ms:.0f}ms · Offset={learned_off_ms:+.0f}ms)!"
                        )
                        self.start_all_mirror_turbo_sniping(
                            from_scheduler=True,
                            target_open_epoch_ms=0,
                            gate_open_epoch_ms=gate_open_local_ms,
                            one_way_latency_ms=one_way_ms,
                            clock_calibrated=is_clock_calib,
                        )

            # TRƯỜNG HỢP 1: CỔNG ĐANG MỞ (:10:00 đến :14:59 của giờ chẵn)
            if is_in_gate_open_window:
                start_dt = now.replace(minute=15, second=0, microsecond=0)
                remain_open_sec = max(0, int((start_dt - now).total_seconds()))
                m_rem = remain_open_sec // 60
                s_rem = remain_open_sec % 60

                # Quét phân loại tài khoản:
                # - entered: Đã vào trong map Double Goer
                # - sniping: Đang trong tiến trình bắn turbo
                # - unentered: Đã chọn tham gia, đang online nhưng chưa vào được map
                unentered_ctrls = []
                sniping_ctrls = []
                entered_ctrls = []
                detected = getattr(self, "detected_games", {})
                for ctrl in self.controllers:
                    if not getattr(ctrl, "mirror_enabled", True):
                        continue
                    if ctrl.assigned_pid and ctrl.assigned_pid in detected:
                        is_in_dungeon = False
                        try:
                            eng = ctrl.engine or (MegDirectEngine.get_engine(ctrl.assigned_pid) if MegDirectEngine else None)
                            if eng and eng.is_mirror_event_map():
                                is_in_dungeon = True
                        except Exception:
                            pass
                        if getattr(ctrl, "_mirror_dungeon_running", False):
                            is_in_dungeon = True

                        if is_in_dungeon:
                            entered_ctrls.append(ctrl)
                        elif getattr(ctrl, "mirror_sniping", False):
                            sniping_ctrls.append(ctrl)
                        else:
                            unentered_ctrls.append(ctrl)

                is_mirror_tab_active = (getattr(self, "active_tab", "") == "mirror" or getattr(self, "active_tab_name", "") == "mirror")
                if is_mirror_tab_active:
                    if hasattr(self, "lbl_mirror_next_event"):
                        self.lbl_mirror_next_event.configure(text=f"Đợt này: {current_event_hour:02d}:10 - {current_event_hour:02d}:15")

                    if hasattr(self, "lbl_mirror_countdown"):
                        self.lbl_mirror_countdown.configure(
                            text=f"⚡ CỔNG ĐANG MỞ: {m_rem:02d}:{s_rem:02d} (Bắt đầu lúc :{15:02d})",
                            text_color="#eab308"
                        )

                    if hasattr(self, "lbl_mirror_sched_status"):
                        if not is_auto:
                            self.lbl_mirror_sched_status.configure(text="⏸️ Tắt tự động", text_color="#94a3b8")
                        elif len(entered_ctrls) > 0 and len(unentered_ctrls) == 0 and len(sniping_ctrls) == 0:
                            self.lbl_mirror_sched_status.configure(text=f"🏆 TẤT CẢ ĐÃ VÀO MAP ({len(entered_ctrls)} TK)", text_color="#10b981")
                        elif len(entered_ctrls) == 0 and len(unentered_ctrls) == 0 and len(sniping_ctrls) == 0:
                            self.lbl_mirror_sched_status.configure(text="⚪ Chưa có TK kết nối", text_color="#94a3b8")
                        elif len(sniping_ctrls) > 0:
                            self.lbl_mirror_sched_status.configure(text=f"⚡ ĐANG CƯỚP CỔNG ({len(sniping_ctrls)} TK)...", text_color="#38bdf8")
                        else:
                            self.lbl_mirror_sched_status.configure(text="⏸️ Đã kết thúc lượt cướp (chờ đợt kế)", text_color="#94a3b8")

                # CHẾ ĐỘ CƯỚP CỔNG 1 LẦN DUY NHẤT:
                # Không tự động bắn lại / retry trong khung :10:00 - :14:59 sau khi lượt pre-fire đã dừng hoặc kết thúc.
                # Đợi đến đợt sự kiện tiếp theo (mốc setup trước 5s của khung giờ chẵn kế tiếp).

            # TRƯỜNG HỢP 2: ĐANG NGOÀI KHUNG MỞ CỔNG (Đếm ngược tới mốc :10 tiếp theo)
            else:
                hours_left = diff_to_open // 3600
                mins_left = (diff_to_open % 3600) // 60
                secs_left = diff_to_open % 60

                is_mirror_tab_active = (getattr(self, "active_tab", "") == "mirror" or getattr(self, "active_tab_name", "") == "mirror")
                if is_mirror_tab_active:
                    if hasattr(self, "lbl_mirror_next_event"):
                        self.lbl_mirror_next_event.configure(
                            text=f"Mở cổng: {next_gate_open.strftime('%H:%M')} (Bắt đầu: {next_event_start.strftime('%H:%M')})"
                        )

                    if hasattr(self, "lbl_mirror_countdown"):
                        if hours_left > 0:
                            cnt_str = f"⏳ Mở cổng sau: {hours_left:02d}:{mins_left:02d}:{secs_left:02d}"
                        else:
                            cnt_str = f"⏳ Mở cổng sau: {mins_left:02d}:{secs_left:02d}"
                        self.lbl_mirror_countdown.configure(text=cnt_str, text_color="#a855f7")

                # Giai đoạn chuẩn bị (kích hoạt từ phút :08, tức là trước giờ mở cổng 120s = 2 phút):
                if diff_to_open <= 120:
                    if is_mirror_tab_active:
                        if hasattr(self, "lbl_mirror_sched_status"):
                            if diff_to_open <= 2:
                                self.lbl_mirror_sched_status.configure(text="⚡ PRE-FIRE TURBO", text_color="#f59e0b")
                            else:
                                self.lbl_mirror_sched_status.configure(text="🏃 ĐANG CHUẨN BỊ", text_color="#38bdf8")
                        if hasattr(self, "lbl_mirror_countdown"):
                            self.lbl_mirror_countdown.configure(text_color="#38bdf8")

                    prep_key = next_gate_open.strftime("%Y%m%d_%H%M_prep")
                    if getattr(self, "_last_mirror_prep_key", None) != prep_key:
                        self._last_mirror_prep_key = prep_key
                        if is_auto and is_prep_enabled:
                            self.append_mirror_log(
                                f"⏰ [Tự Động Chuẩn Bị] Còn {diff_to_open}s tới giờ mở cổng ({next_gate_open.strftime('%H:%M')})! Đang chuyển map về Lugard & kiểm tra vé..."
                            )
                            self.prepare_all_mirror_event()
                else:
                    if is_mirror_tab_active:
                        if hasattr(self, "lbl_mirror_sched_status"):
                            if is_auto:
                                self.lbl_mirror_sched_status.configure(text=f"🟢 Chờ mở cổng ({next_gate_open.strftime('%H:%M')})", text_color="#10b981")
                            else:
                                self.lbl_mirror_sched_status.configure(text="⏸️ Tắt tự động", text_color="#94a3b8")
                    # Nếu đã qua khung mở cổng (:10-:15) mà tài khoản không vào được map Double Goer, tự động khôi phục AutoTrain
                    for ctrl in self.controllers:
                        if getattr(ctrl, 'resume_auto_train_after_mirror', False) and not getattr(ctrl, '_mirror_dungeon_running', False) and not getattr(ctrl, 'mirror_sniping', False):
                            try:
                                eng_c = ctrl.engine or (MegDirectEngine.get_engine(ctrl.assigned_pid) if MegDirectEngine and ctrl.assigned_pid else None)
                                if not (eng_c and eng_c.is_mirror_event_map()):
                                    ctrl._resume_train_after_mirror('Đã hết giờ mở cổng Double Goer, khôi phục AutoTrain')
                            except Exception:
                                pass

            # 5. Tự động thăm dò vé định kỳ: chỉ khi tab Mirror đang mở hoặc sắp mở cổng (trước 5 phút)
            self._mirror_poll_tick = getattr(self, "_mirror_poll_tick", 0) + 1
            is_near_mirror_gate = is_in_gate_open_window or (not is_in_gate_open_window and diff_to_open <= 300)
            if (getattr(self, "active_tab", "") == "mirror" or is_near_mirror_gate) and self._mirror_poll_tick % 4 == 0:
                self.refresh_all_mirror_tickets_display()

            # 6. Tự động kiểm tra chu trình Double Goer (Đợi Safe Zone -> Phút 16 ra bãi -> Săn 3 Box)
            if self._mirror_poll_tick % 3 == 0:
                is_lifecycle_enabled = hasattr(self, "cb_mirror_auto_lifecycle") and (self.cb_mirror_auto_lifecycle.get() == 1)
                for s_i, c in enumerate(self.controllers, 1):
                    # BẮT BUỘC KIỂM TRA: Chỉ xử lý slot ĐÃ ĐƯỢC TÍCH CHỌN tham gia Mirror!
                    if not getattr(c, "mirror_enabled", True):
                        continue
                    detected = getattr(self, "detected_games", {})
                    if c.assigned_pid and c.assigned_pid in detected:
                        try:
                            eng = c.engine or (MegDirectEngine.get_engine(c.assigned_pid) if MegDirectEngine else None)
                            if eng and eng.is_mirror_event_map():
                                if is_lifecycle_enabled and not getattr(c, "_mirror_dungeon_running", False):
                                    c.run_mirror_in_dungeon_lifecycle()
                        except Exception:
                            pass

            # 7. Tự động theo dõi nhân vật vào/ra cổng Mirror để gửi thông báo Telegram
            if hasattr(self, "_monitor_mirror_telemetry_for_telegram"):
                self._monitor_mirror_telemetry_for_telegram()

        except Exception as e:
            log_thread_exception(
                source="DashboardApp._periodic_mirror_scheduler",
                exc=e,
                thread_name="MirrorScheduler",
                details="Lỗi trong chu kỳ lập lịch Double Goer"
            )

        finally:
            self.after(poll_interval_ms, self._periodic_mirror_scheduler)

    def _periodic_license_monitor(self):
        """Giám sát liên tục sự tồn tại của file .dll và trạng thái bản quyền theo thời gian thực (1 giây/lần)."""
        if not getattr(self, "running", True):
            return
        try:
            self.apply_license_lock_state()
            if hasattr(self, "header_stats_lbl"):
                lic_str = license_client.get_license_display_text() if license_client else CURRENT_LICENSE
                if not hasattr(self, "_last_lic_display") or self._last_lic_display != lic_str:
                    self._last_lic_display = lic_str
                    self.update_header_stats()
        except Exception:
            pass
        self.after(2000, self._periodic_license_monitor)


DashboardApp = DashboardHeadlessMixin
