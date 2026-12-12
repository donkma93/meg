#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MEGAMU Snowman (467) — Auto Santa Town + Auto Reset vòng lặp (PySide6 / Qt6)
=============================================================================
Công cụ chuyên dụng cho NPC Snowman (Class ID 467 / 0x1D3) tại Event Square (225, 25)
kèm vòng lặp Auto Reset khép kín (vì server chặn /reset trong Map 62 & Map 40/65):

1) Quét nhiều tài khoản MEGAMU.exe cùng lúc: hiển thị Nhân vật, Lv/Reset (kèm mốc
   Reset thật từ TableResetTable), Point dư, trạng thái MuHelper, Map, Tọa độ, Snowman (467).
2) Vòng lặp khép kín trên Unity MainThread (Game.Update):
   - [Map 62 - Santa Town]: Tự chạy tới tọa độ đích (chung hoặc riêng từng acc),
     giữ/fix tọa độ và tự bật MuHelper farm quái.
   - [Đạt mốc Level Reset]: Tự tắt MuHelper → rời Santa về Lorencia (/m lorencia,
     tuyệt đối không bắn gói C1:D0:0A không hợp lệ) → gửi /reset → xác nhận về Level 1.
   - [Tự cộng Point]: Tự động cộng điểm dư bằng /f /a /v /e /c theo Class (16 class)
     hoặc theo tỷ lệ STR/AGI/VIT/ENE/CMD tùy chỉnh.
   - [Cày Lv 1 → Lv 10 tại Lorencia]: Tự chạy ra bãi Lorencia đã cấu hình (mặc định 70, 147),
     bật MuHelper đánh đến khi đủ Level quay lại (mặc định Lv 10 để mở khóa /m ev).
   - [Quay lại Santa Town]: Tự tắt MuHelper → /m ev (hoặc /m evm) → chạy tới Snowman (467)
     → gọi NpcManager.Talk + fallback C3:30 + tự bấm YES (chặn 'leave santa') → vào Map 62
     → chạy về bãi fix tọa độ → bật lại MuHelper và lặp vô hạn.
3) Lưu/tải toàn bộ cấu hình tự động vào config/snowman_santa_config.json.
"""

from __future__ import annotations

import ctypes
import json
import math
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("megamu.snowman467.santa.qt6")
    except Exception:
        pass

import frida
import psutil
from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtGui import QColor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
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
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

APP_VERSION = "1.7.2"
IS_FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
OFFSETS_PATH = BASE_DIR / "config" / "megamu_offsets.json"
BUNDLED_OFFSETS_PATH = BUNDLE_DIR / "config" / "megamu_offsets.json"
SANTA_CFG_PATH = BASE_DIR / "config" / "snowman_santa_config.json"

SNOWMAN_CLASS_ID = 467  # 0x1D3
SNOWMAN_DEFAULT_X = 225
SNOWMAN_DEFAULT_Y = 25
LORENCIA_MAP = 0
EVENT_SQUARE_NORMAL_MAP = 40
EVENT_SQUARE_MASTER_MAP = 65
EVENT_SQUARE_MAPS = (EVENT_SQUARE_NORMAL_MAP, EVENT_SQUARE_MASTER_MAP)
VALID_PARTY_EV_MODES = ("default", "ev", "evm")
SANTA_TOWN_MAP = 62
STAR_ITEM_ID = 7179     # Group 14, Index 11 (14*512 + 11)
STAR_ITEM_LEVEL = 1     # +1 = Star of Sacred Birth (Sao vào Santa)

EXTRA_RVAS: Dict[str, str] = {
    "c2_30_recv": "0x114FD40",
    "c1_0f_recv": "0x129E560",
    "decode_obscured_int": "0x3AC7C0",
    "get_reset_level": "0x44EE80",
}

CLASS_ID_TO_CODE: Dict[int, str] = {
    0: "DW", 1: "DK", 2: "FE", 3: "MG", 4: "DL", 5: "SU", 6: "RF", 7: "GL",
    8: "RW", 9: "SL", 10: "GC", 11: "KM", 12: "LM", 13: "IK", 14: "AL", 15: "CR",
}

DEFAULT_CLASS_RATIOS: Dict[str, Dict[str, float]] = {
    "DW": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "DK": {"str": 0.50, "agi": 0.40, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
    "FE": {"str": 0.15, "agi": 0.75, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
    "MG": {"str": 0.45, "agi": 0.35, "vit": 0.00, "ene": 0.20, "cmd": 0.00},
    "DL": {"str": 0.30, "agi": 0.30, "vit": 0.00, "ene": 0.10, "cmd": 0.30},
    "SU": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "RF": {"str": 0.50, "agi": 0.20, "vit": 0.30, "ene": 0.00, "cmd": 0.00},
    "GL": {"str": 0.55, "agi": 0.35, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
    "RW": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "SL": {"str": 0.50, "agi": 0.40, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
    "GC": {"str": 0.10, "agi": 0.50, "vit": 0.10, "ene": 0.30, "cmd": 0.00},
    "KM": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "LM": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "IK": {"str": 0.40, "agi": 0.50, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
    "AL": {"str": 0.10, "agi": 0.30, "vit": 0.10, "ene": 0.50, "cmd": 0.00},
    "CR": {"str": 0.50, "agi": 0.40, "vit": 0.10, "ene": 0.00, "cmd": 0.00},
}

KNOWN_MAP_NAMES: Dict[int, str] = {
    0: "Lorencia",
    1: "Dungeon",
    2: "Devias",
    3: "Noria",
    4: "Lost Tower",
    6: "Arena",
    7: "Atlans",
    8: "Tarkan",
    9: "Devil Square",
    10: "Icarus",
    30: "Castle Siege",
    32: "Devil Square",
    33: "Aida",
    34: "Crywolf",
    37: "Kanturu",
    38: "Kanturu Relics",
    40: "Event Square",
    51: "Elbeland",
    53: "Chaos Castle",
    56: "Swamp of Calmness",
    57: "Raklion",
    62: "Santa Town",
    63: "Vulcanus",
    64: "Duel Arena",
    65: "Event Square [M]",
    66: "Ice Temple",
    67: "Vila",
    68: "Double Goer",
    69: "Imperial Guardian",
    79: "Loren Market",
    80: "Karutan 1",
    81: "Karutan 2",
    91: "Acheron",
    112: "Ferea",
    116: "Deep Dungeon 1",
    117: "Deep Dungeon 2",
    118: "Deep Dungeon 3",
    119: "Deep Dungeon 4",
    120: "Deep Dungeon 5",
    122: "Swamp of Darkness",
    123: "Kubera Mine 1",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    # Event Square & Santa (Map 62)
    "auto_move_ev": True,
    "ev_cmd_index": 0,  # 0=/m ev (Map 40), 1=/m evm (Map 65)
    "auto_confirm_yes": True,
    "retry_ms": 1200,
    "enable_santa_dest": True,
    "hold_santa_dest": True,
    "auto_helper_in_santa": True,
    "santa_dest_x": 205,
    "santa_dest_y": 25,
    "santa_tolerance": 2,
    "per_account_dest": {},  # {"CharName": {"x": 205, "y": 25}}
    # Auto Reset vòng lặp (Santa -> Lorencia -> Reset -> Add Point -> Lv10 -> Santa)
    "auto_reset_cycle": True,
    "reset_level_mode": "auto_table",  # "auto_table" | "fixed"
    "reset_level": 400,
    "per_account_reset_level": {},     # {"CharName": 380} — ưu tiên cao nhất (MEGAVIP / cấp RS riêng)
    "return_santa_level": 10,
    "lorencia_x": 70,
    "lorencia_y": 147,
    "lorencia_tolerance": 3,
    # Auto Cộng Point
    "auto_add_point": True,
    "min_add_points": 5,
    "stat_mode": "auto_class",  # "auto_class" | "custom"
    "stat_ratio": {"str": 40, "agi": 40, "vit": 10, "ene": 10, "cmd": 0},
    # Auto Party với nhau khi ở trong map
    "auto_pt_enabled": True,
    "auto_pt_scope": "santa_only",  # "santa_only" | "santa_and_lor" | "any_map"
    "auto_pt_leader": "",           # "" = Tự động chia nhóm 5, hoặc tên nhân vật ưu tiên làm chủ PT (cho acc Tự do)
    "auto_pt_only_own": True,       # Chỉ tự động chấp nhận lời mời từ các acc trong cùng nhóm / danh sách quản lý
    "auto_pt_max_dist": 16,         # Khoảng cách tối đa (ô) trong map để gửi mời PT
    # Nhiều nhóm Party độc lập, mỗi Party 1 tọa độ đích Map Santa (62) & (tùy chọn) bãi Lorencia riêng
    "party_groups": [],             # [{"id","name","leader","santa_x","santa_y","use_custom_lor","lor_x","lor_y","members","color"}]
    # Eco Mode: Tiết kiệm RAM & Giới hạn FPS khi treo nhiều acc
    "eco_fps_enabled": True,
    "eco_fps_limit": 15,
    "eco_ram_trim_enabled": False,
    "eco_ram_trim_sec": 60,
}

try:
    from ui_qt.theme import DARK_OPS_QSS, build_dark_palette
except Exception:
    DARK_OPS_QSS = """
    QMainWindow, QDialog { background-color: #070b14; color: #f1f5f9; font-family: "Segoe UI", sans-serif; font-size: 12px; }
    QWidget { color: #f1f5f9; font-family: "Segoe UI", sans-serif; }
    QFrame#HeaderBar { background-color: #0b1220; border-bottom: 1px solid #1a2438; }
    QFrame#FooterBar { background-color: #080e18; border-top: 1px solid #1a2438; }
    QFrame[surface="card"] { background-color: #0a101d; border: 1px solid #1e293b; border-radius: 7px; }
    QFrame[surface="toolbar"] { background-color: #0f172a; border: 1px solid #1e293b; border-radius: 7px; }
    QPushButton { background-color: #131c30; color: #e2e8f0; border: 1px solid #243149; border-radius: 5px; padding: 5px 10px; font-weight: 600; }
    """
    build_dark_palette = None

EXTRA_QSS = """
QTableWidget {
    background-color: #0a101d;
    alternate-background-color: #0d1526;
    gridline-color: #172136;
    border: 1px solid #1e293b;
    border-radius: 6px;
    selection-background-color: #132746;
    selection-color: #38bdf8;
    font-size: 11px;
}
QTableWidget::item {
    padding: 4px 6px;
}
QHeaderView::section {
    background-color: #0f172a;
    color: #94a3b8;
    border: none;
    border-bottom: 1px solid #1e293b;
    border-right: 1px solid #162035;
    padding: 6px 8px;
    font-weight: 700;
    font-size: 11px;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #0b1220;
    color: #f1f5f9;
    border: 1px solid #243149;
    border-radius: 5px;
    padding: 3px 6px;
    font-size: 11px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #38bdf8;
}
QPlainTextEdit {
    background-color: #070d19;
    color: #cbd5e1;
    border: 1px solid #1e293b;
    border-radius: 6px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 11px;
    padding: 6px;
}
QCheckBox {
    color: #cbd5e1;
    font-size: 11px;
    spacing: 6px;
}
QSplitter::handle {
    background-color: #162035;
}
QFrame[surface="stripAmber"] {
    background-color: #13111c;
    border: 1px solid #3b2f4d;
    border-radius: 7px;
}
QFrame[surface="stripCyan"] {
    background-color: #0b1626;
    border: 1px solid #1e3a5f;
    border-radius: 7px;
}
QFrame[surface="stripEco"] {
    background-color: #091a17;
    border: 1px solid #164e3f;
    border-radius: 7px;
}
QFrame[surface="settingCard"] {
    background-color: #0b1222;
    border: 1px solid #1e2d45;
    border-radius: 8px;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QPushButton[compact="true"] {
    padding: 2px 7px;
    font-size: 11px;
    border-radius: 4px;
}
QTableWidget QSpinBox, QTableWidget QComboBox {
    padding: 1px 4px;
    min-height: 22px;
    font-size: 11px;
}
"""


def compute_stat_allocation(
    points: int,
    class_id: int,
    stat_mode: str = "auto_class",
    custom_ratio: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, int]]:
    """Chia điểm chỉ số (STR/AGI/VIT/ENE/CMD) theo Class hoặc tỷ lệ tùy chỉnh, bù phần dư vào chỉ số cao nhất."""
    pts = max(0, int(points))
    cls_code = CLASS_ID_TO_CODE.get(int(class_id), "DK")
    if stat_mode == "custom" and isinstance(custom_ratio, dict):
        raw_weights = {
            k: max(0.0, float(custom_ratio.get(k, 0.0)))
            for k in ("str", "agi", "vit", "ene", "cmd")
        }
        label = f"Tùy chỉnh ({cls_code})"
    else:
        raw_weights = dict(DEFAULT_CLASS_RATIOS.get(cls_code, DEFAULT_CLASS_RATIOS["DK"]))
        label = cls_code

    total_w = sum(raw_weights.values())
    if total_w <= 0.0 or pts <= 0:
        return label, {"str": 0, "agi": 0, "vit": 0, "ene": 0, "cmd": 0}

    alloc: Dict[str, int] = {}
    for k, w in raw_weights.items():
        alloc[k] = int(pts * (w / total_w))

    rem = pts - sum(alloc.values())
    if rem > 0:
        top_stat = max(raw_weights.items(), key=lambda kv: kv[1])[0]
        alloc[top_stat] += rem
    return label, alloc


def build_stat_chat_commands(alloc: Dict[str, int]) -> List[str]:
    """Tạo danh sách lệnh chat cộng point chuẩn MEGAMU (/f, /a, /v, /e, /c)."""
    mapping = (("str", "/f"), ("agi", "/a"), ("vit", "/v"), ("ene", "/e"), ("cmd", "/c"))
    cmds: List[str] = []
    for key, prefix in mapping:
        val = int(alloc.get(key, 0))
        if val > 0:
            cmds.append(f"{prefix} {val}")
    return cmds


def decide_cycle_phase(
    *,
    auto_reset_cycle: bool,
    level: int,
    eff_reset_level: int,
    return_santa_level: int,
) -> str:
    """Xác định pha hiện tại của vòng lặp Auto Santa / Auto Reset."""
    if not auto_reset_cycle:
        return "santa"
    if level >= max(1, eff_reset_level):
        return "need_reset"
    if level < max(1, return_santa_level):
        return "lorencia_leveling"
    return "santa"


def should_apply_eco_fps(
    *,
    eco_fps_enabled: bool,
    transitioning: bool,
    settled_farming: bool,
) -> bool:
    """Chỉ hạ Eco FPS khi đã vào map xong & ổn định tại bãi farm; nâng lại FPS gốc khi load map / vào Santa / chạy ra bãi."""
    return bool(eco_fps_enabled and (not transitioning) and settled_farming)


def should_auto_add_points(
    *,
    phase: str,
    map_id: int,
    auto_add_point: bool,
    points: int,
    min_add_points: int,
    transitioning: bool,
) -> bool:
    """Chỉ cộng point khi không ở pha chuyển map/reset và không đứng trong Event Square (tránh nghẽn hàng đợi chat)."""
    if not auto_add_point or transitioning:
        return False
    if phase == "need_reset" or map_id in EVENT_SQUARE_MAPS:
        return False
    return int(points) >= max(1, int(min_add_points))


def pick_move_target_with_stall_offset(
    dest_x: int,
    dest_y: int,
    stall_count: int,
    tolerance: int = 2,
) -> Tuple[int, int]:
    """Chọn tọa độ đích; nếu bị kẹt ô do người/quái đứng đè thì xoay nhẹ ±1 ô trong sai số cho phép."""
    bx = _clamp_coord(dest_x, 205)
    by = _clamp_coord(dest_y, 25)
    if stall_count <= 0 or tolerance <= 0:
        return bx, by
    offsets = (
        (0, 0),
        (1, 0),
        (-1, 0),
        (0, 1),
        (0, -1),
        (1, 1),
        (-1, 1),
        (1, -1),
        (-1, -1),
    )
    dx, dy = offsets[int(stall_count) % len(offsets)]
    return _clamp_coord(bx + dx, bx), _clamp_coord(by + dy, by)


def resolve_effective_reset_level(
    *,
    custom_reset_level: Optional[int],
    reset_level_mode: str,
    tbl_req_lv: int,
    fixed_reset_lv: int,
) -> Tuple[int, bool]:
    """Xác định mốc Level Reset thực tế (ưu tiên: mốc riêng từng acc > bảng game > mốc cố định chung).
    Trả về (effective_level, is_custom)."""
    if custom_reset_level is not None and int(custom_reset_level) > 0:
        return max(1, int(custom_reset_level)), True
    if reset_level_mode == "auto_table" and int(tbl_req_lv or 0) > 0:
        return max(1, int(tbl_req_lv)), False
    return max(1, int(fixed_reset_lv or 400)), False


def is_map_eligible_for_auto_pt(map_id: int, scope: str = "santa_only") -> bool:
    """Kiểm tra Map hiện tại có thuộc phạm vi Auto PT không (luôn loại trừ Event Square 40/65)."""
    if map_id < 0 or map_id in EVENT_SQUARE_MAPS:
        return False
    if scope == "santa_and_lor":
        return map_id in (SANTA_TOWN_MAP, LORENCIA_MAP)
    if scope == "any_map":
        return True
    return map_id == SANTA_TOWN_MAP


PARTY_GROUP_COLORS: List[str] = [
    "#38bdf8",  # Cyan
    "#4ade80",  # Emerald
    "#fbbf24",  # Amber
    "#c084fc",  # Purple
    "#f472b6",  # Pink
    "#fb923c",  # Orange
    "#2dd4bf",  # Teal
    "#818cf8",  # Indigo
]


def _clamp_coord(val: Any, default: int) -> int:
    try:
        return max(0, min(255, int(val)))
    except Exception:
        return max(0, min(255, int(default)))


def normalize_party_groups(
    raw_groups: Any,
    *,
    default_santa_x: int = 205,
    default_santa_y: int = 25,
    default_lor_x: int = 70,
    default_lor_y: int = 147,
) -> List[Dict[str, Any]]:
    """Chuẩn hóa danh sách nhóm Party: đảm bảo ID/màu/tọa độ hợp lệ và mỗi nhân vật chỉ thuộc tối đa 1 nhóm."""
    if not isinstance(raw_groups, list):
        return []
    out: List[Dict[str, Any]] = []
    seen_ids: set = set()
    seen_chars_low: set = set()

    for idx, raw in enumerate(raw_groups):
        if not isinstance(raw, dict):
            continue
        base_id = str(raw.get("id", "") or "").strip() or f"pt_{idx + 1}"
        gid = base_id
        suffix = 2
        while gid in seen_ids:
            gid = f"{base_id}_{suffix}"
            suffix += 1
        seen_ids.add(gid)

        name = str(raw.get("name", "") or "").strip() or f"Party {len(out) + 1}"
        color = str(raw.get("color", "") or "").strip()
        if not color.startswith("#") or len(color) not in (4, 7):
            color = PARTY_GROUP_COLORS[len(out) % len(PARTY_GROUP_COLORS)]

        sx = _clamp_coord(raw.get("santa_x", default_santa_x), default_santa_x)
        sy = _clamp_coord(raw.get("santa_y", default_santa_y), default_santa_y)
        use_custom_lor = bool(raw.get("use_custom_lor", False))
        lx = _clamp_coord(raw.get("lor_x", default_lor_x), default_lor_x)
        ly = _clamp_coord(raw.get("lor_y", default_lor_y), default_lor_y)
        ev_mode = str(raw.get("ev_mode", "default") or "default").strip().lower()
        if ev_mode not in VALID_PARTY_EV_MODES:
            ev_mode = "default"

        members: List[str] = []
        raw_members = raw.get("members") or []
        if isinstance(raw_members, list):
            for m in raw_members:
                nm = str(m or "").strip()
                low = nm.lower()
                if not nm or low in seen_chars_low:
                    continue
                seen_chars_low.add(low)
                members.append(nm)

        leader = str(raw.get("leader", "") or "").strip()
        if leader and leader.lower() not in {m.lower() for m in members}:
            leader = ""

        out.append({
            "id": gid,
            "name": name,
            "leader": leader,
            "ev_mode": ev_mode,
            "santa_x": sx,
            "santa_y": sy,
            "use_custom_lor": use_custom_lor,
            "lor_x": lx,
            "lor_y": ly,
            "members": members,
            "color": color,
        })
    return out


def find_party_group_for_char(
    party_groups: Optional[List[Dict[str, Any]]],
    char_name: str,
) -> Optional[Dict[str, Any]]:
    """Tìm nhóm Party chứa nhân vật (so khớp không phân biệt hoa/thường)."""
    target = str(char_name or "").strip().lower()
    if not target or not party_groups:
        return None
    for grp in party_groups:
        for m in (grp.get("members") or []):
            if str(m or "").strip().lower() == target:
                return grp
    return None


def resolve_char_santa_dest(
    char_name: str,
    cfg: Dict[str, Any],
) -> Tuple[int, int, str, Optional[Dict[str, Any]]]:
    """
    Xác định tọa độ đích Map Santa (62) cho nhân vật theo thứ tự ưu tiên:
    1) Tọa độ riêng của từng acc (`per_account_dest`) -> source = "custom"
    2) Tọa độ của nhóm Party mà acc đang thuộc về (`party_groups`) -> source = "party"
    3) Tọa độ chung mặc định (`santa_dest_x`, `santa_dest_y`) -> source = "default"
    Trả về (x, y, source, group_or_none).
    """
    def_x = _clamp_coord(cfg.get("santa_dest_x", 205), 205)
    def_y = _clamp_coord(cfg.get("santa_dest_y", 25), 25)
    cname = str(char_name or "").strip()
    grp = find_party_group_for_char(cfg.get("party_groups"), cname) if cname else None

    per = cfg.get("per_account_dest") or {}
    if cname and isinstance(per, dict):
        entry = per.get(cname)
        if not isinstance(entry, dict):
            clow = cname.lower()
            for k, v in per.items():
                if str(k).strip().lower() == clow and isinstance(v, dict):
                    entry = v
                    break
        if isinstance(entry, dict):
            return (
                _clamp_coord(entry.get("x", def_x), def_x),
                _clamp_coord(entry.get("y", def_y), def_y),
                "custom",
                grp,
            )

    if grp is not None:
        return (
            _clamp_coord(grp.get("santa_x", def_x), def_x),
            _clamp_coord(grp.get("santa_y", def_y), def_y),
            "party",
            grp,
        )

    return def_x, def_y, "default", None


def resolve_char_lorencia_dest(
    char_name: str,
    cfg: Dict[str, Any],
) -> Tuple[int, int, str, Optional[Dict[str, Any]]]:
    """
    Xác định bãi cày Lorencia (Map 0) cho nhân vật:
    1) Nếu thuộc nhóm Party có bật `use_custom_lor` -> dùng tọa độ Lorencia của Party ("party")
    2) Ngược lại -> dùng bãi Lorencia chung ("default")
    """
    def_x = _clamp_coord(cfg.get("lorencia_x", 70), 70)
    def_y = _clamp_coord(cfg.get("lorencia_y", 147), 147)
    cname = str(char_name or "").strip()
    grp = find_party_group_for_char(cfg.get("party_groups"), cname) if cname else None
    if grp is not None and bool(grp.get("use_custom_lor", False)):
        return (
            _clamp_coord(grp.get("lor_x", def_x), def_x),
            _clamp_coord(grp.get("lor_y", def_y), def_y),
            "party",
            grp,
        )
    return def_x, def_y, "default", grp


def resolve_char_event_map(
    char_name: str,
    cfg: Dict[str, Any],
) -> Tuple[str, int, str, Optional[Dict[str, Any]]]:
    """
    Xác định lệnh & Map Event Square mục tiêu cho nhân vật:
    1) Nếu thuộc nhóm Party có chọn riêng `ev_mode` ("ev" -> /m ev Map 40, "evm" -> /m evm Map 65) -> source = "party"
    2) Ngược lại -> dùng cài đặt chung `ev_cmd_index` (0=/m ev Map 40, 1=/m evm Map 65) -> source = "default"
    Trả về (ev_cmd, target_map_id, source, group_or_none).
    """
    cname = str(char_name or "").strip()
    grp = find_party_group_for_char(cfg.get("party_groups"), cname) if cname else None
    if grp is not None:
        mode = str(grp.get("ev_mode", "default") or "default").strip().lower()
        if mode == "ev":
            return "/m ev", EVENT_SQUARE_NORMAL_MAP, "party", grp
        if mode == "evm":
            return "/m evm", EVENT_SQUARE_MASTER_MAP, "party", grp

    if int(cfg.get("ev_cmd_index", 0) or 0) == 0:
        return "/m ev", EVENT_SQUARE_NORMAL_MAP, "default", grp
    return "/m evm", EVENT_SQUARE_MASTER_MAP, "default", grp


def resolve_allowed_party_names(
    char_name: str,
    managed_names: List[str],
    party_groups: Optional[List[Dict[str, Any]]],
) -> List[str]:
    """
    Xác định danh sách tên nhân vật được phép tự động chấp nhận lời mời Party:
    - Nếu nhân vật thuộc 1 nhóm Party cố định -> CHỈ chấp nhận lời mời từ thành viên cùng nhóm đó.
    - Nếu nhân vật ở chế độ Tự do -> CHỈ chấp nhận từ các acc Tự do khác (không thuộc nhóm Party cố định nào).
    """
    groups = party_groups or []
    if not groups:
        return list(managed_names)

    grp = find_party_group_for_char(groups, char_name)
    if grp is not None:
        return [str(m).strip() for m in (grp.get("members") or []) if str(m).strip()]

    assigned_low = {
        str(m).strip().lower()
        for g in groups
        for m in (g.get("members") or [])
        if str(m).strip()
    }
    return [
        str(n).strip()
        for n in managed_names
        if str(n).strip() and str(n).strip().lower() not in assigned_low
    ]


def auto_split_accounts_into_parties(
    char_names: List[str],
    existing_groups: Optional[List[Dict[str, Any]]] = None,
    *,
    default_santa_x: int = 205,
    default_santa_y: int = 25,
    default_lor_x: int = 70,
    default_lor_y: int = 147,
    max_size: int = 5,
) -> List[Dict[str, Any]]:
    """Tự động chia danh sách nhân vật thành nhiều nhóm Party (mỗi nhóm tối đa 5 acc), giữ nguyên tọa độ nhóm cũ nếu có."""
    clean_names: List[str] = []
    seen_low: set = set()
    for nm in char_names:
        s = str(nm or "").strip()
        low = s.lower()
        if s and low not in seen_low:
            seen_low.add(low)
            clean_names.append(s)

    if not clean_names:
        return normalize_party_groups(
            existing_groups or [],
            default_santa_x=default_santa_x,
            default_santa_y=default_santa_y,
            default_lor_x=default_lor_x,
            default_lor_y=default_lor_y,
        )

    old_list = list(existing_groups or [])
    chunk_sz = max(1, min(5, int(max_size or 5)))
    new_groups: List[Dict[str, Any]] = []

    for idx in range(0, len(clean_names), chunk_sz):
        g_idx = idx // chunk_sz
        chunk = clean_names[idx: idx + chunk_sz]
        old = old_list[g_idx] if g_idx < len(old_list) and isinstance(old_list[g_idx], dict) else {}
        old_lead = str(old.get("leader", "") or "").strip()
        lead = old_lead if old_lead.lower() in {m.lower() for m in chunk} else ""
        new_groups.append({
            "id": str(old.get("id", "") or f"pt_{g_idx + 1}"),
            "name": str(old.get("name", "") or f"Party {g_idx + 1}"),
            "leader": lead,
            "ev_mode": str(old.get("ev_mode", "default") or "default"),
            "santa_x": _clamp_coord(old.get("santa_x", default_santa_x), default_santa_x),
            "santa_y": _clamp_coord(old.get("santa_y", default_santa_y), default_santa_y),
            "use_custom_lor": bool(old.get("use_custom_lor", False)),
            "lor_x": _clamp_coord(old.get("lor_x", default_lor_x), default_lor_x),
            "lor_y": _clamp_coord(old.get("lor_y", default_lor_y), default_lor_y),
            "members": chunk,
            "color": str(old.get("color", "") or PARTY_GROUP_COLORS[g_idx % len(PARTY_GROUP_COLORS)]),
        })

    return normalize_party_groups(
        new_groups,
        default_santa_x=default_santa_x,
        default_santa_y=default_santa_y,
        default_lor_x=default_lor_x,
        default_lor_y=default_lor_y,
    )


def plan_party_invites(
    accounts: List[Dict[str, Any]],
    *,
    scope: str = "santa_only",
    preferred_leader: str = "",
    max_dist: float = 16.0,
    busy_leader_pids: Optional[set] = None,
    busy_target_pids: Optional[set] = None,
    party_groups: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Lập kế hoạch gửi lời mời PT giữa các tài khoản đang cùng ở trong map hợp lệ.
    - Hỗ trợ nhiều nhóm Party cố định (`party_groups`): mỗi nhóm chỉ ghép PT nội bộ với nhau,
      tuyệt đối không mời chéo sang nhóm khác kể cả khi đứng gần nhau (ví dụ ở cửa Map 62 / Lorencia),
      và nhiều nhóm có thể phát lời mời song song trong cùng 1 chu kỳ.
    - Các tài khoản không thuộc nhóm nào ("Tự do") được ghép riêng với nhau theo logic tự động / `preferred_leader`.
    """
    busy_leaders = set(busy_leader_pids or ())
    busy_targets = set(busy_target_pids or ())

    def _within_dist(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        if max_dist <= 0:
            return True
        ax, ay = int(a.get("x", -1)), int(a.get("y", -1))
        bx, by = int(b.get("x", -1)), int(b.get("y", -1))
        if ax < 0 or ay < 0 or bx < 0 or by < 0:
            return False
        return math.hypot(ax - bx, ay - by) <= max_dist

    def _pt_state(acc: Dict[str, Any]) -> Tuple[bool, bool, int, set]:
        pt = acc.get("party") or {}
        in_pt = bool(pt.get("inParty", False))
        is_lead = bool(pt.get("isLeader", False))
        members = [str(m).strip().lower() for m in (pt.get("members") or []) if str(m).strip()]
        cnt = int(pt.get("memberCount", 0) or 0)
        if in_pt and cnt <= 0:
            cnt = max(1, len(members))
        return in_pt, is_lead, cnt, set(members)

    def _plan_single_pool(
        pool_accounts: List[Dict[str, Any]],
        pool_preferred_leader: str,
        group_id: str = "",
        group_name: str = "",
    ) -> List[Dict[str, Any]]:
        pref_low = str(pool_preferred_leader or "").strip().lower()
        by_map: Dict[int, List[Dict[str, Any]]] = {}
        for acc in pool_accounts:
            if not acc or acc.get("ok") is False:
                continue
            pid = int(acc.get("pid", 0) or 0)
            pname = str(acc.get("player", "") or "").strip()
            mid = int(acc.get("mapId", -1))
            if pid <= 0 or not pname or not is_map_eligible_for_auto_pt(mid, scope):
                continue
            by_map.setdefault(mid, []).append(acc)

        pool_invites: List[Dict[str, Any]] = []

        def _make_invite(l_pid: int, l_name: str, t_pid: int, t_name: str, mid: int) -> Dict[str, Any]:
            item = {
                "leader_pid": l_pid,
                "leader_name": l_name,
                "target_pid": t_pid,
                "target_name": t_name,
                "map_id": mid,
            }
            if group_id:
                item["group_id"] = group_id
                item["group_name"] = group_name
            return item

        for mid, group in sorted(by_map.items()):
            if len(group) < 2:
                continue
            group_sorted = sorted(group, key=lambda a: int(a.get("pid", 0)))

            existing_leaders: List[Tuple[int, Dict[str, Any], set]] = []
            solos: List[Dict[str, Any]] = []
            for acc in group_sorted:
                in_pt, is_lead, cnt, mset = _pt_state(acc)
                if not in_pt:
                    solos.append(acc)
                elif is_lead and cnt < 5:
                    existing_leaders.append((cnt, acc, mset))

            if not solos:
                continue

            # Trường hợp chỉ định Chủ PT cụ thể cho nhóm / pool
            if pref_low:
                pref_acc = next(
                    (a for a in group_sorted if str(a.get("player", "")).strip().lower() == pref_low),
                    None,
                )
                if pref_acc is None:
                    continue
                p_pid = int(pref_acc["pid"])
                p_name = str(pref_acc["player"]).strip()
                in_pt, is_lead, cnt, mset = _pt_state(pref_acc)
                can_lead = (not in_pt) or (is_lead and cnt < 5)
                if not can_lead or p_pid in busy_leaders:
                    continue
                for tgt in solos:
                    t_pid = int(tgt["pid"])
                    t_name = str(tgt["player"]).strip()
                    if t_pid == p_pid or t_pid in busy_targets:
                        continue
                    if t_name.lower() in mset:
                        continue
                    if _within_dist(pref_acc, tgt):
                        pool_invites.append(_make_invite(p_pid, p_name, t_pid, t_name, mid))
                        break
                continue

            # Chế độ Tự động:
            # 1) Ưu tiên lấp đầy các chủ PT đã có (< 5 thành viên) trong cùng map (đông nhất trước)
            claimed_targets: set = set()
            existing_leaders.sort(key=lambda item: (-item[0], int(item[1]["pid"])))

            for cnt, lead_acc, mset in existing_leaders:
                l_pid = int(lead_acc["pid"])
                l_name = str(lead_acc["player"]).strip()
                if l_pid in busy_leaders:
                    continue
                for tgt in solos:
                    t_pid = int(tgt["pid"])
                    t_name = str(tgt["player"]).strip()
                    if t_pid == l_pid or t_pid in claimed_targets or t_pid in busy_targets:
                        continue
                    if t_name.lower() in mset:
                        continue
                    if _within_dist(lead_acc, tgt):
                        pool_invites.append(_make_invite(l_pid, l_name, t_pid, t_name, mid))
                        claimed_targets.add(t_pid)
                        break

            # Chỉ giữ lại các acc solo không nằm trong tầm mời của bất kỳ chủ PT đang mở slot nào
            unmatched_solos = [
                s for s in solos
                if int(s["pid"]) not in claimed_targets
                and not any(_within_dist(lead_acc, s) for _, lead_acc, _ in existing_leaders)
            ]

            # 2) Với các acc solo không gần chủ PT nào đang mở → bầu 1 acc solo làm chủ PT và mời 1 acc solo gần đó
            if len(unmatched_solos) >= 2:
                for idx, lead_acc in enumerate(unmatched_solos):
                    l_pid = int(lead_acc["pid"])
                    l_name = str(lead_acc["player"]).strip()
                    if l_pid in busy_leaders:
                        continue
                    for tgt in unmatched_solos[idx + 1:]:
                        t_pid = int(tgt["pid"])
                        t_name = str(tgt["player"]).strip()
                        if t_pid in claimed_targets or t_pid in busy_targets:
                            continue
                        if _within_dist(lead_acc, tgt):
                            pool_invites.append(_make_invite(l_pid, l_name, t_pid, t_name, mid))
                            claimed_targets.add(t_pid)
                            break
                    if pool_invites and pool_invites[-1]["map_id"] == mid:
                        break

        return pool_invites

    norm_groups = normalize_party_groups(party_groups) if party_groups else []
    if not norm_groups:
        return _plan_single_pool(accounts, preferred_leader)

    # Phân tách tài khoản theo từng nhóm Party cố định + nhóm Tự do (cô lập hoàn toàn giữa các nhóm)
    char_to_gid: Dict[str, str] = {}
    for g in norm_groups:
        gid = g["id"]
        for m in g.get("members") or []:
            char_to_gid[str(m).strip().lower()] = gid

    buckets: Dict[str, List[Dict[str, Any]]] = {g["id"]: [] for g in norm_groups}
    unassigned: List[Dict[str, Any]] = []
    for acc in accounts:
        if not acc or acc.get("ok") is False:
            continue
        pname = str(acc.get("player", "") or "").strip().lower()
        gid = char_to_gid.get(pname)
        if gid:
            buckets[gid].append(acc)
        else:
            unassigned.append(acc)

    invites: List[Dict[str, Any]] = []
    for g in norm_groups:
        gid = g["id"]
        pool = buckets.get(gid) or []
        if len(pool) >= 2:
            invites.extend(
                _plan_single_pool(
                    pool,
                    str(g.get("leader", "") or ""),
                    group_id=gid,
                    group_name=str(g.get("name", gid)),
                )
            )

    if len(unassigned) >= 2:
        invites.extend(_plan_single_pool(unassigned, preferred_leader))

    return invites


def trim_process_working_set(pid: int) -> Tuple[bool, float, float]:
    """Giải phóng các trang RAM lạnh của tiến trình bằng Win32 EmptyWorkingSet.
    Trả về (ok, before_mb, after_mb)."""
    before_mb = 0.0
    after_mb = 0.0
    try:
        proc = psutil.Process(int(pid))
        before_mb = proc.memory_info().rss / (1024.0 * 1024.0)
    except Exception:
        return False, 0.0, 0.0

    if sys.platform != "win32":
        return False, before_mb, before_mb

    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_SET_QUOTA = 0x0100
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, int(pid))
    if not handle:
        return False, before_mb, before_mb

    ok = False
    try:
        try:
            ok = bool(k32.K32EmptyWorkingSet(handle))
        except Exception:
            try:
                ok = bool(ctypes.windll.psapi.EmptyWorkingSet(handle))
            except Exception:
                ok = False
    finally:
        try:
            k32.CloseHandle(handle)
        except Exception:
            pass

    try:
        after_mb = proc.memory_info().rss / (1024.0 * 1024.0)
    except Exception:
        after_mb = before_mb
    return ok, before_mb, after_mb


