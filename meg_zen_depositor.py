# -*- coding: utf-8 -*-
"""
MEGAMU Auto Zen Depositor (meg_zen_depositor.py)
================================================
Quy trình tự động cất Zen vào nhiều thùng đồ (Multi-Vault) 100% ngầm:
  1. Khi Zen nhân vật đạt ngưỡng kích hoạt (mặc định 2,000,000,000 - 2 tỷ Zen),
     tạm dừng train và warp về thành (Lorencia / Noria / Devias).
  2. Tìm & mở NPC Thủ Kho (Vault Keeper - skin 240).
  3. Tính lượng Zen cất được ngay tại Thủ Kho, LUÔN chừa lại `keep_zen`
     (mặc định 1,000,000 Zen) trên người để đủ phí qua mọi map.
  4. Duyệt qua từng thùng đồ đã mở khóa (mỗi thùng tối đa `max_vault_zen` =
     999,999,999 Zen), gửi trực tiếp gói `C1:81 (type=0)` và chuyển thùng
     bằng gói `F2:02 (cmd=16)` (fallback `/bau <n>`).
  5. Giữ nguyên thùng đồ vừa cất, đóng kho sạch và để AutoTrainWorker tự động
     quay lại bãi train tiếp tục cày.

ZERO-OFFSET-ON-DISK: Không chứa bất kỳ địa chỉ RVA nào.
"""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from meg_talisman_gatherer import (
    VAULT_NPC_CATALOG,
    normalize_vault_town,
    resolve_vault_town_order,
)

DEFAULT_TRIGGER_ZEN = 2_000_000_000
DEFAULT_KEEP_ZEN = 1_000_000
DEFAULT_MAX_VAULT_ZEN = 999_999_999
DEFAULT_FULL_COOLDOWN_MINUTES = 30

DEFAULT_ZEN_DEPOSIT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "trigger_zen": DEFAULT_TRIGGER_ZEN,
    "keep_zen": DEFAULT_KEEP_ZEN,
    "max_vault_zen": DEFAULT_MAX_VAULT_ZEN,
    "start_vault": 0,
    "end_vault": -1,                # -1 = toàn bộ thùng đã mở khóa của tài khoản
    "town": "auto",                 # "auto" | "lorencia" | "noria" | "devias"
    "full_cooldown_minutes": DEFAULT_FULL_COOLDOWN_MINUTES,
    "check_interval_seconds": 10,
}


def compute_deposit_amount(
    player_zen: int,
    vault_zen: int,
    keep_zen: int = DEFAULT_KEEP_ZEN,
    max_vault_zen: int = DEFAULT_MAX_VAULT_ZEN,
) -> Tuple[int, int, int]:
    """
    Tính chính xác (deposit_amount, depositable_total, vault_room):
      - Đảm bảo sau khi cất: player_zen - deposit_amount >= keep_zen
      - Đảm bảo thùng đồ: vault_zen + deposit_amount <= max_vault_zen
    """
    p_zen = max(0, int(player_zen))
    v_zen = max(0, int(vault_zen))
    k_zen = max(0, int(keep_zen))
    cap = max(1, int(max_vault_zen))

    depositable = max(0, p_zen - k_zen)
    vault_room = max(0, cap - v_zen)
    amount = min(depositable, vault_room)
    return amount, depositable, vault_room


