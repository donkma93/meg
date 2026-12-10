#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MEGAMU Smart AutoTrain Worker (Zero-Mouse Native Engine)
======================================================
Mô phỏng 100% thuật toán điều hướng và tự động cắm bãi của MEGAMU Auto Train Dashboard:
- Tuyệt đối KHÔNG đụng chuột, KHÔNG cướp tiêu điểm, KHÔNG click tọa độ màn hình.
- Sử dụng hàm native MoveTo (GameAssembly.dll, nạp RVA từ License RAM) để game tự A* pathfinding.
- Chuyển map chuẩn xác qua MapResolver (/move <map>) và xác thực Map ID từ Telemetry.
- Tự động bật MuHelper khi tới bãi và tự động recheck duy trì trạng thái farm.
- Tự động nhận diện Reset (Level giảm về 1), chờ hồi sinh và tự động chạy lại từ mốc 1.
- Tự động lên cấp và chuyển tiếp chặng bãi tiếp theo mà không dừng khựng.
"""

import os
import sys
import json
import time
import math
import threading
from typing import Optional, Dict, Any, List, Tuple, Callable
from datetime import datetime
try:
    import psutil
except ImportError:
    psutil = None

from meg_direct_engine import MegDirectEngine
try:
    from meg_gate_navigator import (
        GateCatalog,
        KNOWN_MOVE_COMMANDS,
        is_in_acheron_safe_zone,
        is_inside_gate_destination,
        normalize_map_name,
    )
except ImportError:
    GateCatalog = None
    KNOWN_MOVE_COMMANDS = {}
    is_in_acheron_safe_zone = None
    is_inside_gate_destination = None
    normalize_map_name = None
try:
    from meg_crash_tracer import log_thread_exception
except ImportError:
    def log_thread_exception(*args, **kwargs): pass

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

class MapResolver:
    """
    Bộ phân giải lệnh chuyển map và Map ID chuẩn xác từ map_commands.json.
    (Khớp 100% cơ chế của MEGAMU Auto Train Dashboard gốc).
    """
    _instance = None

    def __init__(self, json_path: Optional[str] = None):
        self.aliases: Dict[str, str] = {}
        self.map_ids: Dict[str, int] = {}
        self.id_to_name: Dict[int, str] = {}
        self.display_names: List[str] = []

        candidate_paths = []
        if json_path:
            candidate_paths.append(json_path)

        base_dir = os.path.dirname(os.path.abspath(__file__))
        candidate_paths.append(os.path.join(base_dir, "config", "map_commands.json"))
        candidate_paths.append(os.path.join(base_dir, "map_commands.json"))

        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(sys.executable)
            candidate_paths.append(os.path.join(exe_dir, "config", "map_commands.json"))
            candidate_paths.append(os.path.join(exe_dir, "map_commands.json"))
            if hasattr(sys, "_MEIPASS"):
                candidate_paths.append(os.path.join(sys._MEIPASS, "config", "map_commands.json"))
                candidate_paths.append(os.path.join(sys._MEIPASS, "map_commands.json"))

        found_path = None
        for p in candidate_paths:
            if p and os.path.exists(p):
                found_path = p
                break

        if found_path:
            try:
                with open(found_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for item in data.get("maps", []):
                    display_name = str(item.get("name", "")).strip()
                    command = str(item.get("command", "")).strip()
                    prefix = str(item.get("prefix", "/m")).strip() or "/m"
                    static_map_id = None
                    try:
                        raw_id = item.get("map_id")
                        if raw_id is not None:
                            static_map_id = int(raw_id)
                    except Exception:
                        pass

                    if display_name and display_name not in self.display_names:
                        self.display_names.append(display_name)

                    if static_map_id is not None and static_map_id not in self.id_to_name:
                        self.id_to_name[static_map_id] = display_name

                    if command.startswith("/"):
                        full_command = command
                    else:
                        full_command = f"{prefix} {command}".strip()

                    names = [display_name, command] + item.get("aliases", [])
                    for name in names:
                        norm = self._norm(name)
                        if norm:
                            self.aliases[norm] = full_command
                            if static_map_id is not None:
                                self.map_ids[norm] = static_map_id
            except Exception as e:
                print(f"[MapResolver] Lỗi đọc file map_commands.json: {e}", flush=True)

        # Tích hợp thêm cấu hình từ maps.ini (MAP_CATALOG & ALIASES)
        ini_candidates = [
            os.path.join(base_dir, "maps.ini"),
            os.path.join(base_dir, "config", "maps.ini"),
        ]
        if getattr(sys, "frozen", False):
            ini_candidates.append(os.path.join(exe_dir, "maps.ini"))
            ini_candidates.append(os.path.join(exe_dir, "config", "maps.ini"))
        for ip in ini_candidates:
            if ip and os.path.exists(ip):
                try:
                    import configparser
                    cp = configparser.ConfigParser(interpolation=None)
                    cp.read(ip, encoding="utf-8")
                    if "MAP_CATALOG" in cp:
                        for raw_id, map_name in cp["MAP_CATALOG"].items():
                            try:
                                m_id = int(str(raw_id).strip())
                                name_str = str(map_name).strip()
                                if m_id not in self.id_to_name:
                                    self.id_to_name[m_id] = name_str
                                norm_n = self._norm(name_str)
                                if norm_n and norm_n not in self.map_ids:
                                    self.map_ids[norm_n] = m_id
                                if name_str and name_str not in self.display_names:
                                    self.display_names.append(name_str)
                                if norm_n and norm_n not in self.aliases:
                                    clean_cmd = name_str.lower().replace(" ", "")
                                    self.aliases[norm_n] = f"/m {clean_cmd}"
                            except Exception:
                                pass
                    if "ALIASES" in cp:
                        for alias_k, cmd_v in cp["ALIASES"].items():
                            norm_k = self._norm(str(alias_k).strip())
                            cmd_clean = str(cmd_v).strip().lower()
                            if norm_k and norm_k not in self.aliases:
                                if cmd_clean.startswith("/"):
                                    self.aliases[norm_k] = cmd_clean
                                else:
                                    self.aliases[norm_k] = f"/m {cmd_clean}"
                                norm_cmd = self._norm(cmd_clean)
                                if norm_cmd in self.map_ids and norm_k not in self.map_ids:
                                    self.map_ids[norm_k] = self.map_ids[norm_cmd]
                    if "POPULAR_MAPS" in cp:
                        for _, pop_name in cp["POPULAR_MAPS"].items():
                            name_str = str(pop_name).strip()
                            if name_str and name_str not in self.display_names:
                                self.display_names.append(name_str)
                            norm_p = self._norm(name_str)
                            if norm_p and norm_p not in self.aliases:
                                clean_cmd = name_str.lower().replace(" ", "")
                                self.aliases[norm_p] = f"/m {clean_cmd}"
                    break
                except Exception as e_ini:
                    print(f"[MapResolver] Lỗi đọc maps.ini: {e_ini}", flush=True)

        # Luôn đăng ký Event Square với lệnh chuẩn /m ev
        for ev_key in ["ev", "eventsquare", "event square", "eventsq", "event"]:
            norm_ev = self._norm(ev_key)
            self.aliases[norm_ev] = "/m ev"
            self.map_ids[norm_ev] = 53
        self.id_to_name[53] = "Event Square"
        self.id_to_name[40] = "Event Square"
        if "Event Square" not in self.display_names:
            self.display_names.append("Event Square")

    @classmethod
    def get_instance(cls) -> "MapResolver":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def get_all_map_names(self) -> List[str]:
        """Trả về toàn bộ danh sách tên bản đồ đã hợp nhất từ map_commands.json và maps.ini."""
        return list(self.display_names)

    @staticmethod
    def _norm(text: str) -> str:
        return "".join(ch.lower() for ch in str(text).strip() if ch.isalnum())

    def resolve(self, value: str, alternate: bool = False) -> str:
        s = str(value).strip()
        if not s:
            return ""
        if s.startswith("/"):
            cmd = s
        else:
            norm = self._norm(s)
            if norm in self.aliases:
                cmd = self.aliases[norm]
            else:
                cmd = f"/m {s}"

        # Chuẩn hóa tiền tố lệnh chuyển map trên MEGAMU:
        # - Map 1 từ (Lorencia, Atlans2, ev...): luôn dùng '/m <map>'
        # - Map nhiều từ theo MTeleportWindow (Deep Dungeon 1..5, Swamp of Darkness, Kubera Mine, Atlans Abyss 1..3):
        #   dùng '/move <Map Name>' làm lệnh chính, và '/m <Map Name>' khi alternate=True.
        if cmd.startswith("/warp "):
            arg = cmd[6:].strip()
        elif cmd.startswith("/move "):
            arg = cmd[6:].strip()
        elif cmd.startswith("/m "):
            arg = cmd[3:].strip()
        else:
            return cmd

        if " " in arg:
            return f"/m {arg}" if alternate else f"/move {arg}"
        return f"/m {arg}"

    def expected_map_id(self, value: str) -> Optional[int]:
        norm = self._norm(value)
        if not norm:
            return None
        return self.map_ids.get(norm)

    def get_map_name(self, map_id: int) -> str:
        return self.id_to_name.get(map_id, f"Map #{map_id}")


class AutoTrainWorker:
    """
    Worker xử lý logic tự động chuyển map, di chuyển ra bãi và farm thông minh
    cho 1 Client MEGAMU (PID).
    """

    def __init__(
        self,
        pid: int,
        stages: List[Dict[str, Any]],
        log_callback: Optional[Callable[[str, str], None]] = None,
        progress_callback: Optional[Callable[[str, int], None]] = None,
        config: Optional[Dict[str, Any]] = None,
        slot_idx: int = 1,
        coords_callback: Optional[Callable[[int, int], None]] = None
    ):
        self.pid = pid
        self.stages = stages
        self.log_callback = log_callback
        self.progress_callback = progress_callback
        self.coords_callback = coords_callback
        self.config = config or {}
        self.slot_idx = slot_idx
        self.char_name = self.config.get("char_name") or ""

        # Core Direct Native Engine
        self.core = MegDirectEngine.get_engine(pid)
        self.map_resolver = MapResolver.get_instance()

        # Cấu hình chu kỳ Poll & Recheck
        base_poll = max(0.2, float(self.config.get("poll_interval", 0.55)))
        self.poll_interval = base_poll + ((slot_idx - 1) % 10) * 0.03
        self.stable_poll_interval = 0.22 + ((slot_idx - 1) % 8) * 0.004
        self.helper_recheck_interval = 2.5 + ((slot_idx - 1) % 5) * 0.15
        self.next_helper_check = 0.0

        # Trạng thái luồng
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.is_paused_for_event = False

        # Trạng thái di chuyển & Chặng
        self.current_stage_key = None
        self.current_target: Optional[Tuple[int, int]] = None
        self.arrived_at_spot = False
        self.last_level: Optional[int] = None
        self.last_px: Optional[int] = None
        self.last_py: Optional[int] = None
        self._ui_last_px: Optional[int] = None
        self._ui_last_py: Optional[int] = None
        self.last_dist: Optional[float] = None
        self.last_progress_log_time = 0.0
        self.last_move_issue = 0.0
        self.last_stride_time = 0.0
        self.last_moved_time = 0.0
        self.bypass_angle_offset = 0.0
        self.bypass_idx = 0
        self.last_helper_stop_check = 0.0

        # Tự động Reset & Cộng điểm Point
        self.last_reset_cmd_time = 0.0
        self.last_add_point_time = 0.0
        self.auto_reset = bool(self.config.get("auto_reset", False))
        self.auto_add_point = bool(self.config.get("auto_add_point", False))
        self.reset_level = int(self.config.get("reset_level", 400))
        self.stat_ratio = self.config.get("stat_ratio", {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0})

        # Đồng bộ sự kiện Devil Square
        self.last_devil_attempt_time = 0.0
        self.last_devil_gate_attempt = 0.0
        self.last_devil_attempt_hour = -1
        self.in_devil_square = False
        self.preparing_devil = False
        self.devil_entry_attempts = 0
        self.devil_no_ticket_hour = -1
        self.auto_devil = bool(self.config.get("auto_devil", False))
        self.devil_min_resets = int(self.config.get("devil_min_resets", 0))
        self.devil_max_resets = int(self.config.get("devil_max_resets", 9999))
        if self.devil_max_resets <= 0:
            self.devil_max_resets = 9999
        self.devil_ticket_type = str(self.config.get("devil_ticket_type", "auto")).lower()
        self.current_resets = int(self.config.get("resets", 0))
        self.last_devil_ineligible_log_hour = -1

        # Tự động dọn rác thùng đồ khi cắm bãi
        self.auto_clean_junk = bool(self.config.get("auto_clean_junk", False))
        self.clean_equipment_trash = bool(self.config.get("clean_equipment_trash", True))
        self.last_junk_clean_time = 0.0
        self.junk_clean_interval = max(30.0, float(self.config.get("junk_clean_interval", 60.0)))

        # Xử lý Hồi sinh / Thời gian chờ ra bãi setup riêng cho từng nhân vật
        self.respawn_delay = max(3.0, float(self.config.get("respawn_delay", 15.0)))
        self.respawn_until = 0.0
        self.respawn_armed = False
        self.reset_candidate_since = 0.0
        self.invalid_level_logged = False
        self.state_text = ""
        self.out_of_range_logged = False

        # Tự động né về Lorencia khi bị PK / KILL và tạm dừng auto an toàn
        self.evade_on_kill = bool(self.config.get("evade_on_kill", True))
        self.evade_safe_map = str(self.config.get("evade_safe_map", "lorencia")).strip().lower()
        if not self.evade_safe_map:
            self.evade_safe_map = "lorencia"
        self.evade_cooldown_minutes = float(self.config.get("evade_cooldown_minutes", 10.0))
        self.last_death_count: Optional[int] = None
        self.is_evading_pk = False
        self.evade_until = 0.0
        self.evade_killer_name = ""
        self.last_evade_map_retry = 0.0

        # Tự động về thành (Noria / Lorencia / Devias) tìm Lính Canh Report khi bị PK
        self.pending_pk_report = False
        self.pending_pk_report_killer = ""
        self._last_reported_pk_sig: Optional[Tuple[int, str]] = None
        self._last_dead_state: bool = False
        self._pk_report_cfg_cache: Optional[Dict[str, Any]] = None
        self._pk_report_cfg_mtime: float = -1.0

        # Quản lý Đổi Map & Cổng GATE REA (Alkmar, Ubaid, Debenter, Uruk, Nars, Nixies...)
        self.expected_map_id: Optional[int] = None
        self.route_map_name = ""
        self.map_wait_active = False
        self.map_command_sent_at = 0.0
        self.map_id_before_command: Optional[int] = None
        self.map_unknown_fallback_at = 0.0
        self.map_move_sent = False
        self.next_map_retry_at = 0.0
        self.map_retry_count = 0
        self.gate_catalog: Optional[Any] = None
        self._gate_auto_confirm_armed = False
        self.last_gate_c11c_time = 0.0
        self.last_gate_walk_time = 0.0

    def _log(self, msg: str, level: str = "INFO"):
        if self.log_callback:
            try:
                self.log_callback(msg, level)
            except Exception:
                pass
        else:
            print(f"[{level}] {msg}", flush=True)

    def _set_state(self, st: str):
        self.state_text = st
        if self.progress_callback:
            try:
                self.progress_callback(st, 0)
            except Exception:
                pass

    def start(self):
        if self.running:
            return
        self.running = True
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"AutoTrainWorker-{self.pid}")
        self.thread.start()

    def _load_pk_report_config(self) -> Dict[str, Any]:
        """Đọc cấu hình Auto Report PK (có cache theo mtime để không tốn I/O mỗi tick)."""
        try:
            from pathlib import Path
            from meg_pk_reporter import PkReportConfigManager, DEFAULT_PK_REPORT_CONFIG

            base_dir = Path(os.path.dirname(os.path.abspath(__file__)))
            cfg_path = base_dir / "config" / "pk_report_config.json"
            mtime = cfg_path.stat().st_mtime if cfg_path.exists() else 0.0
            if self._pk_report_cfg_cache is None or mtime != self._pk_report_cfg_mtime:
                self._pk_report_cfg_cache = PkReportConfigManager(base_dir).load()
                self._pk_report_cfg_mtime = mtime
            return self._pk_report_cfg_cache or dict(DEFAULT_PK_REPORT_CONFIG)
        except Exception:
            return {"enabled": False}

    def stop(self, reason: str = "Dừng Auto"):
        self.running = False
        self.stop_event.set()
        self.preparing_devil = False
        self.in_devil_square = False

        # Đợi worker thread kết thúc để tránh race condition gọi di chuyển dở dang
        if self.thread and self.thread.is_alive() and threading.current_thread() != self.thread:
            try:
                self.thread.join(timeout=0.6)
            except Exception:
                pass

        if self.core:
            try:
                # 1. Tắt Auto Move nếu đang chạy
                if hasattr(self.core, "stop_auto_move"):
                    self.core.stop_auto_move()

                # 2. Tắt MuHelper an toàn
                self.core.stop_helper()

                # 3. Hãm phanh cố định nhân vật đứng yên tại vị trí hiện tại
                self.core.cancel_move()

                # Lấy tọa độ hiện tại để ghi log trạng thái dừng
                info = self.core.get_player_info(max_age=0.2)
                if info and info.get("tileX") and info.get("tileY"):
                    cx = int(info["tileX"])
                    cy = int(info["tileY"])
                    self._log(f"Đã dừng Auto [{reason}]: Nhân vật đứng yên tại ({cx}, {cy}), MuHelper đã TẮT.", "INFO")
                else:
                    self._log(f"Đã dừng Auto [{reason}]: Đã hãm phanh di chuyển và tắt MuHelper.", "INFO")
            except Exception as e:
                self._log(f"Lỗi khi dừng auto [{reason}]: {e}", "WARNING")
        else:
            self._log(f"Worker đã dừng [{reason}].", "INFO")

    def pause_for_event(self, reason: str = "Tạm dừng cho sự kiện"):
        """Tạm dừng AutoTrain để nhường quyền ưu tiên cho các sự kiện như Double Goer."""
        self.is_paused_for_event = True
        self._log(f"AutoTrain tạm dừng: {reason}", "INFO")
        if self.core:
            try:
                if hasattr(self.core, "stop_auto_move"):
                    self.core.stop_auto_move()
                self.core.cancel_move()
            except Exception:
                pass

    def resume_from_event(self, reason: str = "Khôi phục AutoTrain"):
        """Khôi phục AutoTrain và đặt lại mục tiêu để đưa nhân vật về bãi train."""
        self.is_paused_for_event = False
        self.current_stage_key = None
        self.arrived_at_spot = False
        self.map_move_sent = False
        self.map_wait_active = False
        self._log(f"AutoTrain khôi phục sau sự kiện: {reason}", "SUCCESS")

    def update_config(self, new_config: Dict[str, Any]):
        """Cập nhật cấu hình trực tiếp khi worker đang chạy (Hot-Reload thông minh)."""
        try:
            self.config.update(new_config)
            if "auto_devil" in new_config:
                self.auto_devil = bool(new_config["auto_devil"])
            if "devil_min_resets" in new_config:
                self.devil_min_resets = int(new_config["devil_min_resets"])
            if "devil_max_resets" in new_config:
                self.devil_max_resets = int(new_config["devil_max_resets"])
                if self.devil_max_resets <= 0:
                    self.devil_max_resets = 9999
            if "devil_ticket_type" in new_config:
                self.devil_ticket_type = str(new_config["devil_ticket_type"]).lower()
            if "resets" in new_config and int(new_config["resets"]) > 0:
                self.current_resets = int(new_config["resets"])
            if "auto_reset" in new_config:
                self.auto_reset = bool(new_config["auto_reset"])
            if "auto_add_point" in new_config:
                self.auto_add_point = bool(new_config["auto_add_point"])
            if "reset_level" in new_config:
                self.reset_level = int(new_config["reset_level"])
            if "stat_ratio" in new_config:
                self.stat_ratio = new_config["stat_ratio"]
            if "stat_mode" in new_config:
                self.config["stat_mode"] = new_config["stat_mode"]
            if "class_profiles" in new_config:
                self.config["class_profiles"] = new_config["class_profiles"]
            if "custom_class" in new_config:
                self.config["custom_class"] = new_config["custom_class"]
            if "min_add_points" in new_config:
                self.config["min_add_points"] = int(new_config["min_add_points"])
            if "auto_clean_junk" in new_config:
                self.auto_clean_junk = bool(new_config["auto_clean_junk"])
            if "clean_equipment_trash" in new_config:
                self.clean_equipment_trash = bool(new_config["clean_equipment_trash"])
            if "junk_clean_interval" in new_config:
                self.junk_clean_interval = max(30.0, float(new_config["junk_clean_interval"]))
            if "respawn_delay" in new_config:
                self.respawn_delay = max(0.0, float(new_config["respawn_delay"]))
            if "evade_on_kill" in new_config:
                self.evade_on_kill = bool(new_config["evade_on_kill"])

            new_stages = new_config.get("stages", [])
            if not new_stages:
                return

            # Nếu danh sách stages không có gì thay đổi so với hiện tại, TUYỆT ĐỐI không reset trạng thái!
            if self.stages == new_stages:
                return

            self.stages = new_stages

            # Đánh giá xem với level hiện tại, chặng mới có gì khác với chặng đang cắm không
            if self.last_level is not None:
                new_idx, new_stage = self._match_stage(self.last_level)
                if new_stage:
                    new_tx, new_ty = self._get_stage_target(new_stage)
                    new_key = (
                        new_idx,
                        int(new_stage.get("min_level", 1)),
                        int(new_stage.get("max_level", 400)),
                        str(new_stage.get("map_name") or new_stage.get("map", "")),
                        new_tx, new_ty
                    )
                    # Nếu chặng phù hợp cho level hiện tại KHÔNG ĐỔI và bot ĐÃ Ở BÃI, giữ nguyên trạng thái cắm bãi!
                    if new_key == self.current_stage_key and self.arrived_at_spot:
                        self._log(f"Cập nhật cấu hình: Chặng hiện tại ({new_stage.get('map_name')}) không đổi, giữ nguyên vị trí cắm bãi.", "INFO")
                        return

            # Chỉ reset lộ trình khi chặng thực sự thay đổi mục tiêu
            self.current_stage_key = None
            self.arrived_at_spot = False
            self.map_move_sent = False
            self.map_wait_active = False
            self._log(f"Đã nạp nóng cấu hình mới ({len(new_stages)} chặng)! Đang điều hướng lại theo chặng mới...", "SUCCESS")
        except Exception as e:
            self._log(f"Lỗi khi nạp nóng cấu hình: {e}", "ERROR")

    def _get_stage_target(self, stage: Dict[str, Any]) -> Tuple[int, int]:
        wps = stage.get("waypoints", [])
        if wps and isinstance(wps, list) and len(wps) > 0:
            last_wp = wps[-1]
            return int(last_wp.get("x", 0)), int(last_wp.get("y", 0))
        if "x" in stage and "y" in stage:
            return int(stage.get("x", 0)), int(stage.get("y", 0))
        return 0, 0

    def _match_stage(self, level: int) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
        """Khớp chặng bãi train tương ứng với cấp độ nhân vật hiện tại (ưu tiên chặng cụ thể nhất)."""
        if not self.stages:
            return None, None
        if len(self.stages) == 1:
            return 0, self.stages[0]

        # Thu thập các chặng thỏa mãn min_level <= level <= max_level
        candidates = []
        for idx, stage in enumerate(self.stages):
            min_l = int(stage.get("min_level", 1))
            max_l = int(stage.get("max_level", 400))
            if min_l <= level <= max_l:
                candidates.append((idx, stage, max_l - min_l))

        if candidates:
            # Ưu tiên dải hẹp nhất (ví dụ chặng 400-400 ưu tiên trước 400-1000)
            candidates.sort(key=lambda c: (c[2], c[0]))
            best_idx, best_stage, _ = candidates[0]
            return best_idx, best_stage

        # Fallback an toàn kể cả khi danh sách chặng chưa sắp xếp theo min_level (vd Config 1: 1033-1110 trước 1-1031)
        ordered = sorted(
            [
                (idx, int(stage.get("min_level", 1)), int(stage.get("max_level", 400)), stage)
                for idx, stage in enumerate(self.stages)
            ],
            key=lambda x: (x[1], x[2], x[0]),
        )
        if level < ordered[0][1]:
            return ordered[0][0], ordered[0][3]
        if level > ordered[-1][2]:
            return ordered[-1][0], ordered[-1][3]

        # Nếu level rơi vào khoảng trống (gap) giữa 2 chặng (vd Lv 1032 giữa 1-1031 và 1033-1110),
        # chọn chặng gần nhất có max_level <= level để đảm bảo đủ cấp độ vào map!
        lower = [item for item in ordered if item[2] <= level]
        if lower:
            chosen = lower[-1]
            return chosen[0], chosen[3]
        return ordered[0][0], ordered[0][3]

    def _reset_route_tracking(self, stage: Dict[str, Any]):
        map_name = stage.get("map_name") or stage.get("map", "")
        self.route_map_name = map_name
        self.expected_map_id = self.map_resolver.expected_map_id(map_name)

        # Lấy tọa độ đích từ waypoints[-1] hoặc stage['x'], stage['y']
        self.current_target = self._get_stage_target(stage)
        self.map_move_sent = False
        self.map_wait_active = False
        self.map_command_sent_at = 0.0
        self.map_id_before_command = None
        self.map_unknown_fallback_at = 0.0
        self.map_soft_verify_at = 0.0
        self.arrived_at_spot = False
        self.respawn_armed = False
        self.last_dist = None
        self.last_move_issue = 0.0
        self.map_sensor_trusted = False
        self.map_sensor_suspect = False
        self.map_retry_count = 0

    def _send_map_command(self, stage: Dict[str, Any], reason: str, current_map_id: Optional[int], use_alternate: bool = False) -> bool:
        map_name = stage.get("map_name") or stage.get("map", "")
        command = self.map_resolver.resolve(map_name, alternate=use_alternate)
        if not command:
            self._log(f"Stage has no map command for '{map_name}'.", "ERROR")
            return False

        x, y = self._get_stage_target(stage)
        self.route_map_name = str(map_name).strip()
        self.expected_map_id = self.map_resolver.expected_map_id(self.route_map_name)
        self.current_target = (x, y)

        # 1. Nếu cấu hình tắt auto_warp: Không gửi lệnh chuyển map, chỉ đi thẳng ra bãi
        if stage.get("auto_warp") is False:
            self._log(f"Bỏ qua lệnh chuyển map '{map_name}' (auto_warp tắt); chỉ cần đi thẳng tới tọa độ ({x}, {y}).", "SUCCESS")
            self._move_to_target_after_map_verified()
            return True

        # 2. Nếu nhân vật đã ở đúng Map ID: Tuyệt đối không dịch chuyển lại, chỉ cần đi đến tọa độ cần đến
        if current_map_id is not None and self.expected_map_id is not None:
            try:
                cur_id = int(current_map_id)
                exp_id = int(self.expected_map_id)
                if cur_id >= 0 and cur_id == exp_id:
                    self._log(
                        f"Nhân vật đã ở tại map '{map_name}' (MapID {exp_id}); "
                        f"không cần dịch chuyển lại, chỉ cần đi đến tọa độ ({x}, {y}).",
                        "SUCCESS"
                    )
                    self._move_to_target_after_map_verified()
                    return True
            except Exception:
                pass

        exp_str = f" [MapID: {self.expected_map_id}]" if self.expected_map_id is not None else ""
        self._log(f"{reason}: {command} -> ({x}, {y}){exp_str}")

        # TRƯỚC KHI GỬI LỆNH CHUYỂN MAP: TẮT MUHELPER VÀ HÃM PHANH DI CHUYỂN!
        # Game MU / MEGAMU chặn tuyệt đối lệnh /move khi đang bật auto đánh hoặc đang di chuyển (In-Combat / Busy)!
        try:
            self.core.stop_helper()
            self.core.cancel_move()
            time.sleep(0.35)  # Chờ 350ms để animation ra chiêu dừng hẳn và thoát trạng thái combat
        except Exception:
            pass

        if not self.core.send_chat(command):
            self._log("Could not send map command.", "WARNING")
            return False

        now = time.time()
        self.map_command_sent_at = now
        self.map_wait_active = True
        self.map_id_before_command = current_map_id
        self.map_unknown_fallback_at = now + max(4.0, float(self.config.get("map_verify_unknown_timeout", 6.0)))
        self.map_soft_verify_at = now + max(2.2, float(self.config.get("map_verify_grace_seconds", 2.8)))
        self.map_move_sent = False
        self.next_map_retry_at = now + max(5.5, float(self.config.get("map_command_retry_delay", 6.5)))
        self.arrived_at_spot = False
        self.respawn_armed = False
        self.last_move_issue = 0.0
        self.last_dist = None

        if self.expected_map_id is not None:
            self._set_state("MAP VERIFY")
        else:
            self._set_state("MAP ID UNKNOWN")
        return True

    def _move_to_target_after_map_verified(self):
        if not self.current_target or self.map_move_sent:
            return
        x, y = self.current_target
        now = time.time()
        self.bypass_angle_offset = 0.0
        self.last_move_issue = now
        self.last_stride_time = now
        self.last_moved_time = now
        self.map_sensor_trusted = True
        self.map_sensor_suspect = False
        self.map_retry_count = 0
        # Đảm bảo tắt MuHelper trước khi chạy để không vừa chạy vừa đánh quái dọc đường
        try:
            if self.core.is_helper_active():
                self.core.stop_helper()
        except Exception:
            pass
        if hasattr(self.core, "start_auto_move"):
            self.core.start_auto_move(x, y, helper=False)
        else:
            self.core.move_to(x, y, bypass_angle=0.0)
        self.map_move_sent = True
        self.map_wait_active = False
        self._set_state(f"CHẠY RA BÃI ({x}, {y})")
        self._log(f"Đã xác thực bản đồ; chỉ cần đi đến tọa độ ({x}, {y}).", "SUCCESS")

    # ------------------------------------------------------------------
    # Tích hợp GATE REA + Auto-Confirm Gate cho các Map [Gate] (Alkmar, Ubaid, Debenter, Uruk, Nars, Nixies...)
    # ------------------------------------------------------------------

    def _ensure_auto_gate_confirm(self):
        """Bật sẵn Auto-Confirm Gate (trì hoãn 300ms, bỏ qua popup 'Do you want to teleport?') trên Engine."""
        if self._gate_auto_confirm_armed or not self.core:
            return
        if hasattr(self.core, "set_auto_gate_confirm"):
            try:
                res = self.core.set_auto_gate_confirm(True)
                if isinstance(res, dict) and res.get("ok"):
                    self._gate_auto_confirm_armed = True
            except Exception:
                pass

    def _disarm_auto_gate_confirm(self):
        """Tắt Auto-Confirm Gate khi đi map thường để cổng quay về (return portal) không tự kéo nhân vật ra khỏi map."""
        if not self._gate_auto_confirm_armed or not self.core:
            return
        if hasattr(self.core, "set_auto_gate_confirm"):
            try:
                self.core.set_auto_gate_confirm(False)
            except Exception:
                pass
        self._gate_auto_confirm_armed = False

    def _ensure_gate_catalog(self):
        if GateCatalog is None:
            return None
        if self.gate_catalog is None:
            self.gate_catalog = GateCatalog()
            self.gate_catalog.load_cache()
        if not self.gate_catalog.is_loaded and self.core and hasattr(self.core, "dump_world_gates"):
            try:
                dump = self.core.dump_world_gates()
                if dump and dump.get("ok"):
                    self.gate_catalog.load_from_dump(dump)
                    try:
                        self.gate_catalog.save_cache()
                    except Exception:
                        pass
            except Exception:
                pass
        return self.gate_catalog if self.gate_catalog.is_loaded else None

    def _resolve_stage_gate_info(self, map_name: str) -> Optional[Dict[str, Any]]:
        """
        Kiểm tra map của chặng có phải là Map [Gate] (Alkmar/Alka, Ubaid/Ubail, Debenter/Deventer,
        Uruk, Nars, Nixies...) hay không. Trả về descriptor đầy đủ (portal, target_gate, dest_map_id, move_cmd).
        """
        if not map_name or GateCatalog is None:
            return None
        cat = self._ensure_gate_catalog()
        if cat is None:
            return None
        res = cat.resolve_target(map_name)
        if not res.get("ok"):
            return None
        pgid = int(res.get("portal_gate_id", -1))
        if pgid <= 0:
            return None
        portal = cat.get_gate(pgid)
        if portal is None:
            return None
        mv = res.get("move")
        canonical = str(res.get("canonical") or normalize_map_name(map_name))
        cmd_word = (mv.command if (mv and mv.command) else KNOWN_MOVE_COMMANDS.get(canonical, canonical)).strip()
        return {
            "canonical": canonical,
            "name": res.get("name") or map_name,
            "dest_map_id": int(res.get("map_id", -1)),
            "dest_gate_id": int(res.get("gate_id", -1)),
            "portal": portal,
            "move_cmd": f"/move {cmd_word}" if cmd_word else "",
        }

    def _handle_gate_map_routing(
        self,
        stage: Dict[str, Any],
        gate_info: Dict[str, Any],
        current_map_id: Optional[int],
        current_coords: Optional[Tuple[int, int]] = None,
    ) -> bool:
        """
        Điều hướng trọn gói qua cổng GATE cho Auto Train:
        - Nếu đã ở bên trong map đích (qua khỏi cổng & ngoài Safe Zone Acheron) -> chạy thẳng tới tọa độ bãi (tx, ty).
        - Nếu đang đứng trên ô cổng Portal -> chờ 0.9s cho Auto-Confirm tự bấm YES, dự phòng bắn thẳng C1:1C (enter_gate).
        - Nếu đang ở cùng map chứa cổng (vd Acheron Town Map 91) -> thử /move <cmd> hoặc tự chạy tới tâm cổng để xuyên cổng.
        - Nếu đang ở map khác (vd Lorencia/Noria/Alkmar khi muốn sang Ubaid) -> gửi /move <cmd> để đáp thẳng lên cổng -> Auto-Confirm xuyên cổng!
        Trả về True nếu đang bận xử lý chuyển map/qua cổng (chặn vòng lặp chạy tọa độ bãi sớm).
        """
        now = time.time()
        self._ensure_auto_gate_confirm()

        cur_map = int(current_map_id) if current_map_id is not None else -1
        if current_coords is not None:
            px, py = int(current_coords[0]), int(current_coords[1])
        else:
            px, py = int(self.last_px or 0), int(self.last_py or 0)

        portal = gate_info["portal"]
        dest_map = int(gate_info["dest_map_id"])
        canonical = gate_info["canonical"]
        g_name = gate_info["name"]
        mv_cmd = gate_info["move_cmd"]

        if cur_map < 0:
            self._set_state(f"GATE LOAD {g_name}")
            return True

        # 1. ĐÃ QUA CỔNG VÀ ĐANG Ở BÊN TRONG KHU VỰC ĐÍCH!
        if is_inside_gate_destination(canonical, dest_map, portal, cur_map, px, py):
            self.map_sensor_trusted = True
            self.map_sensor_suspect = False
            if self.map_wait_active or not self.map_move_sent:
                self._move_to_target_after_map_verified()
                return True
            return False

        # Chưa ở trong khu vực đích -> Đảm bảo không đánh quái/không giữ arrived_at_spot giả
        self.arrived_at_spot = False
        self.map_move_sent = False
        try:
            if self.core.is_helper_active():
                self.core.stop_helper()
        except Exception:
            pass

        # 2. ĐANG ĐỨNG TRÊN Ô PORTAL CỔNG (vd vừa /move hoặc vừa đi tới cổng) -> Đợi Auto-Confirm 300ms hoặc bắn thẳng C1:1C!
        if cur_map == portal.map_id and portal.contains(px, py, pad=2):
            self._set_state(f"QUA CỔNG #{portal.index} -> {g_name}")
            # Nếu vừa mới gửi /move trong < 0.8s, nhường Auto-Confirm 300ms chạy trước
            if (now - self.map_command_sent_at) >= 0.85 and (now - self.last_gate_c11c_time) >= 1.5:
                self.last_gate_c11c_time = now
                self._log(
                    f"🚪 Đang đứng trên cổng Portal #{portal.index} ({px},{py}) -> Bắn REA C1:1C xuyên cổng vào {g_name}!",
                    "INFO",
                )
                try:
                    if hasattr(self.core, "enter_gate"):
                        self.core.enter_gate(portal.index, px, py)
                except Exception as e:
                    self._log(f"Lỗi gọi enter_gate({portal.index}): {e}", "WARNING")
            self.map_wait_active = True
            return True

        # 3. ĐANG Ở CÙNG MAP CHỨA CỔNG & TRONG VÙNG ĐI BỘ ĐƯỢC TỚI CỔNG (vd đang ở Acheron Safe Zone Map 91)
        can_walk_to_portal = (
            cur_map == portal.map_id
            and (
                (cur_map == 91 and is_in_acheron_safe_zone(cur_map, px, py))
                or (cur_map != 91 and math.hypot(portal.center[0] - px, portal.center[1] - py) <= 45.0)
            )
        )

        # Nếu chưa từng gửi /move (hoặc đang ở map khác không thể đi bộ tới cổng) -> Gửi /move <cmd> trước cho siêu nhanh!
        if (not can_walk_to_portal) or (self.map_command_sent_at <= 0.0 and mv_cmd):
            if mv_cmd and (self.map_command_sent_at <= 0.0 or now >= self.next_map_retry_at):
                self._log(f"🚪 Chuyển tới cổng {g_name}: gửi '{mv_cmd}' (Auto-Confirm Gate: ON)...", "INFO")
                try:
                    self.core.stop_helper()
                    self.core.cancel_move()
                    time.sleep(0.25)
                except Exception:
                    pass
                self.core.send_chat(mv_cmd)
                self.map_command_sent_at = now
                self.map_wait_active = True
                self.next_map_retry_at = now + 5.5
                self.map_retry_count += 1
                self._set_state(f"WARP CỔNG {g_name}")
                return True

        # Nếu đang ở Acheron Safe Zone (hoặc cạnh cổng) mà sau 1.8s từ lúc /move vẫn chưa vào cổng -> Tự đi bộ thẳng tới tâm cổng!
        if can_walk_to_portal and (now - self.map_command_sent_at) >= 1.8:
            pcx, pcy = portal.center
            if (now - self.last_gate_walk_time) >= 1.4:
                self.last_gate_walk_time = now
                self._log(
                    f"🚶 Tự động di chuyển tới tâm cổng Portal #{portal.index} ({pcx},{pcy}) để Auto-Confirm qua {g_name}...",
                    "INFO",
                )
                try:
                    if hasattr(self.core, "start_auto_move"):
                        self.core.start_auto_move(pcx, pcy, helper=False)
                    else:
                        self.core.move_to(pcx, pcy, bypass_angle=0.0)
                except Exception:
                    pass
            self._set_state(f"ĐẾN CỔNG {g_name} ({pcx},{pcy})")
            self.map_wait_active = True
            return True

        self._set_state(f"CHỜ CỔNG {g_name}")
        return True

    def _route_map_gate(
        self,
        stage: Dict[str, Any],
        current_map_id: Optional[int],
        current_coords: Optional[Tuple[int, int]] = None,
    ) -> bool:
        """
        Cổng kiểm soát chuyển bản đồ chuẩn v1.3.6 từ MEGAMU Dashboard gốc + tích hợp GATE REA:
        - Tự động nhận diện các Map [Gate] (Alkmar, Ubaid, Debenter, Uruk, Nars, Nixies):
          đến cổng -> Auto-Confirm (0ms/300ms) / C1:1C -> vào đúng map đích rồi chạy thẳng tới tọa độ bãi!
        - Khớp MapID lập tức chuyển trusted và cho phép chạy ra bãi.
        - Chống kẹt: Tuyệt đối không ép nhân vật chạy tọa độ của map đích khi vẫn đang ở map cũ / Safe Zone.
        """
        now = time.time()
        map_name = stage.get("map_name") or stage.get("map", "")
        expected = self.map_resolver.expected_map_id(map_name)
        if expected is not None:
            self.expected_map_id = expected

        # 0. Nếu tắt auto_warp: Không kiểm soát cổng chuyển map, đi thẳng ra bãi
        if stage.get("auto_warp") is False:
            if not self.map_move_sent:
                self._move_to_target_after_map_verified()
            return False

        # 0.5. Tích hợp trọn gói cho các Map [Gate] (Alkmar/Ubaid/Debenter/Uruk/Nars/Nixies)
        gate_info = self._resolve_stage_gate_info(map_name)
        if gate_info is not None:
            return self._handle_gate_map_routing(stage, gate_info, current_map_id, current_coords=current_coords)
        self._disarm_auto_gate_confirm()

        if self.expected_map_id is None:
            return False

        try:
            cur = int(current_map_id) if current_map_id is not None else -1
            exp = int(self.expected_map_id)
        except Exception:
            return False

        # 1. Đang tải map (cur < 0)
        if cur < 0:
            if self.map_wait_active and self.map_command_sent_at > 0:
                self._set_state("MAP VERIFY")
                if self.map_soft_verify_at > 0 and now >= self.map_soft_verify_at:
                    self.map_sensor_suspect = True
                    self.map_wait_active = False
                    self._log("MapID telemetry invalid after /move; using safe XY fallback for this route.", "WARNING")
                    self._move_to_target_after_map_verified()
                return True
            return False

        # 2. Đã đúng MapID mong muốn (cur == exp)
        if cur == exp:
            self.map_sensor_trusted = True
            self.map_sensor_suspect = False
            if self.map_wait_active or not self.map_move_sent:
                self._move_to_target_after_map_verified()
                return True
            return False

        # 3. Sensor đã từng trusted nhưng hiện tại bị lệch map
        if self.map_sensor_trusted and not self.map_wait_active:
            self._set_state(f"MAP WAIT {cur}→{exp}")
            self._send_map_command(stage, reason=f"Wrong map {cur}; expected {exp}", current_map_id=cur)
            return True

        # 4. Chưa gửi lệnh chuyển map lần nào
        if not self.map_wait_active and self.map_command_sent_at <= 0.0:
            self._set_state(f"MAP CHECK {cur}→{exp}")
            self._send_map_command(stage, reason=f"Map check {cur}; expected {exp}", current_map_id=cur)
            return True

        # 5. Đang trong thời gian chờ map sau khi đã gửi lệnh chuyển map
        if self.map_wait_active:
            if cur == exp:
                self.map_sensor_trusted = True
                self.map_sensor_suspect = False
                self._move_to_target_after_map_verified()
                return True

            # Thử lại lệnh chuyển map định kỳ nếu MapID vẫn chưa đổi
            if now >= self.next_map_retry_at:
                self.map_retry_count += 1
                self.next_map_retry_at = now + max(5.5, float(self.config.get("map_command_retry_delay", 6.5)))
                self._log(
                    f"MapID vẫn là {cur} (chưa chuyển sang {exp}) [Lần thử {self.map_retry_count}]. Đang thử lại lệnh chuyển map... "
                    "(Lưu ý: Nếu server game từ chối lệnh, hãy kiểm tra điều kiện Level tối thiểu và Zen của nhân vật)",
                    "WARNING"
                )

                # NẾU THỬ LẠI TỪ LẦN 2 TRỞ ĐI: CÓ THỂ NHÂN VẬT VỪA HỒI SINH BỊ KẸT TỌA ĐỘ / ĐÓNG BĂNG TRẠNG THÁI (RESPAWN FREEZE / NON-WARP TILE)
                # Bước nhẹ 2-3 bước để gửi gói tin Move giải phóng trạng thái kẹt (TUYỆT ĐỐI KHÔNG BẤM PHÍM ESC TRÁNH BẬT BẢNG CÀI ĐẶT GAME)
                if self.map_retry_count >= 2:
                    try:
                        pinfo = self.core.get_player_info(max_age=0.2)
                        if pinfo:
                            c_px = int(pinfo.get("tileX", 0))
                            c_py = int(pinfo.get("tileY", 0))
                            if c_px > 0 and c_py > 0:
                                jiggle_offsets = [(2, 2), (-2, 2), (2, -2), (-2, -2), (3, 0), (0, 3), (-3, 0), (0, -3)]
                                jox, joy = jiggle_offsets[(self.map_retry_count - 1) % len(jiggle_offsets)]
                                jx, jy = c_px + jox, c_py + joy
                                self._log(f"⚡ Nghi ngờ kẹt điểm hồi sinh/SafeZone tại ({c_px}, {c_py}); tự động bước sang ({jx}, {jy}) để mở khóa trạng thái trước khi warp...", "INFO")
                                if hasattr(self.core, "start_auto_move"):
                                    self.core.start_auto_move(jx, jy, helper=False)
                                else:
                                    self.core.move_to(jx, jy, bypass_angle=0.0)
                                time.sleep(0.55)
                                self.core.cancel_move()
                                time.sleep(0.15)
                    except Exception as e:
                        pass

                self._send_map_command(stage, reason=f"Thử lại chuyển map {cur}→{exp}", current_map_id=cur, use_alternate=True)
                return True

            # Quá thời gian kiểm chứng mềm CHỈ ÁP DỤNG KHI cur < 0 (sensor thực sự mất tín hiệu)
            if cur < 0 and self.map_soft_verify_at > 0 and now >= self.map_soft_verify_at:
                self.map_sensor_suspect = True
                self.map_wait_active = False
                self._log(
                    "MapID telemetry không xác định sau /move; áp dụng fallback XY an toàn cho chặng này.",
                    "WARNING"
                )
                self._move_to_target_after_map_verified()
                return True

            self._set_state(f"MAP CHECK {cur}→{exp}")
            return True

        return False

    def _go_to_stage(
        self,
        stage: Dict[str, Any],
        reason: str,
        current_map_id: Optional[int],
        force_command: bool = False,
        current_coords: Optional[Tuple[int, int]] = None
    ) -> bool:
        prev_map_name = self.route_map_name
        prev_expected = self.expected_map_id

        self._reset_route_tracking(stage)
        expected = self.expected_map_id
        map_name = stage.get("map_name") or stage.get("map", "")
        tx, ty = self.current_target if self.current_target else (0, 0)

        # 0. Nếu là Map [Gate] (Alkmar, Ubaid, Debenter, Uruk, Nars, Nixies...) và chưa tắt auto_warp:
        # Dùng hẳn bộ điều hướng Gate REA + Auto-Confirm (tránh nhầm Map 91 Acheron Town là đã ở Ubaid/Alkmar!)
        if stage.get("auto_warp") is not False:
            gate_info = self._resolve_stage_gate_info(map_name)
            if gate_info is not None:
                self.expected_map_id = gate_info["dest_map_id"]
                return self._handle_gate_map_routing(stage, gate_info, current_map_id, current_coords=current_coords)
        self._disarm_auto_gate_confirm()

        # Kiểm tra xem nhân vật đã ở tại map hay chưa
        already_at_map = False
        skip_reason = ""

        # A. Kiểm tra theo MapID từ Telemetry
        if current_map_id is not None and expected is not None:
            try:
                cur_id = int(current_map_id)
                exp_id = int(expected)
                if cur_id >= 0 and exp_id >= 0:
                    if cur_id == exp_id:
                        already_at_map = True
                        skip_reason = f"Đang ở đúng MapID {exp_id} ({map_name})"
                    else:
                        # Khác MapID: Nhân vật đang ở map khác (VD: ELF ở Noria MapID 3, hoặc ở Elbeland MapID 51 muốn về Lorencia MapID 0)
                        # Trong MEGAMU level đầu vẫn chuyển map bình thường -> Bắt buộc gửi lệnh chuyển map, không được coi là đã ở tại map!
                        already_at_map = False
            except Exception:
                pass

        # B. Kiểm tra nếu cùng tên bản đồ với chặng trước đó (chỉ áp dụng khi telemetry chưa xác định được MapID)
        if not already_at_map and (current_map_id is None or int(current_map_id) < 0):
            if prev_map_name and map_name:
                norm_prev = self.map_resolver._norm(prev_map_name)
                norm_new = self.map_resolver._norm(map_name)
                if norm_prev and norm_new and norm_prev == norm_new:
                    already_at_map = True
                    skip_reason = f"Cùng bản đồ '{map_name}' với chặng trước"

        # C. Cấu hình auto_warp = false
        if stage.get("auto_warp") is False:
            already_at_map = True
            skip_reason = "auto_warp đã tắt trong cấu hình"

        # Khi nhân vật thực sự ở tại map rồi thì không cần dịch chuyển lại, chỉ cần đi đến tọa độ cần đến
        if already_at_map and not force_command:
            self._log(
                f"{reason}: {skip_reason} -> Không cần dịch chuyển lại, chỉ cần đi đến tọa độ ({tx}, {ty}).",
                "SUCCESS"
            )
            self._move_to_target_after_map_verified()
            return True

        return self._send_map_command(stage, reason, current_map_id)

    def _ensure_helper(self, target_x: Optional[int] = None, target_y: Optional[int] = None, force_restart: bool = False) -> bool:
        """Đảm bảo bật Auto Đánh (MuHelper) khi đã tới bãi."""
        if not force_restart and self.core.is_helper_active(force_refresh=True):
            return True

        tx = int(target_x) if target_x is not None else (self.current_target[0] if self.current_target else 0)
        ty = int(target_y) if target_y is not None else (self.current_target[1] if self.current_target else 0)

        self._log(f"Đã tới bãi đích ({tx}, {ty}). Đang kích hoạt bật Auto Đánh (MuHelper)...", "SUCCESS")
        ok = self.core.start_helper(target_x=tx, target_y=ty, force_restart=force_restart)
        if ok or self.core.is_helper_active(force_refresh=True):
            self._log("🎉 Auto Đánh (MuHelper) đã BẬT thành công tại đúng tọa độ bãi.", "SUCCESS")
            return True

        self._log("Chưa phát hiện phản hồi bật MuHelper từ game; sẽ tự động thử lại ở chu kỳ tiếp theo...", "WARNING")
        return False

    def _get_stat_ratio_for_player(self, class_id: int) -> Tuple[str, Dict[str, float]]:
        """Lấy tỷ lệ cộng Point chuẩn theo Class hoặc theo cấu hình Tùy Chỉnh của người dùng."""
        stat_mode = self.config.get("stat_mode", "auto_class")
        custom_ratio = self.config.get("stat_ratio")

        # 1. Nếu người dùng chọn Tùy Chỉnh (Custom)
        if stat_mode == "custom" and custom_ratio and isinstance(custom_ratio, dict):
            c_code = self.config.get("custom_class") or CLASS_ID_TO_CODE.get(class_id, "CUSTOM")
            return c_code, custom_ratio

        # 2. Nếu chọn Theo Class (Tự Động)
        class_code = CLASS_ID_TO_CODE.get(class_id, "DK")
        profiles = None
        try:
            from pathlib import Path
            f_path = Path("config/class_stat_profiles.json")
            if not f_path.exists():
                f_path = Path(__file__).resolve().parent / "config" / "class_stat_profiles.json"
            if f_path.exists():
                profiles = json.loads(f_path.read_text(encoding="utf-8"))
        except Exception:
            profiles = None

        if not profiles:
            profiles = self.config.get("class_profiles")

        if profiles and class_code in profiles and "stat_ratio" in profiles[class_code]:
            return class_code, profiles[class_code]["stat_ratio"]

        # 3. Bảng mặc định chuẩn nếu không đọc được file
        defaults = {
            "DW": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "DK": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
            "FE": {"str": 0.15, "agi": 0.75, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
            "MG": {"str": 0.45, "agi": 0.35, "vit": 0.0, "ene": 0.2, "cmd": 0.0},
            "DL": {"str": 0.3, "agi": 0.3, "vit": 0.0, "ene": 0.1, "cmd": 0.3},
            "SU": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "RF": {"str": 0.5, "agi": 0.2, "vit": 0.3, "ene": 0.0, "cmd": 0.0},
            "GL": {"str": 0.55, "agi": 0.35, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
            "RW": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "SL": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
            "GC": {"str": 0.1, "agi": 0.5, "vit": 0.1, "ene": 0.3, "cmd": 0.0},
            "KM": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "LM": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "IK": {"str": 0.4, "agi": 0.5, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
            "AL": {"str": 0.1, "agi": 0.3, "vit": 0.1, "ene": 0.5, "cmd": 0.0},
            "CR": {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0},
        }
        return class_code, defaults.get(class_code, {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0})

    def _run(self):
        """Vòng lặp chính điều hướng và cắm bãi (Smart AutoTrain Main Loop)."""
        time.sleep(((self.slot_idx - 1) % 50) * 0.035)
        self._log(f"Smart AutoTrain worker đã bắt đầu (Chu kỳ poll: {self.poll_interval:.3f}s).", "SUCCESS")
        self._ensure_auto_gate_confirm()

        while self.running and not self.stop_event.is_set():
            now = time.time()
            try:
                # 0. Kiểm tra xem tiến trình game có còn tồn tại không
                if psutil and not psutil.pid_exists(self.pid):
                    self._log(f"Tiến trình MEGAMU.exe (PID {self.pid}) đã biến mất hoặc bị văng/crash. Luồng worker dừng lại.", "ERROR")
                    break

                # 1. Lấy thông tin nhân vật từ Fast Telemetry
                cache_age = 0.12 if not self.arrived_at_spot else 0.8
                info = self.core.get_player_info(max_age=cache_age)
                if info is None:
                    time.sleep(0.18)
                    continue

                level = int(info.get("level", 0))
                current_map_id = info.get("mapId", -1)
                px = int(info.get("tileX", 0))
                py = int(info.get("tileY", 0))

                # Stream tọa độ tức thì lên UI khi nhân vật di chuyển từng ô
                # Dùng biến riêng _ui_last_px/_ui_last_py để KHÔNG ghi đè self.last_px/last_py của bộ phát hiện vật cản!
                if (px, py) != (self._ui_last_px, self._ui_last_py):
                    self._ui_last_px = px
                    self._ui_last_py = py
                    if self.coords_callback and (px > 0 or py > 0):
                        try:
                            self.coords_callback(px, py)
                        except Exception:
                            pass
                is_moving = bool(info.get("isMoving", False))
                info_resets = int(info.get("resets", 0)) if info.get("resets") is not None else 0
                if info_resets > 0:
                    self.current_resets = info_resets
                elif self.current_resets <= 0:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        r_title = ProcessMemoryReader.read_character_resets(self.pid)
                        if r_title is not None and r_title > 0:
                            self.current_resets = r_title
                    except Exception:
                        pass

                # 1.1. Cô lập an toàn khi tạm dừng cho sự kiện hoặc đang trong map sự kiện Double Goer
                if self.is_paused_for_event:
                    time.sleep(self.poll_interval)
                    continue

                # Lưu ý: Trên MEGAMU, Map 65 là Ev. Square [M][G], Map 66 là Ice Temple [G], Map 67 là Vila, Map 87 là Devil Square!
                # Chỉ Map 82..90 (trừ Map 87 Devil Square) và cờ inDoubleGoer từ DoubleGoer.IsEventMap mới là Double Goer / Mirror.
                if (82 <= current_map_id <= 90 and current_map_id != 87) or bool(info.get("inDoubleGoer", False)):
                    time.sleep(self.poll_interval)
                    continue

                # 1.2. Kiểm tra trạng thái tử vong / Bị quái đánh chết hoặc bị người chơi PK
                pk_rep_cfg = self._load_pk_report_config()
                pk_rep_enabled = bool(pk_rep_cfg.get("enabled", False))
                if self.evade_on_kill or pk_rep_enabled:
                    try:
                        from meg_navigator import ProcessMemoryReader
                        death_st = ProcessMemoryReader.read_combat_death_status(self.pid)
                        cur_death_count = death_st.get("death_count", 0)
                        cur_killer = str(death_st.get("killer_name") or "").strip()
                        is_dead = bool(death_st.get("is_dead", False))

                        # Fallback qua Frida RPC nếu RPM chưa đọc kịp KillerName hoặc isDead
                        if self.core and getattr(self.core, "is_ready", False) and hasattr(self.core, "get_pk_report_status"):
                            if (not cur_killer) or (cur_death_count == 0 and not is_dead):
                                pk_rpc = self.core.get_pk_report_status() or {}
                                if pk_rpc.get("ok"):
                                    rpc_dc = int(pk_rpc.get("deathCount", 0) or 0)
                                    if rpc_dc > cur_death_count:
                                        cur_death_count = rpc_dc
                                    if pk_rpc.get("isDead"):
                                        is_dead = True
                                    rpc_k = str(pk_rpc.get("killerName") or "").strip()
                                    if rpc_k and not cur_killer:
                                        cur_killer = rpc_k

                        # Khởi tạo mốc death count ban đầu khi worker vừa bật
                        if self.last_death_count is None:
                            self.last_death_count = cur_death_count

                        # Khi KillerName đã được server xóa sạch (sau khi Report xong) -> reset chữ ký để lần PK sau vẫn báo được
                        if not cur_killer:
                            self._last_reported_pk_sig = None

                        # Phát hiện:
                        # 1) Cạnh lên tử vong (DeathCount tăng hoặc is_dead chuyển False -> True; không lặp vô hạn khi đang nằm chết)
                        # 2) Hoặc KillerName mới vừa vào RAM (trị triệt để race condition KillerName tới trễ 100-500ms sau DeathCount,
                        #    và cả trường hợp vừa bị PK ngay trước khi bật Auto!)
                        death_edge = (cur_death_count > self.last_death_count) or (is_dead and not self._last_dead_state)
                        cur_pk_sig = (cur_death_count, cur_killer.lower()) if cur_killer else None
                        new_pk_killer_arrived = (
                            pk_rep_enabled
                            and bool(cur_killer)
                            and (cur_pk_sig != self._last_reported_pk_sig)
                        )

                        # Nếu vừa phát hiện tử vong nhưng KillerName chưa kịp về RAM -> chờ 0.35s đọc lại 1 nhịp qua Frida RPC
                        if death_edge and pk_rep_enabled and not cur_killer and self.core and getattr(self.core, "is_ready", False) and hasattr(self.core, "get_pk_report_status"):
                            time.sleep(0.35)
                            pk_retry = self.core.get_pk_report_status() or {}
                            if pk_retry.get("ok"):
                                rk2 = str(pk_retry.get("killerName") or "").strip()
                                if rk2:
                                    cur_killer = rk2
                                    cur_pk_sig = (cur_death_count, cur_killer.lower())
                                    new_pk_killer_arrived = (cur_pk_sig != self._last_reported_pk_sig)

                        death_event_detected = death_edge or new_pk_killer_arrived
                        self._last_dead_state = is_dead

                        if death_event_detected and not self.is_evading_pk and (now >= self.evade_until):
                            self.last_death_count = cur_death_count
                            should_report_pk = pk_rep_enabled and (
                                new_pk_killer_arrived
                                or (death_edge and (bool(cur_killer) or not bool(pk_rep_cfg.get("only_when_killer_known", True))))
                            )
                            if (self.evade_on_kill and death_edge) or should_report_pk:
                                self.is_evading_pk = True
                                self.evade_killer_name = cur_killer or "Quái vật / Tử vong"
                                self.pending_pk_report = should_report_pk
                                self.pending_pk_report_killer = cur_killer
                                if should_report_pk and cur_pk_sig is not None:
                                    self._last_reported_pk_sig = cur_pk_sig

                                # Tắt MuHelper & ngừng di chuyển ngay lập tức
                                if self.core:
                                    try:
                                        self.core.stop_helper()
                                        self.core.cancel_move()
                                        if hasattr(self.core, "stop_auto_move"):
                                            self.core.stop_auto_move()
                                    except Exception:
                                        pass

                                # Thời gian chờ ra bãi setup RIÊNG cho từng nhân vật / profile:
                                cd_sec = max(3.0, float(self.respawn_delay)) if self.evade_on_kill else 0.0
                                self.evade_until = now + cd_sec
                                self.respawn_until = now + cd_sec
                                self.last_evade_map_retry = now

                                char_n = getattr(self, "char_name", "") or self.config.get("char_name") or f"Slot {self.slot_idx}"
                                cd_sec_int = int(cd_sec)
                                cd_str = f"{cd_sec_int}s" if cd_sec_int < 60 else f"{cd_sec_int // 60}p{cd_sec_int % 60}s"
                                resume_time_str = time.strftime('%H:%M:%S', time.localtime(self.evade_until))

                                self._log(
                                    f"🚨 [TỬ VONG / PK] Nhân vật '{char_n}' tử vong ({self.evade_killer_name})! (Tổng số lần chết: {cur_death_count})",
                                    "ERROR"
                                )
                                if should_report_pk:
                                    self._log(
                                        f"🛡️ [AUTO REPORT PK] Kích hoạt về thành tìm Lính Canh Report"
                                        + (f" kẻ PK '{cur_killer}'" if cur_killer else "")
                                        + (f", sau đó chờ hết {cd_str} rồi tự ra bãi..." if cd_sec > 0 else "..."),
                                        "WARNING"
                                    )
                                elif self.evade_on_kill:
                                    self._log(
                                        f"🛡️ [TỰ ĐỘNG VỀ LORENCIA] Rút lui về {self.evade_safe_map} an toàn và chờ hết thời gian setup {cd_str} (đến {resume_time_str}) trước khi tự động ra bãi...",
                                        "WARNING"
                                    )
                                    # Chờ 0.35s cho game hoàn tất animation tử vong rồi gửi lệnh rút về thành an toàn
                                    time.sleep(0.35)
                                    if self.core:
                                        self.core.send_chat(f"/m {self.evade_safe_map}")
                                self.arrived_at_spot = False
                                self.current_stage_key = None
                                self.map_move_sent = False
                                self.map_wait_active = False

                        elif cur_death_count > self.last_death_count:
                            self.last_death_count = cur_death_count
                    except Exception as e_pk:
                        pass

                # 1.3. Quản lý trạng thái Auto Report PK & Chờ Hết Thời Gian Setup tại thành an toàn
                if self.is_evading_pk:
                    if self.pending_pk_report and self.core and getattr(self.core, "is_ready", False):
                        killer_to_report = self.pending_pk_report_killer
                        self.pending_pk_report = False
                        self.pending_pk_report_killer = ""
                        try:
                            from meg_pk_reporter import execute_pk_report
                            execute_pk_report(
                                self.core,
                                cfg=pk_rep_cfg,
                                killer_name=killer_to_report,
                                force=False,
                                stop_event=self.stop_event,
                                log_cb=self._log,
                                status_cb=self._set_state,
                            )
                        except Exception as e_rep:
                            self._log(f"⚠️ [AUTO REPORT PK] Lỗi thực thi: {e_rep}", "WARN")
                        now = time.time()
                        self.last_evade_map_retry = now
                        if self.stop_event.is_set() or not self.running:
                            break

                    if now < self.evade_until:
                        rem_sec = int(max(0.0, self.evade_until - now))
                        rem_m = rem_sec // 60
                        rem_s = rem_sec % 60
                        self._set_state(f"CHỜ RA BÃI ({rem_m:02d}:{rem_s:02d})")

                        # Đảm bảo MuHelper luôn TẮT khi đang chờ setup
                        if self.core and (int(now) % 3 == 0):
                            try:
                                self.core.stop_helper()
                                self.core.cancel_move()
                            except Exception:
                                pass

                        # Nếu nhân vật chưa ở thành an toàn (Lorencia=0 / Devias=2 / Noria=3), gửi lại lệnh về thành mỗi 10s
                        safe_map_id = self.map_resolver.expected_map_id(self.evade_safe_map)
                        in_safe_town = (current_map_id in (0, 2, 3)) or (safe_map_id is not None and current_map_id == safe_map_id)
                        if not in_safe_town:
                            if now - self.last_evade_map_retry >= 10.0:
                                self.last_evade_map_retry = now
                                self._log(f"Đang ở map {current_map_id}, tiếp tục gửi /m {self.evade_safe_map}...", "INFO")
                                if self.core:
                                    self.core.send_chat(f"/m {self.evade_safe_map}")

                        time.sleep(max(0.6, self.poll_interval))
                        continue
                    else:
                        # ĐÃ HẾT THỜI GIAN SETUP CHO NHÂN VẬT!
                        self.is_evading_pk = False
                        self.evade_killer_name = ""
                        self.evade_until = 0.0
                        self.respawn_until = 0.0

                        self._log(
                            f"✅ [HẾT THỜI GIAN SETUP ({int(self.respawn_delay)}s)] Đã qua thời gian chờ an toàn. Tự động xuất phát quay lại bãi train ngay!",
                            "SUCCESS"
                        )
                        try:
                            from meg_navigator import ProcessMemoryReader
                            dst = ProcessMemoryReader.read_combat_death_status(self.pid)
                            self.last_death_count = dst.get("death_count", self.last_death_count)
                        except Exception:
                            pass

                        # RESET TOÀN BỘ CÁC CỜ LỘ TRÌNH ĐỂ KÍCH HOẠT QUAY LẠI BÃI NGAY LẬP TỨC
                        self.current_stage_key = None
                        self.arrived_at_spot = False
                        self.map_move_sent = False
                        self.map_wait_active = False
                        self.map_retry_count = 0
                        self.map_sensor_trusted = False
                        self.map_sensor_suspect = False
                        self.map_command_sent_at = 0.0
                        self.next_map_retry_at = 0.0
                        self.last_move_issue = 0.0
                        self.last_dist = None
                        self._set_state("XUẤT PHÁT RA BÃI")

                # 2. Xử lý trạng thái nhân vật chưa tải xong
                if level <= 0:
                    if not self.invalid_level_logged:
                        self._log("Nhân vật đang tải cảnh hoặc chuyển đổi trạng thái...", "WARNING")
                        self.invalid_level_logged = True
                    time.sleep(max(0.45, self.poll_interval))
                    continue
                self.invalid_level_logged = False

                # 2.0. Tự động cộng point nếu có point chưa cộng (Hoạt động ở MỌI map: map ngoài, Devil Square, Blood Castle,...)
                if self.config.get("auto_add_point", False):
                    pts = int(info.get("points", 0))
                    min_pts = int(self.config.get("min_add_points", 1))
                    if pts >= min_pts and (now - self.last_add_point_time) >= 5.0:
                        self.last_add_point_time = now
                        class_id = int(info.get("classId", -1))
                        class_code, ratio = self._get_stat_ratio_for_player(class_id)
                        class_code, raw_ratio = self._get_stat_ratio_for_player(class_id)
                        ratio = {
                            k: max(0.0, float((raw_ratio or {}).get(k, 0.0) or 0.0))
                            for k in ("str", "agi", "vit", "ene", "cmd")
                        }
                        ratio_sum = sum(ratio.values())
                        if ratio_sum <= 0.0:
                            ratio = {"str": 0.4, "agi": 0.4, "vit": 0.1, "ene": 0.1, "cmd": 0.0}
                            ratio_sum = 1.0
                        ratio = {k: v / ratio_sum for k, v in ratio.items()}

                        raw_str = pts * float(ratio.get("str", 0.0))
                        raw_agi = pts * float(ratio.get("agi", 0.0))
                        raw_vit = pts * float(ratio.get("vit", 0.0))
                        raw_ene = pts * float(ratio.get("ene", 0.0))
                        raw_cmd = pts * float(ratio.get("cmd", 0.0))
                        raw_str = pts * ratio["str"]
                        raw_agi = pts * ratio["agi"]
                        raw_vit = pts * ratio["vit"]
                        raw_ene = pts * ratio["ene"]
                        raw_cmd = pts * ratio["cmd"]

                        p_str = int(raw_str)
                        p_agi = int(raw_agi)
                        p_vit = int(raw_vit)
                        p_ene = int(raw_ene)
                        p_cmd = int(raw_cmd)

                        # Bù điểm dư do làm tròn số nguyên vào chỉ số có tỷ lệ cao nhất
                        rem = pts - (p_str + p_agi + p_vit + p_ene + p_cmd)
                        if rem > 0:
                            top_stat = max(ratio.items(), key=lambda x: x[1])[0]
                            if top_stat == "str": p_str += rem
                            elif top_stat == "agi": p_agi += rem
                            elif top_stat == "vit": p_vit += rem
                            elif top_stat == "ene": p_ene += rem
                            elif top_stat == "cmd": p_cmd += rem

                        if hasattr(self.core, "add_stats"):
                            stat_parts = []
                            if p_str > 0: stat_parts.append(f"Str +{p_str}")
                            if p_agi > 0: stat_parts.append(f"Agi +{p_agi}")
                            if p_vit > 0: stat_parts.append(f"Vit +{p_vit}")
                            if p_ene > 0: stat_parts.append(f"Ene +{p_ene}")
                            if p_cmd > 0: stat_parts.append(f"Cmd +{p_cmd}")
                            stat_desc = ", ".join(stat_parts) if stat_parts else "0"
                            self._log(f"⭐ Auto Cộng Point [{class_code}]: +{pts} pts ({stat_desc})", "SUCCESS")
                            self.core.add_stats(p_str, p_agi, p_vit, p_ene, p_cmd)

                # 2.1. Xử lý trạng thái đang trong Map Devil Square (Map 9, 32, 87, 209; Map 120 là Deep Dungeon 5!)
                is_in_ds = (current_map_id in (9, 32, 87, 209)) or (hasattr(self.core, 'is_devil_event_map') and self.core.is_devil_event_map())
                if is_in_ds:
                    if not self.in_devil_square:
                        self.in_devil_square = True
                        self.preparing_devil = False
                        self.devil_entry_attempts = 0
                        self._log(f"🔥 NHÂN VẬT ĐÃ VÀO DEVIL SQUARE (Map {current_map_id})! Bật MuHelper cày quái...", "SUCCESS")
                        self._set_state(f"DEVIL SQUARE ({px}, {py})")
                        self.core.cancel_move()
                        self.core.start_helper()
                    if now >= self.next_helper_check:
                        self._ensure_helper()
                        self.next_helper_check = now + self.helper_recheck_interval
                    time.sleep(self.stable_poll_interval)
                    continue
                elif self.in_devil_square:
                    # Trước đó đang ở trong DS mà giờ không còn ở map 9/32 -> Sự kiện kết thúc
                    self.in_devil_square = False
                    self.preparing_devil = False
                    self.current_stage_key = None
                    self.arrived_at_spot = False
                    try:
                        self.core.stop_helper()
                        self.core.cancel_move()
                    except Exception:
                        pass
                    self._log("🏁 Sự kiện Devil Square đã kết thúc / Nhân vật đã rời map DS.", "SUCCESS")
                    rs_lvl = int(self.config.get("reset_level", 400))
                    if (self.auto_reset or self.config.get("auto_reset", False)) and level >= rs_lvl:
                        self._log(f"⚡ Level {level} đạt mốc Reset ({rs_lvl}) sau Devil Square. Tự động thực hiện /reset...", "SUCCESS")
                        if hasattr(self.core, "do_reset"):
                            self.core.do_reset()
                        else:
                            self.core.send_chat("/reset")
                    else:
                        self._log(f"📍 Rời Devil Square với Level {level} (mốc reset: {rs_lvl}). Tự động định tuyến di chuyển ra bãi train...", "INFO")
                    time.sleep(2.0)
                    continue

                # 2.2. Kiểm tra lịch mở cổng Devil Square nếu bật tùy chọn auto_devil
                is_devil_enabled = self.auto_devil or self.config.get("auto_devil", False)
                if is_devil_enabled and not self.in_devil_square:
                    cur_dt = datetime.now()
                    is_odd_hour = (cur_dt.hour % 2 == 1)

                    # Khung giờ mở cổng chuẩn MEGAMU (Giờ lẻ :27 - :30, chuẩn bị từ :25:00)
                    # 1. Khung giờ chuẩn bị: Giờ lẻ từ :25:00 đến :26:59 (chuẩn bị trước 2 phút, đứng sẵn tại NPC Charon (220, 2) Event Square)
                    is_prep_window = is_odd_hour and (25 <= cur_dt.minute < 27)
                    # 2. Khung giờ mở cổng: Giờ lẻ từ :27:00 đến :29:59 (chính xác từng giây, TUYỆT ĐỐI KHÔNG CÓ KHOẢNG CHẾT)
                    is_gate_open_window = is_odd_hour and (27 <= cur_dt.minute < 30)

                    if is_prep_window or is_gate_open_window:
                        min_rs = self.devil_min_resets
                        max_rs = self.devil_max_resets
                        cur_rs = self.current_resets

                        # 1. KIỂM TRA ĐIỀU KIỆN SỐ RESET:
                        if not (min_rs <= cur_rs <= max_rs):
                            if self.last_devil_ineligible_log_hour != cur_dt.hour:
                                self.last_devil_ineligible_log_hour = cur_dt.hour
                                self._log(
                                    f"⏰ Khung giờ Devil Square (:26-:30): Nhân vật hiện có {cur_rs} Reset "
                                    f"(yêu cầu mốc [{min_rs} - {max_rs}] Reset). "
                                    f"Bỏ qua Devil, tiếp tục cắm bãi train bình thường.",
                                    "INFO"
                                )
                            # Nếu nhân vật lỡ đang ở Event Square mà không đủ reset thì kéo về bãi train
                            if self.preparing_devil or current_map_id in (53, 40):
                                self.preparing_devil = False
                                self.current_stage_key = None
                                self.arrived_at_spot = False
                            # CHƯA ĐỦ RESET: KHÔNG DỪNG TRAIN! Trôi tiếp xuống dưới để Auto Train bình thường

                        else:
                            # 2. ĐỦ RESET -> KIỂM TRA VÉ TRONG HÒM ĐỒ THEO ĐÚNG LOẠI VÉ ĐÃ CẤU HÌNH
                            # QUY TẮC MEGAMU: Vé Master vào được tất cả các level có sẵn!
                            t_pref = getattr(self, "devil_ticket_type", "auto").lower()
                            t_info = self.core.get_devil_ticket_info() if hasattr(self.core, "get_devil_ticket_info") else {}

                            has_valid_ticket = False
                            ticket_desc = ""
                            no_ticket_reason = ""
                            char_ds_level = int(t_info.get("dsLevel", 0))
                            target_ticket_lvl = int(t_info.get("targetTicketLevel", char_ds_level + 1))
                            has_matched = bool(t_info.get("hasMatchedTicket", False))
                            has_master = bool(t_info.get("hasMasterTicket", False))
                            has_normal = bool(t_info.get("hasNormalTicket", False))
                            is_master_tier = (char_ds_level >= 6)

                            if char_ds_level < 0:
                                no_ticket_reason = f"Level hiện tại ({level}) chưa đủ mốc tham gia tối thiểu (Level 50)"
                            elif t_pref == "master":
                                if is_master_tier and has_master:
                                    has_valid_ticket = True
                                    ticket_desc = f"Vé Master ({t_info.get('masterCount', 1)} vé)"
                                elif has_master and not is_master_tier:
                                    no_ticket_reason = (
                                        f"Cấu hình 'Chỉ đi Vé Master', nhưng nhân vật Level {level} "
                                        f"(thuộc DS {char_ds_level + 1}) chưa đạt cấp Master (Level 900+ / DS 7)"
                                    )
                                else:
                                    no_ticket_reason = "Không tìm thấy Vé Master trong hòm đồ"
                            elif t_pref == "normal":
                                if has_matched and not is_master_tier:
                                    has_valid_ticket = True
                                    ticket_desc = f"Vé Thường +{target_ticket_lvl} ({t_info.get('normalMatchedCount', 1)} vé)"
                                else:
                                    no_ticket_reason = f"Không tìm thấy Vé Thường +{target_ticket_lvl} (dành cho Level {level}) trong hòm đồ"
                            else:  # "auto"
                                if has_matched:
                                    has_valid_ticket = True
                                    if is_master_tier:
                                        ticket_desc = f"Vé Master ({t_info.get('masterCount', 1)} vé)"
                                    else:
                                        ticket_desc = f"Vé Thường +{target_ticket_lvl} ({t_info.get('normalMatchedCount', 1)} vé)"
                                elif has_master and not is_master_tier:
                                    no_ticket_reason = (
                                        f"Nhân vật Level {level} thuộc Devil Square {char_ds_level + 1} (cần Vé +{target_ticket_lvl}), "
                                        f"trong hòm đồ chỉ có Vé Master (yêu cầu Level 900+). Vé không khớp cấp độ"
                                    )
                                else:
                                    no_ticket_reason = f"Không tìm thấy Vé Devil Square +{target_ticket_lvl} phù hợp với Level {level} trong hòm đồ"

                            if not has_valid_ticket:
                                if self.devil_no_ticket_hour != cur_dt.hour:
                                    self.devil_no_ticket_hour = cur_dt.hour
                                    self._log(f"❌ Khung giờ Devil Square: {no_ticket_reason}! Bỏ qua Devil, tiếp tục cắm bãi train.", "WARNING")
                                if self.preparing_devil or current_map_id in (53, 40):
                                    self.preparing_devil = False
                                    self.current_stage_key = None
                                    self.arrived_at_spot = False
                                # KHÔNG CÓ VÉ HỢP LỆ: KHÔNG DỪNG TRAIN! Trôi tiếp xuống dưới để Auto Train bình thường

                            else:
                                if self.devil_no_ticket_hour != -2:
                                    self.devil_no_ticket_hour = -2
                                    self._log(f"🎫 Phát hiện {ticket_desc} hợp lệ trong hòm đồ. Chuẩn bị tham gia Devil Square...", "INFO")

                                # 3. ĐỦ RESET VÀ CÓ VÉ HỢP LỆ -> TIẾP CẬN CỔNG EVENT SQUARE
                                if not self.preparing_devil:
                                    self.preparing_devil = True
                                    self.arrived_at_spot = False
                                    self.current_stage_key = None
                                    self._log(f"⏰ Khung giờ Devil Square ({cur_dt.strftime('%H:%M:%S')}) [Reset {cur_rs} ({min_rs}-{max_rs}) | {ticket_desc}]! Tạm chuyển hướng vào cổng...", "INFO")
                                    try:
                                        self.core.stop_helper()
                                        self.core.cancel_move()
                                        if hasattr(self.core, "stop_auto_move"):
                                            self.core.stop_auto_move()
                                    except Exception:
                                        pass

                                # Chuyển sang Event Square (Map 53 hoặc 40)
                                if current_map_id not in (53, 40):
                                    if (now - self.last_devil_attempt_time) >= 6.0:
                                        self.last_devil_attempt_time = now
                                        self._log("📍 Đang chuyển sang Event Square (/m ev) để đi Devil Square...", "INFO")
                                        self.core.send_chat("/m ev")
                                        self._set_state("CHUYỂN SANG EVENT SQUARE")
                                    time.sleep(0.8)
                                    continue

                                # Nhân vật đã ở Event Square (Map 53 hoặc 40): Tiếp cận NPC Charon (220, 2)
                                if abs(px - 220) > 4 or abs(py - 2) > 4:
                                    if hasattr(self.core, "start_auto_move"):
                                        self.core.start_auto_move(220, 2, helper=False)
                                    elif hasattr(self.core, "move_to"):
                                        self.core.move_to(220, 2)
                                    time.sleep(0.8)
                                    continue
                                else:
                                    if hasattr(self.core, "cancel_move"):
                                        self.core.cancel_move()
                                    if hasattr(self.core, "stop_auto_move"):
                                        try: self.core.stop_auto_move()
                                        except Exception: pass

                                if is_prep_window:
                                    self._set_state(f"DEVIL: ĐỨNG YÊN CHỜ CỔNG MỞ ({px}, {py})")
                                    # Hiển thị thông báo native "Entrance is currently closed" trên màn hình game khi đứng chờ
                                    if not getattr(self, "prep_dialog_shown", False):
                                        self.prep_dialog_shown = True
                                        self._log(f"⏰ Đang đứng chờ cổng mở tại NPC Charon ({px}, {py}). Đang hiển thị thông báo trên màn hình game...", "INFO")
                                        if hasattr(self.core, "show_modal_box"):
                                            try: self.core.show_modal_box("DEVIL SQUARE", "Entrance is currently closed", "OK")
                                            except Exception: pass
                                        elif hasattr(self.core, "click_devil_npc"):
                                            try: self.core.click_devil_npc()
                                            except Exception: pass
                                    time.sleep(0.8)
                                    continue

                                if is_gate_open_window:
                                    self.prep_dialog_shown = False
                                    # Đóng dialog thông báo chuẩn bị trước khi gửi lệnh vào cổng
                                    if hasattr(self.core, "close_npc_talk"):
                                        try: self.core.close_npc_talk()
                                        except Exception: pass

                                    # Tiến hành gửi lệnh vào cửa native: 15s đầu gửi nhanh (0.6s) để tranh slot phòng, sau đó 1.2s
                                    gate_retry_interval = 0.6 if (cur_dt.minute == 27 and cur_dt.second < 15) else 1.2
                                    if (now - self.last_devil_gate_attempt) >= gate_retry_interval:
                                        self.last_devil_gate_attempt = now
                                        self.devil_entry_attempts += 1
                                        self._set_state(f"DEVIL: ĐANG VÀO CỔNG... (#{self.devil_entry_attempts})")
                                        if self.devil_entry_attempts % 3 == 1 or self.devil_entry_attempts <= 3:
                                            self._log(f"🚪 Đang gửi lệnh native vào Devil Square tại ({px}, {py}) (Lần {self.devil_entry_attempts} - {ticket_desc})...", "INFO")
                                        res = self.core.enter_devil(ticket_preference=t_pref) if hasattr(self.core, "enter_devil") else {}
                                        if res.get("success") or res.get("ok"):
                                            self._log(f"✅ Đã gửi lệnh vào Devil Square! Chờ xác nhận map...", "SUCCESS")
                                    time.sleep(0.3)
                                    continue

                    else:
                        # 4. NGOÀI KHUNG GIỜ MỞ CỔNG:
                        # Nếu trước đó đang chuẩn bị mà KHÔNG VÀO ĐƯỢC MAP (Hết giờ, phòng đầy, server lỗi):
                        if self.preparing_devil:
                            self.preparing_devil = False
                            self.devil_entry_attempts = 0
                            self._log(f"⏰ Đã hết khung giờ mở cổng Devil Square ({cur_dt.strftime('%H:%M:%S')}) mà không vào được. Tự động QUAY LẠI BÃI TRAIN ngay lập tức!", "WARNING")
                            self.current_stage_key = None
                            self.arrived_at_spot = False
                            # Sẽ tự động trôi xuống logic Auto Train và đưa nhân vật về bãi train!

                # 2.3. Kiểm tra Auto Reset nếu bật cấu hình
                if self.config.get("auto_reset", False) and level >= int(self.config.get("reset_level", 400)):
                    if (now - self.last_reset_cmd_time) >= 15.0:
                        self.last_reset_cmd_time = now
                        self._log(f"⚡ Level {level} đạt mốc Reset ({self.config.get('reset_level', 400)}). Đang gửi lệnh /reset...", "SUCCESS")
                        self.core.send_chat("/reset")
                        time.sleep(1.0)
                        continue

                # 3. Phát hiện Reset (Level từ > 1 giảm xuống 1)
                if self.last_level is not None and self.last_level > 1 and level == 1:
                    if self.reset_candidate_since <= 0:
                        self.reset_candidate_since = now
                        self._log("Phát hiện nhân vật đạt Level 1 (Reset); đang xác nhận...")
                    confirm_s = float(self.config.get("reset_confirm_seconds", 1.5))
                    if (now - self.reset_candidate_since) < confirm_s:
                        time.sleep(max(0.35, self.poll_interval))
                        continue

                    self.current_resets += 1
                    self._log(f"🎉 Xác nhận nhân vật vừa Reset! (Tổng Reset: {self.current_resets}). Đang chờ khởi tạo lại...")
                    time.sleep(float(self.config.get("level1_delay", 4.0)))
                    self.current_stage_key = None
                    self.arrived_at_spot = False
                    self.reset_candidate_since = 0.0
                    self._set_state("")

                self.last_level = level

                # 4. Khớp chặng bãi train tương ứng với Level
                idx, stage = self._match_stage(level)
                if not stage:
                    if not self.out_of_range_logged:
                        self._log(f"Level {level} không nằm trong chặng nào đã cấu hình. Tạm dừng di chuyển.", "WARNING")
                        self.out_of_range_logged = True
                    time.sleep(0.75)
                    continue
                self.out_of_range_logged = False

                # Tạo khóa nhận diện chặng (bất biến từ cấu hình stage)
                tx, ty = self._get_stage_target(stage)
                stage_key = (
                    idx,
                    int(stage.get("min_level", 1)),
                    int(stage.get("max_level", 400)),
                    str(stage.get("map_name") or stage.get("map", "")),
                    tx, ty
                )

                # 5. Nếu chuyển chặng mới -> bắt đầu chuyển map hoặc chạy tới bãi mới
                if stage_key != self.current_stage_key:
                    self.current_stage_key = stage_key
                    stg_title = stage.get("name", f"Chặng #{idx + 1}")
                    map_str = stage.get("map_name") or stage.get("map", "")
                    self._log(f"Level {level} khớp {stg_title} [{stage.get('min_level')}-{stage.get('max_level')}] tại '{map_str}'.")
                    self._go_to_stage(stage, reason=f"Bắt đầu {stg_title}", current_map_id=current_map_id, current_coords=(px, py))
                    time.sleep(0.3)
                    continue

                # 6. Kiểm tra cổng chuyển map (Safe Map Gate + GATE REA Auto-Confirm)
                if self._route_map_gate(stage, current_map_id, current_coords=(px, py)):
                    time.sleep(min(0.7, max(0.25, self.poll_interval)))
                    continue

                # 7. Di chuyển tới bãi train (Movement & Anti-Stuck Tracking)
                if not self.current_target:
                    time.sleep(0.5)
                    continue

                tx, ty = self.current_target
                dist = math.hypot(px - tx, py - ty)
                arrive_thresh = max(4.0, float(self.config.get("arrive_distance", self.config.get("arrival_distance", 4.0))))

                # Trường hợp bãi không yêu cầu tọa độ (tx=0, ty=0) -> tự đánh ngay khi vào map
                if tx == 0 and ty == 0:
                    if not self.arrived_at_spot:
                        self.arrived_at_spot = True
                        self.core.cancel_move()
                        self._log(f"🎉 ĐÃ VÀO MAP ({px}, {py})! Kích hoạt Auto Đánh (MuHelper)...", "SUCCESS")
                        self._set_state(f"TỰ ĐỘNG ĐÁNH ({px}, {py})")
                        self.next_helper_check = now + self.helper_recheck_interval
                        if stage.get("auto_attack", True):
                            self._ensure_helper()
                    if now >= self.next_helper_check:
                        if stage.get("auto_attack", True):
                            self._ensure_helper()
                        self.next_helper_check = now + self.helper_recheck_interval
                    time.sleep(self.stable_poll_interval)
                    continue

                # A. Đã tới đích bãi train
                # Hysteresis Leash:
                # - Khi chưa tới bãi: Cần tiếp cận sát đích (dist <= 1.2 ô) HOẶC đứng yên sát bãi (dist <= arrive_thresh và not is_moving)
                #   TUYỆT ĐỐI không bật helper khi nhân vật vẫn đang chạy (is_moving) để tránh ghim sai tọa độ gốc!
                # - Khi ĐÃ tới bãi: cho phép MuHelper tự do di chuyển săn quái trong bán kính cắm bãi camp_leash (14.0 ô).
                #   Chỉ khi nào bị chết văng về thành (dist > camp_leash) mới coi là rời bãi để bắt đầu lộ trình chạy lại.
                camp_leash = max(14.0, float(self.config.get("respawn_distance", 15.0)))
                raw_arrive = float(self.config.get("arrive_distance", self.config.get("arrival_distance", 1.5)))
                arrive_thresh = max(1.0, min(2.0, raw_arrive))

                if self.arrived_at_spot:
                    is_arrived = (dist <= camp_leash)
                else:
                    is_at_spot = (dist <= 1.2) or (dist <= arrive_thresh and not is_moving)
                    is_arrived = is_at_spot and (not is_moving)

                if is_arrived:
                    if not self.arrived_at_spot:
                        self.arrived_at_spot = True
                        if hasattr(self.core, "stop_auto_move"):
                            self.core.stop_auto_move()
                        self.core.cancel_move()

                        # Chờ 350ms để nhân vật dừng hẳn quán tính và đứng yên hoàn toàn tại đúng tọa độ bãi
                        time.sleep(0.35)

                        # Cập nhật lại tọa độ thực tế sau khi dừng hẳn
                        latest_info = self.core.get_player_info(max_age=0.1)
                        if latest_info:
                            px = int(latest_info.get("tileX", px))
                            py = int(latest_info.get("tileY", py))
                            dist = math.hypot(px - tx, py - ty)

                        self._log(f"🎉 ĐÃ ĐỨNG YÊN TẠI BÃI ({px}, {py}) [Mục tiêu: ({tx}, {ty}) | Lệch: {dist:.1f} ô]! Kích hoạt Auto Đánh (MuHelper)...", "SUCCESS")
                        self._set_state(f"TỰ ĐỘNG ĐÁNH ({tx}, {ty})")

                        if stage.get("auto_attack", True):
                            # Force restart để đảm bảo MuHelper lưu đúng tọa độ bãi (tx, ty) làm tọa độ gốc cắm bãi
                            self._ensure_helper(target_x=tx, target_y=ty, force_restart=True)
                        self.next_helper_check = now + self.helper_recheck_interval

                    # Kiểm tra định kỳ để giữ MuHelper luôn BẬT khi đang cắm bãi
                    if now >= self.next_helper_check:
                        if stage.get("auto_attack", True):
                            self._ensure_helper(target_x=tx, target_y=ty, force_restart=False)
                        self.next_helper_check = now + self.helper_recheck_interval

                    # Tự động dọn rác thùng đồ định kỳ khi đang cắm bãi (nếu bật)
                    if self.auto_clean_junk and (now - self.last_junk_clean_time) >= self.junk_clean_interval:
                        self.last_junk_clean_time = now
                        try:
                            max_lvl = int(self.config.get("max_junk_level", 6))
                            c_res = self.core.clean_inventory_junk(
                                method="drop",
                                category=-1,
                                max_junk_level=max_lvl,
                                clean_equipment_trash=self.clean_equipment_trash
                            )
                            cleaned = int(c_res.get("cleaned", 0) or 0) if isinstance(c_res, dict) else 0
                            if cleaned > 0:
                                self._log(f"🧹 Đã tự động vứt {cleaned} món đồ rác (quần áo/vũ khí thường +{max_lvl}) trên bãi train.", "INFO")
                        except Exception:
                            pass

                    self.last_dist = dist
                    self.last_px = px
                    self.last_py = py
                    time.sleep(self.stable_poll_interval)
                    continue

                # B. Đang trên đường chạy ra bãi (Continuous Sprint Navigation)
                self.arrived_at_spot = False
                self.next_helper_check = 0.0

                # ĐẢM BẢO TẮT MUHELPER TRONG SUỐT QUÁ TRÌNH CHẠY RA BÃI (chưa tới đích)
                # Tuyệt đối không để MuHelper bật sớm trước khi đến vị trí
                if (now - self.last_helper_stop_check) >= 0.75:
                    self.last_helper_stop_check = now
                    try:
                        if self.core.is_helper_active():
                            self._log(f"Đang trên đường chạy tới ({tx}, {ty}) [còn {dist:.1f} ô]; tắt MuHelper để tập trung di chuyển...", "INFO")
                            self.core.stop_helper()
                    except Exception:
                        pass

                if (now - self.last_progress_log_time) >= 1.5:
                    self._log(f"Đang tự tìm đường tới ({tx}, {ty}) [Hiện tại: ({px}, {py})] | Cự ly còn: {dist:.1f} ô...")
                    self._set_state(f"ĐANG CHẠY ({dist:.0f} ô)")
                    self.last_progress_log_time = now

                # 1. Giám sát dịch chuyển tọa độ & phát hiện vật cản
                if (px, py) != (self.last_px, self.last_py):
                    self.last_moved_time = now
                    if self.last_dist is not None and dist < self.last_dist:
                        # Đang tiến gần hơn tới đích -> trả lại góc chạy thẳng
                        self.bypass_angle_offset = 0.0
                else:
                    # Đứng yên tại 1 ô: Nếu quá 1.1s không đổi tọa độ -> có vật cản/hàng rào
                    if self.last_moved_time > 0 and (now - self.last_moved_time) >= 1.1:
                        bypass_angles = [55.0, -55.0, 85.0, -85.0, 120.0, -120.0]
                        self.bypass_angle_offset = bypass_angles[self.bypass_idx % len(bypass_angles)]
                        self.bypass_idx += 1
                        self._log(f"Gặp vật cản tại ({px}, {py}). Lách tiếp tuyến {self.bypass_angle_offset:+.0f}° để vượt chướng ngại vật...")
                        self.last_moved_time = now

                # 2. Sải bước liên tục mỗi 0.85s để nhân vật duy trì chạy một mạch không khựng
                if not self.running or self.stop_event.is_set():
                    break

                time_since_stride = now - self.last_stride_time
                need_stride = (
                    (self.last_stride_time == 0.0) or
                    (time_since_stride >= 0.85) or
                    (self.bypass_angle_offset != 0.0 and time_since_stride >= 0.40)
                )

                if need_stride:
                    if self.last_stride_time == 0.0:
                        self._log(f"Bắt đầu chạy ra bãi: ({px}, {py}) ➔ ({tx}, {ty}) [Còn {dist:.1f} ô]...")

                    if self.bypass_angle_offset == 0.0:
                        is_am_active = hasattr(self.core, "is_auto_move_active") and self.core.is_auto_move_active()
                        if not is_am_active or not is_moving:
                            if hasattr(self.core, "start_auto_move"):
                                self.core.start_auto_move(tx, ty, helper=False)
                            else:
                                self.core.move_to(tx, ty, bypass_angle=0.0)
                    else:
                        if hasattr(self.core, "is_auto_move_active") and self.core.is_auto_move_active():
                            if hasattr(self.core, "stop_auto_move"):
                                self.core.stop_auto_move()
                        self.core.move_to(tx, ty, bypass_angle=self.bypass_angle_offset)

                    self.last_stride_time = now
                    self.last_move_issue = now
                    if self.last_moved_time == 0.0:
                        self.last_moved_time = now

                self.last_dist = dist
                self.last_px = px
                self.last_py = py
                time.sleep(0.12)
            except Exception as e:
                c_name = getattr(self, "char_name", "") or self.config.get("char_name") or "N/A"
                log_thread_exception(
                    source=f"AutoWorker-{self.pid}",
                    exc=e,
                    thread_name=f"Slot{self.slot_idx:02d}_AutoTrainWorker",
                    details=f"Slot: {self.slot_idx}, PID: {self.pid}, Char: {c_name}"
                )
                self._log(f"Lỗi vòng lặp worker: {e} -> Xem chi tiết tại auto_crash_trace.log", "ERROR")
                time.sleep(0.5)