def read_process_ram_mb(pid: int) -> float:
    """Đọc Working Set (MB) hiện tại của 1 PID."""
    try:
        return psutil.Process(int(pid)).memory_info().rss / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def load_offsets() -> Dict[str, Any]:
    for cand in (OFFSETS_PATH, BUNDLED_OFFSETS_PATH):
        if cand.exists():
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return {
        "game_type_info": "0x560B060",
        "game_update": "0x11387E0",
        "game_world": "0x200",
        "world_scene_index": "0x20",
        "viewport": "0x110",
        "data_get_instance": "0xD1C180",
        "player_name": "0x28",
        "player_level": "0x30",
        "player_class": "0x34",
        "player_coord": "0x68",
        "player_inventory": "0x1B0",
        "inventory_items": "0x28",
        "player_helper": "0x1E0",
        "helper_state": "0x20",
        "player_point": "0x238",
        "player_reset_count": "0x2B4",
        "player_last_coord": "0x508",
        "auto_move_working": "0x4C0",
        "auto_move_type": "0x4C4",
        "auto_move_helper": "0x4C8",
        "auto_move_dest": "0x4D0",
        "move_to": "0xC85840",
        "start_auto_move": "0xC8C700",
        "stop_auto_move": "0xC857F0",
        "helper_start": "0x4705D0",
        "helper_stop": "0x469570",
        "helper_send_bf51": "0x471FB0",
        "chat_send": "0x13D5880",
        "static_chat_send": "0xFF2330",
        "ui_chat_frame": "0x50",
        "npc_talk": "0x114C120",
        "npc_send_talk": "0x1151650",
        "npc_close_talk": "0x114AE80",
        "window_hide": "0x283A790",
        "mdialog_confirm_yes": "0x1C7E560",
        "button_press": "0x4762C00",
        "unity_event_invoke": "0x469C8B0",
        "party_invite_by_key": "0x14CBAC0",
        "set_target_framerate": "0x46418F0",
        "get_target_framerate": "0x46418A0",
        "set_vsync_count": "0x46569C0",
        "get_vsync_count": "0x4656970",
        "get_gs_connection": "0x1144B40",
        "gs_send": "0x12BDEA0",
    }