def build_vault_sequence(
    unlocked_vaults: Optional[List[int]],
    current_vault: int = 0,
    start_vault: int = 0,
    end_vault: int = -1,
    fallback_count: int = 5,
) -> List[int]:
    """
    Xây dựng thứ tự duyệt thùng đồ an toàn:
      - Lọc đúng các thùng đã mở khóa trong dải [start_vault .. end_vault] (end_vault < 0 = không giới hạn).
      - Nếu current_vault nằm trong dải hợp lệ, ưu tiên kiểm tra current_vault trước rồi đi tiếp
        các thùng kế tiếp (tránh đổi thùng thừa và tiếp nối thùng vừa cất ở lần trước).
    """
    sv = max(0, int(start_vault))
    ev = int(end_vault)
    cv = max(0, int(current_vault))

    raw = [int(v) for v in (unlocked_vaults or []) if isinstance(v, (int, float)) and int(v) >= 0]
    if raw:
        allowed = sorted(set(v for v in raw if v >= sv and (ev < 0 or v <= ev)))
    else:
        hi = ev if ev >= sv else max(sv + max(1, int(fallback_count)) - 1, cv)
        allowed = list(range(sv, hi + 1))

    if not allowed:
        return []
    if cv in allowed:
        idx = allowed.index(cv)
        return allowed[idx:] + allowed[:idx]
    return allowed


