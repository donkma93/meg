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
     dự phòng C1:D0:0A) → gửi /reset → xác nhận về Level 1.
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
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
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

APP_VERSION = "1.0"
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
EVENT_SQUARE_MAPS = (40, 65)
SANTA_TOWN_MAP = 62

EXTRA_RVAS: Dict[str, str] = {
    "c2_30_recv": "0x1106E10",
    "c1_0f_recv": "0x12612F0",
    "decode_obscured_int": "0x3AC7C0",
    "get_reset_level": "0x453E50",
    "leave_santa_d00a": "0x11032A0",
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
    "return_santa_level": 10,
    "lorencia_x": 70,
    "lorencia_y": 147,
    "lorencia_tolerance": 3,
    # Auto Cộng Point
    "auto_add_point": True,
    "min_add_points": 5,
    "stat_mode": "auto_class",  # "auto_class" | "custom"
    "stat_ratio": {"str": 40, "agi": 40, "vit": 10, "ene": 10, "cmd": 0},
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


def load_offsets() -> Dict[str, Any]:
    for cand in (OFFSETS_PATH, BUNDLED_OFFSETS_PATH):
        if cand.exists():
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return {
        "game_type_info": "0x54F7A58",
        "game_update": "0x10F36E0",
        "game_world": "0x200",
        "world_scene_index": "0x20",
        "viewport": "0x110",
        "data_get_instance": "0xCE4FE0",
        "player_name": "0x28",
        "player_level": "0x30",
        "player_class": "0x34",
        "player_coord": "0x68",
        "player_helper": "0x1E0",
        "helper_state": "0x20",
        "player_point": "0x238",
        "player_reset_count": "0x2B4",
        "player_last_coord": "0x508",
        "auto_move_working": "0x4C0",
        "auto_move_type": "0x4C4",
        "auto_move_helper": "0x4C8",
        "auto_move_dest": "0x4D0",
        "move_to": "0xC23BA0",
        "stop_auto_move": "0xC212A0",
        "helper_start": "0x28EA770",
        "helper_stop": "0x28EB320",
        "helper_send_bf51": "0x28F6CE0",
        "chat_send": "0x1363140",
        "static_chat_send": "0xFB7F60",
        "ui_chat_frame": "0x50",
        "npc_talk": "0x1105A00",
        "npc_send_talk": "0x11029D0",
        "mdialog_confirm_yes": "0x1B87B00",
        "gs_send": "0x12807C0",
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
                if not isinstance(cfg.get("stat_ratio"), dict):
                    cfg["stat_ratio"] = dict(DEFAULT_CONFIG["stat_ratio"])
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

var moveToNative = new NativeFunction(base.add(off("move_to", "0xC23BA0")), "bool", ["pointer", "pointer", "float", "pointer", "bool", "bool", "pointer"]);
var nativeStopAutoMove = new NativeFunction(base.add(off("stop_auto_move", "0xC212A0")), "void", ["pointer", "bool", "pointer"]);
var nativeStartHelper = new NativeFunction(base.add(off("helper_start", "0x28EA770")), "void", ["pointer", "pointer"]);
var nativeStopHelper = new NativeFunction(base.add(off("helper_stop", "0x28EB320")), "void", ["pointer", "pointer"]);
var nativeHelperSendBf51 = new NativeFunction(base.add(off("helper_send_bf51", "0x28F6CE0")), "void", ["int", "pointer"]);
var nativeNpcTalk = new NativeFunction(base.add(off("npc_talk", "0x1105A00")), "void", ["pointer", "pointer", "pointer"]);
var nativeNpcSendTalk = new NativeFunction(base.add(off("npc_send_talk", "0x11029D0")), "void", ["pointer", "pointer"]);
var nativeStaticChatSend = new NativeFunction(base.add(off("static_chat_send", "0xFB7F60")), "void", ["pointer", "pointer"]);
var nativeChatFrameSend = new NativeFunction(base.add(off("chat_send", "0x1363140")), "void", ["pointer", "pointer", "bool", "pointer"]);
var nativeMDialogConfirmYes = new NativeFunction(base.add(off("mdialog_confirm_yes", "0x1B87B00")), "void", ["pointer", "pointer"]);
var nativeDataGetInst = new NativeFunction(base.add(off("data_get_instance", "0xCE4FE0")), "pointer", ["pointer"]);
var nativeDecodeObscuredInt = new NativeFunction(base.add(parseInt(EXTRA.decode_obscured_int, 16)), "int", ["pointer", "pointer"]);
var nativeGetResetLevel = new NativeFunction(base.add(parseInt(EXTRA.get_reset_level, 16)), "int", ["pointer", "int", "pointer"]);
var nativeLeaveSantaD00A = new NativeFunction(base.add(parseInt(EXTRA.leave_santa_d00a, 16)), "void", ["pointer"]);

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
    var ti = base.add(off("game_type_info", "0x54F7A58")).readPointer();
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
        var dlgs = readOpenDialogs(game).map(function(d) {
            return { ptr: d.ptrStr, title: d.title, msg: d.msg };
        });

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
            if (destC && !destC.isNull()) {
                player.add(off("auto_move_dest", "0x4D0")).writePointer(destC);
            }
        } catch (eAlloc) {}
    }

    if (!destC.isNull()) {
        destC.add(0x10).writeS32(parseInt(tx));
        destC.add(0x14).writeS32(parseInt(ty));
        player.add(off("auto_move_dest", "0x4D0")).writePointer(destC);
        player.add(off("auto_move_type", "0x4C4")).writeS32(isAutoMove ? 0 : -1);
        player.add(off("auto_move_helper", "0x4C8")).writeU8(0);
        player.add(off("auto_move_working", "0x4C0")).writeU8(0);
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
    try { player.add(off("auto_move_working", "0x4C0")).writeU8(0); } catch(e) {}
    try { player.add(off("auto_move_type", "0x4C4")).writeS32(-1); } catch(e) {}
    try { nativeStopAutoMove(player, 0, ptr(0)); } catch(e) {}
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
var mainThreadInstalled = false;
var pendingChatQueue = [];
var lastChatDispatchMs = 0;
var pendingMoveTarget = null;
var pendingStopMove = false;
var pendingHelperAction = null; // null | "start" | "stop"
var pendingSnowmanTalk = null;
var pendingConfirmDialog = false;
var pendingLeaveSanta = false;
var confirmedDialogTimes = {};

function installMainThreadHook() {
    if (mainThreadInstalled) return true;
    mainThreadInstalled = true;
    Interceptor.attach(base.add(off("game_update", "0x10F36E0")), {
        onEnter: function(args) {
            if (shuttingDown) return;
            try {
                var game = getGameInstance();
                if (!game || game.isNull()) return;
                var player = game.add(0x208).readPointer();
                var nowMs = Date.now();

                // 1) Stop movement first if requested
                if (pendingStopMove) {
                    pendingStopMove = false;
                    try { dispatchStopMove(player); } catch (eSM) {}
                }

                // 2) MuHelper Start / Stop
                if (pendingHelperAction !== null) {
                    var hAct = pendingHelperAction;
                    pendingHelperAction = null;
                    try {
                        var okH = dispatchHelper(game, player, hAct === "start");
                        send({ ev: "mt_helper", action: hAct, ok: okH });
                    } catch (eH) {
                        send({ ev: "mt_helper", action: hAct, ok: false, err: eH.toString() });
                    }
                }

                // 3) Chat command queue (paced at >= 220ms so /f /a /v /e /c never drop)
                if (pendingChatQueue.length > 0 && (nowMs - lastChatDispatchMs >= 220)) {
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
                                        nativeChatFrameSend(cf, str, 1, ptr(0));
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

                // 5) Talk to Snowman (467) with silent-abort fallback to direct C3:30
                if (pendingSnowmanTalk !== null) {
                    var talkReq = pendingSnowmanTalk;
                    pendingSnowmanTalk = null;
                    try {
                        var npcMgr = game.add(0x120).readPointer();
                        var sn = findSnowmanInViewport(game, player);
                        var targetPtr = sn ? ptr(sn.ptr) : (talkReq.ptr ? ptr(talkReq.ptr) : ptr(0));
                        if (targetPtr && !targetPtr.isNull()) {
                            var okTalk = false;
                            if (npcMgr && !npcMgr.isNull()) {
                                try { npcMgr.add(0x20).writeFloat(0.0); } catch (eT) {}
                                nativeNpcTalk(npcMgr, targetPtr, ptr(0));
                                var afterTalk = 0.0;
                                try { afterTalk = npcMgr.add(0x20).readFloat(); } catch (eAT) {}
                                okTalk = (afterTalk > 0.0);
                            }
                            if (!okTalk) {
                                nativeNpcSendTalk(targetPtr, ptr(0));
                                okTalk = true;
                            }
                            send({ ev: "mt_talk", ok: okTalk, snowman: sn || { ptr: targetPtr.toString(), cls: SNOWMAN_CLS } });
                        } else {
                            send({ ev: "mt_talk", ok: false, err: "snowman_not_found" });
                        }
                    } catch (eTalk) {
                        send({ ev: "mt_talk", ok: false, err: eTalk.toString() });
                    }
                }

                // 6) Explicit fallback Leave Santa (C1:D0:0A) when leaving Map 62 for Reset
                if (pendingLeaveSanta) {
                    pendingLeaveSanta = false;
                    try {
                        nativeLeaveSantaD00A(ptr(0));
                        send({ ev: "mt_leave_santa", ok: true });
                    } catch (eLS) {
                        send({ ev: "mt_leave_santa", ok: false, err: eLS.toString() });
                    }
                }

                // 7) Auto-confirm YES on MDialog (never confirm "leave santa")
                if (pendingConfirmDialog) {
                    pendingConfirmDialog = false;
                    var dlgs = readOpenDialogs(game);
                    for (var di = 0; di < dlgs.length; di++) {
                        var d = dlgs[di];
                        var low = (d.title + " " + d.msg).toLowerCase();
                        if (low.indexOf("leave") !== -1 || low.indexOf("quit") !== -1 || low.indexOf("sair") !== -1 || low.indexOf("rời") !== -1 || low.indexOf("guild") !== -1 || low.indexOf("party") !== -1) {
                            continue;
                        }
                        if (confirmedDialogTimes[d.ptrStr] && (nowMs - confirmedDialogTimes[d.ptrStr] < 4000)) {
                            continue;
                        }
                        confirmedDialogTimes[d.ptrStr] = nowMs;
                        try {
                            nativeMDialogConfirmYes(d.ptr, ptr(0));
                            send({ ev: "mt_confirm_yes", ok: true, title: d.title, msg: d.msg });
                        } catch (eDlg) {
                            send({ ev: "mt_confirm_yes", ok: false, err: eDlg.toString() });
                        }
                    }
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

    Interceptor.attach(base.add(off("npc_talk", "0x1105A00")), {
        onEnter: function(args) {
            if (!watchActive) return;
            send({ ev: "pkt_npc_talk", body: readBodyInfo(args[1]) });
        }
    });
    Interceptor.attach(base.add(off("npc_send_talk", "0x11029D0")), {
        onEnter: function(args) {
            if (!watchActive) return;
            send({ ev: "pkt_npc_send_talk", body: readBodyInfo(args[0]) });
        }
    });
    var SPAM = { "0E": 1, "D4": 1, "D7": 1, "DF": 1, "18": 1, "19": 1, "1E": 1 };
    Interceptor.attach(base.add(off("gs_send", "0x12807C0")), {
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
    queueChat: function(cmd) { installMainThreadHook(); pendingChatQueue.push(String(cmd)); return true; },
    queueChats: function(cmds) {
        installMainThreadHook();
        if (Array.isArray(cmds)) {
            for (var i = 0; i < cmds.length; i++) pendingChatQueue.push(String(cmds[i]));
        }
        return true;
    },
    queueMove: function(x, y, autoMove) { installMainThreadHook(); pendingMoveTarget = { x: parseInt(x), y: parseInt(y), autoMove: !!autoMove }; return true; },
    queueStopMove: function() { installMainThreadHook(); pendingStopMove = true; return true; },
    queueHelper: function(startFlag) { installMainThreadHook(); pendingHelperAction = startFlag ? "start" : "stop"; return true; },
    queueTalkSnowman: function(ptrStr) { installMainThreadHook(); pendingSnowmanTalk = { ptr: ptrStr || "" }; return true; },
    queueConfirmDialog: function() { installMainThreadHook(); pendingConfirmDialog = true; return true; },
    queueLeaveSanta: function() { installMainThreadHook(); pendingLeaveSanta = true; return true; },
    setSniffer: setSniffer,
    prepareShutdown: function() { shuttingDown = true; watchActive = false; pendingChatQueue = []; return true; }
};
"""
        .replace("__OFFS__", json.dumps(offsets))
        .replace("__EXTRA__", json.dumps(EXTRA_RVAS))
    )


class AccountDestDialog(QDialog):
    """Hộp thoại đặt tọa độ điểm đến riêng trong Map Santa (62) cho từng nhân vật."""

    def __init__(self, char_name: str, cur_x: int, cur_y: int, has_custom: bool, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(f"Tọa độ đích Map Santa (62) — {char_name}")
        self.setMinimumWidth(340)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        lbl = QLabel(f"Cấu hình tọa độ di chuyển & giữ vị trí trong Map 62 (Santa Town) cho nhân vật <b>{char_name}</b>:")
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

        self.chk_reset_default = QCheckBox("Dùng lại tọa độ chung mặc định (xóa tọa độ riêng)")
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


class SnowmanManager(QObject):
    """Quản lý quét đa acc và chạy vòng lặp Auto Santa + Auto Reset (Lorencia -> Lv10 -> Santa)."""

    clients_updated = Signal(list)
    account_state_changed = Signal(int, str, str)  # pid, status_text, tone
    account_snapshot_updated = Signal(int, dict)
    log_emitted = Signal(str, str)
    packet_captured = Signal(int, dict)

    def __init__(self, offsets: Dict[str, Any]):
        super().__init__()
        self.offsets = offsets
        self.js_code = build_snowman_frida_js(offsets)
        self._lock = threading.Lock()
        self._workers: Dict[int, threading.Event] = {}
        self._sessions: Dict[int, tuple[frida.core.Session, frida.core.Script]] = {}
        self._sniffer_pid: int = 0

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
            return pair
        sess = frida.attach(pid)
        sc = sess.create_script(self.js_code)
        sc.on("message", lambda msg, data, p=pid: self._on_frida_msg(p, msg))
        sc.load()
        with self._lock:
            self._sessions[pid] = (sess, sc)
        return sess, sc

    def _detach_pid(self, pid: int) -> None:
        with self._lock:
            pair = self._sessions.pop(pid, None)
            if self._sniffer_pid == pid:
                self._sniffer_pid = 0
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

    def _enter_santa_worker(
        self,
        pid: int,
        stop_ev: threading.Event,
        options_provider,
    ) -> None:
        player_label = f"PID {pid}"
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

            last_santa_target: Optional[Tuple[int, int]] = None
            last_lor_target: Optional[Tuple[int, int]] = None
            last_pos: Tuple[int, int] = (-1, -1)
            last_pos_change_ts = time.time()
            last_level: Optional[int] = None
            post_reset_until = 0.0

            stand_idx = 0
            leave_santa_attempts = 0
            santa_arrived = False
            lor_arrived = False
            announced_santa_entry = False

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
                auto_move_ev = bool(opts.get("auto_move_ev", True))
                ev_cmd = str(opts.get("ev_cmd", "/m ev"))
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
                return_santa_lv = max(1, int(opts.get("return_santa_level", 10)))
                lor_x = int(opts.get("lorencia_x", 70))
                lor_y = int(opts.get("lorencia_y", 147))
                lor_tol = max(1, int(opts.get("lorencia_tolerance", 3)))

                auto_add_point = bool(opts.get("auto_add_point", True))
                min_add_points = max(1, int(opts.get("min_add_points", 5)))
                stat_mode = str(opts.get("stat_mode", "auto_class"))
                stat_ratio = opts.get("stat_ratio") or DEFAULT_CONFIG["stat_ratio"]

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
                snowman = snap.get("snowman")
                dialogs = snap.get("dialogs") or []

                eff_reset_lv = tbl_req_lv if (reset_level_mode == "auto_table" and tbl_req_lv > 0) else fixed_reset_lv

                now = time.time()
                if (px, py) != last_pos:
                    last_pos = (px, py)
                    last_pos_change_ts = now

                if level <= 0 or mid < 0:
                    self.account_state_changed.emit(pid, "Đang tải bản đồ / nhân vật...", "warn")
                    if stop_ev.wait(0.6):
                        break
                    continue

                # Phát hiện vừa Reset xong (level tụt xuống 1)
                if last_level is not None and last_level > 10 and level <= 2:
                    rs_str = f"RS {resets}" if resets >= 0 else "RS+"
                    self._emit_log(
                        f"[{player_label}] 🎉 Xác nhận Reset thành công! ({rs_str}, Lv {level}, Point dư: {points}). Bắt đầu cộng point & cày lên Lv {return_santa_lv}!",
                        "ok",
                    )
                    post_reset_until = now + 1.8
                    leave_santa_attempts = 0
                    santa_arrived = False
                    lor_arrived = False
                    announced_santa_entry = False
                last_level = level

                # ── TỰ ĐỘNG CỘNG POINT (/f /a /v /e /c) KHI CÓ ĐIỂM DƯ ────────
                if auto_add_point and points >= min_add_points and (now - last_add_pt_ts >= 4.0):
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

                phase = decide_cycle_phase(
                    auto_reset_cycle=auto_reset_cycle,
                    level=level,
                    eff_reset_level=eff_reset_lv,
                    return_santa_level=return_santa_lv,
                )

                # ================================================================
                # PHASE 1: ĐẠT MỐC RESET → RỜI SANTA/EVENT → LORENCIA → /reset
                # ================================================================
                if phase == "need_reset":
                    santa_arrived = False
                    lor_arrived = False
                    announced_santa_entry = False

                    # Luôn tắt MuHelper trước khi chuyển map hoặc /reset
                    if helper_active:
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
                        if now - last_move_lor_ts >= 4.0:
                            last_move_lor_ts = now
                            sc.exports_sync.queue_stop_move()
                            if mid == SANTA_TOWN_MAP and leave_santa_attempts >= 2 and (leave_santa_attempts % 2 == 0):
                                leave_santa_attempts += 1
                                self._emit_log(
                                    f"[{player_label}] [AutoRS] /m lorencia chưa thoát Map 62 → dùng fallback rời làng (C1:D0:0A)...",
                                    "warn",
                                )
                                sc.exports_sync.queue_leave_santa()
                            else:
                                if mid == SANTA_TOWN_MAP:
                                    leave_santa_attempts += 1
                                self._emit_log(
                                    f"[{player_label}] [AutoRS Lv {level}/{eff_reset_lv}] Đang ở Map {mid} → gửi /m lorencia để Reset",
                                    "info",
                                )
                                sc.exports_sync.queue_chat("/m lorencia")
                        self.account_state_changed.emit(
                            pid,
                            f"[AutoRS Lv {level}/{eff_reset_lv}] Đang về Lorencia (/m lorencia)...",
                            "warn",
                        )
                        if stop_ev.wait(0.7):
                            break
                        continue

                    # Đã ở Lorencia (Map 0) → gửi /reset
                    leave_santa_attempts = 0
                    if now - last_reset_cmd_ts >= 5.0:
                        last_reset_cmd_ts = now
                        sc.exports_sync.queue_stop_move()
                        sc.exports_sync.queue_chat("/reset")
                        self._emit_log(
                            f"[{player_label}] ⚡ Đã ở Lorencia (Lv {level}/{eff_reset_lv}) → gửi /reset!",
                            "ok",
                        )
                    self.account_state_changed.emit(
                        pid,
                        f"[AutoRS] Đã gửi /reset tại Lorencia (Lv {level}/{eff_reset_lv})...",
                        "ok",
                    )
                    if stop_ev.wait(0.7):
                        break
                    continue

                # ================================================================
                # PHASE 2: SAU RESET (Lv 1 → return_santa_lv) → CÀY TẠI LORENCIA
                # ================================================================
                if phase == "lorencia_leveling":
                    santa_arrived = False
                    announced_santa_entry = False
                    leave_santa_attempts = 0

                    if now < post_reset_until:
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia] Chờ ổn định sau Reset & cộng point (Lv {level}/{return_santa_lv})...",
                            "info",
                        )
                        if stop_ev.wait(0.45):
                            break
                        continue

                    if mid != LORENCIA_MAP:
                        if helper_active:
                            sc.exports_sync.queue_helper(False)
                            sc.exports_sync.queue_stop_move()
                        if now - last_move_lor_ts >= 4.0:
                            last_move_lor_ts = now
                            sc.exports_sync.queue_chat("/m lorencia")
                            self._emit_log(
                                f"[{player_label}] [Cày Lv {level}/{return_santa_lv}] Về Lorencia (/m lorencia)...",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Cày Lv {level}/{return_santa_lv}] Đang về Lorencia...",
                            "info",
                        )
                        if stop_ev.wait(0.7):
                            break
                        continue

                    dist_lor = math.hypot(px - lor_x, py - lor_y) if (px >= 0 and py >= 0) else 999.0
                    lor_leash = max(lor_tol + 10, 14) if (lor_arrived and helper_active) else max(2, lor_tol)

                    if dist_lor <= lor_leash:
                        if not lor_arrived:
                            lor_arrived = True
                            last_lor_target = (lor_x, lor_y)
                            sc.exports_sync.queue_stop_move()
                            self._emit_log(
                                f"[{player_label}] [Lorencia] Đã tới bãi ({lor_x},{lor_y}) [hiện ({px},{py})]. Bật MuHelper cày lên Lv {return_santa_lv}!",
                                "ok",
                            )
                            if stop_ev.wait(0.35):
                                break
                        if not helper_active and (now - last_helper_ts >= 2.0):
                            last_helper_ts = now
                            sc.exports_sync.queue_helper(True)
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia] Cày Lv {level}/{return_santa_lv} tại ({px},{py}) • Helper {'BẬT' if helper_active else 'đang bật'}",
                            "ok",
                        )
                    else:
                        lor_arrived = False
                        if helper_active:
                            sc.exports_sync.queue_helper(False)
                        target_changed = (last_lor_target != (lor_x, lor_y))
                        stalled = (now - last_pos_change_ts >= 2.4)
                        need_dispatch = (
                            target_changed
                            or last_lor_walk_ts == 0.0
                            or (not am_working and (now - last_lor_walk_ts >= 1.5))
                            or (stalled and (now - last_lor_walk_ts >= 2.5))
                        )
                        if need_dispatch:
                            last_lor_walk_ts = now
                            last_lor_target = (lor_x, lor_y)
                            sc.exports_sync.queue_move(lor_x, lor_y, True)
                            self._emit_log(
                                f"[{player_label}] [Lorencia Lv {level}/{return_santa_lv}] Chạy ra bãi ({lor_x},{lor_y}) [cách {dist_lor:.1f} ô]",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Lorencia Lv {level}/{return_santa_lv}] Chạy tới ({lor_x},{lor_y}) • cách {dist_lor:.1f} ô",
                            "info",
                        )

                    if stop_ev.wait(0.55):
                        break
                    continue

                # ================================================================
                # PHASE 3: VÀO MAP SANTA (62) + FIX TỌA ĐỘ + BẬT MUHELPER FARM
                # ================================================================
                lor_arrived = False
                leave_santa_attempts = 0

                # ── PHASE 3B: ĐÃ Ở TRONG MAP 62 (SANTA TOWN) ─────────────────
                if mid == SANTA_TOWN_MAP:
                    if not announced_santa_entry:
                        announced_santa_entry = True
                        santa_arrived = False
                        last_santa_walk_ts = 0.0
                        last_santa_target = None
                        self._emit_log(f"[{player_label}] Đã vào Santa Town (Map 62) tại ({px},{py})!", "ok")

                    if not enable_santa_dest:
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
                        if stop_ev.wait(0.7):
                            break
                        continue

                    dist_dest = math.hypot(px - dest_x, py - dest_y) if (px >= 0 and py >= 0) else 999.0
                    # Khi MuHelper đang đánh quái trong Map 62, cho phép biên độ 5 ô (hoặc tol nếu lớn hơn) để không giằng co với MuHelper
                    active_leash = max(tol, 5) if (santa_arrived and auto_helper_in_santa and helper_active) else tol

                    if dist_dest <= active_leash:
                        if not santa_arrived:
                            santa_arrived = True
                            last_santa_target = (dest_x, dest_y)
                            sc.exports_sync.queue_stop_move()
                            self._emit_log(
                                f"[{player_label}] [Map 62] Đã tới điểm đến ({dest_x},{dest_y}) [hiện ({px},{py})].",
                                "ok",
                            )
                            if stop_ev.wait(0.35):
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
                    else:
                        santa_arrived = False
                        if helper_active:
                            sc.exports_sync.queue_helper(False)
                        target_changed = (last_santa_target != (dest_x, dest_y))
                        stalled = (now - last_pos_change_ts >= 2.4)
                        need_dispatch = (
                            target_changed
                            or last_santa_walk_ts == 0.0
                            or (not am_working and (now - last_santa_walk_ts >= 1.5))
                            or (stalled and (now - last_santa_walk_ts >= 2.5))
                        )
                        if need_dispatch:
                            last_santa_walk_ts = now
                            last_santa_target = (dest_x, dest_y)
                            sc.exports_sync.queue_move(dest_x, dest_y, True)
                            self._emit_log(
                                f"[{player_label}] [Map 62] Fix tọa độ → ({dest_x},{dest_y}) [hiện ({px},{py}), cách {dist_dest:.1f} ô]",
                                "info",
                            )
                        self.account_state_changed.emit(
                            pid,
                            f"[Map 62] Đang di chuyển tới ({dest_x},{dest_y}) • cách {dist_dest:.1f} ô",
                            "info",
                        )

                    if stop_ev.wait(0.6):
                        break
                    continue

                announced_santa_entry = False
                santa_arrived = False
                last_santa_target = None

                # Tắt MuHelper nếu đang bật ở map ngoài trước khi /m ev vào Santa
                if helper_active:
                    sc.exports_sync.queue_helper(False)
                    sc.exports_sync.queue_stop_move()
                    self.account_state_changed.emit(pid, "Đang tắt MuHelper để về Event Square...", "info")
                    if stop_ev.wait(0.45):
                        break
                    continue

                # ── PHASE 3A: TỰ BẤM YES POPUP NẾU CÓ ────────────────────────
                if auto_confirm_yes and dialogs:
                    for d in dialogs:
                        low = f"{d.get('title','')} {d.get('msg','')}".lower()
                        if not any(bad in low for bad in ("leave", "quit", "sair", "rời", "guild", "party")):
                            self.account_state_changed.emit(pid, "Đang xác nhận hộp thoại YES...", "info")
                            sc.exports_sync.queue_confirm_dialog()
                            break

                # ── PHASE 3A1: VỀ EVENT SQUARE (MAP 40 / 65) ─────────────────
                if mid not in EVENT_SQUARE_MAPS:
                    if not auto_move_ev:
                        self.account_state_changed.emit(pid, f"Đang ở Map {mid} — hãy về Event Square!", "warn")
                        if stop_ev.wait(1.0):
                            break
                        continue
                    if now - last_move_ev_ts >= 4.0:
                        last_move_ev_ts = now
                        sc.exports_sync.queue_stop_move()
                        self.account_state_changed.emit(pid, f"Đang gửi {ev_cmd} về Event Square...", "info")
                        self._emit_log(f"[{player_label}] Đủ Lv {level} (Map {mid}) → gửi {ev_cmd} về Event Square", "info")
                        sc.exports_sync.queue_chat(ev_cmd)
                    if stop_ev.wait(0.8):
                        break
                    continue

                # ── PHASE 3A2: ĐI LẠI GẦN SNOWMAN (467) TẠI (225, 25) ────────
                tx = int(snowman["x"]) if snowman else SNOWMAN_DEFAULT_X
                ty = int(snowman["y"]) if snowman else SNOWMAN_DEFAULT_Y
                dist = math.hypot(px - tx, py - ty) if (px >= 0 and py >= 0) else 999.0

                if not snowman or dist > 3.8:
                    stand_candidates = [
                        (tx, max(1, ty - 2)),
                        (min(254, tx + 1), max(1, ty - 1)),
                        (max(1, tx - 1), max(1, ty - 1)),
                        (min(254, tx + 1), ty),
                        (max(1, tx - 1), ty),
                    ]
                    stalled = (now - last_pos_change_ts >= 2.2)
                    need_walk = (
                        last_walk_ts == 0.0
                        or (not am_working and (now - last_walk_ts >= 1.5))
                        or (stalled and (now - last_walk_ts >= 2.2))
                    )
                    if need_walk:
                        if stalled and last_walk_ts > 0.0:
                            stand_idx = (stand_idx + 1) % len(stand_candidates)
                        stand_x, stand_y = stand_candidates[stand_idx]
                        last_walk_ts = now
                        sc.exports_sync.queue_move(stand_x, stand_y, True)
                        self._emit_log(
                            f"[{player_label}] Di chuyển tới Snowman ({stand_x},{stand_y}) [hiện ({px},{py}), cách {dist:.1f} ô]",
                            "info",
                        )
                    self.account_state_changed.emit(pid, f"Đang đi tới Snowman ({tx},{ty}) • cách {dist:.1f} ô", "info")
                    if stop_ev.wait(0.45):
                        break
                    continue

                # ── PHASE 3A3: GỌI NpcManager.Talk + C3:30 VÀO SNOWMAN (467) ─
                if (now - last_talk_ts) * 1000.0 >= retry_ms:
                    last_talk_ts = now
                    attempt += 1
                    self.account_state_changed.emit(pid, f"Đang gọi Snowman (467) C3:30 • lần {attempt}", "info")
                    self._emit_log(
                        f"[{player_label}] Gọi Snowman (cls=467, key={snowman.get('key')}, pos=({tx},{ty})) [lần {attempt}]",
                        "info",
                    )
                    sc.exports_sync.queue_talk_snowman(str(snowman.get("ptr", "")))
                    if auto_confirm_yes:
                        if stop_ev.wait(0.35):
                            break
                        sc.exports_sync.queue_confirm_dialog()

                if stop_ev.wait(0.25):
                    break

        except Exception as e:
            if not stop_ev.is_set():
                self.account_state_changed.emit(pid, f"Lỗi: {e}", "danger")
                self._emit_log(f"[{player_label}] Lỗi worker: {e}", "danger")
        finally:
            with self._lock:
                if self._workers.get(pid) is stop_ev:
                    self._workers.pop(pid, None)
            if self._sniffer_pid != pid:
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
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"MEGAMU Santa Auto v{APP_VERSION} — Snowman (467) + Auto Reset (Qt6)")
        for ico_cand in (BASE_DIR / "megamu_dashboard_icon.ico", BUNDLE_DIR / "megamu_dashboard_icon.ico"):
            if ico_cand.exists():
                self.setWindowIcon(QIcon(str(ico_cand)))
                break
        self.resize(1400, 860)
        self.setMinimumSize(1120, 680)

        self.offsets = load_offsets()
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

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_lay = QVBoxLayout(root)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        # ── Header ────────────────────────────────────────────────────────────
        header = QFrame()
        header.setObjectName("HeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(10)

        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        lbl_t = QLabel(f"MEGAMU SANTA AUTO v{APP_VERSION} — SNOWMAN (467) & AUTO RESET VÒNG LẶP")
        lbl_t.setStyleSheet("font-size: 14px; font-weight: 800; color: #f8fafc; letter-spacing: 0.4px;")
        lbl_s = QLabel("Farm Map 62 (Fix tọa độ + MuHelper) → Đủ Lv Reset ra Lorencia (/reset + cộng point) → Cày Lv10 → Quay lại Santa (Snowman 467)")
        lbl_s.setStyleSheet("font-size: 11px; color: #64748b;")
        tbox.addWidget(lbl_t)
        tbox.addWidget(lbl_s)
        hl.addLayout(tbox)
        hl.addStretch(1)

        self.c_total_f, self.c_total = make_chip("Tổng Acc:", "0", "info")
        self.c_lor_f, self.c_lor = make_chip("Lorencia (0):", "0", "warn")
        self.c_ev_f, self.c_ev = make_chip("Event Sq:", "0", "info")
        self.c_santa_f, self.c_santa = make_chip("Santa (62):", "0", "ok")
        self.c_run_f, self.c_run = make_chip("Đang chạy:", "0", "warn")
        for c in (self.c_total_f, self.c_lor_f, self.c_ev_f, self.c_santa_f, self.c_run_f):
            hl.addWidget(c)
        main_lay.addWidget(header)

        # ── Body ──────────────────────────────────────────────────────────────
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(12, 8, 12, 8)
        bl.setSpacing(7)

        # Row 1: Action Toolbar
        ctrl_bar = QFrame()
        ctrl_bar.setProperty("surface", "toolbar")
        cl = QHBoxLayout(ctrl_bar)
        cl.setContentsMargins(10, 7, 10, 7)
        cl.setSpacing(8)

        self.btn_scan = QPushButton("Quét Acc (F5)")
        self.btn_scan.setProperty("tone", "primary")
        self.btn_sel_all = QPushButton("Chọn tất cả")
        self.btn_sel_ev = QPushButton("Chọn EV / Santa")
        self.btn_sel_none = QPushButton("Bỏ chọn")
        self.btn_sel_none.setProperty("tone", "ghost")

        self.btn_start_selected = QPushButton("CHẠY AUTO SANTA + RESET")
        self.btn_start_selected.setProperty("tone", "success")
        self.btn_stop_all = QPushButton("DỪNG TẤT CẢ")
        self.btn_stop_all.setProperty("tone", "danger")

        cl.addWidget(self.btn_scan)
        cl.addWidget(self.btn_sel_all)
        cl.addWidget(self.btn_sel_ev)
        cl.addWidget(self.btn_sel_none)
        cl.addStretch(1)
        cl.addWidget(self.btn_start_selected)
        cl.addWidget(self.btn_stop_all)
        bl.addWidget(ctrl_bar)

        # Row 2: Event Square & Snowman Options
        opt_bar = QFrame()
        opt_bar.setProperty("surface", "utilbar")
        ol = QHBoxLayout(opt_bar)
        ol.setContentsMargins(10, 5, 10, 5)
        ol.setSpacing(10)

        self.chk_auto_ev = QCheckBox("Tự về Event Square")
        self.cmb_ev_cmd = QComboBox()
        self.cmb_ev_cmd.addItems(["/m ev  (Map 40 - Thường)", "/m evm (Map 65 - Master)"])
        self.chk_auto_yes = QCheckBox("Tự bấm YES hộp thoại (chặn 'leave santa')")
        self.chk_auto_helper_santa = QCheckBox("Tự bật MuHelper khi tới bãi Map 62")
        self.chk_auto_helper_santa.setStyleSheet("color: #38bdf8; font-weight: 600;")

        lbl_retry = QLabel("Lặp Talk (ms):")
        lbl_retry.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_retry = QSpinBox()
        self.spn_retry.setRange(500, 10000)
        self.spn_retry.setSingleStep(100)
        self.spn_retry.setFixedWidth(74)

        ol.addWidget(self.chk_auto_ev)
        ol.addWidget(self.cmb_ev_cmd)
        ol.addWidget(self.chk_auto_yes)
        ol.addWidget(self.chk_auto_helper_santa)
        ol.addStretch(1)
        ol.addWidget(lbl_retry)
        ol.addWidget(self.spn_retry)
        bl.addWidget(opt_bar)

        # Row 3: Santa Town (Map 62) Destination & Hold Coordinates Bar
        dest_bar = QFrame()
        dest_bar.setProperty("surface", "stripMoss")
        dl = QHBoxLayout(dest_bar)
        dl.setContentsMargins(10, 6, 10, 6)
        dl.setSpacing(8)

        self.chk_enable_dest = QCheckBox("Đích Map Santa (62):")
        self.chk_enable_dest.setStyleSheet("color: #4ade80; font-weight: 700; font-size: 11px;")

        lbl_x = QLabel("X:")
        lbl_x.setStyleSheet("color: #cbd5e1; font-weight: 700;")
        self.spn_dest_x = QSpinBox()
        self.spn_dest_x.setRange(0, 255)
        self.spn_dest_x.setFixedWidth(62)

        lbl_y = QLabel("Y:")
        lbl_y.setStyleSheet("color: #cbd5e1; font-weight: 700;")
        self.spn_dest_y = QSpinBox()
        self.spn_dest_y.setRange(0, 255)
        self.spn_dest_y.setFixedWidth(62)

        lbl_tol = QLabel("Sai số:")
        lbl_tol.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_tol = QSpinBox()
        self.spn_tol.setRange(1, 10)
        self.spn_tol.setFixedWidth(50)

        self.chk_hold_dest = QCheckBox("Giữ / Fix tọa độ (lệch tự kéo về)")
        self.btn_grab_pos = QPushButton("Lấy tọa độ Map 62 từ Acc")
        self.btn_grab_pos.setProperty("tone", "primary")
        self.btn_set_acc_dest = QPushButton("Đặt tọa độ riêng cho Acc")
        self.btn_set_acc_dest.setProperty("tone", "purple")

        dl.addWidget(self.chk_enable_dest)
        dl.addWidget(lbl_x)
        dl.addWidget(self.spn_dest_x)
        dl.addWidget(lbl_y)
        dl.addWidget(self.spn_dest_y)
        dl.addWidget(lbl_tol)
        dl.addWidget(self.spn_tol)
        dl.addWidget(self.chk_hold_dest)
        dl.addStretch(1)
        dl.addWidget(self.btn_grab_pos)
        dl.addWidget(self.btn_set_acc_dest)
        bl.addWidget(dest_bar)

        # Row 4: Auto Reset Cycle + Lorencia Lv10 + Auto Add Points
        rs_bar = QFrame()
        rs_bar.setProperty("surface", "stripAmber")
        rsl_outer = QVBoxLayout(rs_bar)
        rsl_outer.setContentsMargins(10, 6, 10, 6)
        rsl_outer.setSpacing(6)

        # Sub-row 4A: Reset trigger & Lorencia leveling spot
        rsl1 = QHBoxLayout()
        rsl1.setSpacing(8)

        self.chk_auto_reset = QCheckBox("Bật Auto Reset vòng lặp (Santa → Lorencia → Lv10 → Santa)")
        self.chk_auto_reset.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 11px;")

        self.cmb_rs_mode = QComboBox()
        self.cmb_rs_mode.addItems(["Mốc tự động (bảng game)", "Mốc cố định:"])

        self.spn_rs_lv = QSpinBox()
        self.spn_rs_lv.setRange(50, 1000)
        self.spn_rs_lv.setFixedWidth(64)

        lbl_ret = QLabel("Vào lại Santa ở Lv:")
        lbl_ret.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_return_lv = QSpinBox()
        self.spn_return_lv.setRange(10, 400)
        self.spn_return_lv.setFixedWidth(56)

        lbl_lor = QLabel("Bãi Lorencia:")
        lbl_lor.setStyleSheet("color: #fbbf24; font-weight: 700; font-size: 11px;")
        lbl_lx = QLabel("X:")
        lbl_lx.setStyleSheet("color: #cbd5e1; font-weight: 700;")
        self.spn_lor_x = QSpinBox()
        self.spn_lor_x.setRange(0, 255)
        self.spn_lor_x.setFixedWidth(64)
        lbl_ly = QLabel("Y:")
        lbl_ly.setStyleSheet("color: #cbd5e1; font-weight: 700;")
        self.spn_lor_y = QSpinBox()
        self.spn_lor_y.setRange(0, 255)
        self.spn_lor_y.setFixedWidth(64)

        self.btn_grab_lor = QPushButton("Lấy bãi Lor từ Acc")

        rsl1.addWidget(self.chk_auto_reset)
        rsl1.addWidget(self.cmb_rs_mode)
        rsl1.addWidget(self.spn_rs_lv)
        rsl1.addWidget(lbl_ret)
        rsl1.addWidget(self.spn_return_lv)
        rsl1.addWidget(lbl_lor)
        rsl1.addWidget(lbl_lx)
        rsl1.addWidget(self.spn_lor_x)
        rsl1.addWidget(lbl_ly)
        rsl1.addWidget(self.spn_lor_y)
        rsl1.addStretch(1)
        rsl1.addWidget(self.btn_grab_lor)
        rsl_outer.addLayout(rsl1)

        # Sub-row 4B: Auto Add Points (/f /a /v /e /c)
        rsl2 = QHBoxLayout()
        rsl2.setSpacing(6)

        self.chk_auto_point = QCheckBox("Tự cộng Point (/f /a /v /e /c)")
        self.chk_auto_point.setStyleSheet("color: #c084fc; font-weight: 700; font-size: 11px;")

        self.cmb_stat_mode = QComboBox()
        self.cmb_stat_mode.addItems(["Tự động theo Class (16 class)", "Tỷ lệ tùy chỉnh (%):"])

        def _make_stat_pair(lbl_txt: str) -> tuple[QLabel, QSpinBox]:
            lb = QLabel(lbl_txt)
            lb.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")
            sp = QSpinBox()
            sp.setRange(0, 100)
            sp.setFixedWidth(54)
            return lb, sp

        lbl_str, self.spn_str = _make_stat_pair("STR:")
        lbl_agi, self.spn_agi = _make_stat_pair("AGI:")
        lbl_vit, self.spn_vit = _make_stat_pair("VIT:")
        lbl_ene, self.spn_ene = _make_stat_pair("ENE:")
        lbl_cmd, self.spn_cmd = _make_stat_pair("CMD:")

        lbl_minp = QLabel("Cộng khi ≥:")
        lbl_minp.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.spn_min_pts = QSpinBox()
        self.spn_min_pts.setRange(1, 5000)
        self.spn_min_pts.setFixedWidth(64)

        rsl2.addWidget(self.chk_auto_point)
        rsl2.addWidget(self.cmb_stat_mode)
        for lb, sp in (
            (lbl_str, self.spn_str),
            (lbl_agi, self.spn_agi),
            (lbl_vit, self.spn_vit),
            (lbl_ene, self.spn_ene),
            (lbl_cmd, self.spn_cmd),
        ):
            rsl2.addWidget(lb)
            rsl2.addWidget(sp)
        rsl2.addStretch(1)
        rsl2.addWidget(lbl_minp)
        rsl2.addWidget(self.spn_min_pts)
        rsl_outer.addLayout(rsl2)

        bl.addWidget(rs_bar)

        # Vertical Splitter: Accounts Table (top) + Log/Sniffer Tabs (bottom)
        vsplit = QSplitter(Qt.Vertical)
        vsplit.setChildrenCollapsible(False)

        self.tbl_accs = QTableWidget(0, 11)
        self.tbl_accs.setHorizontalHeaderLabels([
            "Chọn",
            "PID",
            "Nhân vật",
            "Lv / RS (Mốc)",
            "Point",
            "Helper",
            "Map hiện tại",
            "Tọa độ",
            "Đích Map 62",
            "Trạng thái Auto",
            "Thao tác",
        ])
        self.tbl_accs.setAlternatingRowColors(True)
        self.tbl_accs.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_accs.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl_accs.verticalHeader().setVisible(False)
        self.tbl_accs.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        self.tbl_accs.setColumnWidth(0, 44)
        self.tbl_accs.setColumnWidth(1, 58)
        self.tbl_accs.setColumnWidth(2, 108)
        self.tbl_accs.setColumnWidth(3, 140)
        self.tbl_accs.setColumnWidth(4, 58)
        self.tbl_accs.setColumnWidth(5, 58)
        self.tbl_accs.setColumnWidth(6, 138)
        self.tbl_accs.setColumnWidth(7, 74)
        self.tbl_accs.setColumnWidth(8, 112)
        self.tbl_accs.setColumnWidth(10, 88)
        vsplit.addWidget(self.tbl_accs)

        # Bottom panel: 2 tabs
        bottom = QFrame()
        bottom.setProperty("surface", "card")
        bot_lay = QVBoxLayout(bottom)
        bot_lay.setContentsMargins(8, 7, 8, 7)
        bot_lay.setSpacing(6)

        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.btn_tab_log = QPushButton("Nhật ký Santa + Auto Reset")
        self.btn_tab_pkt = QPushButton("Bắt gói Snowman (C3:30 / C2:30 / C1:0F)")
        self._bot_tabs = [self.btn_tab_log, self.btn_tab_pkt]
        for i, b in enumerate(self._bot_tabs):
            b.setProperty("navTab", True)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, idx=i: self._switch_bot_tab(idx))
            nav.addWidget(b)
        nav.addStretch(1)

        self.cmb_sniff_pid = QComboBox()
        self.cmb_sniff_pid.setMinimumWidth(190)
        self.btn_sniff_toggle = QPushButton("Bật Sniffer")
        self.btn_sniff_toggle.setCheckable(True)
        self.btn_sniff_toggle.setProperty("tone", "purple")
        self.btn_export_pkt = QPushButton("Xuất JSON")
        self.btn_clear_bottom = QPushButton("Xóa")
        self.btn_clear_bottom.setProperty("tone", "ghost")

        nav.addWidget(self.cmb_sniff_pid)
        nav.addWidget(self.btn_sniff_toggle)
        nav.addWidget(self.btn_export_pkt)
        nav.addWidget(self.btn_clear_bottom)
        bot_lay.addLayout(nav)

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

        bot_lay.addWidget(self.bot_stack, 1)
        vsplit.addWidget(bottom)
        vsplit.setSizes([380, 200])
        bl.addWidget(vsplit, 1)

        # Footer
        footer = QFrame()
        footer.setObjectName("FooterBar")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 6, 14, 6)
        self.lbl_footer = QLabel("Sẵn sàng • Nhấp đúp cột 'Đích Map 62' để đặt tọa độ riêng từng acc.")
        self.lbl_footer.setStyleSheet("color: #94a3b8; font-size: 11px;")
        fl.addWidget(self.lbl_footer, 1)
        lbl_target = QLabel("Snowman 467 • Auto Reset Lorencia → Lv10 → Santa • Config: config/snowman_santa_config.json")
        lbl_target.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 700;")
        fl.addWidget(lbl_target)

        main_lay.addWidget(body, 1)
        main_lay.addWidget(footer)
        self._switch_bot_tab(0)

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

        self._update_option_enable_states()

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

        self._update_option_enable_states()
        save_santa_config(self.cfg)
        self._refresh_dest_column()

    def _get_dest_for_char(self, char_name: str) -> Tuple[int, int, bool]:
        per = self.cfg.get("per_account_dest") or {}
        if char_name and char_name in per and isinstance(per[char_name], dict):
            return int(per[char_name].get("x", 205)), int(per[char_name].get("y", 25)), True
        return int(self.cfg.get("santa_dest_x", 205)), int(self.cfg.get("santa_dest_y", 25)), False

    def _build_worker_options(self, char_name: str) -> Dict[str, Any]:
        dx, dy, _ = self._get_dest_for_char(char_name)
        ev_cmd = "/m ev" if int(self.cfg.get("ev_cmd_index", 0)) == 0 else "/m evm"
        return {
            "auto_move_ev": bool(self.cfg.get("auto_move_ev", True)),
            "ev_cmd": ev_cmd,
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
            "return_santa_level": int(self.cfg.get("return_santa_level", 10)),
            "lorencia_x": int(self.cfg.get("lorencia_x", 70)),
            "lorencia_y": int(self.cfg.get("lorencia_y", 147)),
            "lorencia_tolerance": int(self.cfg.get("lorencia_tolerance", 3)),
            "auto_add_point": bool(self.cfg.get("auto_add_point", True)),
            "min_add_points": int(self.cfg.get("min_add_points", 5)),
            "stat_mode": str(self.cfg.get("stat_mode", "auto_class")),
            "stat_ratio": dict(self.cfg.get("stat_ratio") or DEFAULT_CONFIG["stat_ratio"]),
        }

    def _connect_signals(self) -> None:
        self.manager.clients_updated.connect(self._on_clients_updated)
        self.manager.account_state_changed.connect(self._on_account_state_changed)
        self.manager.account_snapshot_updated.connect(self._on_account_snapshot_updated)
        self.manager.log_emitted.connect(self._append_log)
        self.manager.packet_captured.connect(self._on_packet_captured)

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
        ):
            w.toggled.connect(self._persist_ui_config)

        for w in (self.cmb_ev_cmd, self.cmb_rs_mode, self.cmb_stat_mode):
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
        ):
            w.valueChanged.connect(self._persist_ui_config)

        self.btn_grab_pos.clicked.connect(lambda: self._on_grab_selected_pos("santa"))
        self.btn_grab_lor.clicked.connect(lambda: self._on_grab_selected_pos("lorencia"))
        self.btn_set_acc_dest.clicked.connect(self._on_edit_account_dest)
        self.tbl_accs.cellDoubleClicked.connect(self._on_table_double_click)

        self.btn_sniff_toggle.clicked.connect(self._on_toggle_sniffer)
        self.btn_export_pkt.clicked.connect(self._on_export_packets)
        self.btn_clear_bottom.clicked.connect(self._on_clear_bottom)

    def _switch_bot_tab(self, index: int) -> None:
        self.bot_stack.setCurrentIndex(index)
        for i, b in enumerate(self._bot_tabs):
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
        req = int(snap.get("nextResetReqLevel", 0))
        cls_code = CLASS_ID_TO_CODE.get(int(snap.get("classId", -1)), "?")
        rs_s = f"RS {rs}" if rs >= 0 else "RS ?"
        req_s = f"/{req}" if req > 0 else ""
        txt = f"[{cls_code}] Lv {lv}{req_s} • {rs_s}"
        if req > 0 and lv >= req:
            return txt, QColor("#fbbf24")
        if lv < self.spn_return_lv.value():
            return txt, QColor("#38bdf8")
        return txt, QColor("#e2e8f0")

    def _fmt_dest_cell(self, char_name: str) -> tuple[str, QColor]:
        if not self.chk_enable_dest.isChecked():
            return "Tắt", QColor("#64748b")
        dx, dy, is_custom = self._get_dest_for_char(char_name)
        if is_custom:
            return f"Riêng ({dx}, {dy})", QColor("#c084fc")
        return f"Chung ({dx}, {dy})", QColor("#38bdf8")

    def _refresh_dest_column(self) -> None:
        for pid, row_idx in self._row_index_by_pid.items():
            if row_idx >= self.tbl_accs.rowCount():
                continue
            c = self._client_rows.get(pid, {})
            pname = str(c.get("player", "")) if c.get("ok") else ""
            txt, col = self._fmt_dest_cell(pname)
            it = self.tbl_accs.item(row_idx, 8)
            if it:
                it.setText(txt)
                it.setForeground(col)

    def _on_clients_updated(self, clients: List[Dict[str, Any]]) -> None:
        prev_checked = self._checked_pids()
        prev_sniff = self.cmb_sniff_pid.currentData()

        self._client_rows.clear()
        self._row_index_by_pid.clear()
        self.tbl_accs.setRowCount(0)
        self.cmb_sniff_pid.clear()

        for row_idx, c in enumerate(clients):
            pid = int(c.get("pid", 0))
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
            self.tbl_accs.setItem(row_idx, 3, it_lv)

            # Col 4: Points
            pts = int(c.get("points", 0)) if ok else 0
            it_pt = QTableWidgetItem(str(pts) if ok else "-")
            it_pt.setForeground(QColor("#c084fc") if pts > 0 else QColor("#64748b"))
            self.tbl_accs.setItem(row_idx, 4, it_pt)

            # Col 5: Helper
            h_act = bool(c.get("helperActive", False)) if ok else False
            it_hlp = QTableWidgetItem("BẬT" if h_act else "TẮT")
            it_hlp.setForeground(QColor("#4ade80") if h_act else QColor("#64748b"))
            self.tbl_accs.setItem(row_idx, 5, it_hlp)

            # Col 6: Map
            it_map = QTableWidgetItem(self._fmt_map(mid) if ok else "-")
            if mid == SANTA_TOWN_MAP:
                it_map.setForeground(QColor("#4ade80"))
            elif mid in EVENT_SQUARE_MAPS:
                it_map.setForeground(QColor("#38bdf8"))
            elif mid == LORENCIA_MAP:
                it_map.setForeground(QColor("#fbbf24"))
            self.tbl_accs.setItem(row_idx, 6, it_map)

            # Col 7: Pos
            self.tbl_accs.setItem(row_idx, 7, QTableWidgetItem(pos))

            # Col 8: Map 62 Dest
            dest_txt, dest_col = self._fmt_dest_cell(pname)
            it_dest = QTableWidgetItem(dest_txt)
            it_dest.setForeground(dest_col)
            self.tbl_accs.setItem(row_idx, 8, it_dest)

            # Col 9: Status
            running = self.manager.is_running(pid)
            default_st = "Đang chạy..." if running else ("Đang ở Map 62" if mid == SANTA_TOWN_MAP else "Sẵn sàng")
            it_st = QTableWidgetItem(default_st if ok else str(c.get("error", "ERR")))
            it_st.setForeground(QColor("#4ade80") if mid == SANTA_TOWN_MAP else (QColor("#f87171") if not ok else QColor("#94a3b8")))
            self.tbl_accs.setItem(row_idx, 9, it_st)

            # Col 10: Action button
            btn = QPushButton("Dừng" if running else "Chạy")
            btn.setProperty("tone", "danger" if running else "success")
            btn.clicked.connect(lambda checked=False, p=pid: self._on_row_action(p))
            self.tbl_accs.setCellWidget(row_idx, 10, btn)

            self.cmb_sniff_pid.addItem(f"{pname} (PID {pid} • Map {mid})", pid)

        if prev_sniff is not None:
            idx = self.cmb_sniff_pid.findData(prev_sniff)
            if idx >= 0:
                self.cmb_sniff_pid.setCurrentIndex(idx)

        self._update_metrics()
        self.lbl_footer.setText(f"Đã quét {len(clients)} tài khoản MEGAMU.exe.")

    def _on_account_snapshot_updated(self, pid: int, snap: Dict[str, Any]) -> None:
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

        h_act = bool(snap.get("helperActive", False))
        it_hlp = self.tbl_accs.item(row_idx, 5)
        it_hlp.setText("BẬT" if h_act else "TẮT")
        it_hlp.setForeground(QColor("#4ade80") if h_act else QColor("#64748b"))

        it_map = self.tbl_accs.item(row_idx, 6)
        it_map.setText(self._fmt_map(mid))
        if mid == SANTA_TOWN_MAP:
            it_map.setForeground(QColor("#4ade80"))
        elif mid in EVENT_SQUARE_MAPS:
            it_map.setForeground(QColor("#38bdf8"))
        elif mid == LORENCIA_MAP:
            it_map.setForeground(QColor("#fbbf24"))
        else:
            it_map.setForeground(QColor("#cbd5e1"))

        self.tbl_accs.item(row_idx, 7).setText(f"({snap.get('x', -1)}, {snap.get('y', -1)})")

        dest_txt, dest_col = self._fmt_dest_cell(pname)
        it_dest = self.tbl_accs.item(row_idx, 8)
        it_dest.setText(dest_txt)
        it_dest.setForeground(dest_col)

        self._update_metrics()

    def _on_account_state_changed(self, pid: int, status_text: str, tone: str) -> None:
        row_idx = self._row_index_by_pid.get(pid)
        if row_idx is not None and row_idx < self.tbl_accs.rowCount():
            it_st = self.tbl_accs.item(row_idx, 9)
            it_st.setText(status_text)
            color_map = {"ok": "#4ade80", "info": "#38bdf8", "warn": "#fbbf24", "danger": "#f87171"}
            it_st.setForeground(QColor(color_map.get(tone, "#cbd5e1")))

            running = self.manager.is_running(pid)
            btn = self.tbl_accs.cellWidget(row_idx, 10)
            if isinstance(btn, QPushButton):
                btn.setText("Dừng" if running else "Chạy")
                btn.setProperty("tone", "danger" if running else "success")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self._update_metrics()

    def _update_metrics(self) -> None:
        total = len(self._client_rows)
        lor_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) == LORENCIA_MAP)
        ev_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) in EVENT_SQUARE_MAPS)
        santa_cnt = sum(1 for c in self._client_rows.values() if c.get("ok") and int(c.get("mapId", -1)) == SANTA_TOWN_MAP)
        run_cnt = self.manager.active_worker_count()
        self.c_total.setText(str(total))
        self.c_lor.setText(str(lor_cnt))
        self.c_ev.setText(str(ev_cnt))
        self.c_santa.setText(str(santa_cnt))
        self.c_run.setText(str(run_cnt))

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
        dx, dy, is_custom = self._get_dest_for_char(pname)
        dlg = AccountDestDialog(pname, dx, dy, is_custom, self)
        if dlg.exec() == QDialog.Accepted:
            val = dlg.result_values()
            per = self.cfg.setdefault("per_account_dest", {})
            if val is None:
                per.pop(pname, None)
                self._append_log(f"[{pname}] Đã chuyển về dùng tọa độ đích chung ({self.spn_dest_x.value()}, {self.spn_dest_y.value()}).", "info")
            else:
                per[pname] = {"x": val[0], "y": val[1]}
                self._append_log(f"[{pname}] Đã lưu tọa độ đích riêng Map 62: ({val[0]}, {val[1]}).", "ok")
            save_santa_config(self.cfg)
            self._refresh_dest_column()

    def _on_table_double_click(self, row: int, col: int) -> None:
        if col == 8:
            self._on_edit_account_dest()

    def _checked_pids(self) -> List[int]:
        out: List[int] = []
        for r in range(self.tbl_accs.rowCount()):
            it = self.tbl_accs.item(r, 0)
            if it and it.checkState() == Qt.Checked:
                out.append(int(it.data(Qt.UserRole) or 0))
        return [p for p in out if p > 0]

    def _select_rows(self, mode: str) -> None:
        for r in range(self.tbl_accs.rowCount()):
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
        self._append_log(
            f"Bắt đầu ({rs_desc}) • Đích Map 62 ({self.spn_dest_x.value()},{self.spn_dest_y.value()}) • Bãi Lorencia ({self.spn_lor_x.value()},{self.spn_lor_y.value()}) cho {len(pids)} acc: {pids}",
            "ok",
        )

    def _on_stop_all(self) -> None:
        self.manager.stop_all()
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
            self._switch_bot_tab(1)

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
        if self.bot_stack.currentIndex() == 0:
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
            f"ev={win.c_ev.text()} santa={win.c_santa.text()} "
            f"dest=({win.spn_dest_x.value()},{win.spn_dest_y.value()}) "
            f"lor_spot=({win.spn_lor_x.value()},{win.spn_lor_y.value()}) "
            f"auto_reset={win.chk_auto_reset.isChecked()}"
        )
        return rc

    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