def load_santa_config() -> Dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if SANTA_CFG_PATH.exists():
        try:
            with open(SANTA_CFG_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                cfg.update(raw)
                if not isinstance(cfg.get("per_account_dest"), dict):
                    cfg["per_account_dest"] = {}
                if not isinstance(cfg.get("per_account_reset_level"), dict):
                    cfg["per_account_reset_level"] = {}
                if not isinstance(cfg.get("stat_ratio"), dict):
                    cfg["stat_ratio"] = dict(DEFAULT_CONFIG["stat_ratio"])
                cfg["party_groups"] = normalize_party_groups(
                    cfg.get("party_groups"),
                    default_santa_x=int(cfg.get("santa_dest_x", 205)),
                    default_santa_y=int(cfg.get("santa_dest_y", 25)),
                    default_lor_x=int(cfg.get("lorencia_x", 70)),
                    default_lor_y=int(cfg.get("lorencia_y", 147)),
                )
        except Exception:
            pass
    return cfg


def save_santa_config(cfg: Dict[str, Any]) -> None:
    try:
        SANTA_CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(SANTA_CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def build_snowman_frida_js(offsets: Dict[str, Any]) -> str:
    """Script Frida chuyên dụng: Snowman (467) + Auto Reset + MuHelper + Fix tọa độ trên Unity MainThread."""
    return (
        r"""
var OFFS = __OFFS__;
var EXTRA = __EXTRA__;
var SNOWMAN_CLS = 467;
var STAR_ITEM_ID = 7179;
var STAR_ITEM_LEVEL = 1;
var ga = Process.getModuleByName("GameAssembly.dll");
var base = ga.base;

function off(key, fallback) {
    var v = OFFS[key];
    if (v === undefined || v === null) return parseInt(fallback || "0", 16);
    if (typeof v === "number") return v;
    return parseInt(v, 16);
}

var il2cpp_string_new = new NativeFunction(ga.findExportByName("il2cpp_string_new"), "pointer", ["pointer"]);
var il2cpp_object_new = null;
try {
    var onExp = ga.findExportByName("il2cpp_object_new");
    if (onExp) il2cpp_object_new = new NativeFunction(onExp, "pointer", ["pointer"]);
} catch (e) {}
var il2cpp_gc_collect = null;
try {
    var gcExp = ga.findExportByName("il2cpp_gc_collect");
    if (gcExp) il2cpp_gc_collect = new NativeFunction(gcExp, "void", ["int"]);
} catch (eGC0) {}

var nativeSetTargetFps = null;
var nativeGetTargetFps = null;
var nativeSetVSyncCount = null;
var nativeGetVSyncCount = null;
try {
    var stfOff = off("set_target_framerate", "0x46418F0");
    if (stfOff > 0) nativeSetTargetFps = new NativeFunction(base.add(stfOff), "void", ["int"]);
} catch (eSTF) {}
try {
    var gtfOff = off("get_target_framerate", "0x46418A0");
    if (gtfOff > 0) nativeGetTargetFps = new NativeFunction(base.add(gtfOff), "int", []);
} catch (eGTF) {}
try {
    var svcOff = off("set_vsync_count", "0x46569C0");
    if (svcOff > 0) nativeSetVSyncCount = new NativeFunction(base.add(svcOff), "void", ["int"]);
} catch (eSVC) {}
try {
    var gvcOff = off("get_vsync_count", "0x4656970");
    if (gvcOff > 0) nativeGetVSyncCount = new NativeFunction(base.add(gvcOff), "int", []);
} catch (eGVC) {}

var moveToNative = new NativeFunction(base.add(off("move_to", "0xC85840")), "bool", ["pointer", "pointer", "float", "pointer", "bool", "bool", "pointer"]);
var nativeStartAutoMove = null;
try {
    var samOff = off("start_auto_move", "0xC8C700");
    if (samOff > 0) nativeStartAutoMove = new NativeFunction(base.add(samOff), "void", ["pointer", "pointer", "int", "bool", "pointer"]);
} catch (eSAM0) {}
var nativeStopAutoMove = new NativeFunction(base.add(off("stop_auto_move", "0xC857F0")), "void", ["pointer", "bool", "pointer"]);
var nativeStartHelper = new NativeFunction(base.add(off("helper_start", "0x4705D0")), "void", ["pointer", "pointer"]);
var nativeStopHelper = new NativeFunction(base.add(off("helper_stop", "0x469570")), "void", ["pointer", "pointer"]);
var nativeHelperSendBf51 = new NativeFunction(base.add(off("helper_send_bf51", "0x471FB0")), "void", ["int", "pointer"]);
var nativeNpcTalk = new NativeFunction(base.add(off("npc_talk", "0x114C120")), "void", ["pointer", "pointer", "pointer"]);
var nativeNpcSendTalk = new NativeFunction(base.add(off("npc_send_talk", "0x1151650")), "void", ["pointer", "pointer"]);
var nativeNpcCloseTalk = null;
try {
    var nctOff = off("npc_close_talk", "0x114AE80");
    if (nctOff > 0) nativeNpcCloseTalk = new NativeFunction(base.add(nctOff), "void", ["pointer"]);
} catch (eNCT0) {}
var nativeWindowHide = null;
try {
    var whOff = off("window_hide", "0x283A790");
    if (whOff > 0) nativeWindowHide = new NativeFunction(base.add(whOff), "void", ["pointer", "pointer"]);
} catch (eWH0) {}
var nativeStaticChatSend = new NativeFunction(base.add(off("static_chat_send", "0xFF2330")), "void", ["pointer", "pointer"]);
var nativeChatFrameSend = new NativeFunction(base.add(off("chat_send", "0x13D5880")), "void", ["pointer", "pointer", "bool", "pointer"]);
var nativeMDialogConfirmYes = new NativeFunction(base.add(off("mdialog_confirm_yes", "0x1C7E560")), "void", ["pointer", "pointer"]);
var nativeButtonPress = null;
var nativeUnityEventInvoke = null;
var nativePartyInviteByKey = null;
try {
    var bpOff = off("button_press", "0x4762C00");
    if (bpOff > 0) nativeButtonPress = new NativeFunction(base.add(bpOff), "void", ["pointer", "pointer"]);
} catch (eBP0) {}
try {
    var ueiOff = off("unity_event_invoke", "0x469C8B0");
    if (ueiOff > 0) nativeUnityEventInvoke = new NativeFunction(base.add(ueiOff), "void", ["pointer", "pointer"]);
} catch (eUE0) {}
try {
    var pibkOff = off("party_invite_by_key", "0x14CBAC0");
    if (pibkOff > 0) nativePartyInviteByKey = new NativeFunction(base.add(pibkOff), "void", ["int", "pointer"]);
} catch (ePI0) {}
var nativeDataGetInst = new NativeFunction(base.add(off("data_get_instance", "0xD1C180")), "pointer", ["pointer"]);
var nativeDecodeObscuredInt = new NativeFunction(base.add(parseInt(EXTRA.decode_obscured_int, 16)), "int", ["pointer", "pointer"]);
var nativeGetResetLevel = new NativeFunction(base.add(parseInt(EXTRA.get_reset_level, 16)), "int", ["pointer", "int", "pointer"]);
var nativeGetGsConnection = null;
try {
    var gscOff = off("get_gs_connection", "0x1144B40");
    if (gscOff > 0) nativeGetGsConnection = new NativeFunction(base.add(gscOff), "pointer", ["pointer"]);
} catch (eGSC0) {}

function isGsDisconnected(game) {
    try {
        if (nativeGetGsConnection) {
            var gs = nativeGetGsConnection(ptr(0));
            if (!gs || gs.isNull()) return true;
            var isTimeout = false;
            var isShutdown = false;
            try { isTimeout = gs.add(0xB4).readU8() !== 0; } catch (eT1) {}
            try { isShutdown = gs.add(0xCC).readU8() !== 0; } catch (eS1) {}
            if (isTimeout || isShutdown) return true;
        }
    } catch (eGS) {}
    return false;
}

function readSceneTransitionState(game) {
    var st = {
        isLoadingScene: false,
        isLoadingWorld: false,
        isWorldReady: true,
        mapServerMoving: false,
        sceneWorldIndex: -1,
        transitioning: false
    };
    if (!game || game.isNull()) return st;
    try {
        var sc = game.add(0x78).readPointer();
        if (sc && !sc.isNull()) {
            st.isLoadingScene = sc.add(0x38).readU8() !== 0;
            st.isLoadingWorld = sc.add(0x39).readU8() !== 0;
            st.isWorldReady = sc.add(0x3A).readU8() !== 0;
            try { st.sceneWorldIndex = sc.add(0x40).readS32(); } catch (eSW) {}
        }
    } catch (eSC) {}
    try {
        var msm = game.add(0xC0).readPointer();
        if (msm && !msm.isNull()) {
            st.mapServerMoving = msm.add(0x20).readU8() !== 0;
        }
    } catch (eMSM) {}
    // Khớp chuẩn SceneHandler.IsLoading (0xD0D7A0: IsLoadingScene || IsLoadingWorld) + MapServerMove._IsActive
    st.transitioning = st.isLoadingScene || st.isLoadingWorld || st.mapServerMoving;
    return st;
}

function getLiveRemoteWindow(game) {
    if (!game || game.isNull()) return ptr(0);
    try {
        var wh = game.add(0x88).readPointer();
        if (!wh || wh.isNull()) return ptr(0);
        var rw = wh.add(0x28).readPointer();
        if (!rw || rw.isNull()) return ptr(0);
        // Khớp WindowHandler.NODBKKMBION (0x284CF60): Unity Object sống khi m_CachedPtr (+0x10) != 0
        var cachedPtr = rw.add(0x10).readPointer();
        if (!cachedPtr || cachedPtr.isNull()) return ptr(0);
        return rw;
    } catch (eRW) {}
    return ptr(0);
}

function pruneTimeMap(mapObj, nowMs, maxAgeMs) {
    try {
        var keys = Object.keys(mapObj);
        if (keys.length < 24) return;
        for (var i = 0; i < keys.length; i++) {
            if (nowMs - (mapObj[keys[i]] || 0) > maxAgeMs) {
                delete mapObj[keys[i]];
            }
        }
    } catch (ePM) {}
}

var coordBuf = Memory.alloc(64);
var obscuredTmp = Memory.alloc(16);
var cachedCoordKlass = ptr(0);
var shuttingDown = false;

function readStr(p) {
    try {
        if (!p || p.isNull()) return "";
        var len = p.add(0x10).readS32();
        if (len <= 0 || len > 256) return "";
        return p.add(0x14).readUtf16String(len);
    } catch (e) { return ""; }
}

function readByteArray(arrPtr) {
    try {
        if (!arrPtr || arrPtr.isNull()) return [];
        var len = arrPtr.add(0x18).readU32();
        if (len <= 0 || len > 512) return [];
        var buf = arrPtr.add(0x20).readByteArray(len);
        return Array.prototype.slice.call(new Uint8Array(buf));
    } catch (e) { return []; }
}

function toHex(bytes) {
    return bytes.map(function(b) { return ("0" + (b & 0xFF).toString(16)).slice(-2).toUpperCase(); }).join(" ");
}

function decodeHeader(bytes) {
    if (!bytes || bytes.length < 3) return "";
    var b0 = bytes[0];
    var type = "RAW";
    var head = bytes[2];
    if (b0 >= 0x10 && b0 <= 0x1E) { type = "C1"; head = (bytes[2] ^ 0xCB) & 0xFF; }
    else if (b0 >= 0x30 && b0 <= 0x3E) { type = "C3"; head = (bytes[2] ^ 0xCB) & 0xFF; }
    else if (b0 === 0xC1 || b0 === 0xC3) { type = (b0 === 0xC1 ? "C1" : "C3"); }
    else if (b0 === 0xC2 || b0 === 0xC4) {
        type = (b0 === 0xC2 ? "C2" : "C4");
        head = bytes.length >= 4 ? bytes[3] : 0;
        var s2 = bytes.length >= 5 ? bytes[4] : -1;
        return type + ":" + ("0" + head.toString(16)).slice(-2).toUpperCase() + (s2 >= 0 ? ":" + ("0" + s2.toString(16)).slice(-2).toUpperCase() : "");
    }
    var sub = bytes.length >= 4 ? bytes[3] : -1;
    return type + ":" + ("0" + head.toString(16)).slice(-2).toUpperCase() + (sub >= 0 ? ":" + ("0" + sub.toString(16)).slice(-2).toUpperCase() : "");
}

function getGameInstance() {
    var ti = base.add(off("game_type_info", "0x560B060")).readPointer();
    if (!ti || ti.isNull()) return ptr(0);
    var sf = ti.add(0xB8).readPointer();
    if (!sf || sf.isNull()) return ptr(0);
    return sf.add(0x8).readPointer();
}

function readBodyInfo(body) {
    if (!body || body.isNull()) return null;
    var info = { ptr: body.toString(), key: -1, cls: -1, name: "", x: -1, y: -1 };
    try { info.key = body.add(0x20).readS32(); } catch(e) {}
    try { info.cls = body.add(off("player_class", "0x34")).readS32(); } catch(e) {}
    try { info.name = readStr(body.add(off("player_name", "0x28")).readPointer()); } catch(e) {}
    try {
        var cp = body.add(off("player_coord", "0x68")).readPointer();
        if (cp && !cp.isNull()) {
            info.x = cp.add(0x10).readS32();
            info.y = cp.add(0x14).readS32();
        }
    } catch(e) {}
    return info;
}

function findSnowmanInViewport(game, player) {
    var viewport = game.add(off("viewport", "0x110")).readPointer();
    if (!viewport || viewport.isNull()) return null;
    var dict = viewport.add(0x20).readPointer();
    if (!dict || dict.isNull()) return null;
    var entries = dict.add(0x18).readPointer();
    var count = dict.add(0x20).readS32();
    if (!entries || entries.isNull() || count <= 0 || count > 2048) return null;

    var best = null;
    for (var i = 0; i < count; i++) {
        var val = entries.add(0x20 + i * 24 + 16).readPointer();
        if (!val || val.isNull()) continue;
        var body = val;
        try {
            var pb = val.add(0x18).readPointer();
            if (pb && !pb.isNull()) body = pb;
        } catch(e) {}
        if (player && !player.isNull() && body.equals(player)) continue;
        var clsId = -1;
        try { clsId = body.add(0x34).readS32(); } catch(e) {}
        var nm = "";
        try { nm = readStr(body.add(off("player_name", "0x28")).readPointer()); } catch(e) {}
        if (clsId === SNOWMAN_CLS || nm.toLowerCase().indexOf("snowman") !== -1) {
            var bi = readBodyInfo(body);
            if (bi) {
                if (clsId === SNOWMAN_CLS) return bi;
                best = bi;
            }
        }
    }
    return best;
}

function countStarsInInventory(player) {
    if (!player || player.isNull()) return -1;
    try {
        var inv = player.add(off("player_inventory", "0x1B0")).readPointer();
        if (!inv || inv.isNull()) return -1;
        var arr = inv.add(off("inventory_items", "0x28")).readPointer();
        if (!arr || arr.isNull()) return -1;
        var arrLen = arr.add(0x18).readS32();
        if (arrLen <= 12) return 0;
        // Quét túi chính (12..75) + túi mở rộng (76..203); bỏ qua Trang bị (0..11) & Shop (204..235)
        var limit = Math.min(arrLen, 204);
        var total = 0;
        for (var s = 12; s < limit; s++) {
            var it = arr.add(0x20 + s * 8).readPointer();
            if (!it || it.isNull()) continue;
            var id60 = -1;
            var lvl = -1;
            try { id60 = it.add(0x60).readS32(); } catch (eId) { continue; }
            if (id60 !== STAR_ITEM_ID) continue;
            try { lvl = it.add(0x10).readS32(); } catch (eLv) { continue; }
            if (lvl !== STAR_ITEM_LEVEL) continue;
            var addCnt = 1;
            try {
                var te = it.add(0x58).readPointer();
                if (te && !te.isNull()) {
                    var maxStack = te.add(0x68).readS32();
                    if (maxStack > 1) {
                        var dur = it.add(0x64).readU8();
                        if (dur > 0) addCnt = dur;
                    }
                }
            } catch (eSt) {}
            total += addCnt;
        }
        return total;
    } catch (eInv) {
        return -1;
    }
}

function readPartyInfo(player) {
    var res = { inParty: false, isLeader: false, leaderName: "", memberCount: 0, members: [] };
    if (!player || player.isNull()) return res;
    try {
        var party = player.add(0x1C0).readPointer();
        if (!party || party.isNull()) return res;
        res.inParty = party.add(0x20).readU8() === 1;
        res.isLeader = party.add(0x21).readU8() === 1;
        try {
            res.leaderName = readStr(party.add(0x28).readPointer());
        } catch (eLN) {}
        try {
            var mList = party.add(0x30).readPointer();
            if (mList && !mList.isNull()) {
                var cnt = mList.add(0x18).readS32();
                var items = mList.add(0x10).readPointer();
                if (cnt > 0 && cnt <= 5 && items && !items.isNull()) {
                    res.memberCount = cnt;
                    for (var i = 0; i < cnt; i++) {
                        var mem = items.add(0x20 + i * 8).readPointer();
                        if (!mem || mem.isNull()) continue;
                        var mName = "";
                        try { mName = readStr(mem.add(0x18).readPointer()); } catch (eMN) {}
                        if (mName) res.members.push(mName);
                    }
                }
            }
        } catch (eML) {}
        if (res.inParty && res.memberCount <= 0 && res.members.length > 0) {
            res.memberCount = res.members.length;
        }
    } catch (eP) {}
    return res;
}

function findPlayerKeyInViewport(game, player, targetName) {
    if (!targetName) return -1;
    var clean = String(targetName).trim().toLowerCase();
    if (!clean) return -1;
    try {
        var viewport = game.add(off("viewport", "0x110")).readPointer();
        if (!viewport || viewport.isNull()) return -1;
        var dict = viewport.add(0x20).readPointer();
        if (!dict || dict.isNull()) return -1;
        var entries = dict.add(0x18).readPointer();
        if (!entries || entries.isNull()) return -1;
        var count = dict.add(0x20).readS32();
        var arrLen = 0;
        try { arrLen = entries.add(0x18).readS32(); } catch (eAL) {}
        var limit = arrLen > 0 ? Math.min(arrLen, 1024) : Math.min(Math.max(count, 0), 1024);
        for (var i = 0; i < limit; i++) {
            var val = entries.add(0x20 + i * 24 + 16).readPointer();
            if (!val || val.isNull()) continue;
            var body = val;
            try {
                var klass = val.readPointer();
                if (klass && !klass.isNull()) {
                    var kName = klass.add(0x10).readPointer().readCString() || "";
                    if (kName.indexOf("ViewportBody") !== -1) {
                        var pb = val.add(0x18).readPointer();
                        if (pb && !pb.isNull()) body = pb;
                    }
                }
            } catch (ePB) {}
            if (player && !player.isNull() && body.equals(player)) continue;
            var nm = "";
            try { nm = readStr(body.add(off("player_name", "0x28")).readPointer()); } catch (eN) {}
            if (nm && nm.trim().toLowerCase() === clean) {
                var bKey = -1;
                try { bKey = body.add(0x20).readS32(); } catch (eK) {}
                if (bKey >= 0) return bKey;
            }
        }
    } catch (eVP) {}
    return -1;
}

function confirmMDialogYes(dlgPtr) {
    if (!dlgPtr || dlgPtr.isNull()) return false;
    var ok = false;
    try {
        nativeMDialogConfirmYes(dlgPtr, ptr(0));
        ok = true;
    } catch (eC1) {}
    if (!ok) {
        try {
            var cb = dlgPtr.add(0x88).readPointer();
            if (cb && !cb.isNull()) {
                var inv = cb.add(0x18).readPointer();
                var tgt = cb.add(0x40).readPointer();
                var mInfo = cb.add(0x28).readPointer();
                if (inv && !inv.isNull()) {
                    var fn = new NativeFunction(inv, "void", ["pointer", "bool", "pointer"]);
                    fn(tgt, 1, mInfo);
                    ok = true;
                }
            }
        } catch (eC2) {}
    }
    if (!ok) {
        try {
            var yesBtn = dlgPtr.add(0x48).readPointer();
            if (yesBtn && !yesBtn.isNull()) {
                if (nativeButtonPress) {
                    try { nativeButtonPress(yesBtn, ptr(0)); ok = true; } catch (eBP1) {}
                }
                if (nativeUnityEventInvoke) {
                    try {
                        var onClick = yesBtn.add(0x100).readPointer();
                        if (onClick && !onClick.isNull()) {
                            nativeUnityEventInvoke(onClick, ptr(0));
                            ok = true;
                        }
                    } catch (eUE1) {}
                }
            }
        } catch (eC3) {}
    }
    return ok;
}

function readOpenDialogs(game) {
    var dialogs = [];
    try {
        var helper = game.add(0x1F8).readPointer();
        if (!helper || helper.isNull()) return dialogs;
        var dDict = helper.add(0x80).readPointer();
        if (!dDict || dDict.isNull()) return dialogs;
        var entries = dDict.add(0x18).readPointer();
        var count = dDict.add(0x20).readS32();
        if (!entries || entries.isNull() || count <= 0) return dialogs;
        var arrLen = entries.add(0x18).readS32();
        var limit = arrLen > 0 ? Math.min(arrLen, 30) : Math.min(count, 30);
        for (var i = 0; i < limit; i++) {
            var valPtr = entries.add(0x20 + i * 24 + 0x10).readPointer();
            if (!valPtr || valPtr.isNull()) continue;
            var winPtr = valPtr.add(0x80).readPointer();
            if (!winPtr || winPtr.isNull()) continue;
            if (winPtr.add(0x48).readU8() === 0) continue;
            var title = "", msg = "";
            try {
                var tc = valPtr.add(0x30).readPointer();
                if (tc && !tc.isNull()) title = readStr(tc.add(0xE8).readPointer());
            } catch(e) {}
            try {
                var mc = valPtr.add(0x38).readPointer();
                if (mc && !mc.isNull()) msg = readStr(mc.add(0xE8).readPointer());
            } catch(e) {}
            dialogs.push({ ptr: valPtr, ptrStr: valPtr.toString(), title: title, msg: msg });
        }
    } catch (e) {}
    return dialogs;
}

function snapshot() {
    try {
        var game = getGameInstance();
        if (!game || game.isNull()) return { ok: false, error: "game_null" };
        var player = game.add(0x208).readPointer();
        var world = game.add(off("game_world", "0x200")).readPointer();
        var pInfo = readBodyInfo(player) || { name: "", x: -1, y: -1, cls: -1 };
        var mapId = -1;
        if (world && !world.isNull()) {
            try { mapId = world.add(off("world_scene_index", "0x20")).readS32(); } catch(e) {}
        }

        var level = 0, points = 0, resets = -1, nextResetReqLevel = 0, accountLevel = 0;
        var helperActive = false, autoMoveWorking = false;

        if (player && !player.isNull()) {
            try { level = player.add(off("player_level", "0x30")).readS32(); } catch(e) {}
            try { points = player.add(off("player_point", "0x238")).readS32(); } catch(e) {}
            try { accountLevel = player.add(0x304).readS32(); } catch(e) {}
            try {
                Memory.copy(obscuredTmp, player.add(off("player_reset_count", "0x2B4")), 16);
                var dec = nativeDecodeObscuredInt(obscuredTmp, ptr(0));
                if (dec >= 0 && dec <= 100000) resets = dec;
            } catch(e) {}
            try {
                if (resets >= 0) {
                    var data = nativeDataGetInst(ptr(0));
                    if (data && !data.isNull()) {
                        var resetTbl = data.add(0x170).readPointer();
                        if (resetTbl && !resetTbl.isNull()) {
                            var req = nativeGetResetLevel(resetTbl, resets + 1, ptr(0));
                            if (req >= 1 && req <= 1500) nextResetReqLevel = req;
                        }
                    }
                }
            } catch(e) {}
            try {
                var ph = player.add(off("player_helper", "0x1E0")).readPointer();
                if (ph && !ph.isNull()) {
                    helperActive = ph.add(off("helper_state", "0x20")).readU8() === 1;
                }
            } catch(e) {}
            try {
                autoMoveWorking = player.add(off("auto_move_working", "0x4C0")).readU8() !== 0;
            } catch(e) {}
        }

        var snowman = findSnowmanInViewport(game, player);
        var partyInfo = readPartyInfo(player);
        var starCount = countStarsInInventory(player);
        var sceneSt = readSceneTransitionState(game);
        var remoteWinOpen = !getLiveRemoteWindow(game).isNull();
        var dlgs = readOpenDialogs(game).map(function(d) {
            return { ptr: d.ptrStr, title: d.title, msg: d.msg };
        });
        var disconnected = isGsDisconnected(game);
        if (!disconnected && dlgs.length > 0) {
            for (var di0 = 0; di0 < dlgs.length; di0++) {
                var dlow = (dlgs[di0].title + " " + dlgs[di0].msg).toLowerCase();
                if (
                    dlow.indexOf("không có kết nối") !== -1 ||
                    dlow.indexOf("khong co ket noi") !== -1 ||
                    dlow.indexOf("đang kết nối lại") !== -1 ||
                    dlow.indexOf("disconnect") !== -1 ||
                    dlow.indexOf("reconnect") !== -1 ||
                    dlow.indexOf("no connection") !== -1 ||
                    dlow.indexOf("desconectado") !== -1
                ) {
                    disconnected = true;
                    break;
                }
            }
        }

        return {
            ok: true,
            player: pInfo.name,
            classId: pInfo.cls,
            level: level,
            points: points > 0 ? points : 0,
            resets: resets,
            accountLevel: accountLevel,
            nextResetReqLevel: nextResetReqLevel,
            mapId: mapId,
            x: pInfo.x,
            y: pInfo.y,
            helperActive: helperActive,
            autoMoveWorking: autoMoveWorking,
            disconnected: disconnected,
            sceneLoading: sceneSt.isLoadingScene || sceneSt.isLoadingWorld,
            mapServerMoving: sceneSt.mapServerMoving,
            transitioning: sceneSt.transitioning,
            worldReady: sceneSt.isWorldReady,
            remoteWindowOpen: remoteWinOpen,
            chatQueueLen: pendingChatQueue.length,
            lastDialogConfirmAgeMs: lastSantaConfirmMs > 0 ? Math.max(0, Date.now() - lastSantaConfirmMs) : 999999,
            party: partyInfo,
            starCount: starCount,
            snowman: snowman,
            dialogs: dlgs
        };
    } catch (e) {
        return { ok: false, error: e.toString() };
    }
}

// ── Exact LocalCharacterBody Move Dispatcher ──────────────────────────────────
function dispatchMoveOnPlayer(player, tx, ty, isAutoMove) {
    if (!player || player.isNull()) return false;
    var destC = ptr(0);
    try {
        var existingC = player.add(off("auto_move_dest", "0x4D0")).readPointer();
        if (existingC && !existingC.isNull()) destC = existingC;
    } catch (eD) {}

    var k = ptr(0);
    if (!destC.isNull()) {
        try { k = destC.readPointer(); } catch (eKD) {}
    }
    if (k.isNull()) {
        try {
            var curC = player.add(off("player_coord", "0x68")).readPointer();
            if (curC && !curC.isNull()) k = curC.readPointer();
        } catch (eK1) {}
    }
    if (k.isNull()) {
        try {
            var lastC = player.add(off("player_last_coord", "0x508")).readPointer();
            if (lastC && !lastC.isNull()) k = lastC.readPointer();
        } catch (eK2) {}
    }
    if (!k.isNull()) {
        cachedCoordKlass = k;
    } else if (cachedCoordKlass && !cachedCoordKlass.isNull()) {
        k = cachedCoordKlass;
    }

    if (destC.isNull() && il2cpp_object_new !== null && !k.isNull()) {
        try {
            destC = il2cpp_object_new(k);
        } catch (eAlloc) {}
    }

    if (!destC.isNull()) {
        destC.add(0x10).writeS32(parseInt(tx));
        destC.add(0x14).writeS32(parseInt(ty));
        if (nativeStartAutoMove !== null) {
            // Gọi StartAutoMove gốc (0xC8C700) để gán auto_move_dest (+0x4D0) kèm IL2CPP GC write barrier an toàn
            nativeStartAutoMove(player, destC, isAutoMove ? 0 : -1, 0, ptr(0));
        } else {
            player.add(off("auto_move_dest", "0x4D0")).writePointer(destC);
            player.add(off("auto_move_type", "0x4C4")).writeS32(isAutoMove ? 0 : -1);
            player.add(off("auto_move_helper", "0x4C8")).writeU8(0);
            player.add(off("auto_move_working", "0x4C0")).writeU8(0);
        }
        moveToNative(player, destC, 0.0, ptr(0), 0, 1, ptr(0));
        return true;
    } else if (!k.isNull()) {
        coordBuf.writePointer(k);
        coordBuf.add(0x08).writePointer(ptr(0));
        coordBuf.add(0x10).writeS32(parseInt(tx));
        coordBuf.add(0x14).writeS32(parseInt(ty));
        moveToNative(player, coordBuf, 0.0, ptr(0), 0, 1, ptr(0));
        return true;
    }
    return false;
}

function dispatchStopMove(player) {
    if (!player || player.isNull()) return false;
    // Truyền stop=1 (true) trước khi xóa flag để StopAutoMove (0xC857F0) hủy auto_move đúng chuẩn
    try { nativeStopAutoMove(player, 1, ptr(0)); } catch(e) {}
    try { player.add(off("auto_move_working", "0x4C0")).writeU8(0); } catch(e) {}
    try { player.add(off("auto_move_type", "0x4C4")).writeS32(-1); } catch(e) {}
    return true;
}

function dispatchHelper(game, player, startFlag) {
    if (!player || player.isNull()) return false;
    // Safeguard: never turn ON MuHelper inside Event Square (Map 40/65)
    if (startFlag) {
        try {
            var world = game.add(off("game_world", "0x200")).readPointer();
            if (world && !world.isNull()) {
                var mid = world.add(off("world_scene_index", "0x20")).readS32();
                if (mid === 40 || mid === 65) return false;
            }
        } catch(e) {}
    }

    var h = ptr(0);
    try { h = player.add(off("player_helper", "0x1E0")).readPointer(); } catch(e) {}
    var isAct = 0;
    if (h && !h.isNull()) {
        try { isAct = h.add(off("helper_state", "0x20")).readU8(); } catch(e) {}
    }

    if (startFlag) {
        if (isAct === 1) return true;
        // CRITICAL: UserHelper requires auto_move_type == -1 and auto_move_working == 0 to attack!
        try { player.add(off("auto_move_working", "0x4C0")).writeU8(0); } catch(e) {}
        try { player.add(off("auto_move_type", "0x4C4")).writeS32(-1); } catch(e) {}
        var sent = false;
        if (h && !h.isNull()) {
            try { nativeStartHelper(h, ptr(0)); sent = true; } catch(e) {}
        }
        if (!sent) {
            try { nativeHelperSendBf51(0, ptr(0)); sent = true; } catch(e) {}
        }
        return sent;
    } else {
        if (isAct === 0) return true;
        var sentStop = false;
        if (h && !h.isNull()) {
            try { nativeStopHelper(h, ptr(0)); sentStop = true; } catch(e) {}
        }
        if (!sentStop) {
            try { nativeHelperSendBf51(1, ptr(0)); sentStop = true; } catch(e) {}
        }
        return sentStop;
    }
}

// ── Unity MainThread Command Queue (via Game.Update) ──────────────────────────
// Nhịp chống flood chuẩn theo ChatFrame (client gốc chặn < 1.0s) & GameServer anti-flood
var CHAT_PACE_MS = 1150;
var HELPER_PACKET_COOLDOWN_MS = 1800;
var NPC_TALK_COOLDOWN_MS = 1200;
var PARTY_INVITE_COOLDOWN_MS = 2500;

var mainThreadInstalled = false;
var pendingChatQueue = [];
var lastChatDispatchMs = 0;
var lastHelperPacketMs = 0;
var lastNpcTalkMs = 0;
var lastPartyInviteMs = 0;
var pendingMoveTarget = null;
var pendingStopMove = false;
var pendingHelperAction = null; // null | "start" | "stop"
var pendingSnowmanTalk = null;
var pendingConfirmDialog = false;
var autoConfirmSantaDialog = false;
var lastSantaDialogScanMs = 0;
var lastSantaConfirmMs = 0;
var confirmedDialogTimes = {};
var pendingPartyInviteName = null;
var autoPartyAcceptEnabled = false;
var autoPartyOnlyOwn = true;
var allowedPartyNames = [];
var expectedInviteUntilMs = 0;
var lastPartyDialogScanMs = 0;
var confirmedPartyDialogTimes = {};
var pendingFpsRequest = null; // null | { mode: "set", fps: N } | { mode: "restore" }
var pendingGcCollect = false;
var savedOrigFps = null;
var savedOrigVSync = null;
var ecoFpsApplied = false;

function installMainThreadHook() {
    if (mainThreadInstalled) return true;
    mainThreadInstalled = true;
    Interceptor.attach(base.add(off("game_update", "0x11387E0")), {
        onEnter: function(args) {
            if (shuttingDown) return;
            try {
                // Fast early-exit: bỏ qua ngay trên >98% frame rảnh để không cấp phát JS object thừa
                var nowMs = Date.now();
                var needSantaDlgScan = autoConfirmSantaDialog && ((nowMs - lastSantaDialogScanMs) >= 80);
                var hasWork = (
                    pendingStopMove ||
                    pendingHelperAction !== null ||
                    pendingChatQueue.length > 0 ||
                    pendingMoveTarget !== null ||
                    pendingSnowmanTalk !== null ||
                    pendingConfirmDialog ||
                    needSantaDlgScan ||
                    pendingPartyInviteName !== null ||
                    pendingFpsRequest !== null ||
                    pendingGcCollect
                );
                var needPtScan = autoPartyAcceptEnabled && ((nowMs - lastPartyDialogScanMs) >= 500);
                if (!hasWork && !needPtScan) return;

                // 0) Eco Mode: FPS limit / restore (luôn xử lý ngay kể cả khi đang tải map để Dynamic FPS nâng FPS load map nhanh)
                if (pendingFpsRequest !== null) {
                    var fReq = pendingFpsRequest;
                    pendingFpsRequest = null;
                    try {
                        if (fReq.mode === "set") {
                            if (!ecoFpsApplied) {
                                if (nativeGetTargetFps) {
                                    try { savedOrigFps = nativeGetTargetFps(); } catch (eGF) {}
                                }
                                if (nativeGetVSyncCount) {
                                    try { savedOrigVSync = nativeGetVSyncCount(); } catch (eGV) {}
                                }
                            }
                            if (nativeSetVSyncCount) {
                                try { nativeSetVSyncCount(0); } catch (eSV) {}
                            }
                            if (nativeSetTargetFps) {
                                nativeSetTargetFps(parseInt(fReq.fps));
                                ecoFpsApplied = true;
                                send({ ev: "mt_eco_fps", mode: "set", fps: parseInt(fReq.fps), ok: true });
                            }
                        } else if (fReq.mode === "restore" && ecoFpsApplied) {
                            if (nativeSetVSyncCount && savedOrigVSync !== null) {
                                try { nativeSetVSyncCount(parseInt(savedOrigVSync)); } catch (eRSV) {}
                            }
                            if (nativeSetTargetFps) {
                                var rFps = (savedOrigFps !== null) ? parseInt(savedOrigFps) : -1;
                                try { nativeSetTargetFps(rFps); } catch (eRSF) {}
                            }
                            ecoFpsApplied = false;
                            savedOrigFps = null;
                            savedOrigVSync = null;
                            send({ ev: "mt_eco_fps", mode: "restore", ok: true });
                        }
                    } catch (eFps) {
                        send({ ev: "mt_eco_fps", mode: fReq.mode, ok: false, err: eFps.toString() });
                    }
                }

                var game = getGameInstance();
                if (!game || game.isNull()) return;

                // Bảo vệ chuyển Map / chuyển Sub-Server (SceneHandler.IsLoadingScene/IsLoadingWorld & MapServerMove._IsActive):
                // TUYỆT ĐỐI không chạy GC, di chuyển, chat, nói chuyện NPC khi game đang load WorldMesh / khóa PacketQueue!
                var sceneSt = readSceneTransitionState(game);
                if (sceneSt.transitioning) {
                    pendingMoveTarget = null;
                    pendingSnowmanTalk = null;
                    pendingStopMove = false;
                    return;
                }

                if (pendingGcCollect) {
                    pendingGcCollect = false;
                    if (il2cpp_gc_collect) {
                        try { il2cpp_gc_collect(0); } catch (eGC1) {}
                    }
                }

                if (!needPtScan && !needSantaDlgScan && !pendingStopMove && pendingHelperAction === null &&
                    pendingChatQueue.length === 0 && pendingMoveTarget === null &&
                    pendingSnowmanTalk === null &&
                    !pendingConfirmDialog && pendingPartyInviteName === null) {
                    return;
                }

                var player = game.add(0x208).readPointer();

                // Nếu kết nối GameServer đang ngắt/timeout -> xóa hàng đợi mạng để không xả gói vào socket chết
                if (isGsDisconnected(game)) {
                    pendingChatQueue = [];
                    pendingHelperAction = null;
                    pendingMoveTarget = null;
                    pendingSnowmanTalk = null;
                    pendingConfirmDialog = false;
                    pendingPartyInviteName = null;
                    return;
                }

                // 1) Stop movement first if requested
                if (pendingStopMove) {
                    pendingStopMove = false;
                    try { dispatchStopMove(player); } catch (eSM) {}
                }

                // 2) MuHelper Start / Stop (bảo vệ chống spam C1:BF:51 tối thiểu >= 1800ms)
                if (pendingHelperAction !== null) {
                    var hAct = pendingHelperAction;
                    pendingHelperAction = null;
                    if (nowMs - lastHelperPacketMs >= HELPER_PACKET_COOLDOWN_MS) {
                        lastHelperPacketMs = nowMs;
                        try {
                            var okH = dispatchHelper(game, player, hAct === "start");
                            send({ ev: "mt_helper", action: hAct, ok: okH });
                        } catch (eH) {
                            send({ ev: "mt_helper", action: hAct, ok: false, err: eH.toString() });
                        }
                    }
                }

                // 3) Chat command queue (giãn cách >= 1150ms > ngưỡng 1.0s gốc của ChatFrame để tránh flood DC)
                if (pendingChatQueue.length > 0 && (nowMs - lastChatDispatchMs >= CHAT_PACE_MS)) {
                    var cmd = pendingChatQueue.shift();
                    lastChatDispatchMs = nowMs;
                    try {
                        var str = il2cpp_string_new(Memory.allocUtf8String(cmd));
                        if (str && !str.isNull()) {
                            var sent = false;
                            try {
                                var gui = game.add(0x1E0).readPointer();
                                if (gui && !gui.isNull()) {
                                    var cf = gui.add(off("ui_chat_frame", "0x50")).readPointer();
                                    if (cf && !cf.isNull()) {
                                        nativeChatFrameSend(cf, str, 0, ptr(0));
                                        sent = true;
                                    }
                                }
                            } catch (eCF) {}
                            if (!sent) {
                                nativeStaticChatSend(str, ptr(0));
                            }
                            send({ ev: "mt_chat", cmd: cmd, ok: true });
                        }
                    } catch (eChat) {
                        send({ ev: "mt_chat", cmd: cmd, ok: false, err: eChat.toString() });
                    }
                }

                // 4) Move player (LocalCharacterBody @ game+0x208)
                if (pendingMoveTarget !== null) {
                    var tgt = pendingMoveTarget;
                    pendingMoveTarget = null;
                    try {
                        var okM = dispatchMoveOnPlayer(player, tgt.x, tgt.y, !!tgt.autoMove);
                        send({ ev: "mt_move", x: tgt.x, y: tgt.y, ok: okM });
                    } catch (eMove) {
                        send({ ev: "mt_move", x: tgt.x, y: tgt.y, ok: false, err: eMove.toString() });
                    }
                }

                // 5) Talk to Snowman (467) — CHỈ cho phép trong Event Square (Map 40/65) và có cooldown chống spam C3:30
                if (pendingSnowmanTalk !== null) {
                    var curMidTalk = -1;
                    try {
                        var wTalk = game.add(off("game_world", "0x200")).readPointer();
                        if (wTalk && !wTalk.isNull()) curMidTalk = wTalk.add(off("world_scene_index", "0x20")).readS32();
                    } catch (eWT) {}
                    if (curMidTalk !== 40 && curMidTalk !== 65) {
                        pendingSnowmanTalk = null;
                    } else if ((curMidTalk === 40 || curMidTalk === 65) && (nowMs - lastNpcTalkMs >= NPC_TALK_COOLDOWN_MS)) {
                        var talkReq = pendingSnowmanTalk;
                        pendingSnowmanTalk = null;
                        try {
                            // Nếu có RemoteWindow kẹt mở (khiến NpcManager.SendTalk im lặng bỏ qua C3:30) → đóng sạch trước!
                            var rw = getLiveRemoteWindow(game);
                            if (rw && !rw.isNull()) {
                                if (nativeWindowHide) {
                                    try { nativeWindowHide(rw, ptr(0)); } catch (eRW1) {}
                                }
                                if (nativeNpcCloseTalk) {
                                    try { nativeNpcCloseTalk(ptr(0)); } catch (eRW2) {}
                                }
                            }
                            var sn = findSnowmanInViewport(game, player);
                            var targetPtr = sn ? ptr(sn.ptr) : (talkReq.ptr ? ptr(talkReq.ptr) : ptr(0));
                            if (targetPtr && !targetPtr.isNull()) {
                                lastNpcTalkMs = nowMs;
                                var okTalk = false;
                                // Disassembly xác nhận NpcManager.Talk(467) nhảy thẳng vào NpcManager.SendTalk (C3:30);
                                // gọi trực tiếp SendTalk tránh lỗi báo dương giả từ LastTalkTime.
                                try {
                                    nativeNpcSendTalk(targetPtr, ptr(0));
                                    okTalk = true;
                                } catch (eST1) {
                                    var npcMgr = game.add(0x120).readPointer();
                                    if (npcMgr && !npcMgr.isNull()) {
                                        try { npcMgr.add(0x20).writeFloat(0.0); } catch (eT) {}
                                        nativeNpcTalk(npcMgr, targetPtr, ptr(0));
                                        okTalk = true;
                                    }
                                }
                                send({ ev: "mt_talk", ok: okTalk, snowman: sn || { ptr: targetPtr.toString(), cls: SNOWMAN_CLS } });
                            } else {
                                send({ ev: "mt_talk", ok: false, err: "snowman_not_found" });
                            }
                        } catch (eTalk) {
                            send({ ev: "mt_talk", ok: false, err: eTalk.toString() });
                        }
                    }
                }

                // 6) Auto-confirm YES on MDialog (tự quét mỗi 80ms khi ở EV 40/65 để bấm YES tức thì ngay frame hộp thoại hiện!)
                if (pendingConfirmDialog || needSantaDlgScan) {
                    var explicitConfirm = pendingConfirmDialog;
                    pendingConfirmDialog = false;
                    if (needSantaDlgScan) lastSantaDialogScanMs = nowMs;
                    var curMidDlg = -1;
                    try {
                        var wDlg = game.add(off("game_world", "0x200")).readPointer();
                        if (wDlg && !wDlg.isNull()) curMidDlg = wDlg.add(off("world_scene_index", "0x20")).readS32();
                    } catch (eWD) {}
                    if (explicitConfirm || curMidDlg === 40 || curMidDlg === 65) {
                        pruneTimeMap(confirmedDialogTimes, nowMs, 30000);
                        var dlgs = readOpenDialogs(game);
                        for (var di = 0; di < dlgs.length; di++) {
                            var d = dlgs[di];
                            var low = (d.title + " " + d.msg).toLowerCase();
                            if (
                                low.indexOf("leave") !== -1 ||
                                low.indexOf("quit") !== -1 ||
                                low.indexOf("sair") !== -1 ||
                                low.indexOf("rời") !== -1 ||
                                low.indexOf("thoát") !== -1 ||
                                low.indexOf("thoat") !== -1 ||
                                low.indexOf("kết nối") !== -1 ||
                                low.indexOf("ket noi") !== -1 ||
                                low.indexOf("connect") !== -1 ||
                                low.indexOf("conex") !== -1 ||
                                low.indexOf("guild") !== -1 ||
                                low.indexOf("party") !== -1 ||
                                low.indexOf("tổ đội") !== -1 ||
                                low.indexOf("to doi") !== -1 ||
                                low.indexOf("nhóm") !== -1 ||
                                low.indexOf("grupo") !== -1
                            ) {
                                continue;
                            }
                            var dKey = d.ptrStr + "|" + d.title + "|" + d.msg;
                            if (confirmedDialogTimes[dKey] && (nowMs - confirmedDialogTimes[dKey] < 1200)) {
                                continue;
                            }
                            confirmedDialogTimes[dKey] = nowMs;
                            lastSantaConfirmMs = nowMs;
                            try {
                                var okDlg = confirmMDialogYes(d.ptr);
                                send({ ev: "mt_confirm_yes", ok: okDlg, title: d.title, msg: d.msg });
                            } catch (eDlg) {
                                send({ ev: "mt_confirm_yes", ok: false, err: eDlg.toString() });
                            }
                        }
                    }
                }

                // 7) Auto Party: send invite (C1:40) với kiểm tra trạng thái PT thật & cooldown >= 2500ms
                if (pendingPartyInviteName !== null) {
                    var targetNm = pendingPartyInviteName;
                    pendingPartyInviteName = null;
                    try {
                        if (!nativePartyInviteByKey) {
                            send({ ev: "mt_party_invite", target: targetNm, ok: false, err: "no_party_offset" });
                        } else if (nowMs - lastPartyInviteMs >= PARTY_INVITE_COOLDOWN_MS) {
                            var pSelf = readPartyInfo(player);
                            var canInvite = (!pSelf.inParty) || (pSelf.isLeader && pSelf.memberCount < 5);
                            if (canInvite) {
                                var pKey = findPlayerKeyInViewport(game, player, targetNm);
                                if (pKey <= 0) {
                                    send({ ev: "mt_party_invite", target: targetNm, ok: false, err: "not_in_viewport" });
                                } else {
                                    lastPartyInviteMs = nowMs;
                                    nativePartyInviteByKey(pKey, ptr(0));
                                    send({ ev: "mt_party_invite", target: targetNm, key: pKey, ok: true });
                                }
                            }
                        }
                    } catch (ePI) {
                        send({ ev: "mt_party_invite", target: targetNm, ok: false, err: ePI.toString() });
                    }
                }

                // 9) Auto Party: auto-confirm incoming Party invite MDialog (mỗi >= 500ms, không phụ thuộc FPS)
                if (needPtScan) {
                    lastPartyDialogScanMs = nowMs;
                    pruneTimeMap(confirmedPartyDialogTimes, nowMs, 60000);
                    try {
                        var pCur = readPartyInfo(player);
                        if (!pCur.inParty) {
                            var pDlgs = readOpenDialogs(game);
                            for (var pi = 0; pi < pDlgs.length; pi++) {
                                var pd = pDlgs[pi];
                                var plow = (pd.title + " " + pd.msg).toLowerCase();
                                var hasPartyWord = (
                                    plow.indexOf("party") !== -1 ||
                                    plow.indexOf("tổ đội") !== -1 ||
                                    plow.indexOf("to doi") !== -1 ||
                                    plow.indexOf("nhóm") !== -1 ||
                                    plow.indexOf("grupo") !== -1
                                );
                                if (!hasPartyWord) continue;
                                if (
                                    plow.indexOf("leave") !== -1 ||
                                    plow.indexOf("remove") !== -1 ||
                                    plow.indexOf("quit") !== -1 ||
                                    plow.indexOf("sair") !== -1 ||
                                    plow.indexOf("rời") !== -1 ||
                                    plow.indexOf("kick") !== -1 ||
                                    plow.indexOf("disband") !== -1 ||
                                    plow.indexOf("move all") !== -1 ||
                                    plow.indexOf("nix") !== -1 ||
                                    plow.indexOf("battle") !== -1 ||
                                    plow.indexOf("random") !== -1
                                ) {
                                    continue;
                                }
                                if (autoPartyOnlyOwn) {
                                    var matchedOwn = false;
                                    for (var ai = 0; ai < allowedPartyNames.length; ai++) {
                                        if (allowedPartyNames[ai] && plow.indexOf(allowedPartyNames[ai]) !== -1) {
                                            matchedOwn = true;
                                            break;
                                        }
                                    }
                                    if (!matchedOwn && nowMs > expectedInviteUntilMs) {
                                        continue;
                                    }
                                }
                                if (confirmedPartyDialogTimes[pd.ptrStr] && (nowMs - confirmedPartyDialogTimes[pd.ptrStr] < 10000)) {
                                    continue;
                                }
                                confirmedPartyDialogTimes[pd.ptrStr] = nowMs;
                                var okConf = confirmMDialogYes(pd.ptr);
                                send({ ev: "mt_party_confirm", ok: okConf, title: pd.title, msg: pd.msg });
                                break;
                            }
                        }
                    } catch (ePA) {}
                }
            } catch (eGU) {}
        }
    });
    return true;
}

// ── Optional Passive Packet Sniffer ───────────────────────────────────────────
var watchActive = false;
var snifferInstalled = false;

function setSniffer(active) {
    watchActive = !!active;
    if (snifferInstalled || !watchActive) return true;
    snifferInstalled = true;

    Interceptor.attach(base.add(off("npc_talk", "0x114C120")), {
        onEnter: function(args) {
            if (!watchActive) return;
            send({ ev: "pkt_npc_talk", body: readBodyInfo(args[1]) });
        }
    });
    Interceptor.attach(base.add(off("npc_send_talk", "0x1151650")), {
        onEnter: function(args) {
            if (!watchActive) return;
            send({ ev: "pkt_npc_send_talk", body: readBodyInfo(args[0]) });
        }
    });
    var SPAM = { "0E": 1, "D4": 1, "D7": 1, "DF": 1, "18": 1, "19": 1, "1E": 1 };
    Interceptor.attach(base.add(off("gs_send", "0x12BDEA0")), {
        onEnter: function(args) {
            if (!watchActive) return;
            var bytes = readByteArray(args[1]);
            if (bytes.length < 3) return;
            var tag = decodeHeader(bytes);
            var parts = tag.split(":");
            if (parts.length >= 2 && SPAM[parts[1]]) return;
            send({ ev: "pkt_gs_send", tag: tag, len: bytes.length, hex: toHex(bytes) });
        }
    });
    Interceptor.attach(base.add(parseInt(EXTRA.c2_30_recv, 16)), {
        onEnter: function(args) {
            if (!watchActive) return;
            var bytes = readByteArray(args[0]);
            send({ ev: "pkt_c2_30", len: bytes.length, result: bytes.length >= 4 ? bytes[3] : -1, hex: toHex(bytes) });
        }
    });
    Interceptor.attach(base.add(parseInt(EXTRA.c1_0f_recv, 16)), {
        onEnter: function(args) {
            if (!watchActive) return;
            var bytes = readByteArray(args[0]);
            send({ ev: "pkt_c1_0f", len: bytes.length, cmd: bytes.length >= 4 ? bytes[3] : -1, sub: bytes.length >= 5 ? bytes[4] : -1, hex: toHex(bytes) });
        }
    });
    return true;
}

rpc.exports = {
    snapshot: snapshot,
    enableMainThread: installMainThreadHook,
    queueChat: function(cmd) {
        installMainThreadHook();
        var s = String(cmd || "").trim();
        if (!s || pendingChatQueue.length >= 8) return false;
        if (pendingChatQueue.length > 0 && pendingChatQueue[pendingChatQueue.length - 1] === s) return true;
        pendingChatQueue.push(s);
        return true;
    },
    queueChats: function(cmds) {
        installMainThreadHook();
        if (Array.isArray(cmds)) {
            for (var i = 0; i < cmds.length && pendingChatQueue.length < 8; i++) {
                var s = String(cmds[i] || "").trim();
                if (!s) continue;
                if (pendingChatQueue.length > 0 && pendingChatQueue[pendingChatQueue.length - 1] === s) continue;
                pendingChatQueue.push(s);
            }
        }
        return true;
    },
    queuePriorityChat: function(cmd) {
        installMainThreadHook();
        var s = String(cmd || "").trim();
        if (!s) return false;
        // Xóa các lệnh cộng point đang tồn đọng phía trước để lệnh warp (/m ...) & /reset luôn đi ngay lập tức
        var kept = [];
        for (var i = 0; i < pendingChatQueue.length; i++) {
            var q = pendingChatQueue[i];
            if (q === s) continue;
            if (/^\/(f|a|v|e|c)\s+/i.test(q)) continue;
            kept.push(q);
        }
        kept.unshift(s);
        pendingChatQueue = kept.slice(0, 8);
        return true;
    },
    clearChatQueue: function() {
        pendingChatQueue = [];
        return true;
    },
    setAutoConfirmSanta: function(enabled) {
        installMainThreadHook();
        autoConfirmSantaDialog = !!enabled;
        return true;
    },
    queueMove: function(x, y, autoMove) { installMainThreadHook(); pendingMoveTarget = { x: parseInt(x), y: parseInt(y), autoMove: !!autoMove }; return true; },
    queueStopMove: function() { installMainThreadHook(); pendingStopMove = true; return true; },
    queueHelper: function(startFlag) { installMainThreadHook(); pendingHelperAction = startFlag ? "start" : "stop"; return true; },
    queueTalkSnowman: function(ptrStr) { installMainThreadHook(); pendingSnowmanTalk = { ptr: ptrStr || "" }; return true; },
    queueConfirmDialog: function() { installMainThreadHook(); pendingConfirmDialog = true; return true; },
    queuePartyInvite: function(targetName) {
        installMainThreadHook();
        pendingPartyInviteName = String(targetName || "").trim();
        return true;
    },
    setAutoPartyAccept: function(enabled, allowedNames, onlyOwn) {
        installMainThreadHook();
        autoPartyAcceptEnabled = !!enabled;
        autoPartyOnlyOwn = (onlyOwn === undefined) ? true : !!onlyOwn;
        var norm = [];
        if (Array.isArray(allowedNames)) {
            for (var i = 0; i < allowedNames.length; i++) {
                var s = String(allowedNames[i] || "").trim().toLowerCase();
                if (s) norm.push(s);
            }
        }
        allowedPartyNames = norm;
        return true;
    },
    markExpectedPartyInvite: function(ttlMs) {
        installMainThreadHook();
        expectedInviteUntilMs = Date.now() + Math.max(2000, parseInt(ttlMs || 10000));
        return true;
    },
    queueSetEcoFps: function(fps) {
        installMainThreadHook();
        var clamped = Math.max(5, Math.min(120, parseInt(fps || 15)));
        pendingFpsRequest = { mode: "set", fps: clamped };
        return true;
    },
    queueRestoreFps: function() {
        if (!mainThreadInstalled && !ecoFpsApplied) return true;
        installMainThreadHook();
        pendingFpsRequest = { mode: "restore" };
        return true;
    },
    queueGcCollect: function() {
        installMainThreadHook();
        pendingGcCollect = true;
        return true;
    },
    setSniffer: setSniffer,
    prepareShutdown: function() {
        shuttingDown = true;
        watchActive = false;
        autoConfirmSantaDialog = false;
        autoPartyAcceptEnabled = false;
        pendingPartyInviteName = null;
        pendingFpsRequest = null;
        pendingGcCollect = false;
        pendingChatQueue = [];
        return true;
    }
};
"""
        .replace("__OFFS__", json.dumps(offsets))
        .replace("__EXTRA__", json.dumps(EXTRA_RVAS))
    )


class AccountDestDialog(QDialog):
    """Hộp thoại đặt tọa độ điểm đến riêng trong Map Santa (62) cho từng nhân vật."""

    def __init__(
        self,
        char_name: str,
        cur_x: int,
        cur_y: int,
        has_custom: bool,
        party_group: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Tọa độ đích Map Santa (62) — {char_name}")
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        extra = ""
        if party_group is not None:
            extra = (
                f"<br><span style='color:{party_group.get('color', '#38bdf8')}'>"
                f"Đang thuộc nhóm <b>{party_group.get('name')}</b> — tọa độ Party: "
                f"({party_group.get('santa_x')}, {party_group.get('santa_y')}).</span>"
            )
        lbl = QLabel(
            f"Cấu hình tọa độ di chuyển & giữ vị trí riêng trong Map 62 (Santa Town) cho nhân vật <b>{char_name}</b>:{extra}"
        )
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        form = QFormLayout()
        self.spn_x = QSpinBox()
        self.spn_x.setRange(0, 255)
        self.spn_x.setValue(max(0, min(255, cur_x)))
        self.spn_y = QSpinBox()
        self.spn_y.setRange(0, 255)
        self.spn_y.setValue(max(0, min(255, cur_y)))
        form.addRow("Tọa độ X (Map 62):", self.spn_x)
        form.addRow("Tọa độ Y (Map 62):", self.spn_y)
        lay.addLayout(form)

        if party_group is not None:
            reset_txt = (
                f"Dùng lại tọa độ của {party_group.get('name')} "
                f"({party_group.get('santa_x')}, {party_group.get('santa_y')}) (xóa tọa độ riêng)"
            )
        else:
            reset_txt = "Dùng lại tọa độ chung mặc định (xóa tọa độ riêng)"
        self.chk_reset_default = QCheckBox(reset_txt)
        self.chk_reset_default.setVisible(has_custom)
        lay.addWidget(self.chk_reset_default)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def result_values(self) -> Optional[Tuple[int, int]]:
        if self.chk_reset_default.isChecked():
            return None
        return (self.spn_x.value(), self.spn_y.value())


class PartyGroupDialog(QDialog):
    """Hộp thoại thêm / sửa một nhóm Party độc lập với tọa độ Santa (62), bãi Lorencia (0) và danh sách thành viên riêng."""

    def __init__(
        self,
        group: Optional[Dict[str, Any]],
        all_groups: List[Dict[str, Any]],
        live_clients: Dict[int, Dict[str, Any]],
        default_santa_x: int,
        default_santa_y: int,
        default_lor_x: int,
        default_lor_y: int,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._is_edit = group is not None
        self._group_id = str(group.get("id", "")) if group else ""
        self._live_clients = dict(live_clients)
        self._selected_color = str(
            (group or {}).get("color") or PARTY_GROUP_COLORS[len(all_groups) % len(PARTY_GROUP_COLORS)]
        )
        self._initial_leader = str((group or {}).get("leader", "") or "").strip()

        self.setWindowTitle(
            f"Chỉnh sửa nhóm Party — {group.get('name')}" if self._is_edit else "Tạo nhóm Party mới"
        )
        self.setMinimumWidth(520)
        self.setMinimumHeight(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        hint = QLabel(
            "Mỗi nhóm Party chạy theo <b>tọa độ Map Santa (62) riêng</b> và <b>cô lập Auto PT hoàn toàn</b> "
            "(chỉ mời & nhận PT thành viên trong cùng nhóm, tối đa 5 acc/nhóm)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)

        # Tên nhóm
        self.edt_name = QLineEdit(str((group or {}).get("name") or f"Party {len(all_groups) + 1}"))
        self.edt_name.setPlaceholderText("Ví dụ: Party 1 - Góc trên phải")
        form.addRow("Tên nhóm Party:", self.edt_name)

        # Màu nhận diện
        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self._color_btns: List[Tuple[str, QPushButton]] = []
        for hex_col in PARTY_GROUP_COLORS:
            b = QPushButton()
            b.setFixedSize(24, 22)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, c=hex_col: self._set_color(c))
            self._color_btns.append((hex_col, b))
            color_row.addWidget(b)
        color_row.addStretch(1)
        form.addRow("Màu nhận diện:", color_row)

        # Map Event Square riêng cho Party này (EV Thường 40 / EV Master 65 / Mặc định)
        self.cmb_ev_mode = QComboBox()
        self.cmb_ev_mode.addItem("Theo mặc định chung (tab Cài đặt)", "default")
        self.cmb_ev_mode.addItem("/m ev  — Map 40 (EV Thường)", "ev")
        self.cmb_ev_mode.addItem("/m evm — Map 65 (EV Master)", "evm")
        cur_ev_mode = str((group or {}).get("ev_mode", "default") or "default").strip().lower()
        ev_idx = self.cmb_ev_mode.findData(cur_ev_mode)
        self.cmb_ev_mode.setCurrentIndex(ev_idx if ev_idx >= 0 else 0)
        form.addRow("Map Event Square:", self.cmb_ev_mode)

        # Tọa độ Map Santa (62)
        santa_row = QHBoxLayout()
        santa_row.setSpacing(6)
        self.spn_sx = QSpinBox()
        self.spn_sx.setRange(0, 255)
        self.spn_sx.setValue(_clamp_coord((group or {}).get("santa_x", default_santa_x), default_santa_x))
        self.spn_sx.setFixedWidth(66)
        self.spn_sy = QSpinBox()
        self.spn_sy.setRange(0, 255)
        self.spn_sy.setValue(_clamp_coord((group or {}).get("santa_y", default_santa_y), default_santa_y))
        self.spn_sy.setFixedWidth(66)

        self.cmb_grab_src = QComboBox()
        self.cmb_grab_src.setMinimumWidth(160)
        for pid, c in sorted(self._live_clients.items()):
            if c.get("ok") and c.get("player"):
                nm = str(c["player"]).strip()
                mid = int(c.get("mapId", -1))
                cx, cy = int(c.get("x", -1)), int(c.get("y", -1))
                self.cmb_grab_src.addItem(f"{nm} [Map {mid} ({cx},{cy})]", (cx, cy))
        self.btn_grab_santa = QPushButton("Lấy tọa độ")
        self.btn_grab_santa.setEnabled(self.cmb_grab_src.count() > 0)
        self.btn_grab_santa.clicked.connect(self._grab_santa_coord)

        santa_row.addWidget(QLabel("X:"))
        santa_row.addWidget(self.spn_sx)
        santa_row.addWidget(QLabel("Y:"))
        santa_row.addWidget(self.spn_sy)
        santa_row.addWidget(self.cmb_grab_src, 1)
        santa_row.addWidget(self.btn_grab_santa)
        form.addRow("Tọa độ Santa (62):", santa_row)

        # Bãi Lorencia riêng (tùy chọn)
        lor_row = QHBoxLayout()
        lor_row.setSpacing(6)
        self.chk_custom_lor = QCheckBox("Dùng bãi Lorencia riêng:")
        self.chk_custom_lor.setChecked(bool((group or {}).get("use_custom_lor", False)))
        self.spn_lx = QSpinBox()
        self.spn_lx.setRange(0, 255)
        self.spn_lx.setValue(_clamp_coord((group or {}).get("lor_x", default_lor_x), default_lor_x))
        self.spn_lx.setFixedWidth(66)
        self.spn_ly = QSpinBox()
        self.spn_ly.setRange(0, 255)
        self.spn_ly.setValue(_clamp_coord((group or {}).get("lor_y", default_lor_y), default_lor_y))
        self.spn_ly.setFixedWidth(66)
        self.btn_grab_lor = QPushButton("Lấy từ Acc trên")
        self.btn_grab_lor.setEnabled(self.cmb_grab_src.count() > 0)
        self.btn_grab_lor.clicked.connect(self._grab_lor_coord)

        lor_row.addWidget(self.chk_custom_lor)
        lor_row.addWidget(QLabel("X:"))
        lor_row.addWidget(self.spn_lx)
        lor_row.addWidget(QLabel("Y:"))
        lor_row.addWidget(self.spn_ly)
        lor_row.addWidget(self.btn_grab_lor)
        lor_row.addStretch(1)
        form.addRow("Bãi Lorencia (0):", lor_row)

        # Chủ PT ưu tiên
        self.cmb_leader = QComboBox()
        form.addRow("Chủ PT ưu tiên:", self.cmb_leader)
        lay.addLayout(form)

        # Danh sách thành viên (tick chọn tối đa 5)
        mem_hdr = QHBoxLayout()
        lbl_m = QLabel("Chọn thành viên Party (tối đa 5 acc):")
        lbl_m.setStyleSheet("font-weight: 700; color: #e2e8f0;")
        self.lbl_count = QLabel("Đã chọn: 0/5")
        self.lbl_count.setStyleSheet("font-weight: 700; color: #38bdf8;")
        mem_hdr.addWidget(lbl_m)
        mem_hdr.addStretch(1)
        mem_hdr.addWidget(self.lbl_count)
        lay.addLayout(mem_hdr)

        self.lst_members = QListWidget()
        self.lst_members.setStyleSheet(
            "QListWidget { background-color: #0b1220; border: 1px solid #243149; border-radius: 6px; padding: 4px; }"
            "QListWidget::item { padding: 4px 6px; }"
        )
        lay.addWidget(self.lst_members, 1)

        # Thêm tên nhân vật thủ công (khi acc chưa bật)
        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.edt_manual_char = QLineEdit()
        self.edt_manual_char.setPlaceholderText("Nhập tên nhân vật khác (nếu acc chưa mở game)...")
        self.btn_add_manual = QPushButton("+ Thêm tên")
        self.btn_add_manual.clicked.connect(self._on_add_manual_char)
        add_row.addWidget(self.edt_manual_char, 1)
        add_row.addWidget(self.btn_add_manual)
        lay.addLayout(add_row)

        self.chk_clear_per_acc = QCheckBox("Xóa tọa độ riêng cũ của thành viên để dùng tọa độ Party này")
        self.chk_clear_per_acc.setChecked(True)
        lay.addWidget(self.chk_clear_per_acc)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        # Map nhân vật -> nhóm hiện tại khác (để hiển thị cảnh báo chuyển nhóm)
        other_owner: Dict[str, str] = {}
        for g in all_groups:
            if self._group_id and g.get("id") == self._group_id:
                continue
            for m in g.get("members") or []:
                other_owner[str(m).strip().lower()] = str(g.get("name", ""))

        cur_members = [str(m).strip() for m in ((group or {}).get("members") or []) if str(m).strip()]
        cur_low = {m.lower() for m in cur_members}
        added_low: set = set()

        # 1) Các acc đang online
        for pid, c in sorted(self._live_clients.items()):
            if not c.get("ok") or not c.get("player"):
                continue
            nm = str(c["player"]).strip()
            low = nm.lower()
            if not nm or low in added_low:
                continue
            added_low.add(low)
            mid = int(c.get("mapId", -1))
            cx, cy = int(c.get("x", -1)), int(c.get("y", -1))
            owner_txt = f"  • đang ở: {other_owner[low]}" if low in other_owner else ""
            label = f"{nm}   [Map {mid} ({cx},{cy})]{owner_txt}"
            self._append_member_item(nm, label, checked=(low in cur_low))

        # 2) Các thành viên đã lưu trong nhóm này nhưng hiện chưa mở game
        for nm in cur_members:
            low = nm.lower()
            if low in added_low:
                continue
            added_low.add(low)
            self._append_member_item(nm, f"{nm}   [offline / chưa mở]", checked=True)

        self._set_color(self._selected_color)
        self.chk_custom_lor.toggled.connect(self._sync_lor_enabled)
        self._sync_lor_enabled()
        self.lst_members.itemChanged.connect(lambda _: self._refresh_member_summary())
        self._refresh_member_summary()

    def _append_member_item(self, char_name: str, label: str, checked: bool) -> None:
        it = QListWidgetItem(label)
        it.setData(Qt.UserRole, char_name)
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.lst_members.addItem(it)

    def _set_color(self, hex_col: str) -> None:
        self._selected_color = hex_col
        for col, btn in self._color_btns:
            border = "2px solid #f8fafc" if col == hex_col else "1px solid #334155"
            btn.setStyleSheet(f"background-color: {col}; border: {border}; border-radius: 4px;")

    def _sync_lor_enabled(self) -> None:
        on = self.chk_custom_lor.isChecked()
        self.spn_lx.setEnabled(on)
        self.spn_ly.setEnabled(on)
        self.btn_grab_lor.setEnabled(on and self.cmb_grab_src.count() > 0)

    def _grab_santa_coord(self) -> None:
        data = self.cmb_grab_src.currentData()
        if isinstance(data, tuple) and len(data) == 2 and data[0] >= 0 and data[1] >= 0:
            self.spn_sx.setValue(_clamp_coord(data[0], 205))
            self.spn_sy.setValue(_clamp_coord(data[1], 25))

    def _grab_lor_coord(self) -> None:
        data = self.cmb_grab_src.currentData()
        if isinstance(data, tuple) and len(data) == 2 and data[0] >= 0 and data[1] >= 0:
            self.spn_lx.setValue(_clamp_coord(data[0], 70))
            self.spn_ly.setValue(_clamp_coord(data[1], 147))

    def _on_add_manual_char(self) -> None:
        nm = self.edt_manual_char.text().strip()
        if not nm:
            return
        low = nm.lower()
        for i in range(self.lst_members.count()):
            it = self.lst_members.item(i)
            if str(it.data(Qt.UserRole) or "").strip().lower() == low:
                it.setCheckState(Qt.Checked)
                self.edt_manual_char.clear()
                return
        self._append_member_item(nm, f"{nm}   [thêm thủ công]", checked=True)
        self.edt_manual_char.clear()
        self._refresh_member_summary()

    def _checked_members(self) -> List[str]:
        out: List[str] = []
        for i in range(self.lst_members.count()):
            it = self.lst_members.item(i)
            if it and it.checkState() == Qt.Checked:
                nm = str(it.data(Qt.UserRole) or "").strip()
                if nm:
                    out.append(nm)
        return out

    def _refresh_member_summary(self) -> None:
        members = self._checked_members()
        cnt = len(members)
        if cnt > 5:
            self.lbl_count.setText(f"Đã chọn: {cnt}/5 (quá 5 acc — MU chỉ cho tối đa 5 người/PT!)")
            self.lbl_count.setStyleSheet("font-weight: 700; color: #f87171;")
        elif cnt >= 2:
            self.lbl_count.setText(f"Đã chọn: {cnt}/5 thành viên")
            self.lbl_count.setStyleSheet("font-weight: 700; color: #4ade80;")
        else:
            self.lbl_count.setText(f"Đã chọn: {cnt}/5 thành viên")
            self.lbl_count.setStyleSheet("font-weight: 700; color: #38bdf8;")

        cur_lead = str(self.cmb_leader.currentData() or self._initial_leader or "").strip()
        self.cmb_leader.blockSignals(True)
        self.cmb_leader.clear()
        self.cmb_leader.addItem("Tự động trong nhóm (PID nhỏ nhất / PT đang mở)", "")
        for nm in members:
            self.cmb_leader.addItem(nm, nm)
        idx = self.cmb_leader.findData(cur_lead)
        self.cmb_leader.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_leader.blockSignals(False)

    def _on_accept(self) -> None:
        if not self.edt_name.text().strip():
            QMessageBox.warning(self, "Thiếu tên", "Vui lòng nhập tên cho nhóm Party.")
            return
        members = self._checked_members()
        if len(members) > 5:
            ans = QMessageBox.question(
                self,
                "Quá 5 thành viên",
                f"Nhóm đang chọn {len(members)} thành viên trong khi 1 Party MU chỉ tối đa 5 người.\n"
                "Bạn có chắc vẫn muốn lưu nhóm này không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
        self.accept()

    def result_group(self) -> Dict[str, Any]:
        return {
            "id": self._group_id or f"pt_{int(time.time() * 1000) % 1000000}",
            "name": self.edt_name.text().strip(),
            "leader": str(self.cmb_leader.currentData() or "").strip(),
            "ev_mode": str(self.cmb_ev_mode.currentData() or "default"),
            "santa_x": int(self.spn_sx.value()),
            "santa_y": int(self.spn_sy.value()),
            "use_custom_lor": bool(self.chk_custom_lor.isChecked()),
            "lor_x": int(self.spn_lx.value()),
            "lor_y": int(self.spn_ly.value()),
            "members": self._checked_members(),
            "color": self._selected_color,
        }

    def should_clear_per_acc_dest(self) -> bool:
        return bool(self.chk_clear_per_acc.isChecked())


class AccountResetLevelDialog(QDialog):
    """Hộp thoại đặt mốc Level Reset riêng cho từng nhân vật (MEGAVIP / cấp RS riêng)."""

    def __init__(
        self,
        char_name: str,
        cur_reset_lv: int,
        has_custom: bool,
        cur_lv: int = 0,
        resets: int = -1,
        tbl_req_lv: int = 0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Level Reset riêng — {char_name}")
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        rs_txt = f"RS {resets}" if resets >= 0 else "RS ?"
        tbl_txt = f" • Mốc bảng game: Lv {tbl_req_lv}" if tbl_req_lv > 0 else ""
        lbl = QLabel(
            f"Cấu hình mốc <b>Level Reset riêng</b> cho nhân vật <b>{char_name}</b> "
            f"(hiện tại: Lv {cur_lv}, {rs_txt}{tbl_txt}).<br>"
            f"<span style='color:#94a3b8'>Mốc riêng này sẽ ưu tiên cao hơn cấu hình chung (phù hợp acc MEGAVIP hoặc cấp RS khác nhau).</span>"
        )
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        form = QFormLayout()
        self.spn_lv = QSpinBox()
        self.spn_lv.setRange(50, 1000)
        self.spn_lv.setValue(max(50, min(1000, int(cur_reset_lv or 400))))
        form.addRow("Mốc Level Reset:", self.spn_lv)
        lay.addLayout(form)

        # Nút chọn nhanh các mốc phổ biến (Free / VIP / MEGAVIP)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lbl_q = QLabel("Chọn nhanh:")
        lbl_q.setStyleSheet("color: #94a3b8; font-size: 11px;")
        preset_row.addWidget(lbl_q)
        for preset_lv in (350, 370, 380, 390, 400):
            b = QPushButton(str(preset_lv))
            b.setFixedWidth(46)
            b.clicked.connect(lambda checked=False, v=preset_lv: self.spn_lv.setValue(v))
            preset_row.addWidget(b)
        preset_row.addStretch(1)
        lay.addLayout(preset_row)

        self.chk_reset_default = QCheckBox("Dùng lại mốc Reset chung mặc định (xóa mốc riêng)")
        self.chk_reset_default.setVisible(has_custom)
        lay.addWidget(self.chk_reset_default)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def result_value(self) -> Optional[int]:
        if self.chk_reset_default.isChecked():
            return None
        return int(self.spn_lv.value())


class SnowmanManager(QObject):
    """Quản lý quét đa acc và chạy vòng lặp Auto Santa + Auto Reset (Lorencia -> Lv10 -> Santa)."""

    clients_updated = Signal(list)
    account_state_changed = Signal(int, str, str)  # pid, status_text, tone
    account_snapshot_updated = Signal(int, dict)
    log_emitted = Signal(str, str)
    packet_captured = Signal(int, dict)
    ram_trimmed = Signal()

    def __init__(self, offsets: Dict[str, Any]):
        super().__init__()
        self.offsets = offsets
        self.js_code = build_snowman_frida_js(offsets)
        self._lock = threading.Lock()
        self._attach_lock = threading.Lock()
        self._last_attach_ts: float = 0.0
        self._workers: Dict[int, threading.Event] = {}
        self._sessions: Dict[int, tuple[frida.core.Session, frida.core.Script]] = {}
        self._sniffer_pid: int = 0
        self._pt_lock = threading.Lock()
        self._live_snapshots: Dict[int, Dict[str, Any]] = {}
        self._last_pt_coord_ts: float = 0.0
        self._last_leader_invite_ts: Dict[int, float] = {}
        self._last_target_invite_ts: Dict[int, float] = {}
        self._last_pt_accept_cfg: Dict[int, tuple] = {}
        self._pt_sync_busy: bool = False
        self._pt_sync_pids: set = set()

    def active_worker_count(self) -> int:
        with self._lock:
            return len(self._workers)

    def is_running(self, pid: int) -> bool:
        with self._lock:
            return pid in self._workers

    def _emit_log(self, msg: str, tone: str = "info") -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_emitted.emit(f"[{ts}] {msg}", tone)

    def _get_or_attach(self, pid: int) -> tuple[frida.core.Session, frida.core.Script]:
        with self._lock:
            pair = self._sessions.get(pid)
        if pair is not None:
            sess0, sc0 = pair
            try:
                if not getattr(sess0, "is_detached", False):
                    return pair
            except Exception:
                pass
            self._detach_pid(pid)

        last_err: Optional[Exception] = None
        with self._attach_lock:
            # Re-check after acquiring attach lock
            with self._lock:
                pair = self._sessions.get(pid)
            if pair is not None:
                return pair

            for attempt in range(1, 4):
                if not psutil.pid_exists(pid):
                    raise RuntimeError(f"PID {pid} đã thoát")
                # Giãn cách nhẹ giữa các lần attach nhiều slot để tránh nghẽn injector Windows
                gap = time.time() - self._last_attach_ts
                if gap < 0.25:
                    time.sleep(0.25 - gap)
                sess = None
                sc = None
                try:
                    self._last_attach_ts = time.time()
                    sess = frida.attach(pid)
                    sc = sess.create_script(self.js_code)
                    sc.on("message", lambda msg, data, p=pid: self._on_frida_msg(p, msg))
                    sc.load()

                    def _on_det(reason, crash=None, p=pid):
                        with self._lock:
                            self._sessions.pop(p, None)

                    try:
                        sess.on("detached", _on_det)
                    except Exception:
                        pass

                    with self._lock:
                        self._sessions[pid] = (sess, sc)
                    return sess, sc
                except Exception as e:
                    last_err = e
                    try:
                        if sc is not None:
                            sc.unload()
                    except Exception:
                        pass
                    try:
                        if sess is not None:
                            sess.detach()
                    except Exception:
                        pass
                    if attempt < 3:
                        self._emit_log(f"[PID {pid}] Thử gắn Frida lại ({attempt}/3): {e}", "warn")
                        time.sleep(0.6 * attempt)
        raise last_err if last_err is not None else RuntimeError(f"Không thể attach Frida tới PID {pid}")

    def _detach_pid(self, pid: int) -> None:
        with self._lock:
            pair = self._sessions.pop(pid, None)
            if self._sniffer_pid == pid:
                self._sniffer_pid = 0
        with self._pt_lock:
            self._live_snapshots.pop(pid, None)
            self._last_pt_accept_cfg.pop(pid, None)
        if pair is None:
            return
        sess, sc = pair
        try:
            sc.exports_sync.prepare_shutdown()
        except Exception:
            pass
        try:
            sc.unload()
        except Exception:
            pass
        try:
            sess.detach()
        except Exception:
            pass

    def _on_frida_msg(self, pid: int, msg: Dict[str, Any]) -> None:
        if msg.get("type") != "send":
            return
        payload = msg.get("payload")
        if not isinstance(payload, dict):
            return
        ev = payload.get("ev", "")
        if ev.startswith("pkt_"):
            payload["ts"] = datetime.now().strftime("%H:%M:%S.%f")[:-3]
            self.packet_captured.emit(pid, payload)
        elif ev == "mt_confirm_yes" and payload.get("ok"):
            self._emit_log(f"[PID {pid}] Đã tự bấm YES hộp thoại: {payload.get('title')!r} — {payload.get('msg')!r}", "ok")
        elif ev == "mt_move" and not payload.get("ok"):
            self._emit_log(f"[PID {pid}] Lỗi moveTo ({payload.get('x')},{payload.get('y')}): {payload.get('err', 'false')}", "danger")
        elif ev == "mt_talk" and not payload.get("ok"):
            self._emit_log(f"[PID {pid}] Lỗi gọi Snowman: {payload.get('err')}", "warn")
        elif ev == "mt_helper" and not payload.get("ok"):
            self._emit_log(f"[PID {pid}] Lỗi MuHelper ({payload.get('action')}): {payload.get('err', 'blocked')}", "warn")
        elif ev == "mt_party_confirm" and payload.get("ok"):
            self._emit_log(
                f"[PID {pid}] 🤝 Đã tự đồng ý lời mời Party: {payload.get('msg') or payload.get('title')!r}",
                "ok",
            )
        elif ev == "mt_party_invite":
            if payload.get("ok"):
                self._emit_log(
                    f"[PID {pid}] 📨 Đã gửi lời mời Party → {payload.get('target')} (key={payload.get('key')})",
                    "info",
                )
            elif payload.get("err") != "not_in_viewport":
                self._emit_log(
                    f"[PID {pid}] Lỗi mời Party {payload.get('target')}: {payload.get('err')}",
                    "warn",
                )
        elif ev == "mt_eco_fps" and payload.get("ok"):
            if payload.get("mode") == "set":
                self._emit_log(f"[PID {pid}] 🍃 Eco Mode: Đã giới hạn FPS game về {payload.get('fps')} FPS.", "info")
            elif payload.get("mode") == "restore":
                self._emit_log(f"[PID {pid}] 🍃 Eco Mode: Đã khôi phục FPS gốc của game.", "info")

    def scan_all_clients_async(self) -> None:
        threading.Thread(target=self._scan_all_worker, daemon=True).start()

    def _scan_all_worker(self) -> None:
        pids = []
        for p in psutil.process_iter(["pid", "name"]):
            try:
                if (p.info["name"] or "").lower() == "megamu.exe":
                    pids.append(int(p.info["pid"]))
            except Exception:
                continue

        results: List[Dict[str, Any]] = []
        for pid in sorted(pids):
            with self._lock:
                existing = self._sessions.get(pid)
            if existing is not None:
                try:
                    snap = existing[1].exports_sync.snapshot()
                    snap["pid"] = pid
                    results.append(snap)
                    continue
                except Exception:
                    self._detach_pid(pid)
            try:
                with self._attach_lock:
                    with self._lock:
                        existing2 = self._sessions.get(pid)
                    if existing2 is not None:
                        snap = existing2[1].exports_sync.snapshot()
                        snap["pid"] = pid
                        results.append(snap)
                        continue
                    gap = time.time() - self._last_attach_ts
                    if gap < 0.25:
                        time.sleep(0.25 - gap)
                    self._last_attach_ts = time.time()
                    sess = frida.attach(pid)
                    sc = sess.create_script(self.js_code)
                    sc.load()
                    snap = sc.exports_sync.snapshot()
                    sc.unload()
                    sess.detach()
                    snap["pid"] = pid
                    results.append(snap)
            except Exception as e:
                results.append({"pid": pid, "ok": False, "error": str(e)})
        self.clients_updated.emit(results)

    def start_enter_santa(self, pids: List[int], options_provider) -> None:
        """Khởi động worker Santa + Auto Reset vòng lặp cho từng PID."""
        for pid in pids:
            with self._lock:
                if pid in self._workers:
                    continue
                stop_ev = threading.Event()
                self._workers[pid] = stop_ev
            t = threading.Thread(
                target=self._enter_santa_worker,
                args=(pid, stop_ev, options_provider),
                daemon=True,
            )
            t.start()

    def stop_pid(self, pid: int) -> None:
        with self._lock:
            ev = self._workers.pop(pid, None)
        if ev is not None:
            ev.set()
            self.account_state_changed.emit(pid, "Đã dừng", "warn")
            self._emit_log(f"[PID {pid}] Đã dừng auto Snowman / Santa Reset.", "warn")

    def stop_all(self) -> None:
        with self._lock:
            items = list(self._workers.items())
            self._workers.clear()
        for pid, ev in items:
            ev.set()
            self.account_state_changed.emit(pid, "Đã dừng", "warn")
        if items:
            self._emit_log(f"Đã dừng toàn bộ {len(items)} luồng chạy.", "warn")

    def set_sniffer_target(self, pid: int, enabled: bool) -> None:
        threading.Thread(target=self._set_sniffer_worker, args=(int(pid), bool(enabled)), daemon=True).start()

    def _set_sniffer_worker(self, pid: int, enabled: bool) -> None:
        old_pid = self._sniffer_pid
        if old_pid and old_pid != pid:
            with self._lock:
                old_pair = self._sessions.get(old_pid)
            if old_pair is not None:
                try:
                    old_pair[1].exports_sync.set_sniffer(False)
                except Exception:
                    pass
                if not self.is_running(old_pid):
                    self._detach_pid(old_pid)
            self._sniffer_pid = 0

        if not enabled or pid <= 0:
            if pid > 0:
                with self._lock:
                    pair = self._sessions.get(pid)
                if pair is not None:
                    try:
                        pair[1].exports_sync.set_sniffer(False)
                    except Exception:
                        pass
                    if not self.is_running(pid):
                        self._detach_pid(pid)
            self._sniffer_pid = 0
            self._emit_log("Đã tắt Sniffer bắt gói Snowman.", "info")
            return

        try:
            _, sc = self._get_or_attach(pid)
            sc.exports_sync.set_sniffer(True)
            self._sniffer_pid = pid
            self._emit_log(f"[PID {pid}] Đã bật Sniffer (npc_talk / C3:30 / gs_send / C2:30 / C1:0F).", "ok")
        except Exception as e:
            self._emit_log(f"[PID {pid}] Lỗi bật Sniffer: {e}", "danger")

    def _sync_party_accept_for_pid(
        self,
        pid: int,
        sc: Any,
        enabled: bool,
        allowed_names: List[str],
        only_own: bool,
    ) -> None:
        norm_names = tuple(sorted({str(n).strip().lower() for n in allowed_names if str(n).strip()}))
        cfg_key = (bool(enabled), norm_names, bool(only_own))
        with self._pt_lock:
            if self._last_pt_accept_cfg.get(pid) == cfg_key:
                return
            self._last_pt_accept_cfg[pid] = cfg_key
        try:
            sc.exports_sync.set_auto_party_accept(bool(enabled), list(norm_names), bool(only_own))
        except Exception:
            with self._pt_lock:
                self._last_pt_accept_cfg.pop(pid, None)

    def _maybe_coordinate_auto_party(self, opts: Dict[str, Any]) -> None:
        if not bool(opts.get("auto_pt_enabled", True)):
            return
        now = time.time()
        with self._pt_lock:
            if now - self._last_pt_coord_ts < 2.0:
                return
            self._last_pt_coord_ts = now
            with self._lock:
                active_pids = set(self._workers.keys())
                sessions_copy = dict(self._sessions)
            accounts = [
                dict(s)
                for p, s in self._live_snapshots.items()
                if p in active_pids
                and not s.get("disconnected")
                and not s.get("transitioning")
                and (now - float(s.get("_ts", 0.0))) <= 6.0
            ]
            busy_leaders = {p for p, ts in self._last_leader_invite_ts.items() if now - ts < 2.5}
            busy_targets = {p for p, ts in self._last_target_invite_ts.items() if now - ts < 6.0}

        if len(accounts) < 2:
            return

        actions = plan_party_invites(
            accounts,
            scope=str(opts.get("auto_pt_scope", "santa_only")),
            preferred_leader=str(opts.get("auto_pt_leader", "")),
            max_dist=float(opts.get("auto_pt_max_dist", 16)),
            busy_leader_pids=busy_leaders,
            busy_target_pids=busy_targets,
            party_groups=opts.get("party_groups"),
        )
        if not actions:
            return

        for act in actions:
            l_pid = int(act["leader_pid"])
            t_pid = int(act["target_pid"])
            l_name = str(act["leader_name"])
            t_name = str(act["target_name"])
            mid = int(act["map_id"])
            grp_tag = f"[{act['group_name']}] " if act.get("group_name") else ""
            l_pair = sessions_copy.get(l_pid)
            t_pair = sessions_copy.get(t_pid)
            if not l_pair or not t_pair:
                continue
            with self._pt_lock:
                self._last_leader_invite_ts[l_pid] = now
                self._last_target_invite_ts[t_pid] = now
            try:
                t_pair[1].exports_sync.mark_expected_party_invite(10000)
            except Exception:
                pass
            try:
                l_pair[1].exports_sync.queue_party_invite(t_name)
                self._emit_log(
                    f"[AutoPT Map {mid}] {grp_tag}{l_name} (PID {l_pid}) → mời PT {t_name} (PID {t_pid})",
                    "info",
                )
            except Exception as e:
                self._emit_log(f"[AutoPT] Lỗi gửi mời PT từ {l_name} tới {t_name}: {e}", "warn")

    def sync_party_now_async(self, pids: List[int], opts: Dict[str, Any]) -> None:
        """Kích hoạt ghép PT ngay lập tức cho các tài khoản được chọn đang đứng trong cùng map."""
        with self._pt_lock:
            if self._pt_sync_busy:
                self._emit_log("[AutoPT] Đang thực hiện ghép PT, vui lòng chờ giây lát...", "warn")
                return
            self._pt_sync_busy = True
        threading.Thread(
            target=self._sync_party_now_worker,
            args=(list(pids), dict(opts)),
            daemon=True,
        ).start()

    def _sync_party_now_worker(self, pids: List[int], opts: Dict[str, Any]) -> None:
        temp_attached: List[int] = []
        try:
            clean_pids = [int(p) for p in pids if int(p) > 0]
            if len(clean_pids) < 2:
                self._emit_log("[AutoPT] Cần chọn ít nhất 2 tài khoản để ghép PT với nhau.", "warn")
                return

            with self._pt_lock:
                self._pt_sync_pids.update(clean_pids)

            scope = str(opts.get("auto_pt_scope", "santa_only"))
            preferred_leader = str(opts.get("auto_pt_leader", ""))
            only_own = bool(opts.get("auto_pt_only_own", True))
            max_dist = float(opts.get("auto_pt_max_dist", 16))
            managed_names = list(opts.get("managed_names") or [])
            party_groups = list(opts.get("party_groups") or [])

            scripts: Dict[int, Any] = {}
            for pid in clean_pids:
                with self._lock:
                    already = pid in self._sessions
                try:
                    _, sc = self._get_or_attach(pid)
                    sc.exports_sync.enable_main_thread()
                    scripts[pid] = sc
                    if not already:
                        temp_attached.append(pid)
                except Exception as e:
                    self._emit_log(f"[AutoPT] Không thể gắn Frida vào PID {pid}: {e}", "warn")

            if len(scripts) < 2:
                self._emit_log("[AutoPT] Không đủ 2 tài khoản kết nối được để ghép PT.", "warn")
                return

            total_sent = 0
            for round_idx in range(4):
                snaps: List[Dict[str, Any]] = []
                names_in_sync = list(managed_names)
                for pid, sc in list(scripts.items()):
                    try:
                        snap = sc.exports_sync.snapshot()
                        snap["pid"] = pid
                        if snap.get("ok"):
                            snaps.append(snap)
                            self.account_snapshot_updated.emit(pid, snap)
                            nm = str(snap.get("player", "") or "").strip()
                            if nm:
                                names_in_sync.append(nm)
                    except Exception:
                        continue

                for snap in snaps:
                    pid = int(snap["pid"])
                    mid = int(snap.get("mapId", -1))
                    sc = scripts.get(pid)
                    if sc is not None:
                        elig = is_map_eligible_for_auto_pt(mid, scope)
                        allowed_for_pid = resolve_allowed_party_names(
                            str(snap.get("player", "") or ""),
                            names_in_sync,
                            party_groups,
                        )
                        self._sync_party_accept_for_pid(pid, sc, elig, allowed_for_pid, only_own)

                actions = plan_party_invites(
                    snaps,
                    scope=scope,
                    preferred_leader=preferred_leader,
                    max_dist=max_dist,
                    party_groups=party_groups,
                )
                if not actions:
                    if round_idx == 0:
                        self._emit_log(
                            "[AutoPT] Không có cặp tài khoản nào cần mời PT (đã cùng PT, khác nhóm/map, chưa ở map hợp lệ hoặc đứng cách xa nhau).",
                            "info",
                        )
                    break

                for act in actions:
                    l_sc = scripts.get(int(act["leader_pid"]))
                    t_sc = scripts.get(int(act["target_pid"]))
                    if not l_sc or not t_sc:
                        continue
                    grp_tag = f"[{act['group_name']}] " if act.get("group_name") else ""
                    try:
                        t_sc.exports_sync.mark_expected_party_invite(10000)
                    except Exception:
                        pass
                    try:
                        l_sc.exports_sync.queue_party_invite(str(act["target_name"]))
                        total_sent += 1
                        self._emit_log(
                            f"[AutoPT Map {act['map_id']}] {grp_tag}{act['leader_name']} → mời PT {act['target_name']}",
                            "ok",
                        )
                    except Exception as e:
                        self._emit_log(f"[AutoPT] Lỗi mời {act['target_name']}: {e}", "warn")

                time.sleep(1.8)

            # Đọc lại snapshot cuối cùng để cập nhật cột Party trên bảng
            for pid, sc in list(scripts.items()):
                try:
                    snap = sc.exports_sync.snapshot()
                    snap["pid"] = pid
                    if snap.get("ok"):
                        self.account_snapshot_updated.emit(pid, snap)
                except Exception:
                    pass

            if total_sent > 0:
                self._emit_log(f"[AutoPT] Hoàn tất đợt ghép PT nhanh (đã gửi {total_sent} lời mời).", "ok")
        finally:
            for pid in temp_attached:
                if not self.is_running(pid) and self._sniffer_pid != pid:
                    self._detach_pid(pid)
            with self._pt_lock:
                self._pt_sync_pids.difference_update(pids)
                self._pt_sync_busy = False

    def trim_ram_now_async(self, pids: List[int]) -> None:
        """Dọn RAM tức thì (IL2CPP GC nếu đã attach + Win32 EmptyWorkingSet) cho các tiến trình MEGAMU."""
        threading.Thread(target=self._trim_ram_now_worker, args=(list(pids),), daemon=True).start()

    def _trim_ram_now_worker(self, pids: List[int]) -> None:
        clean_pids = [int(p) for p in pids if int(p) > 0]
        if not clean_pids:
            self._emit_log("[EcoRAM] Không có tiến trình MEGAMU nào để dọn RAM.", "warn")
            return
        with self._lock:
            sessions_copy = dict(self._sessions)
        gc_triggered = 0
        for pid in clean_pids:
            pair = sessions_copy.get(pid)
            if pair is not None:
                try:
                    pair[1].exports_sync.queue_gc_collect()
                    gc_triggered += 1
                except Exception:
                    pass
        if gc_triggered > 0:
            time.sleep(0.2)

        total_before = 0.0
        total_after = 0.0
        ok_cnt = 0
        for pid in clean_pids:
            ok, b_mb, a_mb = trim_process_working_set(pid)
            total_before += b_mb
            total_after += a_mb
            if ok:
                ok_cnt += 1
        freed = max(0.0, total_before - total_after)
        self._emit_log(
            f"[EcoRAM] Đã dọn RAM {ok_cnt}/{len(clean_pids)} acc MEGAMU: "
            f"{total_before / 1024.0:.2f} GB → {total_after / 1024.0:.2f} GB "
            f"(giải phóng {freed / 1024.0:.2f} GB).",
            "ok",
        )
        self.ram_trimmed.emit()

    def _enter_santa_worker(
        self,
        pid: int,
        stop_ev: threading.Event,
        options_provider,
    ) -> None:
        player_label = f"PID {pid}"
        sc = None
        applied_eco_fps: Optional[int] = None
        try:
            if stop_ev.is_set():
                return
            self.account_state_changed.emit(pid, "Đang gắn Frida...", "info")
            _, sc = self._get_or_attach(pid)
            sc.exports_sync.enable_main_thread()

            attempt = 0
            last_move_ev_ts = 0.0
            last_move_lor_ts = 0.0
            last_reset_cmd_ts = 0.0
            last_add_pt_ts = 0.0
            last_walk_ts = 0.0
            last_talk_ts = 0.0
            last_santa_walk_ts = 0.0
            last_lor_walk_ts = 0.0
            last_helper_ts = 0.0
            last_ram_trim_ts = 0.0
            applied_eco_fps: Optional[int] = None
            last_santa_confirm_watch: Optional[bool] = None

            last_santa_target: Optional[Tuple[int, int]] = None
            last_lor_target: Optional[Tuple[int, int]] = None
            last_pos: Tuple[int, int] = (-1, -1)
            last_pos_change_ts = time.time()
            last_level: Optional[int] = None
            last_mid: Optional[int] = None
            last_phase: Optional[str] = None
            post_reset_until = 0.0

            stand_idx = 0
            santa_stall_cnt = 0
            lor_stall_cnt = 0
            leave_santa_attempts = 0
            reset_attempts = 0
            stopped_for_snowman = False
            santa_arrived = False
            lor_arrived = False
            announced_santa_entry = False

            def _sync_dynamic_fps(want_eco: bool, fps_lim: int) -> None:
                nonlocal applied_eco_fps
                if want_eco:
                    if applied_eco_fps != fps_lim:
                        try:
                            sc.exports_sync.queue_set_eco_fps(fps_lim)
                            applied_eco_fps = fps_lim
                        except Exception:
                            pass
                elif applied_eco_fps is not None:
                    try:
                        sc.exports_sync.queue_restore_fps()
                    except Exception:
                        pass
                    applied_eco_fps = None

            def _sync_santa_confirm_watch(want_watch: bool) -> None:
                nonlocal last_santa_confirm_watch
                if last_santa_confirm_watch == want_watch:
                    return
                try:
                    sc.exports_sync.set_auto_confirm_santa(bool(want_watch))
                    last_santa_confirm_watch = bool(want_watch)
                except Exception:
                    pass

            while not stop_ev.is_set():
                snap = sc.exports_sync.snapshot()
                if stop_ev.is_set():
                    break
                snap["pid"] = pid
                if not snap.get("ok"):
                    self.account_state_changed.emit(pid, f"Lỗi đọc game: {snap.get('error')}", "danger")
                    if stop_ev.wait(1.0):
                        break
                    continue

                self.account_snapshot_updated.emit(pid, snap)
                pname = snap.get("player") or f"PID {pid}"
                player_label = f"{pname} ({pid})"

                opts = options_provider(pname)
                mid_cur = int(snap.get("mapId", -1))
                snap_copy = dict(snap)
                snap_copy["_ts"] = time.time()
                with self._pt_lock:
                    self._live_snapshots[pid] = snap_copy
                    live_names = [
                        str(s.get("player", "") or "").strip()
                        for s in self._live_snapshots.values()
                        if s.get("player")
                    ]
                managed_names = list(opts.get("managed_names") or []) + live_names
                party_groups = list(opts.get("party_groups") or [])
                auto_pt_enabled = bool(opts.get("auto_pt_enabled", True))
                auto_pt_scope = str(opts.get("auto_pt_scope", "santa_only"))
                auto_pt_only_own = bool(opts.get("auto_pt_only_own", True))
                pt_accept_on = auto_pt_enabled and is_map_eligible_for_auto_pt(mid_cur, auto_pt_scope)
                allowed_pt_names = resolve_allowed_party_names(pname, managed_names, party_groups)
                self._sync_party_accept_for_pid(pid, sc, pt_accept_on, allowed_pt_names, auto_pt_only_own)
                if auto_pt_enabled:
                    self._maybe_coordinate_auto_party(opts)
                auto_move_ev = bool(opts.get("auto_move_ev", True))
                ev_cmd = str(opts.get("ev_cmd", "/m ev"))
                ev_target_map = int(
                    opts.get(
                        "ev_target_map",
                        EVENT_SQUARE_NORMAL_MAP if ev_cmd.strip().lower() == "/m ev" else EVENT_SQUARE_MASTER_MAP,
                    )
                )
                auto_confirm_yes = bool(opts.get("auto_confirm_yes", True))
                retry_ms = max(400, int(opts.get("retry_ms", 1200)))
                enable_santa_dest = bool(opts.get("enable_santa_dest", True))
                hold_santa_dest = bool(opts.get("hold_santa_dest", True))
                auto_helper_in_santa = bool(opts.get("auto_helper_in_santa", True))
                dest_x = int(opts.get("santa_dest_x", 205))
                dest_y = int(opts.get("santa_dest_y", 25))
                tol = max(1, int(opts.get("santa_tolerance", 2)))

                auto_reset_cycle = bool(opts.get("auto_reset_cycle", True))
                reset_level_mode = str(opts.get("reset_level_mode", "auto_table"))
                fixed_reset_lv = max(1, int(opts.get("reset_level", 400)))
                custom_reset_lv = opts.get("custom_reset_level")
                return_santa_lv = max(1, int(opts.get("return_santa_level", 10)))
                lor_x = int(opts.get("lorencia_x", 70))
                lor_y = int(opts.get("lorencia_y", 147))
                lor_tol = max(1, int(opts.get("lorencia_tolerance", 3)))

                auto_add_point = bool(opts.get("auto_add_point", True))
                min_add_points = max(1, int(opts.get("min_add_points", 5)))
                stat_mode = str(opts.get("stat_mode", "auto_class"))
                stat_ratio = opts.get("stat_ratio") or DEFAULT_CONFIG["stat_ratio"]

                eco_fps_enabled = bool(opts.get("eco_fps_enabled", True))
                eco_fps_limit = max(5, min(60, int(opts.get("eco_fps_limit", 15))))
                eco_ram_trim_enabled = bool(opts.get("eco_ram_trim_enabled", True))
                eco_ram_trim_sec = max(15, int(opts.get("eco_ram_trim_sec", 60)))

                mid = int(snap.get("mapId", -1))
                px = int(snap.get("x", -1))
                py = int(snap.get("y", -1))
                level = int(snap.get("level", 0))
                class_id = int(snap.get("classId", -1))
                points = int(snap.get("points", 0))
                resets = int(snap.get("resets", -1))
                tbl_req_lv = int(snap.get("nextResetReqLevel", 0))
                helper_active = bool(snap.get("helperActive", False))
                am_working = bool(snap.get("autoMoveWorking", False))
                transitioning = bool(snap.get("transitioning", False))
                last_dlg_confirm_age_ms = int(snap.get("lastDialogConfirmAgeMs", 999999) or 999999)
                snowman = snap.get("snowman")
                dialogs = snap.get("dialogs") or []

                eff_reset_lv, _ = resolve_effective_reset_level(
                    custom_reset_level=custom_reset_lv,
                    reset_level_mode=reset_level_mode,
                    tbl_req_lv=tbl_req_lv,
                    fixed_reset_lv=fixed_reset_lv,
                )

                now = time.time()

                # Khi đổi map: xóa bộ đếm chạy/kẹt cũ để lệnh di chuyển đầu tiên trên map mới đi NGAY LẬP TỨC!
                if last_mid is not None and mid != last_mid:
                    last_santa_walk_ts = 0.0
                    last_lor_walk_ts = 0.0
                    last_walk_ts = 0.0
                    last_talk_ts = 0.0
                    santa_stall_cnt = 0
                    lor_stall_cnt = 0
                    stand_idx = 0
                    attempt = 0
                    reset_attempts = 0
                    stopped_for_snowman = False
                    last_pos = (-1, -1)
                    last_pos_change_ts = now
                last_mid = mid

                if (px, py) != last_pos:
                    last_pos = (px, py)
                    last_pos_change_ts = now

                if snap.get("disconnected"):
                    _sync_santa_confirm_watch(False)
                    self.account_state_changed.emit(pid, "Mất kết nối — chờ game tự kết nối lại...", "danger")
                    if stop_ev.wait(1.5):
                        break
                    continue

                # Bảo vệ chuyển Map / chuyển Sub-Server (SceneHandler.IsLoadingScene/IsLoadingWorld / MapServerMove):
                # Nâng lại FPS gốc để Unity load WorldMesh nhanh & tuyệt đối không bắn gói Move/Chat/GC lúc đang load map!
                if transitioning or level <= 0 or mid < 0:
                    _sync_dynamic_fps(False, eco_fps_limit)
                    _sync_santa_confirm_watch(False)
                    st_msg = (
                        "Đang chuyển Sub-Server (MapServerMove)..."
                        if snap.get("mapServerMoving")
                        else "Đang tải bản đồ / nhân vật (chờ ổn định)..."
                    )
                    self.account_state_changed.emit(pid, st_msg, "warn")
                    if stop_ev.wait(0.35):
                        break
                    continue

                # Phát hiện vừa Reset xong (level tụt xuống 1)
                if last_level is not None and last_level > 10 and level <= 2:
                    rs_str = f"RS {resets}" if resets >= 0 else "RS+"
                    self._emit_log(
                        f"[{player_label}] 🎉 Xác nhận Reset thành công! ({rs_str}, Lv {level}, Point dư: {points}). Bắt đầu cộng point & cày lên Lv {return_santa_lv}!",
                        "ok",
                    )
                    post_reset_until = now + 1.2
                    leave_santa_attempts = 0
                    reset_attempts = 0
                    santa_arrived = False
                    lor_arrived = False
                    lor_stall_cnt = 0
                    santa_stall_cnt = 0
                    announced_santa_entry = False
                last_level = level

                phase = decide_cycle_phase(
                    auto_reset_cycle=auto_reset_cycle,
                    level=level,
                    eff_reset_level=eff_reset_lv,
                    return_santa_level=return_santa_lv,
                )

                if last_phase is not None and phase != last_phase:
                    last_pos_change_ts = now
                    santa_stall_cnt = 0
                    lor_stall_cnt = 0
                    stopped_for_snowman = False
                last_phase = phase

                # Dynamic Eco FPS: chỉ giảm FPS khi đã ổn định tại bãi farm (tránh làm chậm load map / đi bộ / vào Santa 4x!)
                settled_farming = (
                    (phase == "santa" and mid == SANTA_TOWN_MAP and santa_arrived and (helper_active or not auto_helper_in_santa))
                    or (phase == "lorencia_leveling" and mid == LORENCIA_MAP and lor_arrived and helper_active)
                )
                _sync_dynamic_fps(
                    should_apply_eco_fps(
                        eco_fps_enabled=eco_fps_enabled,
                        transitioning=transitioning,
                        settled_farming=settled_farming,
                    ),
                    eco_fps_limit,
                )

                # Chỉ dọn RAM (GC + WorkingSet) khi ĐÃ ỔN ĐỊNH TẠI BÃI FARM (tuyệt đối không dọn lúc vừa reset hoặc đang chuyển map)
                if eco_ram_trim_enabled and settled_farming and (now - last_ram_trim_ts >= eco_ram_trim_sec):
                    last_ram_trim_ts = now
                    try:
                        sc.exports_sync.queue_gc_collect()
                    except Exception:
                        pass
                    trim_process_working_set(pid)
                    self.ram_trimmed.emit()

                # Bật tự bấm YES trên MainThread (80ms) khi đang ở Event Square vào Santa
                _sync_santa_confirm_watch(
                    bool(auto_confirm_yes and phase == "santa" and mid in EVENT_SQUARE_MAPS)
                )

                # ── TỰ ĐỘNG CỘNG POINT (/f /a /v /e /c) KHI CÓ ĐIỂM DƯ ────────
                # Chỉ cộng tại bãi farm (Map 0 lúc cày Lv / Map 62 Santa); không spam trong EV hoặc lúc sắp Reset
                if (
                    should_auto_add_points(
                        phase=phase,
                        map_id=mid,
                        auto_add_point=auto_add_point,
                        points=points,
                        min_add_points=min_add_points,
                        transitioning=transitioning,
                    )
                    and (now - last_add_pt_ts >= 6.0)
                ):
                    cls_label, alloc = compute_stat_allocation(points, class_id, stat_mode, stat_ratio)
                    cmds = build_stat_chat_commands(alloc)
                    if cmds:
                        last_add_pt_ts = now
                        sc.exports_sync.queue_chats(cmds)
                        desc = ", ".join(f"{k.upper()}+{v}" for k, v in alloc.items() if v > 0)
                        self._emit_log(
                            f"[{player_label}] ⭐ Auto Cộng Point [{cls_label}]: +{points} pts ({desc})",
                            "ok",
                        )

                # ================================================================
                # PHASE 1: ĐẠT MỐC RESET → RỜI SANTA/EVENT → LORENCIA → /reset
                # ================================================================
                if phase == "need_reset":
                    santa_arrived = False
                    lor_arrived = False
                    announced_santa_entry = False

                    # Luôn tắt MuHelper trước khi chuyển map hoặc /reset (có cooldown >= 2.0s chống spam BF:51)
                    if helper_active:
                        if now - last_helper_ts >= 2.0:
                            last_helper_ts = now
                            sc.exports_sync.queue_helper(False)
                            sc.exports_sync.queue_stop_move()
                        self.account_state_changed.emit(
                            pid,
                            f"[AutoRS Lv {level}/{eff_reset_lv}] Đang tắt MuHelper để về Lorencia...",
                            "warn",
                        )
                        if stop_ev.wait(0.45):
                            break
                        continue

                    if mid != LORENCIA_MAP:
                        # Chỉ dùng lệnh /m lorencia hợp lệ ưu tiên đầu hàng đợi (xóa stat chat tồn đọng, không bắn C1:D0:0A)
                        move_lor_interval = 6.0 if leave_santa_attempts >= 3 else 4.0
                        if now - last_move_lor_ts >= move_lor_interval:
                            last_move_lor_ts = now
                            sc.exports_sync.queue_stop_move()
                            if mid == SANTA_TOWN_MAP:
                                leave_santa_attempts += 1
                            self._emit_log(
                                f"[{player_label}] [AutoRS Lv {level}/{eff_reset_lv}] Đang ở Map {mid} → gửi /m lorencia để Reset",
                                "info",
                            )
                            sc.exports_sync.queue_priority_chat("/m lorencia")
                        self.account_state_changed.emit(
                            pid,
                            f"[AutoRS Lv {level}/{eff_reset_lv}] Đang về Lorencia (/m lorencia)...",
                            "warn",
                        )
                        if stop_ev.wait(0.55):
                            break
                        continue

                    # Đã ở Lorencia (Map 0) → xác nhận popup nếu có & gửi /reset ưu tiên đầu hàng đợi
                    leave_santa_attempts = 0
                    if auto_confirm_yes and dialogs:
                        for d in dialogs:
                            low = f"{d.get('title','')} {d.get('msg','')}".lower()
                            if "reset" in low and not any(b in low for b in ("disconnect", "connect", "kết nối", "party", "guild")):
                                sc.exports_sync.queue_confirm_dialog()
                                break
                    if now - last_reset_cmd_ts >= 3.8:
                        last_reset_cmd_ts = now
                        reset_attempts += 1
                        sc.exports_sync.queue_stop_move()
                        sc.exports_sync.queue_priority_chat("/reset")
                        if reset_attempts >= 3:
                            self._emit_log(
                                f"[{player_label}] ⚠ Đã gửi /reset lần {reset_attempts} tại Lorencia nhưng Lv vẫn {level}/{eff_reset_lv} (kiểm tra mốc RS thật / Zen / cooldown)!",
                                "warn",
                            )
                        else:
                            self._emit_log(
                                f"[{player_label}] ⚡ Đã ở Lorencia (Lv {level}/{eff_reset_lv}) → gửi /reset (lần {reset_attempts})!",
                                "ok",
                            )
                    self.account_state_changed.emit(
                        pid,
                        f"[AutoRS] Đã gửi /reset tại Lorencia (Lv {level}/{eff_reset_lv} • lần {reset_attempts})...",
                        "warn" if reset_attempts >= 3 else "ok",
                    )
                    if stop_ev.wait(0.55):
                        break
                    continue

                # ================================================================
                # PHASE 2: SAU RESET (Lv 1 → return_santa_lv) → CÀY TẠI LORENCIA
                # ================================================================
                if phase == "lorencia_leveling":
                    santa_arrived = False
                    announced_santa_entry = False
                    leave_santa_attempts = 0
                    reset_attempts = 0

                    if now < post_reset_until:
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia] Chờ ổn định sau Reset & cộng point (Lv {level}/{return_santa_lv})...",
                            "info",
                        )
                        if stop_ev.wait(0.35):
                            break
                        continue

                    if mid != LORENCIA_MAP:
                        if helper_active:
                            if now - last_helper_ts >= 2.0:
                                last_helper_ts = now
                                sc.exports_sync.queue_helper(False)
                                sc.exports_sync.queue_stop_move()
                            if stop_ev.wait(0.45):
                                break
                            continue
                        if now - last_move_lor_ts >= 4.0:
                            last_move_lor_ts = now
                            sc.exports_sync.queue_priority_chat("/m lorencia")
                            self._emit_log(
                                f"[{player_label}] [Cày Lv {level}/{return_santa_lv}] Về Lorencia (/m lorencia)...",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Cày Lv {level}/{return_santa_lv}] Đang về Lorencia...",
                            "info",
                        )
                        if stop_ev.wait(0.55):
                            break
                        continue

                    dist_lor = math.hypot(px - lor_x, py - lor_y) if (px >= 0 and py >= 0) else 999.0
                    lor_leash = max(lor_tol + 10, 14) if (lor_arrived and helper_active) else max(2, lor_tol)

                    if dist_lor <= lor_leash:
                        lor_stall_cnt = 0
                        if not lor_arrived:
                            lor_arrived = True
                            last_lor_target = (lor_x, lor_y)
                            sc.exports_sync.queue_stop_move()
                            self._emit_log(
                                f"[{player_label}] [Lorencia] Đã tới bãi ({lor_x},{lor_y}) [hiện ({px},{py})]. Bật MuHelper cày lên Lv {return_santa_lv}!",
                                "ok",
                            )
                            if stop_ev.wait(0.15):
                                break
                        if not helper_active and (now - last_helper_ts >= 2.0):
                            last_helper_ts = now
                            sc.exports_sync.queue_helper(True)
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia] Cày Lv {level}/{return_santa_lv} tại ({px},{py}) • Helper {'BẬT' if helper_active else 'đang bật'}",
                            "ok",
                        )
                        if stop_ev.wait(0.55):
                            break
                        continue
                    else:
                        lor_arrived = False
                        if helper_active:
                            if now - last_helper_ts >= 2.0:
                                last_helper_ts = now
                                sc.exports_sync.queue_helper(False)
                            if stop_ev.wait(0.45):
                                break
                            continue
                        target_changed = (last_lor_target != (lor_x, lor_y))
                        stalled = (now - last_pos_change_ts >= 1.8)
                        need_dispatch = (
                            target_changed
                            or last_lor_walk_ts == 0.0
                            or (not am_working and (now - last_lor_walk_ts >= 1.1))
                            or (stalled and (now - last_lor_walk_ts >= 1.9))
                        )
                        if need_dispatch:
                            if stalled and last_lor_walk_ts > 0.0:
                                lor_stall_cnt += 1
                            elif target_changed:
                                lor_stall_cnt = 0
                            mv_lx, mv_ly = pick_move_target_with_stall_offset(lor_x, lor_y, lor_stall_cnt, lor_tol)
                            last_lor_walk_ts = now
                            last_lor_target = (lor_x, lor_y)
                            sc.exports_sync.queue_move(mv_lx, mv_ly, True)
                            self._emit_log(
                                f"[{player_label}] [Lorencia Lv {level}/{return_santa_lv}] Chạy ra bãi ({mv_lx},{mv_ly}) [cách {dist_lor:.1f} ô]",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia Lv {level}/{return_santa_lv}] Chạy tới ({lor_x},{lor_y}) • cách {dist_lor:.1f} ô",
                            "info",
                        )

                    if stop_ev.wait(0.35):
                        break
                    continue

                # ================================================================
                # PHASE 3: VÀO MAP SANTA (62) + FIX TỌA ĐỘ + BẬT MUHELPER FARM
                # ================================================================
                lor_arrived = False
                leave_santa_attempts = 0
                reset_attempts = 0

                # ── PHASE 3B: ĐÃ Ở TRONG MAP 62 (SANTA TOWN) ─────────────────
                if mid == SANTA_TOWN_MAP:
                    stopped_for_snowman = False
                    if not announced_santa_entry:
                        announced_santa_entry = True
                        santa_arrived = False
                        santa_stall_cnt = 0
                        last_santa_walk_ts = 0.0
                        last_santa_target = None
                        self._emit_log(f"[{player_label}] Đã vào Santa Town (Map 62) tại ({px},{py})!", "ok")

                    if not enable_santa_dest:
                        santa_arrived = True
                        if auto_helper_in_santa and not helper_active and (now - last_helper_ts >= 2.0):
                            last_helper_ts = now
                            sc.exports_sync.queue_helper(True)
                        if not auto_reset_cycle:
                            self.account_state_changed.emit(pid, "THÀNH CÔNG — Đã vào Santa Town (Map 62)!", "ok")
                            break
                        self.account_state_changed.emit(
                            pid,
                            f"[Map 62] Farm Lv {level}/{eff_reset_lv} • Helper {'BẬT' if helper_active else 'TẮT'}",
                            "ok",
                        )
                        if stop_ev.wait(0.65):
                            break
                        continue

                    dist_dest = math.hypot(px - dest_x, py - dest_y) if (px >= 0 and py >= 0) else 999.0
                    # Khi MuHelper đang đánh quái trong Map 62, cho phép biên độ 5 ô (hoặc tol nếu lớn hơn) để không giằng co với MuHelper
                    active_leash = max(tol, 5) if (santa_arrived and auto_helper_in_santa and helper_active) else tol

                    if dist_dest <= active_leash:
                        santa_stall_cnt = 0
                        if not santa_arrived:
                            santa_arrived = True
                            last_santa_target = (dest_x, dest_y)
                            sc.exports_sync.queue_stop_move()
                            self._emit_log(
                                f"[{player_label}] [Map 62] Đã tới bãi ({dest_x},{dest_y}) [hiện ({px},{py})].",
                                "ok",
                            )
                            if stop_ev.wait(0.15):
                                break

                        if auto_helper_in_santa and not helper_active and (now - last_helper_ts >= 2.0):
                            last_helper_ts = now
                            sc.exports_sync.queue_helper(True)
                            self._emit_log(
                                f"[{player_label}] [Map 62] Kích hoạt MuHelper farm tại ({dest_x},{dest_y}) (mốc RS: Lv {eff_reset_lv}).",
                                "ok",
                            )

                        if not hold_santa_dest and not auto_reset_cycle:
                            self.account_state_changed.emit(
                                pid,
                                f"THÀNH CÔNG — Đã tới ({dest_x},{dest_y}) trong Santa!",
                                "ok",
                            )
                            break

                        rs_txt = f"Lv {level}/{eff_reset_lv}" if auto_reset_cycle else f"Lv {level}"
                        h_txt = "Helper BẬT" if helper_active else ("đang bật Helper" if auto_helper_in_santa else "Helper TẮT")
                        self.account_state_changed.emit(
                            pid,
                            f"[Map 62] {rs_txt} • Giữ ({dest_x},{dest_y}) • {h_txt}",
                            "ok",
                        )
                        if stop_ev.wait(0.65):
                            break
                        continue
                    else:
                        santa_arrived = False
                        if helper_active:
                            if now - last_helper_ts >= 2.0:
                                last_helper_ts = now
                                sc.exports_sync.queue_helper(False)
                            self.account_state_changed.emit(
                                pid,
                                f"[Map 62] Đang tắt Helper để kéo về ({dest_x},{dest_y})...",
                                "info",
                            )
                            if stop_ev.wait(0.45):
                                break
                            continue
                        target_changed = (last_santa_target != (dest_x, dest_y))
                        stalled = (now - last_pos_change_ts >= 1.8)
                        need_dispatch = (
                            target_changed
                            or last_santa_walk_ts == 0.0
                            or (not am_working and (now - last_santa_walk_ts >= 1.1))
                            or (stalled and (now - last_santa_walk_ts >= 1.9))
                        )
                        if need_dispatch:
                            if stalled and last_santa_walk_ts > 0.0:
                                santa_stall_cnt += 1
                            elif target_changed:
                                santa_stall_cnt = 0
                            mv_sx, mv_sy = pick_move_target_with_stall_offset(dest_x, dest_y, santa_stall_cnt, tol)
                            last_santa_walk_ts = now
                            last_santa_target = (dest_x, dest_y)
                            sc.exports_sync.queue_move(mv_sx, mv_sy, True)
                            self._emit_log(
                                f"[{player_label}] [Map 62] Ra bãi → ({mv_sx},{mv_sy}) [hiện ({px},{py}), cách {dist_dest:.1f} ô]",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Map 62] Đang chạy ra bãi ({dest_x},{dest_y}) • cách {dist_dest:.1f} ô",
                            "info",
                        )

                    if stop_ev.wait(0.35):
                        break
                    continue

                announced_santa_entry = False
                santa_arrived = False
                last_santa_target = None

                # Tắt MuHelper nếu đang bật ở map ngoài trước khi /m ev vào Santa (có cooldown chống spam BF:51)
                if helper_active:
                    if now - last_helper_ts >= 2.0:
                        last_helper_ts = now
                        sc.exports_sync.queue_helper(False)
                        sc.exports_sync.queue_stop_move()
                    self.account_state_changed.emit(pid, "Đang tắt MuHelper để về Event Square...", "info")
                    if stop_ev.wait(0.45):
                        break
                    continue

                # ── PHASE 3A: KIỂM TRA POPUP ĐANG MỞ (TRÁNH SPAM C3:30 KHI ĐANG CHỜ YES/TELEPORT) ──
                has_confirmable_dialog = False
                if auto_confirm_yes and dialogs:
                    for d in dialogs:
                        low = f"{d.get('title','')} {d.get('msg','')}".lower()
                        if not any(
                            bad in low
                            for bad in (
                                "leave",
                                "quit",
                                "sair",
                                "rời",
                                "thoát",
                                "thoat",
                                "kết nối",
                                "ket noi",
                                "connect",
                                "conex",
                                "guild",
                                "party",
                                "tổ đội",
                                "to doi",
                                "nhóm",
                                "grupo",
                            )
                        ):
                            has_confirmable_dialog = True
                            self.account_state_changed.emit(pid, "Đang xác nhận hộp thoại YES vào Santa...", "info")
                            sc.exports_sync.queue_confirm_dialog()
                            break

                # ── PHASE 3A1: VỀ ĐÚNG EVENT SQUARE CỦA PARTY (MAP 40 / 65) ──
                need_ev_warp = (mid != ev_target_map) if auto_move_ev else (mid not in EVENT_SQUARE_MAPS)
                if need_ev_warp:
                    stopped_for_snowman = False
                    if not auto_move_ev:
                        self.account_state_changed.emit(pid, f"Đang ở Map {mid} — hãy về Event Square!", "warn")
                        if stop_ev.wait(1.0):
                            break
                        continue
                    if now - last_move_ev_ts >= 4.0:
                        last_move_ev_ts = now
                        sc.exports_sync.queue_stop_move()
                        ev_label = (
                            "Event Square [M] (Map 65)"
                            if ev_target_map == EVENT_SQUARE_MASTER_MAP
                            else "Event Square (Map 40)"
                        )
                        self.account_state_changed.emit(pid, f"Đang gửi {ev_cmd} → {ev_label}...", "info")
                        self._emit_log(
                            f"[{player_label}] Đủ Lv {level} (Map {mid}) → gửi {ev_cmd} về {ev_label}",
                            "info",
                        )
                        sc.exports_sync.queue_priority_chat(ev_cmd)
                    if stop_ev.wait(0.55):
                        break
                    continue

                # Nếu đang có popup YES mở hoặc vừa bấm YES (< 1.5s) → chờ server dịch chuyển sang Map 62, không spam thêm C3:30!
                if has_confirmable_dialog or last_dlg_confirm_age_ms < 1500:
                    self.account_state_changed.emit(pid, "Đã bấm YES — đang chờ vào Santa Town (Map 62)...", "ok")
                    if stop_ev.wait(0.2):
                        break
                    continue

                # ── PHASE 3A2: ĐI SÁT SNOWMAN (467) TẠI (225, 25) & DỪNG HẲN TRƯỚC KHI TALK ────────
                tx = int(snowman["x"]) if snowman else SNOWMAN_DEFAULT_X
                ty = int(snowman["y"]) if snowman else SNOWMAN_DEFAULT_Y
                dist = math.hypot(px - tx, py - ty) if (px >= 0 and py >= 0) else 999.0

                if not snowman or dist > 2.9:
                    stopped_for_snowman = False
                    stand_candidates = [
                        (tx, max(1, ty - 1)),
                        (min(254, tx + 1), max(1, ty - 1)),
                        (max(1, tx - 1), max(1, ty - 1)),
                        (tx, max(1, ty - 2)),
                        (min(254, tx + 1), ty),
                        (max(1, tx - 1), ty),
                    ]
                    stalled = (now - last_pos_change_ts >= 1.6)
                    need_walk = (
                        last_walk_ts == 0.0
                        or (not am_working and (now - last_walk_ts >= 1.0))
                        or (stalled and (now - last_walk_ts >= 1.6))
                    )
                    if need_walk:
                        if stalled and last_walk_ts > 0.0:
                            stand_idx = (stand_idx + 1) % len(stand_candidates)
                        stand_x, stand_y = stand_candidates[stand_idx]
                        last_walk_ts = now
                        sc.exports_sync.queue_move(stand_x, stand_y, True)
                        self._emit_log(
                            f"[{player_label}] Di chuyển sát Snowman ({stand_x},{stand_y}) [hiện ({px},{py}), cách {dist:.1f} ô]",
                            "info",
                        )
                    self.account_state_changed.emit(pid, f"Đang đi tới Snowman ({tx},{ty}) • cách {dist:.1f} ô", "info")
                    if stop_ev.wait(0.28):
                        break
                    continue

                # Đã áp sát Snowman (<= 2.9 ô): dừng hẳn di chuyển & chờ 150ms đồng bộ tọa độ server để C3:30 ăn ngay phát đầu!
                if am_working or not stopped_for_snowman:
                    stopped_for_snowman = True
                    sc.exports_sync.queue_stop_move()
                    if stop_ev.wait(0.15):
                        break
                    continue

                # ── PHASE 3A3: GỬI C3:30 TRỰC TIẾP SNOWMAN (467) (ĐỒNG BỘ COOLDOWN >= 1250ms) ─
                effective_talk_ms = max(retry_ms, 1250)
                if (now - last_talk_ts) * 1000.0 >= effective_talk_ms:
                    last_talk_ts = now
                    attempt += 1
                    self.account_state_changed.emit(pid, f"Đang gọi Snowman (467) C3:30 • lần {attempt}", "info")
                    self._emit_log(
                        f"[{player_label}] Gọi Snowman (cls=467, key={snowman.get('key')}, pos=({tx},{ty}), cách {dist:.1f} ô) [lần {attempt}]",
                        "info",
                    )
                    sc.exports_sync.queue_talk_snowman(str(snowman.get("ptr", "")))

                if stop_ev.wait(0.18):
                    break

        except Exception as e:
            if not stop_ev.is_set():
                self.account_state_changed.emit(pid, f"Lỗi: {e}", "danger")
                self._emit_log(f"[{player_label}] Lỗi worker: {e}", "danger")
        finally:
            if sc is not None:
                try:
                    sc.exports_sync.set_auto_confirm_santa(False)
                except Exception:
                    pass
                if applied_eco_fps is not None:
                    try:
                        sc.exports_sync.queue_restore_fps()
                        time.sleep(0.12)
                    except Exception:
                        pass
            with self._lock:
                if self._workers.get(pid) is stop_ev:
                    self._workers.pop(pid, None)
            with self._pt_lock:
                self._live_snapshots.pop(pid, None)
                self._last_pt_accept_cfg.pop(pid, None)
                in_pt_sync = pid in self._pt_sync_pids
            if self._sniffer_pid != pid and not in_pt_sync:
                self._detach_pid(pid)

    def shutdown_all(self) -> None:
        self.stop_all()
        with self._lock:
            pids = list(self._sessions.keys())
        for pid in pids:
            self._detach_pid(pid)