class ZenDepositConfigManager:
    """Quản lý lưu/nạp cấu hình Tự Động Cất Zen (config/zen_deposit_config.json)."""

    def __init__(self, base_dir: Optional[Path] = None):
        root = Path(base_dir) if base_dir else Path(__file__).resolve().parent
        self.config_path = root / "config" / "zen_deposit_config.json"

    def load(self) -> Dict[str, Any]:
        cfg = dict(DEFAULT_ZEN_DEPOSIT_CONFIG)
        try:
            if self.config_path.exists():
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg.update(raw)
        except Exception:
            pass
        return self._sanitize(cfg)

    def save(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cfg = self._sanitize(data)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        return cfg

    @staticmethod
    def _sanitize(raw: Dict[str, Any]) -> Dict[str, Any]:
        cfg = dict(DEFAULT_ZEN_DEPOSIT_CONFIG)
        if isinstance(raw, dict):
            cfg.update(raw)
        cfg["enabled"] = bool(cfg.get("enabled", False))
        try:
            cfg["trigger_zen"] = max(2_000_000, min(2_000_000_000, int(cfg.get("trigger_zen", DEFAULT_TRIGGER_ZEN))))
        except Exception:
            cfg["trigger_zen"] = DEFAULT_TRIGGER_ZEN
        try:
            cfg["keep_zen"] = max(0, min(500_000_000, int(cfg.get("keep_zen", DEFAULT_KEEP_ZEN))))
        except Exception:
            cfg["keep_zen"] = DEFAULT_KEEP_ZEN
        try:
            cfg["max_vault_zen"] = max(1_000_000, min(2_000_000_000, int(cfg.get("max_vault_zen", DEFAULT_MAX_VAULT_ZEN))))
        except Exception:
            cfg["max_vault_zen"] = DEFAULT_MAX_VAULT_ZEN
        try:
            cfg["start_vault"] = max(0, min(100, int(cfg.get("start_vault", 0))))
        except Exception:
            cfg["start_vault"] = 0
        try:
            ev = int(cfg.get("end_vault", -1))
            cfg["end_vault"] = -1 if ev < 0 else max(cfg["start_vault"], min(100, ev))
        except Exception:
            cfg["end_vault"] = -1
        cfg["town"] = normalize_vault_town(cfg.get("town", "auto"))
        try:
            cfg["full_cooldown_minutes"] = max(1, min(1440, int(cfg.get("full_cooldown_minutes", DEFAULT_FULL_COOLDOWN_MINUTES))))
        except Exception:
            cfg["full_cooldown_minutes"] = DEFAULT_FULL_COOLDOWN_MINUTES
        try:
            cfg["check_interval_seconds"] = max(3, min(300, int(cfg.get("check_interval_seconds", 10))))
        except Exception:
            cfg["check_interval_seconds"] = 10
        return cfg


def _is_stopped(stop_event: Optional[threading.Event]) -> bool:
    return bool(stop_event is not None and stop_event.is_set())


def _sleep_cancelable(seconds: float, stop_event: Optional[threading.Event]) -> bool:
    end_t = time.time() + max(0.0, float(seconds))
    while time.time() < end_t:
        if _is_stopped(stop_event):
            return False
        time.sleep(min(0.15, max(0.02, end_t - time.time())))
    return not _is_stopped(stop_event)


def _fmt_zen(val: int) -> str:
    return f"{int(val):,}"


def _read_player_zen(core: Any) -> int:
    if hasattr(core, "get_warehouse_zen_info"):
        try:
            st = core.get_warehouse_zen_info() or {}
            if st.get("ok") and int(st.get("playerZen", -1)) >= 0:
                return int(st["playerZen"])
        except Exception:
            pass
    if hasattr(core, "get_player_zen"):
        try:
            z = int(core.get_player_zen())
            if z >= 0:
                return z
        except Exception:
            pass
    return -1


def _open_vault_keeper(
    core: Any,
    town_key: str,
    stop_event: Optional[threading.Event],
    log: Callable[[str, str], None],
    status: Callable[[str], None],
) -> bool:
    """Warp về thành, tìm NPC Thủ Kho (skin 240) và mở cửa sổ Kho đồ."""
    info_town = VAULT_NPC_CATALOG[town_key]
    target_map_id = info_town["map_id"]

    # 1. Warp về thành nếu chưa ở đúng thành
    pinfo = core.get_player_info(max_age=0.1) or {}
    cur_map = int(pinfo.get("mapId", -1))
    if cur_map != target_map_id:
        status(f"💰 VỀ {info_town['label'].upper()} CẤT ZEN")
        log(f"💰 [Auto Cất Zen] Chuyển về {info_town['label']} ({info_town['map_cmd']}) để mở Thủ Kho...", "INFO")
        for _ in range(3):
            if _is_stopped(stop_event):
                return False
            core.send_chat(info_town["map_cmd"])
            t0 = time.time()
            while time.time() - t0 < 4.5:
                if _is_stopped(stop_event):
                    return False
                pi = core.get_player_info(max_age=0.1) or {}
                if int(pi.get("mapId", -1)) == target_map_id:
                    cur_map = target_map_id
                    break
                time.sleep(0.25)
            if cur_map == target_map_id:
                break
        if cur_map != target_map_id:
            log(f"⚠️ [Auto Cất Zen] Không thể dịch chuyển về {info_town['label']} (MapID={cur_map}).", "WARNING")
            return False
        _sleep_cancelable(0.6, stop_event)

    # 2. Nếu cửa sổ Kho đồ đang mở sẵn -> dùng luôn
    st0 = core.get_warehouse_zen_info() or {}
    if st0.get("ok") and st0.get("warehouseOpen"):
        return True

    # 3. Tìm NPC Thủ Kho (Vault Keeper skin 240) quanh thành
    status(f"💰 TÌM THỦ KHO ({info_town['label']})")
    npc = core.find_vault_keeper_npc() if hasattr(core, "find_vault_keeper_npc") else {"found": False}
    if not (npc and npc.get("found")):
        waypoints = info_town.get("waypoints") or ([info_town["npc_pos"]] if "npc_pos" in info_town else [])
        for wx, wy in waypoints:
            if _is_stopped(stop_event):
                return False
            if hasattr(core, "start_auto_move"):
                core.start_auto_move(wx, wy, helper=False)
            elif hasattr(core, "move_to"):
                core.move_to(wx, wy)
            t0 = time.time()
            while time.time() - t0 < 8.0:
                if _is_stopped(stop_event):
                    return False
                npc = core.find_vault_keeper_npc() if hasattr(core, "find_vault_keeper_npc") else {"found": False}
                if npc and npc.get("found"):
                    break
                pi = core.get_player_info(max_age=0.1) or {}
                if math.hypot(int(pi.get("tileX", 0)) - wx, int(pi.get("tileY", 0)) - wy) <= 3.0:
                    break
                time.sleep(0.25)
            if npc and npc.get("found"):
                break

    if not (npc and npc.get("found")):
        log(f"⚠️ [Auto Cất Zen] Không tìm thấy NPC Thủ Kho tại {info_town['label']}.", "WARNING")
        return False

    # 4. Tiến lại gần NPC Thủ Kho nếu còn xa (> 2.8 ô)
    nx, ny = int(npc.get("x", 0)), int(npc.get("y", 0))
    if float(npc.get("dist", 99.0)) > 2.8 and nx > 0 and ny > 0:
        if hasattr(core, "start_auto_move"):
            core.start_auto_move(nx, ny, helper=False)
        elif hasattr(core, "move_to"):
            core.move_to(nx, ny)
        t0 = time.time()
        while time.time() - t0 < 10.0:
            if _is_stopped(stop_event):
                return False
            pi = core.get_player_info(max_age=0.1) or {}
            if math.hypot(int(pi.get("tileX", 0)) - nx, int(pi.get("tileY", 0)) - ny) <= 2.5:
                break
            time.sleep(0.2)
        try:
            if hasattr(core, "stop_auto_move"):
                core.stop_auto_move()
            core.cancel_move()
        except Exception:
            pass
        _sleep_cancelable(0.25, stop_event)

    # 5. Mở cửa sổ Thủ Kho bằng talk_to_npc_by_ptr (C1:30, thử tối đa 3 lần)
    for attempt in range(1, 4):
        if _is_stopped(stop_event):
            return False
        npc_fresh = core.find_vault_keeper_npc() if hasattr(core, "find_vault_keeper_npc") else npc
        ptr_str = (npc_fresh or npc).get("ptr") or npc.get("ptr")
        if ptr_str:
            if hasattr(core, "talk_to_npc_by_ptr"):
                core.talk_to_npc_by_ptr(ptr_str)
            elif hasattr(core, "interact_npc"):
                core.interact_npc(ptr_str)
        t0 = time.time()
        while time.time() - t0 < 2.6:
            if _is_stopped(stop_event):
                return False
            st = core.get_warehouse_zen_info() or {}
            if st.get("ok") and st.get("warehouseOpen"):
                _sleep_cancelable(0.35, stop_event)
                return True
            time.sleep(0.2)
        if attempt < 3:
            _sleep_cancelable(0.4, stop_event)

    log("⚠️ [Auto Cất Zen] Đã tương tác Thủ Kho nhưng cửa sổ Kho đồ không mở.", "WARNING")
    return False


def _switch_to_vault(
    core: Any,
    target_vault: int,
    town_key: str,
    stop_event: Optional[threading.Event],
    log: Callable[[str, str], None],
    status: Callable[[str], None],
) -> Tuple[bool, Dict[str, Any]]:
    """
    Chuyển sang thùng đồ #target_vault và xác nhận RAM đã đồng bộ:
      - Ưu tiên 1: Gọi native F2:02 (cmd=16) trực tiếp qua switch_warehouse_vault().
      - Fallback: Đóng kho -> gửi `/bau <n>` -> mở lại Thủ Kho.
    """
    st = core.get_warehouse_zen_info() or {}
    if st.get("ok") and st.get("warehouseOpen") and int(st.get("currentVault", -1)) == target_vault:
        return True, st

    # Ưu tiên 1: Native switch khi kho đang mở (nhanh, không mất bước đóng/mở)
    if hasattr(core, "switch_warehouse_vault"):
        prev_raw = str(st.get("vaultZenRaw", ""))
        sw_res = core.switch_warehouse_vault(target_vault) or {}
        if sw_res.get("ok"):
            t0 = time.time()
            # Đợi tối thiểu 0.45s để server phản hồi danh sách & MoneyText của thùng mới
            _sleep_cancelable(0.45, stop_event)
            while time.time() - t0 < 2.2:
                if _is_stopped(stop_event):
                    return False, {}
                cur_st = core.get_warehouse_zen_info() or {}
                if (
                    cur_st.get("ok")
                    and cur_st.get("warehouseOpen")
                    and int(cur_st.get("currentVault", -1)) == target_vault
                    and int(cur_st.get("vaultZen", -1)) >= 0
                ):
                    if str(cur_st.get("vaultZenRaw", "")) != prev_raw or (time.time() - t0) >= 0.85:
                        return True, cur_st
                time.sleep(0.15)

    # Fallback: Đóng kho -> /bau <n> -> mở lại Thủ Kho
    log(f"🔄 [Auto Cất Zen] Chuyển sang Thùng #{target_vault} qua lệnh /bau {target_vault}...", "INFO")
    try:
        if hasattr(core, "close_warehouse_window"):
            core.close_warehouse_window()
    except Exception:
        pass
    _sleep_cancelable(0.45, stop_event)

    core.send_chat(f"/bau {target_vault}")
    _sleep_cancelable(0.85, stop_event)

    if not _open_vault_keeper(core, town_key, stop_event, log, status):
        return False, {}

    cur_st = core.get_warehouse_zen_info() or {}
    if cur_st.get("ok") and cur_st.get("warehouseOpen") and int(cur_st.get("currentVault", -1)) == target_vault:
        return True, cur_st
    return False, cur_st


def execute_auto_zen_deposit(
    core: Any,
    cfg: Optional[Dict[str, Any]] = None,
    force: bool = False,
    stop_event: Optional[threading.Event] = None,
    log_cb: Optional[Callable[[str, str], None]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Thực thi trọn gói quy trình tự động cất Zen vào nhiều thùng đồ:
      - Chạm ngưỡng `trigger_zen` (hoặc `force=True`) -> về thành -> mở Thủ Kho.
      - Luôn chừa lại `keep_zen` (mặc định 1,000,000 Zen) trên người.
      - Rải đều qua từng thùng đồ đã mở khóa, mỗi thùng tối đa `max_vault_zen` (999,999,999 Zen).
      - Xong việc đóng kho (KHÔNG chuyển lại về thùng 0) để AutoTrainWorker tự quay lại bãi train.
    """
    def _log(msg: str, level: str = "INFO"):
        if log_cb:
            try:
                log_cb(msg, level)
            except Exception:
                pass

    def _status(txt: str):
        if status_cb:
            try:
                status_cb(txt)
            except Exception:
                pass

    if not core or not getattr(core, "is_ready", False):
        return {"ok": False, "error": "engine_not_ready", "total_deposited": 0}

    conf = ZenDepositConfigManager._sanitize(cfg or {})
    trigger_zen = int(conf["trigger_zen"])
    keep_zen = int(conf["keep_zen"])
    max_vault_zen = int(conf["max_vault_zen"])
    start_vault = int(conf["start_vault"])
    end_vault = int(conf["end_vault"])

    start_zen = _read_player_zen(core)
    if start_zen < 0:
        return {"ok": False, "error": "zen_unreadable", "total_deposited": 0}

    if (not force) and start_zen < trigger_zen:
        return {
            "ok": True,
            "skipped": True,
            "reason": "below_trigger",
            "start_zen": start_zen,
            "end_zen": start_zen,
            "total_deposited": 0,
        }

    if start_zen <= keep_zen:
        return {
            "ok": True,
            "skipped": True,
            "reason": "nothing_to_deposit",
            "start_zen": start_zen,
            "end_zen": start_zen,
            "total_deposited": 0,
        }

    _log(
        f"💰 [Auto Cất Zen] Zen hiện tại {_fmt_zen(start_zen)} (chừa lại {_fmt_zen(keep_zen)}, "
        f"tối đa {_fmt_zen(max_vault_zen)}/thùng). Bắt đầu về thành cất Zen...",
        "SUCCESS",
    )

    # Tắt MuHelper & dừng di chuyển trước khi warp
    try:
        core.stop_helper()
        core.cancel_move()
        if hasattr(core, "stop_auto_move"):
            core.stop_auto_move()
    except Exception:
        pass
    _sleep_cancelable(0.3, stop_event)

    pinfo = core.get_player_info(max_age=0.2) or {}
    cur_map = int(pinfo.get("mapId", -1))
    town_order = resolve_vault_town_order(conf.get("town", "auto"), cur_map)
    town_key = town_order[0]

    total_deposited = 0
    deposited_by_vault: Dict[int, int] = {}
    all_vaults_full = False
    last_vault = 0
    wh_opened = False

    try:
        for cand_town in town_order:
            if _is_stopped(stop_event):
                break
            if _open_vault_keeper(core, cand_town, stop_event, _log, _status):
                town_key = cand_town
                wh_opened = True
                break
        if not wh_opened:
            return {
                "ok": False,
                "error": "cannot_open_warehouse",
                "start_zen": start_zen,
                "end_zen": _read_player_zen(core),
                "total_deposited": 0,
                "deposited_by_vault": {},
                "all_vaults_full": False,
            }

        st = core.get_warehouse_zen_info() or {}
        if not st.get("ok"):
            return {"ok": False, "error": "warehouse_state_failed", "total_deposited": 0}

        cur_vault = int(st.get("currentVault", 0))
        last_vault = cur_vault
        unlocked = st.get("unlockedVaults") or []
        vault_seq = build_vault_sequence(
            unlocked_vaults=unlocked,
            current_vault=cur_vault,
            start_vault=start_vault,
            end_vault=end_vault,
        )
        if not vault_seq:
            _log("⚠️ [Auto Cất Zen] Không có thùng đồ nào hợp lệ trong dải đã chọn.", "WARNING")
            return {
                "ok": False,
                "error": "no_valid_vaults",
                "start_zen": start_zen,
                "end_zen": _read_player_zen(core),
                "total_deposited": 0,
                "deposited_by_vault": {},
                "all_vaults_full": True,
            }

        _log(
            f"📦 [Auto Cất Zen] Danh sách thùng khả dụng: {vault_seq} (đang mở Thùng #{cur_vault}).",
            "INFO",
        )

        full_or_rejected_count = 0
        for v_idx in vault_seq:
            if _is_stopped(stop_event):
                break

            cur_zen = _read_player_zen(core)
            if cur_zen <= keep_zen:
                break

            _status(f"💰 CẤT ZEN THÙNG #{v_idx}")
            ok_sw, vst = _switch_to_vault(core, v_idx, town_key, stop_event, _log, _status)
            if not ok_sw:
                _log(f"⚠️ [Auto Cất Zen] Không chuyển được sang Thùng #{v_idx}, bỏ qua sang thùng tiếp theo.", "WARNING")
                full_or_rejected_count += 1
                continue

            last_vault = v_idx
            p_zen_now = int(vst.get("playerZen", cur_zen))
            v_zen_now = int(vst.get("vaultZen", -1))
            if v_zen_now < 0:
                _log(f"⚠️ [Auto Cất Zen] Không đọc được Zen của Thùng #{v_idx}, bỏ qua.", "WARNING")
                full_or_rejected_count += 1
                continue

            amount, depositable, room = compute_deposit_amount(
                player_zen=p_zen_now,
                vault_zen=v_zen_now,
                keep_zen=keep_zen,
                max_vault_zen=max_vault_zen,
            )
            if depositable <= 0:
                break
            if room <= 0 or amount <= 0:
                _log(
                    f"📦 [Auto Cất Zen] Thùng #{v_idx} đã đầy ({_fmt_zen(v_zen_now)} / {_fmt_zen(max_vault_zen)} Zen) → chuyển thùng kế tiếp.",
                    "INFO",
                )
                full_or_rejected_count += 1
                continue

            _log(
                f"💰 [Auto Cất Zen] Đang cất {_fmt_zen(amount)} Zen vào Thùng #{v_idx} "
                f"(hiện có {_fmt_zen(v_zen_now)} → mục tiêu {_fmt_zen(v_zen_now + amount)})...",
                "INFO",
            )
            dep_res = core.deposit_warehouse_zen(amount) if hasattr(core, "deposit_warehouse_zen") else {"ok": False}
            if not (dep_res and dep_res.get("ok")):
                _log(f"⚠️ [Auto Cất Zen] Gửi lệnh C1:81 cất Zen vào Thùng #{v_idx} thất bại: {dep_res}", "WARNING")
                full_or_rejected_count += 1
                continue

            # Chờ server xác nhận thay đổi Zen trên người / trong thùng (tối đa 2.5s)
            confirmed = False
            actual_dep = 0
            t0 = time.time()
            while time.time() - t0 < 2.5:
                if _is_stopped(stop_event):
                    break
                chk = core.get_warehouse_zen_info() or {}
                if chk.get("ok"):
                    new_p = int(chk.get("playerZen", -1))
                    new_v = int(chk.get("vaultZen", -1))
                    delta_p = (p_zen_now - new_p) if new_p >= 0 else 0
                    delta_v = (new_v - v_zen_now) if new_v >= 0 else 0
                    if delta_p > 0 or delta_v > 0:
                        actual_dep = delta_p if delta_p > 0 else delta_v
                        confirmed = True
                        break
                time.sleep(0.15)

            if confirmed and actual_dep > 0:
                total_deposited += actual_dep
                deposited_by_vault[v_idx] = deposited_by_vault.get(v_idx, 0) + actual_dep
                _log(
                    f"✅ [Auto Cất Zen] Đã cất thành công {_fmt_zen(actual_dep)} Zen vào Thùng #{v_idx}! "
                    f"(Còn trên người: {_fmt_zen(_read_player_zen(core))} Zen)",
                    "SUCCESS",
                )
            else:
                _log(
                    f"⚠️ [Auto Cất Zen] Thùng #{v_idx} không nhận Zen (có thể đang khóa mật khẩu hoặc đã đầy) → thử thùng kế tiếp.",
                    "WARNING",
                )
                full_or_rejected_count += 1

        end_zen = _read_player_zen(core)
        remaining_over_keep = max(0, end_zen - keep_zen)
        if remaining_over_keep > 0 and full_or_rejected_count >= len(vault_seq):
            all_vaults_full = True
        elif remaining_over_keep >= 100_000 and total_deposited == 0:
            all_vaults_full = True

        if total_deposited > 0:
            detail_str = ", ".join(f"Thùng #{k}: +{_fmt_zen(v)}" for k, v in deposited_by_vault.items())
            _log(
                f"🎉 [Auto Cất Zen] Hoàn tất! Tổng đã cất {_fmt_zen(total_deposited)} Zen ({detail_str}) | "
                f"Còn trên người: {_fmt_zen(end_zen)} Zen. Tự động quay lại bãi train!",
                "SUCCESS",
            )
        elif all_vaults_full:
            _log(
                f"⚠️ [Auto Cất Zen] Toàn bộ {len(vault_seq)} thùng đồ đều đã đầy ({_fmt_zen(max_vault_zen)}/thùng)! "
                f"Tạm nghỉ {conf['full_cooldown_minutes']} phút và quay lại bãi train.",
                "WARNING",
            )

        return {
            "ok": True,
            "skipped": False,
            "start_zen": start_zen,
            "end_zen": end_zen,
            "total_deposited": total_deposited,
            "deposited_by_vault": deposited_by_vault,
            "all_vaults_full": all_vaults_full,
            "last_vault": last_vault,
        }
    finally:
        # Đóng cửa sổ Kho đồ sạch (KHÔNG đổi lại về thùng 0) để nhân vật đi train tiếp
        if wh_opened and hasattr(core, "close_warehouse_window"):
            try:
                core.close_warehouse_window()
            except Exception:
                pass
            _sleep_cancelable(0.3, stop_event)