def make_chip(label: str, value: str, tone: str = "info") -> tuple[QFrame, QLabel]:
    frame = QFrame()
    frame.setProperty("metricChip", True)
    frame.setProperty("tone", tone)
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(10, 4, 10, 4)
    lay.setSpacing(6)
    l1 = QLabel(label)
    l1.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
    l2 = QLabel(value)
    l2.setStyleSheet("color: #f8fafc; font-size: 11px; font-weight: 700;")
    lay.addWidget(l1)
    lay.addWidget(l2)
    return frame, l2


class SnowmanSantaWindow(QMainWindow):
    TAB_OPS = 0
    TAB_SETTINGS = 1
    TAB_LOGS = 2
    LOG_SUB_TEXT = 0
    LOG_SUB_PKT = 1

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"MEGAMU Santa Auto v{APP_VERSION} — Multi-Party + Snowman (467) + Auto Reset (Qt6)")
        for ico_cand in (BASE_DIR / "megamu_dashboard_icon.ico", BUNDLE_DIR / "megamu_dashboard_icon.ico"):
            if ico_cand.exists():
                self.setWindowIcon(QIcon(str(ico_cand)))
                break
        self.resize(1380, 840)
        self.setMinimumSize(1120, 680)

        self.offsets = load_offsets()
        self._cfg_lock = threading.RLock()
        self.cfg = load_santa_config()
        self.manager = SnowmanManager(self.offsets)
        self._client_rows: Dict[int, Dict[str, Any]] = {}
        self._row_index_by_pid: Dict[int, int] = {}
        self._packet_log: List[Dict[str, Any]] = []
        self._loading_ui = True

        self._build_ui()
        self._apply_config_to_ui()
        self._loading_ui = False
        self._connect_signals()

        QShortcut(QKeySequence("F5"), self, activated=self.manager.scan_all_clients_async)
        QTimer.singleShot(250, self.manager.scan_all_clients_async)
        self._ram_timer = QTimer(self)
        self._ram_timer.setInterval(5000)
        self._ram_timer.timeout.connect(self._refresh_ram_chip)
        self._ram_timer.start()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_lay = QVBoxLayout(root)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        # ── Header gọn gàng ───────────────────────────────────────────────────
        header = QFrame()
        header.setObjectName("HeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 14, 8)
        hl.setSpacing(8)

        tbox = QVBoxLayout()
        tbox.setSpacing(1)
        lbl_t = QLabel(f"MEGAMU SANTA AUTO v{APP_VERSION} — MULTI-PARTY")
        lbl_t.setStyleSheet("font-size: 13px; font-weight: 800; color: #f8fafc; letter-spacing: 0.4px;")
        lbl_s = QLabel("Nhiều Party chạy tọa độ riêng & cô lập Auto PT • Auto Reset → Cộng Point → Lv10 → Santa")
        lbl_s.setStyleSheet("font-size: 10.5px; color: #64748b;")
        tbox.addWidget(lbl_t)
        tbox.addWidget(lbl_s)
        hl.addLayout(tbox)
        hl.addStretch(1)

        self.c_total_f, self.c_total = make_chip("Acc:", "0", "info")
        self.c_santa_f, self.c_santa = make_chip("Santa:", "0", "ok")
        self.c_lor_f, self.c_lor = make_chip("Lor:", "0", "warn")
        self.c_ev_f, self.c_ev = make_chip("EV:", "0", "info")
        self.c_stars_f, self.c_stars = make_chip("Sao:", "0", "warn")
        self.c_pt_f, self.c_pt = make_chip("PT:", "0", "info")
        self.c_ram_f, self.c_ram = make_chip("RAM:", "0 MB", "info")
        self.c_run_f, self.c_run = make_chip("Chạy:", "0", "warn")
        for c in (
            self.c_total_f,
            self.c_santa_f,
            self.c_lor_f,
            self.c_ev_f,
            self.c_stars_f,
            self.c_pt_f,
            self.c_ram_f,
            self.c_run_f,
        ):
            hl.addWidget(c)
        main_lay.addWidget(header)

        # ── Body ──────────────────────────────────────────────────────────────
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(10, 7, 10, 7)
        bl.setSpacing(7)

        # Thanh điều hướng chính + Nút thao tác nhanh (CHỈ 1 THANH DUY NHẤT!)
        top_bar = QFrame()
        top_bar.setProperty("surface", "toolbar")
        tl = QHBoxLayout(top_bar)
        tl.setContentsMargins(8, 6, 8, 6)
        tl.setSpacing(6)

        self.btn_nav_ops = QPushButton("Điều hành & Nhiều Party (0 PT)")
        self.btn_nav_settings = QPushButton("Cài đặt Auto")
        self.btn_nav_logs = QPushButton("Nhật ký & Bắt gói")
        self._main_tabs = [self.btn_nav_ops, self.btn_nav_settings, self.btn_nav_logs]
        for i, b in enumerate(self._main_tabs):
            b.setProperty("navTab", True)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, idx=i: self._switch_main_tab(idx))
            tl.addWidget(b)

        tl.addStretch(1)

        self.btn_scan = QPushButton("Quét Acc (F5)")
        self.btn_scan.setProperty("tone", "primary")
        self.btn_pt_now = QPushButton("Ghép PT ngay")
        self.btn_pt_now.setProperty("tone", "purple")
        self.btn_trim_ram_now = QPushButton("Dọn RAM")
        self.btn_start_selected = QPushButton("CHẠY AUTO")
        self.btn_start_selected.setProperty("tone", "success")
        self.btn_stop_all = QPushButton("DỪNG TẤT CẢ")
        self.btn_stop_all.setProperty("tone", "danger")
        self.btn_update = QPushButton("🔄 Cập nhật")
        self.btn_update.setToolTip("Kiểm tra và tải bản cập nhật mới nhất từ GitHub Releases")
        self.btn_update.clicked.connect(lambda: self.check_for_updates_ui(manual=True))
        self._update_info: Optional[Dict[str, Any]] = None

        for b in (
            self.btn_scan,
            self.btn_pt_now,
            self.btn_trim_ram_now,
            self.btn_start_selected,
            self.btn_stop_all,
            self.btn_update,
        ):
            tl.addWidget(b)
        bl.addWidget(top_bar)
        QTimer.singleShot(2500, lambda: self.check_for_updates_ui(manual=False))

        # ── Main Stacked Workspace (3 trang thoáng, rõ ràng) ──────────────────
        self.main_stack = QStackedWidget()

        # =====================================================================
        # PAGE 0: ĐIỀU HÀNH & NHIỀU PARTY (MẶC ĐỊNH — RỘNG RÃI, SỬA TỌA ĐỘ TRỰC TIẾP)
        # =====================================================================
        ops_page = QWidget()
        ops_lay = QVBoxLayout(ops_page)
        ops_lay.setContentsMargins(0, 0, 0, 0)
        ops_lay.setSpacing(6)

        ops_split = QSplitter(Qt.Vertical)
        ops_split.setChildrenCollapsible(False)

        # -- Khung trên: Bảng Tài Khoản --
        acc_card = QFrame()
        acc_card.setProperty("surface", "card")
        acc_lay = QVBoxLayout(acc_card)
        acc_lay.setContentsMargins(8, 6, 8, 6)
        acc_lay.setSpacing(5)

        acc_bar = QHBoxLayout()
        acc_bar.setSpacing(6)
        lbl_acc_hdr = QLabel("DANH SÁCH TÀI KHOẢN")
        lbl_acc_hdr.setStyleSheet("color: #e2e8f0; font-size: 11px; font-weight: 800; letter-spacing: 0.3px;")
        self.btn_sel_all = QPushButton("Chọn tất cả")
        self.btn_sel_all.setProperty("compact", True)
        self.btn_sel_ev = QPushButton("Chọn EV/Santa")
        self.btn_sel_ev.setProperty("compact", True)
        self.btn_sel_none = QPushButton("Bỏ chọn")
        self.btn_sel_none.setProperty("tone", "ghost")
        self.btn_sel_none.setProperty("compact", True)

        lbl_flt = QLabel("Lọc PT:")
        lbl_flt.setStyleSheet("color: #94a3b8; font-size: 11px; margin-left: 6px;")
        self.cmb_filter_pt = QComboBox()
        self.cmb_filter_pt.setMinimumWidth(145)
        self.cmb_filter_pt.addItem("Tất cả tài khoản", "__all__")

        self.btn_set_acc_dest = QPushButton("Tọa độ riêng Acc")
        self.btn_set_acc_dest.setProperty("tone", "purple")
        self.btn_set_acc_dest.setProperty("compact", True)
        self.btn_set_acc_rs_lv = QPushButton("Lv RS riêng")
        self.btn_set_acc_rs_lv.setProperty("tone", "purple")
        self.btn_set_acc_rs_lv.setProperty("compact", True)

        acc_bar.addWidget(lbl_acc_hdr)
        acc_bar.addWidget(self.btn_sel_all)
        acc_bar.addWidget(self.btn_sel_ev)
        acc_bar.addWidget(self.btn_sel_none)
        acc_bar.addWidget(lbl_flt)
        acc_bar.addWidget(self.cmb_filter_pt)
        acc_bar.addStretch(1)
        acc_bar.addWidget(self.btn_set_acc_dest)
        acc_bar.addWidget(self.btn_set_acc_rs_lv)
        acc_lay.addLayout(acc_bar)

        self.tbl_accs = QTableWidget(0, 14)
        self.tbl_accs.setHorizontalHeaderLabels([
            "Chọn",
            "PID",
            "Nhân vật",
            "Lv / RS (Mốc)",
            "Point",
            "Sao",
            "Helper",
            "Nhóm PT",
            "Party",
            "Map hiện tại",
            "Tọa độ",
            "Đích Map 62",
            "Trạng thái Auto",
            "Thao tác",
        ])
        self.tbl_accs.setAlternatingRowColors(True)
        self.tbl_accs.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_accs.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_accs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tbl_accs.verticalHeader().setVisible(False)
        self.tbl_accs.horizontalHeader().setSectionResizeMode(12, QHeaderView.Stretch)
        self.tbl_accs.setColumnWidth(0, 42)
        self.tbl_accs.setColumnWidth(1, 50)
        self.tbl_accs.setColumnWidth(2, 102)
        self.tbl_accs.setColumnWidth(3, 128)
        self.tbl_accs.setColumnWidth(4, 46)
        self.tbl_accs.setColumnWidth(5, 54)
        self.tbl_accs.setColumnWidth(6, 48)
        self.tbl_accs.setColumnWidth(7, 94)
        self.tbl_accs.setColumnWidth(8, 106)
        self.tbl_accs.setColumnWidth(9, 120)
        self.tbl_accs.setColumnWidth(10, 68)
        self.tbl_accs.setColumnWidth(11, 118)
        self.tbl_accs.setColumnWidth(13, 74)
        acc_lay.addWidget(self.tbl_accs, 1)
        ops_split.addWidget(acc_card)

        # -- Khung dưới: Bảng Nhiều Party & Tọa độ riêng (SỬA X/Y TRỰC TIẾP TỪNG PARTY!) --
        pt_card = QFrame()
        pt_card.setProperty("surface", "card")
        pt_lay = QVBoxLayout(pt_card)
        pt_lay.setContentsMargins(8, 6, 8, 6)
        pt_lay.setSpacing(6)

        pt_tools = QHBoxLayout()
        pt_tools.setSpacing(6)
        self.lbl_party_section_title = QLabel("NHÓM PARTY & TỌA ĐỘ RIÊNG (0)")
        self.lbl_party_section_title.setStyleSheet(
            "color: #38bdf8; font-size: 11px; font-weight: 800; letter-spacing: 0.3px;"
        )
        self.btn_pt_add = QPushButton("+ Thêm Party")
        self.btn_pt_add.setProperty("tone", "success")
        self.btn_pt_add.setProperty("compact", True)
        self.btn_auto_split_pt = QPushButton("Chia nhanh nhóm 5")
        self.btn_auto_split_pt.setProperty("tone", "purple")
        self.btn_auto_split_pt.setProperty("compact", True)
        self.btn_pt_assign_checked = QPushButton("Gán Acc đã tích → PT chọn")
        self.btn_pt_assign_checked.setProperty("tone", "primary")
        self.btn_pt_assign_checked.setProperty("compact", True)
        self.btn_pt_edit = QPushButton("Sửa thành viên")
        self.btn_pt_edit.setProperty("compact", True)
        self.btn_pt_del = QPushButton("Xóa PT")
        self.btn_pt_del.setProperty("tone", "danger")
        self.btn_pt_del.setProperty("compact", True)

        self.btn_pt_start_group = QPushButton("Chạy PT chọn")
        self.btn_pt_start_group.setProperty("tone", "success")
        self.btn_pt_start_group.setProperty("compact", True)
        self.btn_pt_stop_group = QPushButton("Dừng PT chọn")
        self.btn_pt_stop_group.setProperty("tone", "danger")
        self.btn_pt_stop_group.setProperty("compact", True)

        pt_tools.addWidget(self.lbl_party_section_title)
        for b in (
            self.btn_pt_add,
            self.btn_auto_split_pt,
            self.btn_pt_assign_checked,
            self.btn_pt_edit,
            self.btn_pt_del,
        ):
            pt_tools.addWidget(b)
        pt_tools.addStretch(1)
        pt_tools.addWidget(self.btn_pt_start_group)
        pt_tools.addWidget(self.btn_pt_stop_group)
        pt_lay.addLayout(pt_tools)

        self.lbl_party_empty_hint = QLabel(
            "💡 Chưa có nhóm Party nào — bấm 'Chia nhanh nhóm 5' hoặc '+ Thêm Party' để tạo PT 1, PT 2, PT 3... "
            "rồi chọn Map Event (EV / Master) và nhập trực tiếp tọa độ Map Santa (62) & Lorencia riêng trên từng dòng Party!"
        )
        self.lbl_party_empty_hint.setWordWrap(True)
        self.lbl_party_empty_hint.setStyleSheet(
            "background-color: #0b192c; border: 1px dashed #2563eb; border-radius: 6px; "
            "color: #93c5fd; padding: 7px 10px; font-size: 11px;"
        )
        pt_lay.addWidget(self.lbl_party_empty_hint)

        self.tbl_parties = QTableWidget(0, 7)
        self.tbl_parties.setHorizontalHeaderLabels([
            "Nhóm Party",
            "Map Event",
            "Tọa độ Santa (Map 62) — Sửa trực tiếp",
            "Bãi Lorencia (Map 0) riêng",
            "Chủ PT nhóm",
            "Thành viên (Online / 5) — Nhấp đúp sửa",
            "Thao tác PT",
        ])
        self.tbl_parties.setAlternatingRowColors(True)
        self.tbl_parties.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_parties.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_parties.verticalHeader().setVisible(False)
        self.tbl_parties.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.tbl_parties.setColumnWidth(0, 118)
        self.tbl_parties.setColumnWidth(1, 126)
        self.tbl_parties.setColumnWidth(2, 228)
        self.tbl_parties.setColumnWidth(3, 212)
        self.tbl_parties.setColumnWidth(4, 122)
        self.tbl_parties.setColumnWidth(6, 138)
        pt_lay.addWidget(self.tbl_parties, 1)

        # Thanh bật/tắt nhanh các chế độ chính ngay dưới bảng Party (khỏi chuyển tab)
        quick_strip = QFrame()
        quick_strip.setProperty("surface", "utilbar")
        ql = QHBoxLayout(quick_strip)
        ql.setContentsMargins(8, 4, 8, 4)
        ql.setSpacing(12)

        self.chk_quick_reset = QCheckBox("Auto Reset")
        self.chk_quick_reset.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 11px;")
        self.chk_quick_pt = QCheckBox("Auto PT")
        self.chk_quick_pt.setStyleSheet("color: #38bdf8; font-weight: 700; font-size: 11px;")
        self.chk_quick_hold = QCheckBox("Fix tọa độ")
        self.chk_quick_hold.setStyleSheet("color: #4ade80; font-weight: 700; font-size: 11px;")
        self.chk_quick_eco = QCheckBox("Eco FPS")
        self.chk_quick_eco.setStyleSheet("color: #34d399; font-weight: 700; font-size: 11px;")

        self.lbl_quick_defaults = QLabel("Mặc định acc Tự do: Santa (205, 25) • Lorencia (70, 147)")
        self.lbl_quick_defaults.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.btn_open_settings = QPushButton("Cài đặt chi tiết →")
        self.btn_open_settings.setProperty("tone", "ghost")
        self.btn_open_settings.setProperty("compact", True)

        ql.addWidget(self.chk_quick_reset)
        ql.addWidget(self.chk_quick_pt)
        ql.addWidget(self.chk_quick_hold)
        ql.addWidget(self.chk_quick_eco)
        ql.addStretch(1)
        ql.addWidget(self.lbl_quick_defaults)
        ql.addWidget(self.btn_open_settings)
        pt_lay.addWidget(quick_strip)

        ops_split.addWidget(pt_card)
        ops_split.setSizes([360, 290])
        ops_lay.addWidget(ops_split, 1)
        self.main_stack.addWidget(ops_page)

        # =====================================================================
        # PAGE 1: CÀI ĐẶT AUTO (4 THẺ 2x2 GỌN GÀNG, THOÁNG MẮT)
        # =====================================================================
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_host = QWidget()
        grid = QGridLayout(settings_host)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(10)

        def _make_card(title: str, accent: str) -> tuple[QFrame, QVBoxLayout]:
            card = QFrame()
            card.setProperty("surface", "settingCard")
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 12, 14, 12)
            v.setSpacing(9)
            hdr = QLabel(title)
            hdr.setStyleSheet(
                f"color: {accent}; font-size: 12px; font-weight: 800; letter-spacing: 0.3px; "
                "padding-bottom: 4px; border-bottom: 1px solid #1e293b;"
            )
            v.addWidget(hdr)
            return card, v

        # Card 1: Event Square & Santa (Map 62)
        c_santa, c_santa_l = _make_card("1. VÀO EVENT SQUARE & MAP SANTA (62)", "#4ade80")
        ev_r = QHBoxLayout()
        ev_r.setSpacing(8)
        self.chk_auto_ev = QCheckBox("Tự về Event Square")
        self.cmb_ev_cmd = QComboBox()
        self.cmb_ev_cmd.addItems(["/m ev  (Map 40 - Thường)", "/m evm (Map 65 - Master)"])
        ev_r.addWidget(self.chk_auto_ev)
        ev_r.addWidget(self.cmb_ev_cmd, 1)
        c_santa_l.addLayout(ev_r)

        self.chk_auto_yes = QCheckBox("Tự bấm YES hộp thoại (chặn 'leave santa')")
        self.chk_auto_helper_santa = QCheckBox("Tự bật MuHelper khi tới bãi Map 62")
        self.chk_auto_helper_santa.setStyleSheet("color: #38bdf8; font-weight: 600;")
        c_santa_l.addWidget(self.chk_auto_yes)
        c_santa_l.addWidget(self.chk_auto_helper_santa)

        dest_r1 = QHBoxLayout()
        dest_r1.setSpacing(8)
        self.chk_enable_dest = QCheckBox("Bật chạy về tọa độ đích Map 62")
        self.chk_enable_dest.setStyleSheet("color: #4ade80; font-weight: 700;")
        self.chk_hold_dest = QCheckBox("Giữ / Fix tọa độ (lệch tự kéo về)")
        dest_r1.addWidget(self.chk_enable_dest)
        dest_r1.addWidget(self.chk_hold_dest)
        dest_r1.addStretch(1)
        c_santa_l.addLayout(dest_r1)

        dest_r2 = QHBoxLayout()
        dest_r2.setSpacing(8)
        lbl_def_s = QLabel("Tọa độ mặc định (acc Tự do):")
        lbl_def_s.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_dest_x = QSpinBox()
        self.spn_dest_x.setRange(0, 255)
        self.spn_dest_x.setFixedWidth(64)
        self.spn_dest_y = QSpinBox()
        self.spn_dest_y.setRange(0, 255)
        self.spn_dest_y.setFixedWidth(64)
        self.btn_grab_pos = QPushButton("Lấy từ Acc chọn")
        self.btn_grab_pos.setProperty("tone", "primary")
        dest_r2.addWidget(lbl_def_s)
        dest_r2.addWidget(QLabel("X:"))
        dest_r2.addWidget(self.spn_dest_x)
        dest_r2.addWidget(QLabel("Y:"))
        dest_r2.addWidget(self.spn_dest_y)
        dest_r2.addWidget(self.btn_grab_pos)
        dest_r2.addStretch(1)
        c_santa_l.addLayout(dest_r2)

        dest_r3 = QHBoxLayout()
        dest_r3.setSpacing(8)
        lbl_tol = QLabel("Sai số tọa độ (ô):")
        lbl_tol.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_tol = QSpinBox()
        self.spn_tol.setRange(1, 10)
        self.spn_tol.setFixedWidth(56)
        lbl_retry = QLabel("Lặp Talk Snowman (ms):")
        lbl_retry.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_retry = QSpinBox()
        self.spn_retry.setRange(500, 10000)
        self.spn_retry.setSingleStep(100)
        self.spn_retry.setFixedWidth(78)
        dest_r3.addWidget(lbl_tol)
        dest_r3.addWidget(self.spn_tol)
        dest_r3.addSpacing(12)
        dest_r3.addWidget(lbl_retry)
        dest_r3.addWidget(self.spn_retry)
        dest_r3.addStretch(1)
        c_santa_l.addLayout(dest_r3)

        lbl_s_note = QLabel(
            "• Lưu ý: Lệnh /m ev hoặc /m evm và tọa độ ở đây là mặc định chung. "
            "Mỗi Party có thể chọn riêng Map Event (EV / Master) và tọa độ Santa riêng ở tab Điều hành & Nhiều Party."
        )
        lbl_s_note.setWordWrap(True)
        lbl_s_note.setStyleSheet("color: #64748b; font-size: 11px;")
        c_santa_l.addWidget(lbl_s_note)
        c_santa_l.addStretch(1)
        grid.addWidget(c_santa, 0, 0)

        # Card 2: Auto Reset & Lorencia
        c_rs, c_rs_l = _make_card("2. AUTO RESET VÒNG LẶP & BÃI LORENCIA (MAP 0)", "#fbbf24")
        self.chk_auto_reset = QCheckBox("Bật Auto Reset vòng lặp (Santa → Lor → /reset → Santa)")
        self.chk_auto_reset.setStyleSheet("color: #fbbf24; font-weight: 700;")
        c_rs_l.addWidget(self.chk_auto_reset)

        rs_r1 = QHBoxLayout()
        rs_r1.setSpacing(8)
        lbl_rsm = QLabel("Mốc Reset:")
        lbl_rsm.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.cmb_rs_mode = QComboBox()
        self.cmb_rs_mode.addItems(["Mốc tự động (bảng game)", "Mốc cố định:"])
        self.spn_rs_lv = QSpinBox()
        self.spn_rs_lv.setRange(50, 1000)
        self.spn_rs_lv.setFixedWidth(68)
        rs_r1.addWidget(lbl_rsm)
        rs_r1.addWidget(self.cmb_rs_mode, 1)
        rs_r1.addWidget(self.spn_rs_lv)
        c_rs_l.addLayout(rs_r1)

        rs_r2 = QHBoxLayout()
        rs_r2.setSpacing(8)
        lbl_ret = QLabel("Quay lại Santa khi đạt Lv:")
        lbl_ret.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_return_lv = QSpinBox()
        self.spn_return_lv.setRange(10, 400)
        self.spn_return_lv.setFixedWidth(64)
        rs_r2.addWidget(lbl_ret)
        rs_r2.addWidget(self.spn_return_lv)
        rs_r2.addStretch(1)
        c_rs_l.addLayout(rs_r2)

        rs_r3 = QHBoxLayout()
        rs_r3.setSpacing(8)
        lbl_lor = QLabel("Bãi Lorencia mặc định:")
        lbl_lor.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 11px;")
        self.spn_lor_x = QSpinBox()
        self.spn_lor_x.setRange(0, 255)
        self.spn_lor_x.setFixedWidth(64)
        self.spn_lor_y = QSpinBox()
        self.spn_lor_y.setRange(0, 255)
        self.spn_lor_y.setFixedWidth(64)
        self.btn_grab_lor = QPushButton("Lấy từ Acc chọn")
        self.btn_grab_lor.setProperty("tone", "primary")
        rs_r3.addWidget(lbl_lor)
        rs_r3.addWidget(QLabel("X:"))
        rs_r3.addWidget(self.spn_lor_x)
        rs_r3.addWidget(QLabel("Y:"))
        rs_r3.addWidget(self.spn_lor_y)
        rs_r3.addWidget(self.btn_grab_lor)
        rs_r3.addStretch(1)
        c_rs_l.addLayout(rs_r3)

        lbl_rs_note = QLabel("• Mỗi Party có thể bật bãi Lorencia riêng trên bảng Party để tránh dẫm bãi khi Reset cùng lúc.")
        lbl_rs_note.setWordWrap(True)
        lbl_rs_note.setStyleSheet("color: #64748b; font-size: 11px;")
        c_rs_l.addWidget(lbl_rs_note)
        c_rs_l.addStretch(1)
        grid.addWidget(c_rs, 0, 1)

        # Card 3: Auto Cộng Point
        c_pts, c_pts_l = _make_card("3. TỰ ĐỘNG CỘNG POINT (/f /a /v /e /c)", "#c084fc")
        self.chk_auto_point = QCheckBox("Bật tự cộng Point khi có điểm dư")
        self.chk_auto_point.setStyleSheet("color: #c084fc; font-weight: 700;")
        c_pts_l.addWidget(self.chk_auto_point)

        pt_r1 = QHBoxLayout()
        pt_r1.setSpacing(8)
        self.cmb_stat_mode = QComboBox()
        self.cmb_stat_mode.addItems(["Tự động theo Class (16 class)", "Tỷ lệ tùy chỉnh (%):"])
        lbl_minp = QLabel("Cộng khi ≥:")
        lbl_minp.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_min_pts = QSpinBox()
        self.spn_min_pts.setRange(1, 5000)
        self.spn_min_pts.setFixedWidth(68)
        pt_r1.addWidget(self.cmb_stat_mode, 1)
        pt_r1.addWidget(lbl_minp)
        pt_r1.addWidget(self.spn_min_pts)
        c_pts_l.addLayout(pt_r1)

        pt_r2 = QHBoxLayout()
        pt_r2.setSpacing(8)

        def _make_stat_pair(lbl_txt: str) -> tuple[QLabel, QSpinBox]:
            lb = QLabel(lbl_txt)
            lb.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")
            sp = QSpinBox()
            sp.setRange(0, 100)
            sp.setFixedWidth(56)
            return lb, sp

        lbl_str, self.spn_str = _make_stat_pair("STR:")
        lbl_agi, self.spn_agi = _make_stat_pair("AGI:")
        lbl_vit, self.spn_vit = _make_stat_pair("VIT:")
        lbl_ene, self.spn_ene = _make_stat_pair("ENE:")
        lbl_cmd, self.spn_cmd = _make_stat_pair("CMD:")
        for lb, sp in (
            (lbl_str, self.spn_str),
            (lbl_agi, self.spn_agi),
            (lbl_vit, self.spn_vit),
            (lbl_ene, self.spn_ene),
            (lbl_cmd, self.spn_cmd),
        ):
            pt_r2.addWidget(lb)
            pt_r2.addWidget(sp)
        pt_r2.addStretch(1)
        c_pts_l.addLayout(pt_r2)
        c_pts_l.addStretch(1)
        grid.addWidget(c_pts, 1, 0)

        # Card 4: Auto Party & Eco Mode
        c_pe, c_pe_l = _make_card("4. AUTO PARTY & ECO MODE (FPS / RAM)", "#38bdf8")
        pe_r1 = QHBoxLayout()
        pe_r1.setSpacing(8)
        self.chk_auto_pt = QCheckBox("Bật Auto PT trong map")
        self.chk_auto_pt.setStyleSheet("color: #38bdf8; font-weight: 700;")
        self.chk_pt_only_own = QCheckBox("Chỉ nhận PT cùng nhóm")
        pe_r1.addWidget(self.chk_auto_pt)
        pe_r1.addWidget(self.chk_pt_only_own)
        pe_r1.addStretch(1)
        c_pe_l.addLayout(pe_r1)

        pe_r2 = QHBoxLayout()
        pe_r2.setSpacing(8)
        lbl_pt_scope = QLabel("Phạm vi:")
        lbl_pt_scope.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.cmb_pt_scope = QComboBox()
        self.cmb_pt_scope.addItem("Chỉ Map Santa (62)", "santa_only")
        self.cmb_pt_scope.addItem("Santa (62) & Lorencia (0)", "santa_and_lor")
        self.cmb_pt_scope.addItem("Mọi map cùng nhau (trừ EV)", "any_map")
        lbl_pt_dist = QLabel("Tầm mời (ô):")
        lbl_pt_dist.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_pt_dist = QSpinBox()
        self.spn_pt_dist.setRange(4, 40)
        self.spn_pt_dist.setFixedWidth(56)
        pe_r2.addWidget(lbl_pt_scope)
        pe_r2.addWidget(self.cmb_pt_scope, 1)
        pe_r2.addWidget(lbl_pt_dist)
        pe_r2.addWidget(self.spn_pt_dist)
        c_pe_l.addLayout(pe_r2)

        pe_r3 = QHBoxLayout()
        pe_r3.setSpacing(8)
        lbl_pt_lead = QLabel("Chủ PT (acc Tự do):")
        lbl_pt_lead.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.cmb_pt_leader = QComboBox()
        self.cmb_pt_leader.addItem("Tự động (chia nhóm 5)", "")
        pe_r3.addWidget(lbl_pt_lead)
        pe_r3.addWidget(self.cmb_pt_leader, 1)
        c_pe_l.addLayout(pe_r3)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color: #1e293b; background-color: #1e293b; max-height: 1px;")
        c_pe_l.addWidget(sep)

        eco_r1 = QHBoxLayout()
        eco_r1.setSpacing(8)
        self.chk_eco_fps = QCheckBox("Eco Mode: Giới hạn FPS game")
        self.chk_eco_fps.setStyleSheet("color: #34d399; font-weight: 700;")
        self.spn_eco_fps = QSpinBox()
        self.spn_eco_fps.setRange(5, 60)
        self.spn_eco_fps.setSuffix(" FPS")
        self.spn_eco_fps.setFixedWidth(76)
        eco_r1.addWidget(self.chk_eco_fps)
        eco_r1.addWidget(self.spn_eco_fps)
        eco_r1.addStretch(1)
        c_pe_l.addLayout(eco_r1)

        eco_r2 = QHBoxLayout()
        eco_r2.setSpacing(8)
        self.chk_eco_ram = QCheckBox("Tự dọn RAM định kỳ (IL2CPP GC + Trim)")
        lbl_eco_sec = QLabel("Mỗi:")
        lbl_eco_sec.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_eco_ram_sec = QSpinBox()
        self.spn_eco_ram_sec.setRange(15, 600)
        self.spn_eco_ram_sec.setSingleStep(15)
        self.spn_eco_ram_sec.setSuffix("s")
        self.spn_eco_ram_sec.setFixedWidth(70)
        eco_r2.addWidget(self.chk_eco_ram)
        eco_r2.addWidget(lbl_eco_sec)
        eco_r2.addWidget(self.spn_eco_ram_sec)
        eco_r2.addStretch(1)
        c_pe_l.addLayout(eco_r2)
        c_pe_l.addStretch(1)
        grid.addWidget(c_pe, 1, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        settings_scroll.setWidget(settings_host)
        self.main_stack.addWidget(settings_scroll)

        # =====================================================================
        # PAGE 2: NHẬT KÝ & BẮT GÓI SNOWMAN
        # =====================================================================
        log_page = QFrame()
        log_page.setProperty("surface", "card")
        log_lay = QVBoxLayout(log_page)
        log_lay.setContentsMargins(8, 7, 8, 7)
        log_lay.setSpacing(6)

        log_nav = QHBoxLayout()
        log_nav.setSpacing(6)
        self.btn_tab_log = QPushButton("Nhật ký hoạt động")
        self.btn_tab_pkt = QPushButton("Bắt gói Snowman (C3:30 / C2:30 / C1:0F)")
        self._log_tabs = [self.btn_tab_log, self.btn_tab_pkt]
        for i, b in enumerate(self._log_tabs):
            b.setProperty("navTab", True)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, idx=i: self._switch_log_tab(idx))
            log_nav.addWidget(b)
        log_nav.addStretch(1)

        self.cmb_sniff_pid = QComboBox()
        self.cmb_sniff_pid.setMinimumWidth(190)
        self.btn_sniff_toggle = QPushButton("Bật Sniffer")
        self.btn_sniff_toggle.setCheckable(True)
        self.btn_sniff_toggle.setProperty("tone", "purple")
        self.btn_export_pkt = QPushButton("Xuất JSON")
        self.btn_clear_bottom = QPushButton("Xóa")
        self.btn_clear_bottom.setProperty("tone", "ghost")

        log_nav.addWidget(self.cmb_sniff_pid)
        log_nav.addWidget(self.btn_sniff_toggle)
        log_nav.addWidget(self.btn_export_pkt)
        log_nav.addWidget(self.btn_clear_bottom)
        log_lay.addLayout(log_nav)

        self.bot_stack = QStackedWidget()
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.bot_stack.addWidget(self.txt_log)

        self.tbl_pkts = QTableWidget(0, 5)
        self.tbl_pkts.setHorizontalHeaderLabels(["Thời gian", "PID", "Sự kiện", "Opcode", "Chi tiết / Hex"])
        self.tbl_pkts.setAlternatingRowColors(True)
        self.tbl_pkts.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_pkts.verticalHeader().setVisible(False)
        self.tbl_pkts.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.tbl_pkts.setColumnWidth(0, 88)
        self.tbl_pkts.setColumnWidth(1, 62)
        self.tbl_pkts.setColumnWidth(2, 130)
        self.tbl_pkts.setColumnWidth(3, 95)
        self.bot_stack.addWidget(self.tbl_pkts)

        log_lay.addWidget(self.bot_stack, 1)
        self.main_stack.addWidget(log_page)

        bl.addWidget(self.main_stack, 1)

        # Footer luôn hiển thị dòng log mới nhất
        footer = QFrame()
        footer.setObjectName("FooterBar")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 5, 14, 5)
        self.lbl_footer = QLabel(
            "Sẵn sàng • Nhập trực tiếp tọa độ Santa (62) & Lorencia riêng trên từng dòng Party • Chuột phải dòng Acc để gán nhanh vào PT."
        )
        self.lbl_footer.setStyleSheet("color: #94a3b8; font-size: 11px;")
        fl.addWidget(self.lbl_footer, 1)
        lbl_target = QLabel("Multi-Party Santa Auto • config/snowman_santa_config.json")
        lbl_target.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 700;")
        fl.addWidget(lbl_target)

        main_lay.addWidget(body, 1)
        main_lay.addWidget(footer)
        self._switch_main_tab(self.TAB_OPS)
        self._switch_log_tab(self.LOG_SUB_TEXT)

    def _apply_config_to_ui(self) -> None:
        self.chk_auto_ev.setChecked(bool(self.cfg.get("auto_move_ev", True)))
        self.cmb_ev_cmd.setCurrentIndex(int(self.cfg.get("ev_cmd_index", 0)))
        self.chk_auto_yes.setChecked(bool(self.cfg.get("auto_confirm_yes", True)))
        self.chk_auto_helper_santa.setChecked(bool(self.cfg.get("auto_helper_in_santa", True)))
        self.spn_retry.setValue(int(self.cfg.get("retry_ms", 1200)))

        self.chk_enable_dest.setChecked(bool(self.cfg.get("enable_santa_dest", True)))
        self.chk_hold_dest.setChecked(bool(self.cfg.get("hold_santa_dest", True)))
        self.spn_dest_x.setValue(int(self.cfg.get("santa_dest_x", 205)))
        self.spn_dest_y.setValue(int(self.cfg.get("santa_dest_y", 25)))
        self.spn_tol.setValue(int(self.cfg.get("santa_tolerance", 2)))

        self.chk_auto_reset.setChecked(bool(self.cfg.get("auto_reset_cycle", True)))
        rs_mode = str(self.cfg.get("reset_level_mode", "auto_table"))
        self.cmb_rs_mode.setCurrentIndex(0 if rs_mode == "auto_table" else 1)
        self.spn_rs_lv.setValue(int(self.cfg.get("reset_level", 400)))
        self.spn_return_lv.setValue(int(self.cfg.get("return_santa_level", 10)))
        self.spn_lor_x.setValue(int(self.cfg.get("lorencia_x", 70)))
        self.spn_lor_y.setValue(int(self.cfg.get("lorencia_y", 147)))

        self.chk_auto_point.setChecked(bool(self.cfg.get("auto_add_point", True)))
        st_mode = str(self.cfg.get("stat_mode", "auto_class"))
        self.cmb_stat_mode.setCurrentIndex(0 if st_mode == "auto_class" else 1)
        sr = self.cfg.get("stat_ratio") or DEFAULT_CONFIG["stat_ratio"]
        self.spn_str.setValue(int(sr.get("str", 40)))
        self.spn_agi.setValue(int(sr.get("agi", 40)))
        self.spn_vit.setValue(int(sr.get("vit", 10)))
        self.spn_ene.setValue(int(sr.get("ene", 10)))
        self.spn_cmd.setValue(int(sr.get("cmd", 0)))
        self.spn_min_pts.setValue(int(self.cfg.get("min_add_points", 5)))

        self.chk_auto_pt.setChecked(bool(self.cfg.get("auto_pt_enabled", True)))
        pt_scope = str(self.cfg.get("auto_pt_scope", "santa_only"))
        scope_idx = self.cmb_pt_scope.findData(pt_scope)
        self.cmb_pt_scope.setCurrentIndex(scope_idx if scope_idx >= 0 else 0)
        saved_leader = str(self.cfg.get("auto_pt_leader", "") or "").strip()
        if saved_leader and self.cmb_pt_leader.findData(saved_leader) < 0:
            self.cmb_pt_leader.addItem(f"{saved_leader} (đã lưu)", saved_leader)
        lead_idx = self.cmb_pt_leader.findData(saved_leader)
        self.cmb_pt_leader.setCurrentIndex(lead_idx if lead_idx >= 0 else 0)
        self.spn_pt_dist.setValue(int(self.cfg.get("auto_pt_max_dist", 16)))
        self.chk_pt_only_own.setChecked(bool(self.cfg.get("auto_pt_only_own", True)))

        self.chk_eco_fps.setChecked(bool(self.cfg.get("eco_fps_enabled", True)))
        self.spn_eco_fps.setValue(int(self.cfg.get("eco_fps_limit", 15)))
        self.chk_eco_ram.setChecked(bool(self.cfg.get("eco_ram_trim_enabled", True)))
        self.spn_eco_ram_sec.setValue(int(self.cfg.get("eco_ram_trim_sec", 60)))

        self._update_option_enable_states()
        self._sync_quick_strip()
        self._refresh_party_groups_ui()

    def _sync_quick_strip(self) -> None:
        pairs = (
            (self.chk_quick_reset, self.chk_auto_reset.isChecked()),
            (self.chk_quick_pt, self.chk_auto_pt.isChecked()),
            (self.chk_quick_hold, self.chk_hold_dest.isChecked()),
            (self.chk_quick_eco, self.chk_eco_fps.isChecked()),
        )
        for cb, val in pairs:
            cb.blockSignals(True)
            cb.setChecked(bool(val))
            cb.blockSignals(False)
        ev_txt = "/m ev (Map 40)" if self.cmb_ev_cmd.currentIndex() == 0 else "/m evm (Map 65)"
        self.lbl_quick_defaults.setText(
            f"Mặc định: {ev_txt} • Santa ({self.spn_dest_x.value()}, {self.spn_dest_y.value()}) • "
            f"Lorencia ({self.spn_lor_x.value()}, {self.spn_lor_y.value()})"
        )

    def _update_option_enable_states(self) -> None:
        is_fixed_rs = (self.cmb_rs_mode.currentIndex() == 1)
        self.spn_rs_lv.setEnabled(is_fixed_rs)
        self.cmb_rs_mode.setEnabled(True)
        self.spn_return_lv.setEnabled(True)
        self.spn_lor_x.setEnabled(True)
        self.spn_lor_y.setEnabled(True)
        self.btn_grab_lor.setEnabled(True)

        is_custom_stat = (self.cmb_stat_mode.currentIndex() == 1)
        self.cmb_stat_mode.setEnabled(True)
        self.spn_min_pts.setEnabled(True)
        for sp in (self.spn_str, self.spn_agi, self.spn_vit, self.spn_ene, self.spn_cmd):
            sp.setEnabled(is_custom_stat)

    def _persist_ui_config(self) -> None:
        if self._loading_ui:
            return
        with self._cfg_lock:
            self.cfg["auto_move_ev"] = self.chk_auto_ev.isChecked()
            self.cfg["ev_cmd_index"] = self.cmb_ev_cmd.currentIndex()
            self.cfg["auto_confirm_yes"] = self.chk_auto_yes.isChecked()
            self.cfg["auto_helper_in_santa"] = self.chk_auto_helper_santa.isChecked()
            self.cfg["retry_ms"] = self.spn_retry.value()

            self.cfg["enable_santa_dest"] = self.chk_enable_dest.isChecked()
            self.cfg["hold_santa_dest"] = self.chk_hold_dest.isChecked()
            self.cfg["santa_dest_x"] = self.spn_dest_x.value()
            self.cfg["santa_dest_y"] = self.spn_dest_y.value()
            self.cfg["santa_tolerance"] = self.spn_tol.value()

            self.cfg["auto_reset_cycle"] = self.chk_auto_reset.isChecked()
            self.cfg["reset_level_mode"] = "auto_table" if self.cmb_rs_mode.currentIndex() == 0 else "fixed"
            self.cfg["reset_level"] = self.spn_rs_lv.value()
            self.cfg["return_santa_level"] = self.spn_return_lv.value()
            self.cfg["lorencia_x"] = self.spn_lor_x.value()
            self.cfg["lorencia_y"] = self.spn_lor_y.value()

            self.cfg["auto_add_point"] = self.chk_auto_point.isChecked()
            self.cfg["min_add_points"] = self.spn_min_pts.value()
            self.cfg["stat_mode"] = "auto_class" if self.cmb_stat_mode.currentIndex() == 0 else "custom"
            self.cfg["stat_ratio"] = {
                "str": self.spn_str.value(),
                "agi": self.spn_agi.value(),
                "vit": self.spn_vit.value(),
                "ene": self.spn_ene.value(),
                "cmd": self.spn_cmd.value(),
            }

            self.cfg["auto_pt_enabled"] = self.chk_auto_pt.isChecked()
            self.cfg["auto_pt_scope"] = str(self.cmb_pt_scope.currentData() or "santa_only")
            self.cfg["auto_pt_leader"] = str(self.cmb_pt_leader.currentData() or "")
            self.cfg["auto_pt_max_dist"] = self.spn_pt_dist.value()
            self.cfg["auto_pt_only_own"] = self.chk_pt_only_own.isChecked()

            self.cfg["eco_fps_enabled"] = self.chk_eco_fps.isChecked()
            self.cfg["eco_fps_limit"] = self.spn_eco_fps.value()
            self.cfg["eco_ram_trim_enabled"] = self.chk_eco_ram.isChecked()
            self.cfg["eco_ram_trim_sec"] = self.spn_eco_ram_sec.value()
            save_santa_config(self.cfg)

        self._update_option_enable_states()
        self._sync_quick_strip()
        self._refresh_dest_column()
        self._refresh_lv_rs_column()
        self._refresh_party_groups_ui()

    def _get_party_groups(self) -> List[Dict[str, Any]]:
        with self._cfg_lock:
            return [
                {**g, "members": list(g.get("members") or [])}
                for g in (self.cfg.get("party_groups") or [])
            ]

    def _save_party_groups(self, groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self._cfg_lock:
            norm = normalize_party_groups(
                groups,
                default_santa_x=int(self.cfg.get("santa_dest_x", 205)),
                default_santa_y=int(self.cfg.get("santa_dest_y", 25)),
                default_lor_x=int(self.cfg.get("lorencia_x", 70)),
                default_lor_y=int(self.cfg.get("lorencia_y", 147)),
            )
            self.cfg["party_groups"] = norm
            save_santa_config(self.cfg)
        self._refresh_party_groups_ui()
        self._refresh_dest_column()
        return norm

    def _get_dest_for_char(self, char_name: str) -> Tuple[int, int, str, Optional[Dict[str, Any]]]:
        with self._cfg_lock:
            return resolve_char_santa_dest(char_name, self.cfg)

    def _get_custom_reset_lv_for_char(self, char_name: str) -> Optional[int]:
        cname = str(char_name or "").strip()
        if not cname:
            return None
        with self._cfg_lock:
            per = self.cfg.get("per_account_reset_level") or {}
            raw = per.get(cname)
            if raw is None:
                clow = cname.lower()
                for k, v in per.items():
                    if str(k).strip().lower() == clow:
                        raw = v
                        break
            if raw is not None:
                try:
                    val = int(raw)
                    if val > 0:
                        return val
                except Exception:
                    pass
            return None

    def _build_worker_options(self, char_name: str) -> Dict[str, Any]:
        with self._cfg_lock:
            dx, dy, _, _ = resolve_char_santa_dest(char_name, self.cfg)
            lx, ly, _, _ = resolve_char_lorencia_dest(char_name, self.cfg)
            ev_cmd, ev_target_map, _, _ = resolve_char_event_map(char_name, self.cfg)
            custom_rs_lv = self._get_custom_reset_lv_for_char(char_name)
            party_groups_copy = [
                {**g, "members": list(g.get("members") or [])}
                for g in (self.cfg.get("party_groups") or [])
            ]
            managed_names = [
                str(c.get("player", "") or "").strip()
                for c in self._client_rows.values()
                if c.get("ok") and str(c.get("player", "") or "").strip()
            ]
            return {
                "auto_move_ev": bool(self.cfg.get("auto_move_ev", True)),
                "ev_cmd": ev_cmd,
                "ev_target_map": ev_target_map,
                "auto_confirm_yes": bool(self.cfg.get("auto_confirm_yes", True)),
                "auto_helper_in_santa": bool(self.cfg.get("auto_helper_in_santa", True)),
                "retry_ms": int(self.cfg.get("retry_ms", 1200)),
                "enable_santa_dest": bool(self.cfg.get("enable_santa_dest", True)),
                "hold_santa_dest": bool(self.cfg.get("hold_santa_dest", True)),
                "santa_dest_x": dx,
                "santa_dest_y": dy,
                "santa_tolerance": int(self.cfg.get("santa_tolerance", 2)),
                "auto_reset_cycle": bool(self.cfg.get("auto_reset_cycle", True)),
                "reset_level_mode": str(self.cfg.get("reset_level_mode", "auto_table")),
                "reset_level": int(self.cfg.get("reset_level", 400)),
                "custom_reset_level": custom_rs_lv,
                "return_santa_level": int(self.cfg.get("return_santa_level", 10)),
                "lorencia_x": lx,
                "lorencia_y": ly,
                "lorencia_tolerance": int(self.cfg.get("lorencia_tolerance", 3)),
                "auto_add_point": bool(self.cfg.get("auto_add_point", True)),
                "min_add_points": int(self.cfg.get("min_add_points", 5)),
                "stat_mode": str(self.cfg.get("stat_mode", "auto_class")),
                "stat_ratio": dict(self.cfg.get("stat_ratio") or DEFAULT_CONFIG["stat_ratio"]),
                "auto_pt_enabled": bool(self.cfg.get("auto_pt_enabled", True)),
                "auto_pt_scope": str(self.cfg.get("auto_pt_scope", "santa_only")),
                "auto_pt_leader": str(self.cfg.get("auto_pt_leader", "")),
                "auto_pt_only_own": bool(self.cfg.get("auto_pt_only_own", True)),
                "auto_pt_max_dist": int(self.cfg.get("auto_pt_max_dist", 16)),
                "party_groups": party_groups_copy,
                "eco_fps_enabled": bool(self.cfg.get("eco_fps_enabled", True)),
                "eco_fps_limit": int(self.cfg.get("eco_fps_limit", 15)),
                "eco_ram_trim_enabled": bool(self.cfg.get("eco_ram_trim_enabled", True)),
                "eco_ram_trim_sec": int(self.cfg.get("eco_ram_trim_sec", 60)),
                "managed_names": managed_names,
            }

    def _connect_signals(self) -> None:
        self.manager.clients_updated.connect(self._on_clients_updated)
        self.manager.account_state_changed.connect(self._on_account_state_changed)
        self.manager.account_snapshot_updated.connect(self._on_account_snapshot_updated)
        self.manager.log_emitted.connect(self._append_log)
        self.manager.packet_captured.connect(self._on_packet_captured)
        self.manager.ram_trimmed.connect(self._refresh_ram_chip)

        self.btn_scan.clicked.connect(self.manager.scan_all_clients_async)
        self.btn_sel_all.clicked.connect(lambda: self._select_rows("all"))
        self.btn_sel_ev.clicked.connect(lambda: self._select_rows("ev"))
        self.btn_sel_none.clicked.connect(lambda: self._select_rows("none"))
        self.btn_start_selected.clicked.connect(self._on_start_selected)
        self.btn_stop_all.clicked.connect(self._on_stop_all)

        for w in (
            self.chk_auto_ev,
            self.chk_auto_yes,
            self.chk_auto_helper_santa,
            self.chk_enable_dest,
            self.chk_hold_dest,
            self.chk_auto_reset,
            self.chk_auto_point,
            self.chk_auto_pt,
            self.chk_pt_only_own,
            self.chk_eco_fps,
            self.chk_eco_ram,
        ):
            w.toggled.connect(self._persist_ui_config)

        for w in (self.cmb_ev_cmd, self.cmb_rs_mode, self.cmb_stat_mode, self.cmb_pt_scope, self.cmb_pt_leader):
            w.currentIndexChanged.connect(self._persist_ui_config)

        for w in (
            self.spn_retry,
            self.spn_dest_x,
            self.spn_dest_y,
            self.spn_tol,
            self.spn_rs_lv,
            self.spn_return_lv,
            self.spn_lor_x,
            self.spn_lor_y,
            self.spn_str,
            self.spn_agi,
            self.spn_vit,
            self.spn_ene,
            self.spn_cmd,
            self.spn_min_pts,
            self.spn_pt_dist,
            self.spn_eco_fps,
            self.spn_eco_ram_sec,
        ):
            w.valueChanged.connect(self._persist_ui_config)

        self.btn_auto_split_pt.clicked.connect(self._on_auto_split_parties)
        self.btn_pt_now.clicked.connect(self._on_sync_party_now)
        self.btn_trim_ram_now.clicked.connect(self._on_trim_ram_now)
        self.btn_open_settings.clicked.connect(lambda: self._switch_main_tab(self.TAB_SETTINGS))
        self.cmb_filter_pt.currentIndexChanged.connect(self._apply_party_filter)

        # Đồng bộ 2 chiều thanh bật/tắt nhanh ở Tab Điều hành <-> Cài đặt chi tiết
        self.chk_quick_reset.toggled.connect(lambda v: self.chk_auto_reset.setChecked(v))
        self.chk_quick_pt.toggled.connect(lambda v: self.chk_auto_pt.setChecked(v))
        self.chk_quick_hold.toggled.connect(lambda v: self.chk_hold_dest.setChecked(v))
        self.chk_quick_eco.toggled.connect(lambda v: self.chk_eco_fps.setChecked(v))

        self.btn_pt_add.clicked.connect(lambda: self._on_add_party_group())
        self.btn_pt_edit.clicked.connect(lambda: self._on_edit_party_group())
        self.btn_pt_del.clicked.connect(self._on_delete_party_group)
        self.btn_pt_assign_checked.clicked.connect(self._on_assign_checked_to_party)
        self.btn_pt_start_group.clicked.connect(lambda: self._on_start_party_group())
        self.btn_pt_stop_group.clicked.connect(lambda: self._on_stop_party_group())
        self.tbl_parties.cellDoubleClicked.connect(self._on_party_table_double_click)

        self.btn_grab_pos.clicked.connect(lambda: self._on_grab_selected_pos("santa"))
        self.btn_grab_lor.clicked.connect(lambda: self._on_grab_selected_pos("lorencia"))
        self.btn_set_acc_dest.clicked.connect(self._on_edit_account_dest)
        self.btn_set_acc_rs_lv.clicked.connect(self._on_edit_account_reset_level)
        self.tbl_accs.cellDoubleClicked.connect(self._on_table_double_click)
        self.tbl_accs.customContextMenuRequested.connect(self._on_accounts_context_menu)

        self.btn_sniff_toggle.clicked.connect(self._on_toggle_sniffer)
        self.btn_export_pkt.clicked.connect(self._on_export_packets)
        self.btn_clear_bottom.clicked.connect(self._on_clear_bottom)

    def check_for_updates_ui(self, manual: bool = False) -> None:
        try:
            import updater
        except Exception:
            if manual:
                QMessageBox.information(self, "Cập nhật", "Module updater chưa khả dụng.")
            return
        if manual and self._update_info and self._update_info.get("has_update"):
            try:
                from ui_qt.dialogs import UpdateDialogQt
                UpdateDialogQt(self._update_info, f"v{APP_VERSION}", self).exec()
            except Exception as exc:
                QMessageBox.information(self, "Cập nhật", f"Có bản mới {self._update_info.get('latest_version')}.\n{self._update_info.get('release_url')}\n({exc})")
            return

        if manual:
            self.btn_update.setEnabled(False)
            self.btn_update.setText("⏳ Kiểm tra...")

        def _w() -> None:
            try:
                res = updater.check_for_updates(f"v{APP_VERSION}", asset_keywords=("santa",))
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
                                UpdateDialogQt(res, f"v{APP_VERSION}", self).exec()
                            except Exception as exc:
                                QMessageBox.information(self, "Cập nhật", f"Có bản mới {latest}:\n{res.get('release_url')}\n({exc})")
                    else:
                        self.btn_update.setText("🔄 Cập nhật")
                        if manual:
                            QMessageBox.information(self, "Cập nhật", f"Bạn đang dùng phiên bản mới nhất (v{APP_VERSION}).")
                QTimer.singleShot(0, _done)
            except Exception as e:
                def _err() -> None:
                    self.btn_update.setEnabled(True)
                    self.btn_update.setText("🔄 Cập nhật")
                    if manual:
                        QMessageBox.warning(self, "Cập nhật", str(e))
                QTimer.singleShot(0, _err)

        threading.Thread(target=_w, daemon=True).start()

    def _switch_main_tab(self, index: int) -> None:
        self.main_stack.setCurrentIndex(index)
        for i, b in enumerate(self._main_tabs):
            active = i == index
            b.setChecked(active)
            b.setProperty("active", active)
            b.style().unpolish(b)
            b.style().polish(b)

    def _switch_log_tab(self, index: int) -> None:
        self.bot_stack.setCurrentIndex(index)
        for i, b in enumerate(self._log_tabs):
            active = i == index
            b.setChecked(active)
            b.setProperty("active", active)
            b.style().unpolish(b)
            b.style().polish(b)

    def _fmt_map(self, mid: int) -> str:
        name = KNOWN_MAP_NAMES.get(mid)
        return f"{mid} ({name})" if name else str(mid)

    def _fmt_lv_rs(self, snap: Dict[str, Any]) -> tuple[str, QColor]:
        lv = int(snap.get("level", 0))
        rs = int(snap.get("resets", -1))
        tbl_req = int(snap.get("nextResetReqLevel", 0))
        pname = str(snap.get("player", "") or "").strip()
        custom_lv = self._get_custom_reset_lv_for_char(pname)
        rs_mode = "auto_table" if self.cmb_rs_mode.currentIndex() == 0 else "fixed"
        eff_req, is_custom = resolve_effective_reset_level(
            custom_reset_level=custom_lv,
            reset_level_mode=rs_mode,
            tbl_req_lv=tbl_req,
            fixed_reset_lv=self.spn_rs_lv.value(),
        )
        cls_code = CLASS_ID_TO_CODE.get(int(snap.get("classId", -1)), "?")
        rs_s = f"RS {rs}" if rs >= 0 else "RS ?"
        req_s = f"/{eff_req}*" if is_custom else (f"/{eff_req}" if eff_req > 0 else "")
        txt = f"[{cls_code}] Lv {lv}{req_s} • {rs_s}"
        if eff_req > 0 and lv >= eff_req:
            return txt, QColor("#fbbf24")
        if lv < self.spn_return_lv.value():
            return txt, QColor("#38bdf8")
        if is_custom:
            return txt, QColor("#c084fc")
        return txt, QColor("#e2e8f0")

    def _refresh_lv_rs_column(self) -> None:
        for pid, row_idx in self._row_index_by_pid.items():
            if row_idx >= self.tbl_accs.rowCount():
                continue
            c = self._client_rows.get(pid, {})
            if not c.get("ok"):
                continue
            lv_txt, lv_col = self._fmt_lv_rs(c)
            it = self.tbl_accs.item(row_idx, 3)
            if it:
                it.setText(lv_txt)
                it.setForeground(lv_col)
                pname = str(c.get("player", "") or "").strip()
                custom_lv = self._get_custom_reset_lv_for_char(pname)
                it.setToolTip(
                    f"Mốc Reset riêng: Lv {custom_lv} (nhấp đúp để đổi)"
                    if custom_lv
                    else "Đang dùng mốc Reset chung (nhấp đúp để đặt Lv Reset riêng cho acc này)"
                )

    def _fmt_party_group_cell(self, char_name: str) -> tuple[str, QColor, str]:
        grp = find_party_group_for_char(self._get_party_groups(), char_name)
        if grp is None:
            return "Tự do", QColor("#64748b"), "Chưa gán nhóm Party cố định (nhấp đúp hoặc chuột phải để gán vào 1 Party)"
        gname = str(grp.get("name", "Party"))
        gcol = QColor(str(grp.get("color", "#38bdf8")))
        lead = str(grp.get("leader", "") or "").strip()
        is_lead_tag = " ★" if (lead and lead.lower() == char_name.strip().lower()) else ""
        ev_mode = str(grp.get("ev_mode", "default") or "default").strip().lower()
        ev_badge = " [EV]" if ev_mode == "ev" else (" [EVM]" if ev_mode == "evm" else "")
        ev_tip = (
            " • Event: /m ev (Map 40)"
            if ev_mode == "ev"
            else (" • Event: /m evm (Map 65 Master)" if ev_mode == "evm" else " • Event: mặc định chung")
        )
        lor_tip = (
            f" • Bãi Lor riêng: ({grp.get('lor_x')}, {grp.get('lor_y')})"
            if grp.get("use_custom_lor")
            else " • Bãi Lor: chung"
        )
        tip = f"Nhóm {gname}{ev_tip} • Đích Santa (62): ({grp.get('santa_x')}, {grp.get('santa_y')}){lor_tip} (nhấp đúp để đổi nhóm)"
        return f"● {gname}{ev_badge}{is_lead_tag}", gcol, tip

    def _fmt_dest_cell(self, char_name: str) -> tuple[str, QColor, str]:
        if not self.chk_enable_dest.isChecked():
            return "Tắt", QColor("#64748b"), "Đang tắt di chuyển tọa độ đích Map 62"
        dx, dy, src, grp = self._get_dest_for_char(char_name)
        if src == "custom":
            return f"Riêng ({dx}, {dy})", QColor("#c084fc"), f"Tọa độ ghi đè riêng cho {char_name} (nhấp đúp để sửa/xóa)"
        if src == "party" and grp is not None:
            gname = str(grp.get("name", "PT"))
            gcol = QColor(str(grp.get("color", "#38bdf8")))
            return f"{gname} ({dx}, {dy})", gcol, f"Tọa độ theo nhóm {gname} (nhấp đúp để đặt tọa độ riêng cho acc này)"
        return f"Chung ({dx}, {dy})", QColor("#38bdf8"), "Tọa độ chung mặc định (nhấp đúp để đặt tọa độ riêng)"

    def _fmt_star_cell(self, snap: Dict[str, Any]) -> tuple[str, QColor]:
        raw = snap.get("starCount", -1)
        try:
            cnt = int(raw)
        except Exception:
            cnt = -1
        if cnt < 0:
            return "-", QColor("#64748b")
        if cnt == 0:
            return "★ 0", QColor("#f87171")
        if cnt <= 5:
            return f"★ {cnt}", QColor("#fbbf24")
        return f"★ {cnt}", QColor("#fde047")

    def _fmt_party_cell(self, snap: Dict[str, Any]) -> tuple[str, QColor]:
        pt = snap.get("party") or {}
        if not pt.get("inParty"):
            return "Solo", QColor("#64748b")
        cnt = int(pt.get("memberCount", 0) or 0)
        if cnt <= 0:
            cnt = max(1, len(pt.get("members") or []))
        if pt.get("isLeader"):
            return f"★ Chủ PT ({cnt}/5)", QColor("#fbbf24")
        lead = str(pt.get("leaderName", "") or "").strip()
        if lead:
            return f"PT {cnt}/5 ({lead})", QColor("#38bdf8")
        return f"PT {cnt}/5", QColor("#38bdf8")

    def _refresh_dest_column(self) -> None:
        for pid, row_idx in self._row_index_by_pid.items():
            if row_idx >= self.tbl_accs.rowCount():
                continue
            c = self._client_rows.get(pid, {})
            pname = str(c.get("player", "")) if c.get("ok") else ""

            grp_txt, grp_col, grp_tip = self._fmt_party_group_cell(pname)
            it_grp = self.tbl_accs.item(row_idx, 7)
            if it_grp:
                it_grp.setText(grp_txt)
                it_grp.setForeground(grp_col)
                it_grp.setToolTip(grp_tip)

            dest_txt, dest_col, dest_tip = self._fmt_dest_cell(pname)
            it_dest = self.tbl_accs.item(row_idx, 11)
            if it_dest:
                it_dest.setText(dest_txt)
                it_dest.setForeground(dest_col)
                it_dest.setToolTip(dest_tip)

    def _pids_for_party_group(self, group_id: str) -> List[int]:
        groups = self._get_party_groups()
        grp = next((g for g in groups if g.get("id") == group_id), None)
        if grp is None:
            return []
        mlow = {str(m).strip().lower() for m in (grp.get("members") or []) if str(m).strip()}
        if not mlow:
            return []
        with self._cfg_lock:
            return sorted(
                pid
                for pid, c in self._client_rows.items()
                if c.get("ok") and str(c.get("player", "") or "").strip().lower() in mlow
            )

    def _refresh_party_filter_combo(self, groups: List[Dict[str, Any]]) -> None:
        cur_data = self.cmb_filter_pt.currentData() or "__all__"
        with self._cfg_lock:
            total_acc = len(self._client_rows)
        assigned_low = {
            str(m).strip().lower()
            for g in groups
            for m in (g.get("members") or [])
            if str(m).strip()
        }
        with self._cfg_lock:
            free_cnt = sum(
                1
                for c in self._client_rows.values()
                if not c.get("ok") or str(c.get("player", "") or "").strip().lower() not in assigned_low
            )

        self.cmb_filter_pt.blockSignals(True)
        self.cmb_filter_pt.clear()
        self.cmb_filter_pt.addItem(f"Tất cả ({total_acc})", "__all__")
        for g in groups:
            gid = str(g["id"])
            onl = len(self._pids_for_party_group(gid))
            self.cmb_filter_pt.addItem(f"● {g['name']} ({onl} onl)", gid)
        self.cmb_filter_pt.addItem(f"Tự do ({free_cnt})", "__free__")
        idx = self.cmb_filter_pt.findData(cur_data)
        self.cmb_filter_pt.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_filter_pt.blockSignals(False)
        self._apply_party_filter()

    def _apply_party_filter(self) -> None:
        flt = str(self.cmb_filter_pt.currentData() or "__all__")
        groups = self._get_party_groups()
        for r in range(self.tbl_accs.rowCount()):
            if flt == "__all__":
                self.tbl_accs.setRowHidden(r, False)
                continue
            it = self.tbl_accs.item(r, 0)
            pid = int(it.data(Qt.UserRole) or 0) if it else 0
            c = self._client_rows.get(pid, {})
            pname = str(c.get("player", "") or "").strip() if c.get("ok") else ""
            grp = find_party_group_for_char(groups, pname) if pname else None
            if flt == "__free__":
                show = (grp is None)
            else:
                show = (grp is not None and grp.get("id") == flt)
            self.tbl_accs.setRowHidden(r, not show)

    def _on_inline_party_santa_changed(self, group_id: str, x: int, y: int) -> None:
        nx, ny = _clamp_coord(x, 205), _clamp_coord(y, 25)
        changed = False
        with self._cfg_lock:
            for g in (self.cfg.get("party_groups") or []):
                if g.get("id") == group_id:
                    if int(g.get("santa_x", -1)) != nx or int(g.get("santa_y", -1)) != ny:
                        g["santa_x"] = nx
                        g["santa_y"] = ny
                        changed = True
                    break
            if changed:
                save_santa_config(self.cfg)
        if changed:
            self._refresh_dest_column()

    def _on_inline_party_lor_changed(self, group_id: str, use_custom: bool, x: int, y: int) -> None:
        nx, ny = _clamp_coord(x, 70), _clamp_coord(y, 147)
        changed = False
        with self._cfg_lock:
            for g in (self.cfg.get("party_groups") or []):
                if g.get("id") == group_id:
                    if (
                        bool(g.get("use_custom_lor", False)) != bool(use_custom)
                        or int(g.get("lor_x", -1)) != nx
                        or int(g.get("lor_y", -1)) != ny
                    ):
                        g["use_custom_lor"] = bool(use_custom)
                        g["lor_x"] = nx
                        g["lor_y"] = ny
                        changed = True
                    break
            if changed:
                save_santa_config(self.cfg)
        if changed:
            self._refresh_dest_column()

    def _on_inline_party_ev_mode_changed(self, group_id: str, ev_mode: str) -> None:
        mode = str(ev_mode or "default").strip().lower()
        if mode not in VALID_PARTY_EV_MODES:
            mode = "default"
        changed = False
        gname = group_id
        with self._cfg_lock:
            for g in (self.cfg.get("party_groups") or []):
                if g.get("id") == group_id:
                    gname = str(g.get("name", group_id))
                    if str(g.get("ev_mode", "default") or "default").strip().lower() != mode:
                        g["ev_mode"] = mode
                        changed = True
                    break
            if changed:
                save_santa_config(self.cfg)
        if changed:
            self._refresh_dest_column()
            desc = (
                "/m ev (Map 40 - EV Thường)"
                if mode == "ev"
                else ("/m evm (Map 65 - EV Master)" if mode == "evm" else "mặc định chung")
            )
            self._append_log(f"[MultiPT] {gname} → đặt Map Event: {desc}.", "info")

    def _on_inline_party_leader_changed(self, group_id: str, leader_name: str) -> None:
        lead = str(leader_name or "").strip()
        changed = False
        with self._cfg_lock:
            for g in (self.cfg.get("party_groups") or []):
                if g.get("id") == group_id:
                    if str(g.get("leader", "") or "").strip() != lead:
                        g["leader"] = lead
                        changed = True
                    break
            if changed:
                save_santa_config(self.cfg)
        if changed:
            self._refresh_dest_column()

    def _on_party_table_double_click(self, row: int, col: int) -> None:
        # Chỉ mở hộp thoại chỉnh sửa khi nhấp đúp vào tên PT (0) hoặc danh sách thành viên (5)
        if col in (0, 5):
            self._on_edit_party_group()

    def _refresh_party_groups_ui(self) -> None:
        groups = self._get_party_groups()
        n = len(groups)
        self.lbl_party_section_title.setText(f"NHÓM PARTY & TỌA ĐỘ RIÊNG ({n})")
        self.btn_nav_ops.setText(f"Điều hành & Nhiều Party ({n} PT)")
        self.lbl_party_empty_hint.setVisible(n == 0)

        prev_sel_id = self._selected_party_group_id()
        with self._cfg_lock:
            online_names_low = {
                str(c.get("player", "") or "").strip().lower()
                for c in self._client_rows.values()
                if c.get("ok") and str(c.get("player", "") or "").strip()
            }

        self.tbl_parties.setRowCount(0)
        sel_row = -1
        for r_idx, g in enumerate(groups):
            gid = str(g["id"])
            if gid == prev_sel_id:
                sel_row = r_idx
            self.tbl_parties.insertRow(r_idx)
            self.tbl_parties.setRowHeight(r_idx, 40)

            # Col 0: Tên nhóm + màu
            gcol = QColor(str(g.get("color", "#38bdf8")))
            it_name = QTableWidgetItem(f"● {g['name']}")
            it_name.setForeground(gcol)
            it_name.setData(Qt.UserRole, gid)
            it_name.setToolTip("Nhấp đúp để đổi tên, màu hoặc chọn thành viên")
            self.tbl_parties.setItem(r_idx, 0, it_name)

            # Col 1: Map Event (EV Thường / EV Master / Mặc định) — Chọn trực tiếp inline!
            cmb_ev = QComboBox()
            cmb_ev.addItem("Mặc định", "default")
            cmb_ev.addItem("EV (Map 40)", "ev")
            cmb_ev.addItem("Master (Map 65)", "evm")
            cur_ev = str(g.get("ev_mode", "default") or "default").strip().lower()
            ev_i = cmb_ev.findData(cur_ev)
            cmb_ev.setCurrentIndex(ev_i if ev_i >= 0 else 0)
            cmb_ev.setToolTip("Chọn map Event Square riêng cho Party này (/m ev = Map 40, /m evm = Map 65 Master)")
            cmb_ev.currentIndexChanged.connect(
                lambda _i, g_id=gid, cb=cmb_ev: self._on_inline_party_ev_mode_changed(g_id, str(cb.currentData() or "default"))
            )
            self.tbl_parties.setCellWidget(r_idx, 1, cmb_ev)

            # Col 2: Tọa độ Map Santa (62) — Sửa trực tiếp inline + nút Lấy!
            w_santa = QWidget()
            ls = QHBoxLayout(w_santa)
            ls.setContentsMargins(4, 2, 4, 2)
            ls.setSpacing(4)
            lbl_sx = QLabel("X")
            lbl_sx.setStyleSheet("color: #94a3b8; font-size: 10.5px; font-weight: 700;")
            spn_sx = QSpinBox()
            spn_sx.setRange(0, 255)
            spn_sx.setValue(_clamp_coord(g.get("santa_x", 205), 205))
            spn_sx.setFixedWidth(54)
            lbl_sy = QLabel("Y")
            lbl_sy.setStyleSheet("color: #94a3b8; font-size: 10.5px; font-weight: 700;")
            spn_sy = QSpinBox()
            spn_sy.setRange(0, 255)
            spn_sy.setValue(_clamp_coord(g.get("santa_y", 25), 25))
            spn_sy.setFixedWidth(54)
            btn_grab = QPushButton("Lấy")
            btn_grab.setProperty("tone", "primary")
            btn_grab.setProperty("compact", True)
            btn_grab.setFixedWidth(40)
            btn_grab.setToolTip("Lấy tọa độ Map 62 từ Acc đang chọn (hoặc thành viên của PT đang ở Map 62)")
            spn_sx.valueChanged.connect(
                lambda val, g_id=gid, sy=spn_sy: self._on_inline_party_santa_changed(g_id, val, sy.value())
            )
            spn_sy.valueChanged.connect(
                lambda val, g_id=gid, sx=spn_sx: self._on_inline_party_santa_changed(g_id, sx.value(), val)
            )
            btn_grab.clicked.connect(
                lambda checked=False, g_id=gid, sx=spn_sx, sy=spn_sy: self._on_grab_santa_for_party(g_id, sx, sy)
            )
            ls.addWidget(lbl_sx)
            ls.addWidget(spn_sx)
            ls.addWidget(lbl_sy)
            ls.addWidget(spn_sy)
            ls.addWidget(btn_grab)
            self.tbl_parties.setCellWidget(r_idx, 2, w_santa)

            # Col 3: Bãi Lorencia (Map 0) riêng — Toggle + X/Y inline
            w_lor = QWidget()
            ll = QHBoxLayout(w_lor)
            ll.setContentsMargins(4, 2, 4, 2)
            ll.setSpacing(4)
            chk_lor = QCheckBox("Riêng")
            chk_lor.setChecked(bool(g.get("use_custom_lor", False)))
            chk_lor.setToolTip("Bật để dùng bãi Lorencia (Map 0) riêng cho Party này")
            spn_lx = QSpinBox()
            spn_lx.setRange(0, 255)
            spn_lx.setValue(_clamp_coord(g.get("lor_x", 70), 70))
            spn_lx.setFixedWidth(52)
            spn_lx.setEnabled(chk_lor.isChecked())
            spn_ly = QSpinBox()
            spn_ly.setRange(0, 255)
            spn_ly.setValue(_clamp_coord(g.get("lor_y", 147), 147))
            spn_ly.setFixedWidth(52)
            spn_ly.setEnabled(chk_lor.isChecked())

            def _bind_lor(g_id=gid, ck=chk_lor, lx=spn_lx, ly=spn_ly):
                def _on_toggle(checked: bool):
                    lx.setEnabled(checked)
                    ly.setEnabled(checked)
                    self._on_inline_party_lor_changed(g_id, checked, lx.value(), ly.value())

                ck.toggled.connect(_on_toggle)
                lx.valueChanged.connect(lambda v: self._on_inline_party_lor_changed(g_id, ck.isChecked(), v, ly.value()))
                ly.valueChanged.connect(lambda v: self._on_inline_party_lor_changed(g_id, ck.isChecked(), lx.value(), v))

            _bind_lor()
            ll.addWidget(chk_lor)
            ll.addWidget(spn_lx)
            ll.addWidget(spn_ly)
            self.tbl_parties.setCellWidget(r_idx, 3, w_lor)

            # Col 4: Chủ PT inline ComboBox
            members = list(g.get("members") or [])
            cmb_lead = QComboBox()
            cmb_lead.addItem("Tự động", "")
            for nm in members:
                cmb_lead.addItem(f"★ {nm}", nm)
            cur_lead = str(g.get("leader", "") or "").strip()
            l_idx = cmb_lead.findData(cur_lead)
            cmb_lead.setCurrentIndex(l_idx if l_idx >= 0 else 0)
            cmb_lead.currentIndexChanged.connect(
                lambda _i, g_id=gid, cb=cmb_lead: self._on_inline_party_leader_changed(g_id, str(cb.currentData() or ""))
            )
            self.tbl_parties.setCellWidget(r_idx, 4, cmb_lead)

            # Col 5: Thành viên
            onl_cnt = sum(1 for m in members if m.strip().lower() in online_names_low)
            mem_preview = ", ".join(members) if members else "(chưa có thành viên — nhấp đúp để chọn)"
            it_mem = QTableWidgetItem(f"[{len(members)}/5 • {onl_cnt} onl]  {mem_preview}")
            it_mem.setForeground(
                QColor("#f87171") if len(members) > 5 else (QColor("#e2e8f0") if members else QColor("#64748b"))
            )
            it_mem.setToolTip(f"{mem_preview}\n(Nhấp đúp để thêm/bớt thành viên)")
            self.tbl_parties.setItem(r_idx, 5, it_mem)

            # Col 6: Nút Chọn + Chạy/Dừng PT
            grp_pids = self._pids_for_party_group(gid)
            any_running = any(self.manager.is_running(p) for p in grp_pids)
            w_act = QWidget()
            la = QHBoxLayout(w_act)
            la.setContentsMargins(4, 2, 4, 2)
            la.setSpacing(4)
            btn_sel = QPushButton("Chọn")
            btn_sel.setProperty("compact", True)
            btn_sel.setToolTip("Tích chọn các tài khoản thuộc Party này ở bảng trên")
            btn_sel.clicked.connect(lambda checked=False, g_id=gid: self._on_select_party_members(g_id))
            btn_run = QPushButton("Dừng PT" if any_running else "Chạy PT")
            btn_run.setObjectName("btnPartyRun")
            btn_run.setProperty("tone", "danger" if any_running else "success")
            btn_run.setProperty("compact", True)
            btn_run.setEnabled(len(grp_pids) > 0)
            btn_run.clicked.connect(lambda checked=False, g_id=gid: self._on_toggle_party_group_run(g_id))
            la.addWidget(btn_sel)
            la.addWidget(btn_run, 1)
            self.tbl_parties.setCellWidget(r_idx, 6, w_act)

        if sel_row >= 0:
            self.tbl_parties.selectRow(sel_row)
        elif self.tbl_parties.rowCount() > 0:
            self.tbl_parties.selectRow(0)

        self._refresh_party_filter_combo(groups)

    def _refresh_party_run_buttons(self) -> None:
        for r_idx in range(self.tbl_parties.rowCount()):
            it = self.tbl_parties.item(r_idx, 0)
            cell = self.tbl_parties.cellWidget(r_idx, 6)
            btn = cell.findChild(QPushButton, "btnPartyRun") if cell is not None else None
            if not it or not isinstance(btn, QPushButton):
                continue
            gid = str(it.data(Qt.UserRole) or "")
            grp_pids = self._pids_for_party_group(gid)
            any_running = any(self.manager.is_running(p) for p in grp_pids)
            want_txt = "Dừng PT" if any_running else "Chạy PT"
            want_tone = "danger" if any_running else "success"
            btn.setEnabled(len(grp_pids) > 0)
            if btn.text() != want_txt or btn.property("tone") != want_tone:
                btn.setText(want_txt)
                btn.setProperty("tone", want_tone)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

    def _selected_party_group_id(self) -> str:
        row = self.tbl_parties.currentRow()
        if row < 0 or row >= self.tbl_parties.rowCount():
            return ""
        it = self.tbl_parties.item(row, 0)
        return str(it.data(Qt.UserRole) or "") if it else ""

    def _assign_chars_to_group(self, char_names: List[str], target_gid: str, clear_per_acc: bool = True) -> None:
        clean = [str(n or "").strip() for n in char_names if str(n or "").strip()]
        if not clean:
            return
        clean_low = {n.lower() for n in clean}
        groups = self._get_party_groups()

        # Gỡ khỏi mọi nhóm cũ trước
        for g in groups:
            g["members"] = [m for m in (g.get("members") or []) if m.strip().lower() not in clean_low]
            if str(g.get("leader", "")).strip().lower() in clean_low:
                g["leader"] = ""

        target_grp = None
        if target_gid:
            for g in groups:
                if g.get("id") == target_gid:
                    target_grp = g
                    for nm in clean:
                        if nm.lower() not in {m.lower() for m in g["members"]}:
                            g["members"].append(nm)
                    break

        if clear_per_acc and target_grp is not None:
            with self._cfg_lock:
                per = self.cfg.setdefault("per_account_dest", {})
                for k in list(per.keys()):
                    if str(k).strip().lower() in clean_low:
                        per.pop(k, None)

        self._save_party_groups(groups)
        if target_grp is not None:
            self._append_log(
                f"[MultiPT] Đã gán {len(clean)} acc ({', '.join(clean)}) → {target_grp['name']} "
                f"[Santa ({target_grp['santa_x']},{target_grp['santa_y']})].",
                "ok",
            )
        else:
            self._append_log(f"[MultiPT] Đã chuyển {len(clean)} acc ({', '.join(clean)}) về chế độ Tự do.", "info")

    def _on_add_party_group(self, prefill_members: Optional[List[str]] = None) -> None:
        groups = self._get_party_groups()
        with self._cfg_lock:
            sx = int(self.cfg.get("santa_dest_x", 205))
            sy = int(self.cfg.get("santa_dest_y", 25))
            lx = int(self.cfg.get("lorencia_x", 70))
            ly = int(self.cfg.get("lorencia_y", 147))
            live_copy = dict(self._client_rows)

        # Nếu đang chọn 1 acc đang ở Map 62, gợi ý luôn tọa độ của acc đó
        sel_pid = self._selected_row_pid()
        sel_c = live_copy.get(sel_pid) if sel_pid else None
        if sel_c and sel_c.get("ok") and int(sel_c.get("mapId", -1)) == SANTA_TOWN_MAP:
            cx, cy = int(sel_c.get("x", -1)), int(sel_c.get("y", -1))
            if 0 <= cx <= 255 and 0 <= cy <= 255:
                sx, sy = cx, cy

        template = None
        if prefill_members:
            template = {
                "id": "",
                "name": f"Party {len(groups) + 1}",
                "leader": "",
                "ev_mode": "default",
                "santa_x": sx,
                "santa_y": sy,
                "use_custom_lor": False,
                "lor_x": lx,
                "lor_y": ly,
                "members": list(prefill_members),
                "color": PARTY_GROUP_COLORS[len(groups) % len(PARTY_GROUP_COLORS)],
            }

        dlg = PartyGroupDialog(template, groups, live_copy, sx, sy, lx, ly, self)
        if dlg.exec() == QDialog.Accepted:
            new_grp = dlg.result_group()
            new_low = {m.strip().lower() for m in new_grp["members"]}
            for g in groups:
                g["members"] = [m for m in g["members"] if m.strip().lower() not in new_low]
            groups.append(new_grp)
            if dlg.should_clear_per_acc_dest() and new_low:
                with self._cfg_lock:
                    per = self.cfg.setdefault("per_account_dest", {})
                    for k in list(per.keys()):
                        if str(k).strip().lower() in new_low:
                            per.pop(k, None)
            self._save_party_groups(groups)
            self._switch_main_tab(self.TAB_OPS)
            ev_m = str(new_grp.get("ev_mode", "default") or "default").lower()
            ev_s = "/m ev (Map 40)" if ev_m == "ev" else ("/m evm (Map 65)" if ev_m == "evm" else "mặc định")
            self._append_log(
                f"[MultiPT] Đã tạo {new_grp['name']} • Event: {ev_s} • Santa ({new_grp['santa_x']},{new_grp['santa_y']}) • {len(new_grp['members'])} thành viên.",
                "ok",
            )

    def _on_edit_party_group(self, group_id: Optional[str] = None) -> None:
        gid = group_id or self._selected_party_group_id()
        groups = self._get_party_groups()
        target = next((g for g in groups if g.get("id") == gid), None)
        if target is None:
            QMessageBox.information(self, "Chọn Party", "Hãy chọn 1 nhóm Party trong bảng bên dưới để chỉnh sửa.")
            return
        with self._cfg_lock:
            sx = int(self.cfg.get("santa_dest_x", 205))
            sy = int(self.cfg.get("santa_dest_y", 25))
            lx = int(self.cfg.get("lorencia_x", 70))
            ly = int(self.cfg.get("lorencia_y", 147))
            live_copy = dict(self._client_rows)

        dlg = PartyGroupDialog(target, groups, live_copy, sx, sy, lx, ly, self)
        if dlg.exec() == QDialog.Accepted:
            updated = dlg.result_group()
            upd_low = {m.strip().lower() for m in updated["members"]}
            new_list: List[Dict[str, Any]] = []
            for g in groups:
                if g.get("id") == gid:
                    new_list.append(updated)
                else:
                    g["members"] = [m for m in g["members"] if m.strip().lower() not in upd_low]
                    new_list.append(g)
            if dlg.should_clear_per_acc_dest() and upd_low:
                with self._cfg_lock:
                    per = self.cfg.setdefault("per_account_dest", {})
                    for k in list(per.keys()):
                        if str(k).strip().lower() in upd_low:
                            per.pop(k, None)
            self._save_party_groups(new_list)
            ev_m = str(updated.get("ev_mode", "default") or "default").lower()
            ev_s = "/m ev (Map 40)" if ev_m == "ev" else ("/m evm (Map 65)" if ev_m == "evm" else "mặc định")
            self._append_log(
                f"[MultiPT] Đã cập nhật {updated['name']} • Event: {ev_s} • Santa ({updated['santa_x']},{updated['santa_y']}) • {len(updated['members'])} thành viên.",
                "ok",
            )

    def _on_delete_party_group(self) -> None:
        gid = self._selected_party_group_id()
        groups = self._get_party_groups()
        target = next((g for g in groups if g.get("id") == gid), None)
        if target is None:
            QMessageBox.information(self, "Chọn Party", "Hãy chọn 1 nhóm Party cần xóa.")
            return
        ans = QMessageBox.question(
            self,
            "Xóa nhóm Party",
            f"Bạn có chắc muốn xóa nhóm '{target['name']}'?\nCác thành viên sẽ trở về chế độ Tự do.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        remaining = [g for g in groups if g.get("id") != gid]
        self._save_party_groups(remaining)
        self._append_log(f"[MultiPT] Đã xóa nhóm {target['name']}.", "warn")

    def _on_grab_santa_for_party(
        self,
        group_id: Optional[str] = None,
        spn_sx: Optional[QSpinBox] = None,
        spn_sy: Optional[QSpinBox] = None,
    ) -> None:
        gid = group_id or self._selected_party_group_id()
        groups = self._get_party_groups()
        target = next((g for g in groups if g.get("id") == gid), None)
        if target is None:
            QMessageBox.information(self, "Chọn Party", "Hãy chọn 1 nhóm Party trước.")
            return

        # Ưu tiên: (1) Acc đang chọn trong bảng nếu đang ở Map 62 -> (2) Thành viên của chính PT này đang ở Map 62 -> (3) Acc đang chọn ở bất kỳ map nào
        sel_pid = self._selected_row_pid()
        sel_c = self._client_rows.get(sel_pid) if sel_pid else None
        src_c = None
        if sel_c and sel_c.get("ok") and int(sel_c.get("mapId", -1)) == SANTA_TOWN_MAP:
            src_c = sel_c
        if src_c is None:
            for mpid in self._pids_for_party_group(gid):
                mc = self._client_rows.get(mpid)
                if mc and mc.get("ok") and int(mc.get("mapId", -1)) == SANTA_TOWN_MAP:
                    src_c = mc
                    break
        if src_c is None and sel_c and sel_c.get("ok"):
            src_c = sel_c

        if not src_c:
            QMessageBox.information(
                self,
                "Chọn Acc",
                "Hãy bấm chọn 1 dòng tài khoản ở bảng trên (hoặc để 1 thành viên của Party đứng trong Map 62) để lấy tọa độ.",
            )
            return
        x, y = int(src_c.get("x", -1)), int(src_c.get("y", -1))
        if x < 0 or y < 0 or x > 255 or y > 255:
            QMessageBox.warning(self, "Tọa độ không hợp lệ", "Không đọc được tọa độ hợp lệ từ tài khoản này.")
            return
        if spn_sx is not None and spn_sy is not None:
            spn_sx.setValue(x)
            spn_sy.setValue(y)
        else:
            target["santa_x"] = x
            target["santa_y"] = y
            self._save_party_groups(groups)
        self._append_log(
            f"[MultiPT] Đã lấy tọa độ ({x}, {y}) từ {src_c.get('player')} cho {target['name']}.",
            "ok",
        )

    def _on_assign_checked_to_party(self) -> None:
        gid = self._selected_party_group_id()
        if not gid:
            QMessageBox.information(self, "Chọn Party", "Hãy tạo hoặc chọn 1 nhóm Party ở bảng bên dưới trước.")
            return
        pids = self._checked_pids()
        if not pids:
            spid = self._selected_row_pid()
            if spid:
                pids = [spid]
        names = [
            str(self._client_rows[p].get("player", "") or "").strip()
            for p in pids
            if p in self._client_rows and self._client_rows[p].get("ok")
        ]
        names = [n for n in names if n]
        if not names:
            QMessageBox.information(self, "Chọn Acc", "Hãy tích chọn (hoặc bấm chọn) ít nhất 1 tài khoản ở bảng trên.")
            return
        self._assign_chars_to_group(names, gid, clear_per_acc=True)

    def _on_auto_split_parties(self) -> None:
        pids = self._checked_pids()
        if not pids:
            pids = sorted(pid for pid, c in self._client_rows.items() if c.get("ok") and c.get("player"))
        names = [
            str(self._client_rows[p].get("player", "") or "").strip()
            for p in pids
            if p in self._client_rows and self._client_rows[p].get("ok")
        ]
        names = [n for n in names if n]
        if not names:
            QMessageBox.information(self, "Chưa có Acc", "Hãy quét tài khoản MEGAMU trước khi chia nhanh nhóm Party.")
            return
        existing = self._get_party_groups()
        with self._cfg_lock:
            sx = int(self.cfg.get("santa_dest_x", 205))
            sy = int(self.cfg.get("santa_dest_y", 25))
            lx = int(self.cfg.get("lorencia_x", 70))
            ly = int(self.cfg.get("lorencia_y", 147))
        new_groups = auto_split_accounts_into_parties(
            names,
            existing,
            default_santa_x=sx,
            default_santa_y=sy,
            default_lor_x=lx,
            default_lor_y=ly,
            max_size=5,
        )
        self._save_party_groups(new_groups)
        self._switch_main_tab(self.TAB_OPS)
        self._append_log(
            f"[MultiPT] Đã chia nhanh {len(names)} tài khoản thành {len(new_groups)} nhóm Party (mỗi nhóm tối đa 5 acc). "
            "Hãy nhập hoặc bấm 'Lấy' tọa độ Santa riêng ngay trên từng dòng Party!",
            "ok",
        )

    def _on_select_party_members(self, group_id: Optional[str] = None) -> None:
        gid = group_id or self._selected_party_group_id()
        if not gid:
            return
        grp_pids = set(self._pids_for_party_group(gid))
        for r in range(self.tbl_accs.rowCount()):
            it = self.tbl_accs.item(r, 0)
            if it:
                pid = int(it.data(Qt.UserRole) or 0)
                it.setCheckState(Qt.Checked if pid in grp_pids else Qt.Unchecked)

    def _on_start_party_group(self, group_id: Optional[str] = None) -> None:
        gid = group_id or self._selected_party_group_id()
        groups = self._get_party_groups()
        target = next((g for g in groups if g.get("id") == gid), None)
        if target is None:
            return
        pids = self._pids_for_party_group(gid)
        if not pids:
            QMessageBox.information(self, "Chưa mở Acc", f"Nhóm {target['name']} chưa có tài khoản nào đang online.")
            return
        self._persist_ui_config()
        self.manager.start_enter_santa(pids, self._build_worker_options)
        for pid in pids:
            self._on_account_state_changed(pid, "Đang khởi động...", "info")
        self._refresh_party_groups_ui()
        ev_m = str(target.get("ev_mode", "default") or "default").lower()
        ev_s = (
            "/m ev (Map 40)"
            if ev_m == "ev"
            else ("/m evm (Map 65)" if ev_m == "evm" else ("/m ev" if int(self.cfg.get("ev_cmd_index", 0) or 0) == 0 else "/m evm"))
        )
        self._append_log(
            f"[MultiPT] Bắt đầu chạy {target['name']} ({len(pids)} acc) → {ev_s} → Santa ({target['santa_x']},{target['santa_y']}).",
            "ok",
        )

    def _on_stop_party_group(self, group_id: Optional[str] = None) -> None:
        gid = group_id or self._selected_party_group_id()
        groups = self._get_party_groups()
        target = next((g for g in groups if g.get("id") == gid), None)
        if target is None:
            return
        pids = self._pids_for_party_group(gid)
        stopped = 0
        for pid in pids:
            if self.manager.is_running(pid):
                self.manager.stop_pid(pid)
                stopped += 1
        self._refresh_party_groups_ui()
        if stopped > 0:
            self._append_log(f"[MultiPT] Đã dừng {stopped} acc thuộc {target['name']}.", "warn")

    def _on_toggle_party_group_run(self, group_id: str) -> None:
        pids = self._pids_for_party_group(group_id)
        if any(self.manager.is_running(p) for p in pids):
            self._on_stop_party_group(group_id)
        else:
            self._on_start_party_group(group_id)

    def _on_quick_assign_selected_party(self) -> None:
        pid = self._selected_row_pid()
        c = self._client_rows.get(pid) if pid else None
        if not c or not c.get("ok") or not c.get("player"):
            return
        pname = str(c["player"]).strip()
        menu = QMenu(self)
        groups = self._get_party_groups()
        cur_grp = find_party_group_for_char(groups, pname)
        for g in groups:
            mark = "✓ " if (cur_grp and cur_grp.get("id") == g.get("id")) else ""
            act = menu.addAction(
                f"{mark}{g['name']} — Santa ({g['santa_x']},{g['santa_y']}) [{len(g['members'])}/5]"
            )
            act.triggered.connect(lambda checked=False, gid=g["id"], nm=pname: self._assign_chars_to_group([nm], gid))
        if groups:
            menu.addSeparator()
        act_new = menu.addAction(f"+ Tạo Party mới với {pname}...")
        act_new.triggered.connect(lambda checked=False, nm=pname: self._on_add_party_group([nm]))
        if cur_grp is not None:
            act_free = menu.addAction("Gỡ khỏi nhóm (về Tự do)")
            act_free.triggered.connect(lambda checked=False, nm=pname: self._assign_chars_to_group([nm], "", clear_per_acc=False))
        from PySide6.QtGui import QCursor
        menu.exec(QCursor.pos())

    def _on_accounts_context_menu(self, pos) -> None:
        pids = self._checked_pids()
        sel_pid = self._selected_row_pid()
        if sel_pid and sel_pid not in pids:
            target_pids = [sel_pid]
        else:
            target_pids = pids or ([sel_pid] if sel_pid else [])
        names = [
            str(self._client_rows[p].get("player", "") or "").strip()
            for p in target_pids
            if p in self._client_rows and self._client_rows[p].get("ok")
        ]
        names = [n for n in names if n]
        if not names:
            return

        menu = QMenu(self)
        groups = self._get_party_groups()
        label_prefix = f"Gán {len(names)} acc vào" if len(names) > 1 else f"Gán {names[0]} vào"
        for g in groups:
            act = menu.addAction(
                f"{label_prefix} {g['name']} ({g['santa_x']},{g['santa_y']}) [{len(g['members'])}/5]"
            )
            act.triggered.connect(lambda checked=False, gid=g["id"], nms=list(names): self._assign_chars_to_group(nms, gid))
        act_new = menu.addAction(f"+ Tạo Party mới từ {len(names)} acc này...")
        act_new.triggered.connect(lambda checked=False, nms=list(names): self._on_add_party_group(nms))
        act_free = menu.addAction("Gỡ khỏi nhóm Party (về Tự do)")
        act_free.triggered.connect(lambda checked=False, nms=list(names): self._assign_chars_to_group(nms, "", clear_per_acc=False))
        menu.addSeparator()
        act_dest = menu.addAction("Đặt tọa độ đích riêng cho Acc đang chọn...")
        act_dest.triggered.connect(self._on_edit_account_dest)
        act_rs = menu.addAction("Đặt mốc Level Reset riêng cho Acc đang chọn...")
        act_rs.triggered.connect(self._on_edit_account_reset_level)
        menu.exec(self.tbl_accs.viewport().mapToGlobal(pos))

    def _refresh_pt_leader_combo(self, clients: List[Dict[str, Any]]) -> None:
        cur_val = str(self.cmb_pt_leader.currentData() or self.cfg.get("auto_pt_leader", "") or "").strip()
        seen_names: List[str] = []
        for c in clients:
            if c.get("ok"):
                nm = str(c.get("player", "") or "").strip()
                if nm and nm not in seen_names:
                    seen_names.append(nm)
        self.cmb_pt_leader.blockSignals(True)
        self.cmb_pt_leader.clear()
        self.cmb_pt_leader.addItem("Tự động (chia nhóm 5)", "")
        for nm in seen_names:
            self.cmb_pt_leader.addItem(nm, nm)
        if cur_val and cur_val not in seen_names:
            self.cmb_pt_leader.addItem(f"{cur_val} (đã lưu)", cur_val)
        idx = self.cmb_pt_leader.findData(cur_val)
        self.cmb_pt_leader.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_pt_leader.blockSignals(False)

    def _on_clients_updated(self, clients: List[Dict[str, Any]]) -> None:
        prev_checked = self._checked_pids()
        prev_sniff = self.cmb_sniff_pid.currentData()

        with self._cfg_lock:
            self._client_rows.clear()
        self._row_index_by_pid.clear()
        self.tbl_accs.setRowCount(0)
        self.cmb_sniff_pid.clear()
        self._refresh_pt_leader_combo(clients)

        for row_idx, c in enumerate(clients):
            pid = int(c.get("pid", 0))
            with self._cfg_lock:
                self._client_rows[pid] = c
            self._row_index_by_pid[pid] = row_idx
            self.tbl_accs.insertRow(row_idx)
            self.tbl_accs.setRowHeight(row_idx, 30)

            ok = bool(c.get("ok"))
            pname = str(c.get("player", "")) if ok else "ERR"
            mid = int(c.get("mapId", -1)) if ok else -1
            pos = f"({c.get('x', -1)}, {c.get('y', -1)})" if ok else "-"

            # Col 0: Checkbox
            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            auto_check = (pid in prev_checked) or (not prev_checked and mid in (*EVENT_SQUARE_MAPS, SANTA_TOWN_MAP))
            chk_item.setCheckState(Qt.Checked if auto_check else Qt.Unchecked)
            chk_item.setData(Qt.UserRole, pid)
            self.tbl_accs.setItem(row_idx, 0, chk_item)

            # Col 1..2
            self.tbl_accs.setItem(row_idx, 1, QTableWidgetItem(str(pid)))
            self.tbl_accs.setItem(row_idx, 2, QTableWidgetItem(pname))

            # Col 3: Lv / RS
            lv_txt, lv_col = self._fmt_lv_rs(c) if ok else ("-", QColor("#f87171"))
            it_lv = QTableWidgetItem(lv_txt)
            it_lv.setForeground(lv_col)
            if ok:
                c_lv = self._get_custom_reset_lv_for_char(pname)
                it_lv.setToolTip(
                    f"Mốc Reset riêng: Lv {c_lv} (nhấp đúp để đổi)"
                    if c_lv
                    else "Đang dùng mốc Reset chung (nhấp đúp để đặt Lv Reset riêng cho acc này)"
                )
            self.tbl_accs.setItem(row_idx, 3, it_lv)

            # Col 4: Points
            pts = int(c.get("points", 0)) if ok else 0
            it_pt = QTableWidgetItem(str(pts) if ok else "-")
            it_pt.setForeground(QColor("#c084fc") if pts > 0 else QColor("#64748b"))
            self.tbl_accs.setItem(row_idx, 4, it_pt)

            # Col 5: Sao (Star of Sacred Birth trong rương)
            star_txt, star_col = self._fmt_star_cell(c) if ok else ("-", QColor("#64748b"))
            it_star = QTableWidgetItem(star_txt)
            it_star.setForeground(star_col)
            it_star.setTextAlignment(Qt.AlignCenter)
            self.tbl_accs.setItem(row_idx, 5, it_star)

            # Col 6: Helper
            h_act = bool(c.get("helperActive", False)) if ok else False
            it_hlp = QTableWidgetItem("BẬT" if h_act else "TẮT")
            it_hlp.setForeground(QColor("#4ade80") if h_act else QColor("#64748b"))
            self.tbl_accs.setItem(row_idx, 6, it_hlp)

            # Col 7: Nhóm PT (Multi-Party Group)
            grp_txt, grp_col, grp_tip = self._fmt_party_group_cell(pname) if ok else ("-", QColor("#64748b"), "")
            it_grp = QTableWidgetItem(grp_txt)
            it_grp.setForeground(grp_col)
            it_grp.setToolTip(grp_tip)
            self.tbl_accs.setItem(row_idx, 7, it_grp)

            # Col 8: Party (in-game status)
            pt_txt, pt_col = self._fmt_party_cell(c) if ok else ("-", QColor("#64748b"))
            it_pty = QTableWidgetItem(pt_txt)
            it_pty.setForeground(pt_col)
            self.tbl_accs.setItem(row_idx, 8, it_pty)

            # Col 9: Map
            it_map = QTableWidgetItem(self._fmt_map(mid) if ok else "-")
            if mid == SANTA_TOWN_MAP:
                it_map.setForeground(QColor("#4ade80"))
            elif mid in EVENT_SQUARE_MAPS:
                it_map.setForeground(QColor("#38bdf8"))
            elif mid == LORENCIA_MAP:
                it_map.setForeground(QColor("#fbbf24"))
            self.tbl_accs.setItem(row_idx, 9, it_map)

            # Col 10: Pos
            self.tbl_accs.setItem(row_idx, 10, QTableWidgetItem(pos))

            # Col 11: Map 62 Dest
            dest_txt, dest_col, dest_tip = self._fmt_dest_cell(pname)
            it_dest = QTableWidgetItem(dest_txt)
            it_dest.setForeground(dest_col)
            it_dest.setToolTip(dest_tip)
            self.tbl_accs.setItem(row_idx, 11, it_dest)

            # Col 12: Status
            running = self.manager.is_running(pid)
            default_st = "Đang chạy..." if running else ("Đang ở Map 62" if mid == SANTA_TOWN_MAP else "Sẵn sàng")
            it_st = QTableWidgetItem(default_st if ok else str(c.get("error", "ERR")))
            it_st.setForeground(QColor("#4ade80") if mid == SANTA_TOWN_MAP else (QColor("#f87171") if not ok else QColor("#94a3b8")))
            self.tbl_accs.setItem(row_idx, 12, it_st)

            # Col 13: Action button
            btn = QPushButton("Dừng" if running else "Chạy")
            btn.setProperty("tone", "danger" if running else "success")
            btn.clicked.connect(lambda checked=False, p=pid: self._on_row_action(p))
            self.tbl_accs.setCellWidget(row_idx, 13, btn)

            self.cmb_sniff_pid.addItem(f"{pname} (PID {pid} • Map {mid})", pid)

        if prev_sniff is not None:
            idx = self.cmb_sniff_pid.findData(prev_sniff)
            if idx >= 0:
                self.cmb_sniff_pid.setCurrentIndex(idx)

        self._refresh_party_groups_ui()
        self._update_metrics()
        self.lbl_footer.setText(f"Đã quét {len(clients)} tài khoản MEGAMU.exe.")

    def _on_account_snapshot_updated(self, pid: int, snap: Dict[str, Any]) -> None:
        with self._cfg_lock:
            self._client_rows[pid] = snap
        row_idx = self._row_index_by_pid.get(pid)
        if row_idx is None or row_idx >= self.tbl_accs.rowCount():
            return
        mid = int(snap.get("mapId", -1))
        pname = str(snap.get("player", ""))
        self.tbl_accs.item(row_idx, 2).setText(pname)

        lv_txt, lv_col = self._fmt_lv_rs(snap)
        it_lv = self.tbl_accs.item(row_idx, 3)
        it_lv.setText(lv_txt)
        it_lv.setForeground(lv_col)

        pts = int(snap.get("points", 0))
        it_pt = self.tbl_accs.item(row_idx, 4)
        it_pt.setText(str(pts))
        it_pt.setForeground(QColor("#c084fc") if pts > 0 else QColor("#64748b"))

        star_txt, star_col = self._fmt_star_cell(snap)
        it_star = self.tbl_accs.item(row_idx, 5)
        it_star.setText(star_txt)
        it_star.setForeground(star_col)

        h_act = bool(snap.get("helperActive", False))
        it_hlp = self.tbl_accs.item(row_idx, 6)
        it_hlp.setText("BẬT" if h_act else "TẮT")
        it_hlp.setForeground(QColor("#4ade80") if h_act else QColor("#64748b"))

        grp_txt, grp_col, grp_tip = self._fmt_party_group_cell(pname)
        it_grp = self.tbl_accs.item(row_idx, 7)
        it_grp.setText(grp_txt)
        it_grp.setForeground(grp_col)
        it_grp.setToolTip(grp_tip)

        pt_txt, pt_col = self._fmt_party_cell(snap)
        it_pty = self.tbl_accs.item(row_idx, 8)
        it_pty.setText(pt_txt)
        it_pty.setForeground(pt_col)

        it_map = self.tbl_accs.item(row_idx, 9)
        it_map.setText(self._fmt_map(mid))
        if mid == SANTA_TOWN_MAP:
            it_map.setForeground(QColor("#4ade80"))
        elif mid in EVENT_SQUARE_MAPS:
            it_map.setForeground(QColor("#38bdf8"))
        elif mid == LORENCIA_MAP:
            it_map.setForeground(QColor("#fbbf24"))
        else:
            it_map.setForeground(QColor("#cbd5e1"))

        self.tbl_accs.item(row_idx, 10).setText(f"({snap.get('x', -1)}, {snap.get('y', -1)})")

        dest_txt, dest_col, dest_tip = self._fmt_dest_cell(pname)
        it_dest = self.tbl_accs.item(row_idx, 11)
        it_dest.setText(dest_txt)
        it_dest.setForeground(dest_col)
        it_dest.setToolTip(dest_tip)

        self._update_metrics()

    def _on_account_state_changed(self, pid: int, status_text: str, tone: str) -> None:
        row_idx = self._row_index_by_pid.get(pid)
        if row_idx is not None and row_idx < self.tbl_accs.rowCount():
            it_st = self.tbl_accs.item(row_idx, 12)
            it_st.setText(status_text)
            color_map = {"ok": "#4ade80", "info": "#38bdf8", "warn": "#fbbf24", "danger": "#f87171"}
            it_st.setForeground(QColor(color_map.get(tone, "#cbd5e1")))

            running = self.manager.is_running(pid)
            btn = self.tbl_accs.cellWidget(row_idx, 13)
            if isinstance(btn, QPushButton):
                btn.setText("Dừng" if running else "Chạy")
                btn.setProperty("tone", "danger" if running else "success")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self._refresh_party_run_buttons()
        self._update_metrics()

    def _update_metrics(self) -> None:
        total = len(self._client_rows)
        lor_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) == LORENCIA_MAP)
        ev_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) in EVENT_SQUARE_MAPS)
        santa_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) == SANTA_TOWN_MAP)
        total_stars = sum(
            max(0, int(c.get("starCount", 0) or 0))
            for c in self._client_rows.values()
            if c.get("ok") and int(c.get("starCount", -1)) >= 0
        )
        pt_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and bool((c.get("party") or {}).get("inParty")))
        run_cnt = self.manager.active_worker_count()
        self.c_total.setText(str(total))
        self.c_lor.setText(str(lor_cnt))
        self.c_ev.setText(str(ev_cnt))
        self.c_santa.setText(str(santa_cnt))
        self.c_stars.setText(f"★ {total_stars}")
        self.c_pt.setText(f"{pt_cnt}/{total}" if total > 0 else "0")
        self.c_run.setText(str(run_cnt))
        self._refresh_ram_chip()

    def _refresh_ram_chip(self) -> None:
        pids = list(self._client_rows.keys())
        if not pids:
            self.c_ram.setText("0 MB")
            return
        total_mb = sum(read_process_ram_mb(pid) for pid in pids)
        if total_mb >= 1024.0:
            self.c_ram.setText(f"{total_mb / 1024.0:.2f} GB")
        else:
            self.c_ram.setText(f"{total_mb:.0f} MB")

    def _selected_row_pid(self) -> int:
        row = self.tbl_accs.currentRow()
        if row < 0:
            return 0
        it = self.tbl_accs.item(row, 0)
        return int(it.data(Qt.UserRole) or 0) if it else 0

    def _on_grab_selected_pos(self, target: str) -> None:
        pid = self._selected_row_pid()
        c = self._client_rows.get(pid) if pid else None
        if not c or not c.get("ok"):
            QMessageBox.information(self, "Chọn Acc", "Hãy bấm chọn 1 dòng tài khoản trong bảng để lấy tọa độ hiện tại.")
            return
        x = int(c.get("x", -1))
        y = int(c.get("y", -1))
        if x < 0 or y < 0 or x > 255 or y > 255:
            QMessageBox.warning(self, "Tọa độ không hợp lệ", "Không đọc được tọa độ hợp lệ từ tài khoản này.")
            return
        if target == "lorencia":
            self.spn_lor_x.setValue(x)
            self.spn_lor_y.setValue(y)
            self._append_log(f"Đã lấy tọa độ ({x}, {y}) từ {c.get('player')} làm bãi cày Lorencia (Map 0).", "ok")
        else:
            self.spn_dest_x.setValue(x)
            self.spn_dest_y.setValue(y)
            self._append_log(f"Đã lấy tọa độ ({x}, {y}) từ {c.get('player')} làm tọa độ đích chung Map 62.", "ok")

    def _on_edit_account_dest(self) -> None:
        pid = self._selected_row_pid()
        c = self._client_rows.get(pid) if pid else None
        if not c or not c.get("ok") or not c.get("player"):
            QMessageBox.information(self, "Chọn Acc", "Hãy chọn 1 dòng tài khoản để đặt tọa độ đích riêng trong Map 62.")
            return
        pname = str(c["player"])
        dx, dy, src, grp = self._get_dest_for_char(pname)
        is_custom = (src == "custom")
        dlg = AccountDestDialog(pname, dx, dy, is_custom, party_group=grp, parent=self)
        if dlg.exec() == QDialog.Accepted:
            val = dlg.result_values()
            with self._cfg_lock:
                per = self.cfg.setdefault("per_account_dest", {})
                if val is None:
                    for k in list(per.keys()):
                        if str(k).strip().lower() == pname.strip().lower():
                            per.pop(k, None)
                    if grp is not None:
                        self._append_log(
                            f"[{pname}] Đã chuyển về dùng tọa độ của {grp['name']} ({grp['santa_x']}, {grp['santa_y']}).",
                            "info",
                        )
                    else:
                        self._append_log(
                            f"[{pname}] Đã chuyển về dùng tọa độ đích chung ({self.spn_dest_x.value()}, {self.spn_dest_y.value()}).",
                            "info",
                        )
                else:
                    per[pname] = {"x": val[0], "y": val[1]}
                    self._append_log(f"[{pname}] Đã lưu tọa độ đích riêng Map 62: ({val[0]}, {val[1]}).", "ok")
                save_santa_config(self.cfg)
            self._refresh_dest_column()

    def _on_edit_account_reset_level(self) -> None:
        pid = self._selected_row_pid()
        c = self._client_rows.get(pid) if pid else None
        if not c or not c.get("ok") or not c.get("player"):
            QMessageBox.information(self, "Chọn Acc", "Hãy chọn 1 dòng tài khoản để đặt mốc Level Reset riêng.")
            return
        pname = str(c["player"]).strip()
        custom_lv = self._get_custom_reset_lv_for_char(pname)
        tbl_req = int(c.get("nextResetReqLevel", 0) or 0)
        rs_mode = "auto_table" if self.cmb_rs_mode.currentIndex() == 0 else "fixed"
        eff_lv, has_custom = resolve_effective_reset_level(
            custom_reset_level=custom_lv,
            reset_level_mode=rs_mode,
            tbl_req_lv=tbl_req,
            fixed_reset_lv=self.spn_rs_lv.value(),
        )
        dlg = AccountResetLevelDialog(
            pname,
            eff_lv,
            has_custom,
            cur_lv=int(c.get("level", 0) or 0),
            resets=int(c.get("resets", -1)),
            tbl_req_lv=tbl_req,
            parent=self,
        )
        if dlg.exec() == QDialog.Accepted:
            val = dlg.result_value()
            per = self.cfg.setdefault("per_account_reset_level", {})
            if val is None:
                per.pop(pname, None)
                self._append_log(f"[{pname}] Đã chuyển về dùng mốc Level Reset chung.", "info")
            else:
                per[pname] = int(val)
                self._append_log(f"[{pname}] Đã lưu mốc Level Reset riêng: Lv {val}.", "ok")
            save_santa_config(self.cfg)
            self._refresh_lv_rs_column()

    def _on_table_double_click(self, row: int, col: int) -> None:
        if col == 3:
            self._on_edit_account_reset_level()
        elif col == 7:
            self._on_quick_assign_selected_party()
        elif col == 11:
            self._on_edit_account_dest()

    def _on_sync_party_now(self) -> None:
        pids = self._checked_pids()
        if len(pids) < 2:
            pids = [pid for pid, c in self._client_rows.items() if c.get("ok")]
        if len(pids) < 2:
            QMessageBox.information(
                self,
                "Chưa đủ Acc",
                "Cần ít nhất 2 tài khoản MEGAMU đang mở (và đứng trong cùng map) để ghép PT với nhau.",
            )
            return
        self._persist_ui_config()
        opts = self._build_worker_options("")
        self._append_log(
            f"[AutoPT] Bắt đầu ghép PT ngay cho {len(pids)} acc (phạm vi: {self.cmb_pt_scope.currentText()})...",
            "info",
        )
        self.manager.sync_party_now_async(pids, opts)

    def _on_trim_ram_now(self) -> None:
        pids = self._checked_pids()
        if not pids:
            pids = list(self._client_rows.keys())
        if not pids:
            QMessageBox.information(self, "Trống", "Chưa có tài khoản MEGAMU nào để dọn RAM.")
            return
        self.manager.trim_ram_now_async(pids)

    def _checked_pids(self) -> List[int]:
        out: List[int] = []
        for r in range(self.tbl_accs.rowCount()):
            it = self.tbl_accs.item(r, 0)
            if it and it.checkState() == Qt.Checked:
                out.append(int(it.data(Qt.UserRole) or 0))
        return [p for p in out if p > 0]

    def _select_rows(self, mode: str) -> None:
        for r in range(self.tbl_accs.rowCount()):
            if self.tbl_accs.isRowHidden(r):
                continue
            it = self.tbl_accs.item(r, 0)
            if not it:
                continue
            pid = int(it.data(Qt.UserRole) or 0)
            c = self._client_rows.get(pid, {})
            mid = int(c.get("mapId", -1)) if c.get("ok") else -1
            if mode == "all":
                it.setCheckState(Qt.Checked)
            elif mode == "ev":
                it.setCheckState(Qt.Checked if mid in (*EVENT_SQUARE_MAPS, SANTA_TOWN_MAP) else Qt.Unchecked)
            else:
                it.setCheckState(Qt.Unchecked)

    def _on_row_action(self, pid: int) -> None:
        if self.manager.is_running(pid):
            self.manager.stop_pid(pid)
        else:
            self._persist_ui_config()
            self.manager.start_enter_santa([pid], self._build_worker_options)
            self._on_account_state_changed(pid, "Đang khởi động...", "info")

    def _on_start_selected(self) -> None:
        pids = self._checked_pids()
        if not pids:
            QMessageBox.information(self, "Chưa chọn Acc", "Hãy tích chọn ít nhất 1 tài khoản trong bảng để chạy.")
            return
        self._persist_ui_config()
        self.manager.start_enter_santa(pids, self._build_worker_options)
        for pid in pids:
            self._on_account_state_changed(pid, "Đang khởi động...", "info")
        rs_desc = "Auto Reset BẬT" if self.chk_auto_reset.isChecked() else "Chỉ vào Santa"
        n_grps = len(self._get_party_groups())
        pt_extra = f" • {n_grps} nhóm PT riêng" if n_grps > 0 else ""
        pt_desc = f"Auto PT BẬT ({self.cmb_pt_scope.currentText()}{pt_extra})" if self.chk_auto_pt.isChecked() else "Auto PT TẮT"
        self._refresh_party_groups_ui()
        self._append_log(
            f"Bắt đầu ({rs_desc} • {pt_desc}) • Đích chung Map 62 ({self.spn_dest_x.value()},{self.spn_dest_y.value()}) • Bãi Lorencia ({self.spn_lor_x.value()},{self.spn_lor_y.value()}) cho {len(pids)} acc: {pids}",
            "ok",
        )

    def _on_stop_all(self) -> None:
        self.manager.stop_all()
        self._refresh_party_groups_ui()
        self._update_metrics()

    def _on_toggle_sniffer(self) -> None:
        enabled = self.btn_sniff_toggle.isChecked()
        pid = self.cmb_sniff_pid.currentData()
        if enabled and not pid:
            self.btn_sniff_toggle.setChecked(False)
            QMessageBox.information(self, "Chọn Acc", "Chưa có tài khoản nào trong danh sách Sniffer.")
            return
        self.btn_sniff_toggle.setText("Tắt Sniffer" if enabled else "Bật Sniffer")
        self.manager.set_sniffer_target(int(pid or 0), enabled)
        if enabled:
            self._switch_main_tab(self.TAB_LOGS)
            self._switch_log_tab(self.LOG_SUB_PKT)

    def _on_packet_captured(self, pid: int, p: Dict[str, Any]) -> None:
        p["pid"] = pid
        self._packet_log.append(p)
        if len(self._packet_log) > 1500:
            self._packet_log = self._packet_log[-1000:]

        ev = p.get("ev", "")
        ts = p.get("ts", "")
        opcode = ""
        detail = ""
        color = QColor("#cbd5e1")
        if ev in ("pkt_npc_talk", "pkt_npc_send_talk"):
            b = p.get("body") or {}
            cls_id = int(b.get("cls", -1))
            opcode = "C3:30" if ev == "pkt_npc_send_talk" else "HOOK"
            detail = f"cls={cls_id} (0x{cls_id & 0xFFFF:03X}) key={b.get('key')} name={b.get('name')!r} ({b.get('x')},{b.get('y')})"
            color = QColor("#4ade80" if cls_id == SNOWMAN_CLASS_ID else "#38bdf8")
        elif ev == "pkt_gs_send":
            opcode = str(p.get("tag", ""))
            detail = f"len={p.get('len')} | {p.get('hex', '')}"
            color = QColor("#fbbf24")
        elif ev == "pkt_c2_30":
            opcode = "C2:30"
            detail = f"result={p.get('result')} | {p.get('hex', '')}"
            color = QColor("#c084fc")
        elif ev == "pkt_c1_0f":
            opcode = "C1:0F"
            detail = f"cmd=0x{int(p.get('cmd', 0)) & 0xFF:02X} sub={p.get('sub')} | {p.get('hex', '')}"
            color = QColor("#4ade80")

        r = self.tbl_pkts.rowCount()
        self.tbl_pkts.insertRow(r)
        for col, val in enumerate((ts, str(pid), ev.replace("pkt_", ""), opcode, detail)):
            it = QTableWidgetItem(val)
            it.setForeground(color)
            self.tbl_pkts.setItem(r, col, it)
        self.tbl_pkts.scrollToBottom()

    def _on_export_packets(self) -> None:
        if not self._packet_log:
            QMessageBox.information(self, "Trống", "Chưa có gói tin nào được ghi lại.")
            return
        default_name = str(BASE_DIR / "scratch" / f"snowman467_packets_{time.strftime('%Y%m%d_%H%M%S')}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Xuất gói tin JSON", default_name, "JSON Files (*.json)")
        if not path:
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._packet_log, f, ensure_ascii=False, indent=2)
        self._append_log(f"Đã xuất {len(self._packet_log)} gói tin ra {path}", "ok")

    def _on_clear_bottom(self) -> None:
        if self.bot_stack.currentIndex() == self.LOG_SUB_TEXT:
            self.txt_log.clear()
        else:
            self._packet_log.clear()
            self.tbl_pkts.setRowCount(0)

    def _append_log(self, text: str, tone: str = "info") -> None:
        self.txt_log.appendPlainText(text)
        self.lbl_footer.setText(text)

    def closeEvent(self, event) -> None:
        self._persist_ui_config()
        self.manager.shutdown_all()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    if build_dark_palette is not None:
        app.setPalette(build_dark_palette())
    app.setStyleSheet(DARK_OPS_QSS + "\n" + EXTRA_QSS)

    win = SnowmanSantaWindow()
    if "--smoke-test" in sys.argv:
        win.show()
        QTimer.singleShot(2500, app.quit)
        rc = app.exec()
        print(
            f"[SMOKE-TEST] rc={rc} total={win.c_total.text()} lor={win.c_lor.text()} "
            f"ev={win.c_ev.text()} santa={win.c_santa.text()} stars={win.c_stars.text()} pt={win.c_pt.text()} "
            f"party_groups={len(win._get_party_groups())} "
            f"ram={win.c_ram.text()} dest=({win.spn_dest_x.value()},{win.spn_dest_y.value()}) "
            f"lor_spot=({win.spn_lor_x.value()},{win.spn_lor_y.value()}) "
            f"auto_reset={win.chk_auto_reset.isChecked()} auto_pt={win.chk_auto_pt.isChecked()} "
            f"eco_fps={win.chk_eco_fps.isChecked()}({win.spn_eco_fps.value()}) eco_ram={win.chk_eco_ram.isChecked()}"
        )
        return rc

    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
