#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MEGAMU Inventory Auto-Sorter — Phương án 1 (Sắp xếp theo Nhóm Vật Phẩm + 2D Bin-Packing)
========================================================================================
Sắp xếp lại túi đồ nhân vật gọn gàng, chuẩn kích thước 2D (1x1, 1x2, 2x2, 2x3, 2x4)
và tuyệt đối không lệch đồ (anti-desync) trên MEGAMU:

  Thứ tự nhóm (Phương án 1):
    0. 💎 Ngọc (Jewels: Bless, Soul, Chaos, Life, Creation, Guardian, Harmony, Gemstone...)
    1. 🧿 Bùa (Talismans: Talisman of Luck 7221, Chaos Assembly 7264, Elemental...)
    2. 🎟️ Vé & Hộp Sự Kiện (Mirror, Devil Square, Blood Castle, Box of Kundun/Luck, Ribbon...)
    3. 🧪 Bình Máu / Mana / Buff (HP/MP/SD/AG Potions, Antidote, Apple, Town Portal...)
    4. ⚔️ Trang bị (Vũ khí → Khiên → Giáp [Mũ/Áo/Quần/Tay/Chân] → Cánh → Ring/Pendant/Pet)
    5. 📦 Đồ nhiệm vụ & Khác

  Cơ chế an toàn 3 lớp:
    - Lớp 1 (Dry-Run 2D Planner): Mô phỏng 100% lưới 8x8 (Main 12..75) và 8x4 (Ext1 76..107,
      Ext2 108..139) trước khi bắn bất kỳ gói C3:24 nào. Tự động giải vòng khóa (cycle breaking)
      bằng cách dời tạm vật phẩm chặn ra vùng trống xa nhất, tránh tuyệt đối hoán đổi đè nhau
      và tránh tự đè lên footprint cũ (self-overlap).
    - Lớp 2 (Verify Replay): Chạy kiểm chứng lại toàn bộ chuỗi nước đi trên lưới ảo trước khi
      thực thi thật (đảm bảo mọi ô đích trống 100%, không mất bất kỳ vật phẩm nào).
    - Lớp 3 (RAM-Verified Step): Thực thi từng gói C3:24 bằng con trỏ tươi mới và chờ RAM xác
      nhận (fromSlot == NULL && toSlot != NULL) trước khi đi bước tiếp theo. Nếu server từ chối
      bất kỳ bước nào sẽ dừng ngay lập tức.
"""

import copy
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple


# Định nghĩa lưới túi đồ chuẩn MU Online / MEGAMU (không bao giờ đụng Wear 0..11 & Shop 204..235)
@dataclass(frozen=True)
class GridPage:
    key: str
    label: str
    start_slot: int
    cols: int
    rows: int

    @property
    def size(self) -> int:
        return self.cols * self.rows

    @property
    def end_slot(self) -> int:
        return self.start_slot + self.size  # exclusive

    def contains(self, slot: int) -> bool:
        return self.start_slot <= slot < self.end_slot

    def slot_to_rc(self, slot: int) -> Tuple[int, int]:
        rel = slot - self.start_slot
        return rel // self.cols, rel % self.cols

    def rc_to_slot(self, r: int, c: int) -> int:
        return self.start_slot + r * self.cols + c

    def footprint(self, slot: int, w: int, h: int) -> Optional[Tuple[int, ...]]:
        if not self.contains(slot):
            return None
        r, c = self.slot_to_rc(slot)
        if r < 0 or c < 0 or (c + w) > self.cols or (r + h) > self.rows:
            return None
        cells = []
        for dr in range(h):
            for dc in range(w):
                cells.append(self.rc_to_slot(r + dr, c + dc))
        return tuple(cells)


PAGE_MAIN = GridPage("main", "Túi chính", 12, 8, 8)         # 12..75  (64 ô)
PAGE_EXT1 = GridPage("ext1", "Túi mở rộng 1", 76, 8, 4)     # 76..107 (32 ô)
PAGE_EXT2 = GridPage("ext2", "Túi mở rộng 2", 108, 8, 4)    # 108..139 (32 ô)
ALL_INV_PAGES: Tuple[GridPage, ...] = (PAGE_MAIN, PAGE_EXT1, PAGE_EXT2)


GROUP_NAMES: Dict[int, str] = {
    0: "💎 Ngọc",
    1: "🧿 Bùa",
    2: "🎟️ Vé & Hộp",
    3: "🧪 Bình & Buff",
    4: "⚔️ Trang bị",
    5: "📦 Khác",
}

# Các Item ID chuẩn thuộc nhóm Ngọc / Bùa / Bình
JEWEL_SECTION14_TYPES = {13, 14, 16, 22, 31, 41, 42, 43, 44, 112, 160, 161, 244, 245, 246}
JEWEL_SECTION12_TYPES = {15, 30, 31, 136, 137, 138, 139, 140, 141, 142, 143}
TALISMAN_IDS = {7221, 7264, 7357, 7358}
POTION_SECTION14_TYPES = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 35, 36, 37, 38, 39, 40, 70, 71, 72, 133}
TICKET_BOX_KEYWORDS = (
    "ticket", "mirror", "devil", "blood", "cloak of invisibility", "invitation",
    "illusion", "kalima", "lost map", "symbol of kundun", "box of", "box",
    "chest", "gift", "ribbon", "chocolate", "candy", "firecracker", "star of",
    "medal", "heart of love", "seal", "scroll of", "dimensional", "gaion", "secromicon",
)
POTION_KEYWORDS = (
    "potion", "antidote", "apple", "alcohol", "ale", "remedy", "town portal",
    "elixir", "complex", "sd potion", "ag potion",
)

DEFAULT_INVENTORY_SORT_CONFIG: Dict[str, Any] = {
    "mode": "group",             # Phương án 1: "group" (Theo nhóm vật phẩm)
    "scope": "per_page",         # "main_only" | "per_page" | "combined"
    "auto_stack_first": True,    # Tự động gom chồng Ngọc & Bùa trước khi xếp
    "pause_helper": True,        # Tạm tắt MuHelper trong lúc sắp xếp để tránh xung đột
    "step_timeout_ms": 800,      # Thời gian tối đa chờ RAM xác nhận mỗi bước C3:24
}


class InventorySortConfigManager:
    """Lưu & đọc cấu hình Sắp xếp túi đồ tại config/inventory_sort_config.json."""

    def __init__(self, base_dir: Path):
        self.config_path = Path(base_dir) / "config" / "inventory_sort_config.json"

    def load(self) -> Dict[str, Any]:
        cfg = copy.deepcopy(DEFAULT_INVENTORY_SORT_CONFIG)
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    cfg.update(data)
            except Exception:
                pass
        scope = str(cfg.get("scope", "per_page")).strip().lower()
        if scope not in ("main_only", "per_page", "combined"):
            scope = "per_page"
        cfg["mode"] = "group"
        cfg["scope"] = scope
        cfg["auto_stack_first"] = bool(cfg.get("auto_stack_first", True))
        cfg["pause_helper"] = bool(cfg.get("pause_helper", True))
        cfg["step_timeout_ms"] = max(250, min(3000, int(cfg.get("step_timeout_ms", 800) or 800)))
        return cfg

    def save(self, cfg: Dict[str, Any]) -> bool:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            merged = copy.deepcopy(DEFAULT_INVENTORY_SORT_CONFIG)
            if isinstance(cfg, dict):
                merged.update(cfg)
            scope = str(merged.get("scope", "per_page")).strip().lower()
            if scope not in ("main_only", "per_page", "combined"):
                scope = "per_page"
            merged["mode"] = "group"
            merged["scope"] = scope
            merged["auto_stack_first"] = bool(merged.get("auto_stack_first", True))
            merged["pause_helper"] = bool(merged.get("pause_helper", True))
            merged["step_timeout_ms"] = max(250, min(3000, int(merged.get("step_timeout_ms", 800) or 800)))
            self.config_path.write_text(
                json.dumps(merged, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return True
        except Exception:
            return False


def classify_sort_group(item: Dict[str, Any]) -> Tuple[int, int]:
    """
    Phân loại vật phẩm theo Phương án 1 -> trả về (group_id, sub_group_id):
      0: 💎 Ngọc (Jewels)
      1: 🧿 Bùa (Talismans)
      2: 🎟️ Vé & Hộp Sự Kiện
      3: 🧪 Bình Máu / Mana / Buff
      4: ⚔️ Trang bị (sub 0=Vũ khí, 1=Khiên, 2=Giáp, 3=Cánh, 4=Ring/Pend/Pet)
      5: 📦 Đồ nhiệm vụ & Khác
    """
    idx = int(item.get("id", -1) or -1)
    sec = idx // 512 if idx >= 0 else -1
    itype = idx % 512 if idx >= 0 else -1
    nm = str(item.get("name") or "").lower()

    # 1. Bùa (Talisman) — kiểm tra trước Ngọc để tránh Talisman of Chaos Assembly dính "chaos"
    if idx in TALISMAN_IDS or "talisman" in nm or "chaos assembly" in nm:
        sub = 0 if idx == 7221 else (1 if idx == 7264 else 2)
        return 1, sub

    # 2. Ngọc (Jewels)
    if (
        (sec == 14 and itype in JEWEL_SECTION14_TYPES)
        or (sec == 12 and itype in JEWEL_SECTION12_TYPES)
        or "jewel of" in nm
        or "gemstone" in nm
    ):
        return 0, idx

    # 3. Vé & Hộp Sự Kiện
    if any(kw in nm for kw in TICKET_BOX_KEYWORDS):
        return 2, sec

    # 4. Bình Máu / Mana / Buff
    if (sec == 14 and itype in POTION_SECTION14_TYPES) or any(kw in nm for kw in POTION_KEYWORDS):
        return 3, itype

    # 5. Trang bị (Vũ khí -> Khiên -> Giáp -> Cánh -> Ring/Pendant/Pet)
    if 0 <= sec <= 5:
        return 4, sec          # Vũ khí
    if sec == 6:
        return 4, 10           # Khiên
    if 7 <= sec <= 11:
        return 4, 20 + (sec - 7)  # Mũ -> Áo -> Quần -> Tay -> Chân
    if sec == 12:
        return 4, 30           # Cánh / Áo choàng / Ngọc skill
    if sec == 13:
        return 4, 40           # Ring / Pendant / Pet / Mount

    # 6. Đồ nhiệm vụ & Khác
    return 5, sec


def sort_key_method1(item: Dict[str, Any]) -> Tuple[Any, ...]:
    """Khóa sắp xếp chuẩn Phương án 1."""
    grp, sub = classify_sort_group(item)
    w = max(1, min(4, int(item.get("w", 1) or 1)))
    h = max(1, min(4, int(item.get("h", 1) or 1)))
    idx = int(item.get("id", 0) or 0)
    lvl = int(item.get("level", 0) or 0)
    cnt = int(item.get("count", 1) or 1)
    slot = int(item.get("slot", 0) or 0)
    return (grp, sub, idx, -lvl, -cnt, -(w * h), slot)


def _find_page_for_slot(slot: int, pages: Sequence[GridPage]) -> Optional[GridPage]:
    for pg in pages:
        if pg.contains(slot):
            return pg
    return None


def _all_footprints_for_item(w: int, h: int, pages: Sequence[GridPage]) -> List[Tuple[int, Tuple[int, ...]]]:
    res: List[Tuple[int, Tuple[int, ...]]] = []
    for pg in pages:
        for r in range(pg.rows - h + 1):
            for c in range(pg.cols - w + 1):
                sl = pg.rc_to_slot(r, c)
                fp = pg.footprint(sl, w, h)
                if fp is not None:
                    res.append((sl, fp))
    return res


def _try_pack_order(
    ordered_items: Sequence[Dict[str, Any]],
    pages: Sequence[GridPage],
) -> Optional[Dict[int, int]]:
    """
    Thử đặt từng item vào ô Top-Left đầu tiên vừa khít trên `pages`.
    Trả về mapping `{item_uid: target_slot}` hoặc `None` nếu có món không đặt vừa.
    """
    occupied: Set[int] = set()
    placement: Dict[int, int] = {}

    for it in ordered_items:
        uid = int(it["uid"])
        w = max(1, min(4, int(it.get("w", 1) or 1)))
        h = max(1, min(4, int(it.get("h", 1) or 1)))
        placed_slot: Optional[int] = None
        for pg in pages:
            for r in range(pg.rows - h + 1):
                for c in range(pg.cols - w + 1):
                    sl = pg.rc_to_slot(r, c)
                    fp = pg.footprint(sl, w, h)
                    if fp is not None and not any(cell in occupied for cell in fp):
                        placed_slot = sl
                        occupied.update(fp)
                        break
                if placed_slot is not None:
                    break
            if placed_slot is not None:
                break
        if placed_slot is None:
            return None
        placement[uid] = placed_slot

    return placement


def plan_target_layout(
    items: Sequence[Dict[str, Any]],
    pages: Sequence[GridPage],
) -> Tuple[Optional[Dict[int, int]], str]:
    """
    Tính toán bố cục đích tối ưu theo Phương án 1 (có fallback chống phân mảnh 2D):
      1. Thứ tự chuẩn Phương án 1 (strict_group)
      2. Trong mỗi nhóm đặt đồ lớn trước (group_big_first)
      3. Đặt đồ diện tích lớn nhất trước, tie-break theo Phương án 1 (area_fallback)
    """
    if not items:
        return {}, "empty"

    # Chiến lược 1: Đúng chuẩn Phương án 1
    ord1 = sorted(items, key=sort_key_method1)
    p1 = _try_pack_order(ord1, pages)
    if p1 is not None:
        return p1, "strict_group"

    # Chiến lược 2: Giữ nguyên thứ tự nhóm Phương án 1, trong từng nhóm đặt đồ lớn trước
    def _key_group_big(it: Dict[str, Any]):
        grp, sub = classify_sort_group(it)
        w = max(1, min(4, int(it.get("w", 1) or 1)))
        h = max(1, min(4, int(it.get("h", 1) or 1)))
        return (grp, -(w * h), -h, -w, sub, int(it.get("id", 0) or 0), -int(it.get("level", 0) or 0), int(it.get("slot", 0) or 0))

    ord2 = sorted(items, key=_key_group_big)
    p2 = _try_pack_order(ord2, pages)
    if p2 is not None:
        return p2, "group_big_first"

    # Chiến lược 3: Fallback diện tích lớn trước để chống phân mảnh khi túi rất chật
    def _key_area_first(it: Dict[str, Any]):
        w = max(1, min(4, int(it.get("w", 1) or 1)))
        h = max(1, min(4, int(it.get("h", 1) or 1)))
        grp, sub = classify_sort_group(it)
        return (-(w * h), -h, -w, grp, sub, int(it.get("id", 0) or 0), int(it.get("slot", 0) or 0))

    ord3 = sorted(items, key=_key_area_first)
    p3 = _try_pack_order(ord3, pages)
    if p3 is not None:
        return p3, "area_fallback"

    return None, "no_fit"


def _build_cell_owner(
    cur_pos: Dict[int, int],
    item_by_uid: Dict[int, Dict[str, Any]],
    pages: Sequence[GridPage],
) -> Dict[int, int]:
    cell_owner: Dict[int, int] = {}
    for uid, sl in cur_pos.items():
        it = item_by_uid[uid]
        pg = _find_page_for_slot(sl, pages)
        if pg is None:
            continue
        fp = pg.footprint(sl, int(it["w"]), int(it["h"]))
        if fp is None:
            continue
        for c in fp:
            cell_owner[c] = uid
    return cell_owner


def _find_scratch_slot(
    uid: int,
    item_by_uid: Dict[int, Dict[str, Any]],
    cur_pos: Dict[int, int],
    cell_owner: Dict[int, int],
    avoid_cells: Set[int],
    pages: Sequence[GridPage],
    recent_slots: Set[int],
) -> Optional[int]:
    """
    Tìm ô trống tạm an toàn (không đè lên bất kỳ vật phẩm nào, không đè footprint cũ của `uid`,
    và ưu tiên ô nằm ngoài `avoid_cells`, ưu tiên góc cuối/xa nhất).
    """
    it = item_by_uid[uid]
    w, h = int(it["w"]), int(it["h"])
    c_sl = cur_pos[uid]

    candidates_clean: List[Tuple[int, int]] = []
    candidates_any: List[Tuple[int, int]] = []

    for p_idx, pg in enumerate(pages):
        for r in range(pg.rows - h + 1):
            for c in range(pg.cols - w + 1):
                sl = pg.rc_to_slot(r, c)
                if sl == c_sl:
                    continue
                fp = pg.footprint(sl, w, h)
                if fp is None:
                    continue
                # Tuyệt đối phải 100% trống (không đè lên chính footprint cũ lẫn món khác)
                if any(cell in cell_owner for cell in fp):
                    continue
                overlap_avoid = sum(1 for cell in fp if cell in avoid_cells)
                # Ưu tiên trang cuối, hàng cuối, cột phải, và tránh slot vừa đứng
                penalty = 10000 if sl in recent_slots else 0
                score = p_idx * 1000 + r * 30 + c - penalty
                if overlap_avoid == 0:
                    candidates_clean.append((score, sl))
                else:
                    candidates_any.append((score - overlap_avoid * 500, sl))

    if candidates_clean:
        candidates_clean.sort(key=lambda x: x[0], reverse=True)
        return candidates_clean[0][1]
    if candidates_any:
        candidates_any.sort(key=lambda x: x[0], reverse=True)
        return candidates_any[0][1]
    return None


def verify_move_plan(
    initial_items: Sequence[Dict[str, Any]],
    target_slots: Dict[int, int],
    moves: Sequence[Tuple[int, int]],
    pages: Sequence[GridPage],
    disallow_self_overlap: bool = True,
) -> Tuple[bool, str]:
    """
    Mô phỏng lại toàn bộ chuỗi nước đi `moves = [(from_slot, to_slot), ...]` từ trạng thái ban đầu.
    Xác minh:
      - Mọi bước đều xuất phát từ 1 vật phẩm sống thật.
      - Vùng đích W×H hoàn toàn nằm trong trang hợp lệ và 100% trống (không va chạm & không self-overlap).
      - Kết thúc: 100% vật phẩm đều ở đúng `target_slots[uid]` và không bị thất lạc món nào.
    """
    item_by_uid = {int(it["uid"]): it for it in initial_items}
    cur_pos: Dict[int, int] = {int(it["uid"]): int(it["slot"]) for it in initial_items}
    slot_to_uid: Dict[int, int] = {int(it["slot"]): int(it["uid"]) for it in initial_items}

    for step_idx, (src, dst) in enumerate(moves):
        if src not in slot_to_uid:
            return False, f"step {step_idx}: no item at src slot {src}"
        uid = slot_to_uid[src]
        it = item_by_uid[uid]
        w, h = int(it["w"]), int(it["h"])

        dst_pg = _find_page_for_slot(dst, pages)
        if dst_pg is None:
            return False, f"step {step_idx}: dst slot {dst} out of allowed pages"
        dst_fp = dst_pg.footprint(dst, w, h)
        if dst_fp is None:
            return False, f"step {step_idx}: item {w}x{h} out of bounds at dst {dst}"

        cell_owner = _build_cell_owner(cur_pos, item_by_uid, pages)
        for cell in dst_fp:
            owner = cell_owner.get(cell)
            if owner is not None:
                if owner == uid and not disallow_self_overlap:
                    continue
                return False, f"step {step_idx}: dst cell {cell} occupied by uid {owner} (moving uid {uid} {src}->{dst})"

        del slot_to_uid[src]
        cur_pos[uid] = dst
        slot_to_uid[dst] = uid

    for uid, want_sl in target_slots.items():
        if cur_pos.get(uid) != want_sl:
            return False, f"final mismatch for uid {uid}: got {cur_pos.get(uid)}, expected {want_sl}"

    return True, "ok"


def plan_relocation_moves(
    items: Sequence[Dict[str, Any]],
    target_slots: Dict[int, int],
    pages: Sequence[GridPage],
    max_moves: int = 260,
) -> Tuple[bool, List[Tuple[int, int]], str]:
    """
    Lập lịch chuỗi di chuyển `[(from_slot, to_slot), ...]` không deadlock & không hoán đổi đè nhau
    để đưa toàn bộ `items` từ vị trí hiện tại về `target_slots`.
    """
    if not items:
        return True, [], "empty"

    item_by_uid = {int(it["uid"]): it for it in items}
    cur_pos: Dict[int, int] = {int(it["uid"]): int(it["slot"]) for it in items}
    moves: List[Tuple[int, int]] = []
    recent_history: Dict[int, Set[int]] = {uid: set() for uid in item_by_uid}

    def _is_done() -> bool:
        return all(cur_pos[u] == target_slots[u] for u in item_by_uid)

    def _do_move(uid: int, dst: int):
        src = cur_pos[uid]
        moves.append((src, dst))
        recent_history[uid].add(src)
        if len(recent_history[uid]) > 4:
            recent_history[uid].clear()
            recent_history[uid].add(src)
        cur_pos[uid] = dst

    def _target_fp(uid: int) -> Tuple[int, ...]:
        dst = target_slots[uid]
        pg = _find_page_for_slot(dst, pages)
        assert pg is not None
        fp = pg.footprint(dst, int(item_by_uid[uid]["w"]), int(item_by_uid[uid]["h"]))
        assert fp is not None
        return fp

    stuck_rounds = 0
    while not _is_done():
        if len(moves) >= max_moves:
            return False, [], "max_moves_exceeded"

        cell_owner = _build_cell_owner(cur_pos, item_by_uid, pages)

        # 1. Direct pass: mọi món có vùng đích 100% trống (không overlap với bất kỳ ai, kể cả chính mình)
        moved_direct = False
        misplaced = [u for u in item_by_uid if cur_pos[u] != target_slots[u]]
        # Ưu tiên đưa đồ lớn về đích trước ngay khi đích trống
        misplaced.sort(
            key=lambda u: (-(int(item_by_uid[u]["w"]) * int(item_by_uid[u]["h"])), target_slots[u])
        )
        for uid in misplaced:
            tfp = _target_fp(uid)
            if not any(c in cell_owner for c in tfp):
                _do_move(uid, target_slots[uid])
                moved_direct = True
                stuck_rounds = 0
                break
        if moved_direct:
            continue

        # 2. Cycle-breaking / Blocker Eviction: tìm món misplaced và dời 1 blocker ra chỗ trống tạm
        evicted = False
        # Sắp xếp ứng viên theo: ít blocker nhất -> đồ lớn hơn -> target slot nhỏ hơn
        candidates = []
        for uid in misplaced:
            tfp = _target_fp(uid)
            blockers = sorted({cell_owner[c] for c in tfp if c in cell_owner})
            candidates.append((len(blockers), -(int(item_by_uid[uid]["w"]) * int(item_by_uid[uid]["h"])), target_slots[uid], uid, blockers, set(tfp)))
        candidates.sort(key=lambda x: (x[0], x[1], x[2]))

        for _nb, _neg_area, _tsl, target_uid, blockers, tfp_set in candidates:
            # Ưu tiên dời blocker nhỏ nhất (dễ tìm chỗ trống tạm nhất) và chưa ở đúng đích
            blockers_sorted = sorted(
                blockers,
                key=lambda b: (
                    cur_pos[b] == target_slots[b],
                    int(item_by_uid[b]["w"]) * int(item_by_uid[b]["h"]),
                    -cur_pos[b],
                ),
            )
            for b_uid in blockers_sorted:
                scratch = _find_scratch_slot(
                    b_uid,
                    item_by_uid,
                    cur_pos,
                    cell_owner,
                    avoid_cells=tfp_set,
                    pages=pages,
                    recent_slots=recent_history[b_uid],
                )
                if scratch is not None:
                    _do_move(b_uid, scratch)
                    evicted = True
                    stuck_rounds = 0
                    break
            if evicted:
                break

        if evicted:
            continue

        # 3. Evacuation pass: nếu blocker quá to (vd 2x3/2x4) không vừa ô trống lẻ nào,
        # thử dời 1 món nhỏ đang chiếm ô cạnh vùng trống (ưu tiên món 1x1 / 1x2) để hợp nhất ô trống lớn!
        small_moved = False
        small_uids = sorted(
            item_by_uid.keys(),
            key=lambda u: (int(item_by_uid[u]["w"]) * int(item_by_uid[u]["h"]), cur_pos[u] == target_slots[u], cur_pos[u]),
        )
        for s_uid in small_uids:
            # Tránh dời vòng lặp vô tận
            scratch = _find_scratch_slot(
                s_uid,
                item_by_uid,
                cur_pos,
                cell_owner,
                avoid_cells=set(),
                pages=pages,
                recent_slots=recent_history[s_uid],
            )
            if scratch is not None and scratch != cur_pos[s_uid]:
                _do_move(s_uid, scratch)
                small_moved = True
                stuck_rounds += 1
                break

        if not small_moved or stuck_rounds >= 24:
            return False, [], "insufficient_free_space_for_2d_rotation"

    ok_v, reason_v = verify_move_plan(items, target_slots, moves, pages, disallow_self_overlap=True)
    if not ok_v:
        return False, [], f"verify_failed: {reason_v}"
    return True, moves, "ok"


def _normalize_snapshot_items(raw_items: Sequence[Dict[str, Any]], pages: Sequence[GridPage]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    uid_seq = 1
    for raw in raw_items or []:
        sl = int(raw.get("slot", -1) or -1)
        pg = _find_page_for_slot(sl, pages)
        if pg is None:
            continue
        w = max(1, min(4, int(raw.get("w", 1) or 1)))
        h = max(1, min(4, int(raw.get("h", 1) or 1)))
        if pg.footprint(sl, w, h) is None:
            # Nếu w/h đọc lỗi vượt biên -> kẹp an toàn về 1x1
            w, h = 1, 1
        item_copy = dict(raw)
        item_copy["uid"] = uid_seq
        item_copy["slot"] = sl
        item_copy["w"] = w
        item_copy["h"] = h
        out.append(item_copy)
        uid_seq += 1
    return out


def plan_inventory_sort(
    snapshot: Dict[str, Any],
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Lập toàn bộ kế hoạch sắp xếp túi đồ (Dry-Run 100% trên bộ nhớ ảo) theo Phương án 1.
    Trả về `{ok, already_sorted, moves, item_count, strategy, pages_used, group_counts, error}`.
    """
    conf = copy.deepcopy(DEFAULT_INVENTORY_SORT_CONFIG)
    if isinstance(cfg, dict):
        conf.update(cfg)

    if not snapshot or not snapshot.get("ok"):
        return {"ok": False, "error": (snapshot or {}).get("error", "invalid_snapshot"), "moves": []}

    scope = str(conf.get("scope", "per_page")).strip().lower()
    ext_count = max(0, min(2, int(snapshot.get("extCount", 0) or 0)))

    active_pages: List[GridPage] = [PAGE_MAIN]
    if scope != "main_only":
        if ext_count >= 1:
            active_pages.append(PAGE_EXT1)
        if ext_count >= 2:
            active_pages.append(PAGE_EXT2)

    raw_items = snapshot.get("items") or []
    all_moves: List[Tuple[int, int]] = []
    strategies: List[str] = []
    total_items = 0
    group_counts: Dict[str, int] = {}

    # Đếm thống kê theo nhóm
    for it in _normalize_snapshot_items(raw_items, active_pages):
        g_id, _ = classify_sort_group(it)
        g_lbl = GROUP_NAMES.get(g_id, "📦 Khác")
        group_counts[g_lbl] = group_counts.get(g_lbl, 0) + 1

    if scope == "combined" and len(active_pages) > 1:
        items_norm = _normalize_snapshot_items(raw_items, active_pages)
        total_items = len(items_norm)
        target_slots, strat = plan_target_layout(items_norm, active_pages)
        if target_slots is None:
            return {"ok": False, "error": "không tìm được bố cục 2D vừa khít", "moves": [], "item_count": total_items}
        ok_m, moves, reason = plan_relocation_moves(items_norm, target_slots, active_pages)
        if not ok_m:
            return {
                "ok": False,
                "error": f"Túi quá đầy để xoay đồ lớn ({reason}). Hãy dọn bớt vài ô trống rồi thử lại.",
                "moves": [],
                "item_count": total_items,
            }
        all_moves.extend(moves)
        strategies.append(f"combined:{strat}")
    else:
        # Xếp riêng từng trang (main_only hoặc per_page) — không làm trộn đồ giữa các trang mở rộng
        for pg in active_pages:
            pg_items = _normalize_snapshot_items(raw_items, [pg])
            total_items += len(pg_items)
            if not pg_items:
                continue
            target_slots, strat = plan_target_layout(pg_items, [pg])
            if target_slots is None:
                return {"ok": False, "error": f"{pg.label}: không tìm được bố cục 2D hợp lệ", "moves": [], "item_count": total_items}
            ok_m, moves, reason = plan_relocation_moves(pg_items, target_slots, [pg])
            if not ok_m:
                return {
                    "ok": False,
                    "error": f"{pg.label} quá đầy để xoay đồ lớn ({reason}). Hãy chừa thêm ô trống rồi thử lại.",
                    "moves": [],
                    "item_count": total_items,
                }
            all_moves.extend(moves)
            strategies.append(f"{pg.key}:{strat}")

    return {
        "ok": True,
        "already_sorted": len(all_moves) == 0,
        "moves": all_moves,
        "move_count": len(all_moves),
        "item_count": total_items,
        "ext_count": ext_count,
        "pages_used": [p.label for p in active_pages],
        "strategy": ", ".join(strategies) or "empty",
        "group_counts": group_counts,
    }


def format_sort_preview(plan: Dict[str, Any]) -> str:
    """Tạo chuỗi mô tả gọn đẹp kết quả Dry-Run để hiển thị trên UI."""
    if not plan or not plan.get("ok"):
        return f"❌ Không thể lập kế hoạch sắp xếp: {(plan or {}).get('error', 'unknown')}"
    gc = plan.get("group_counts") or {}
    grp_str = " · ".join(f"{k}: {v}" for k, v in gc.items()) if gc else "Túi trống"
    pages_str = ", ".join(plan.get("pages_used") or [])
    if plan.get("already_sorted"):
        return f"✅ Túi đồ ({pages_str}) đã gọn gàng đúng thứ tự Phương án 1 ({plan.get('item_count', 0)} món · 0 bước di chuyển).\n{grp_str}"
    return (
        f"🗂️ Sẵn sàng sắp xếp {plan.get('item_count', 0)} món trên [{pages_str}] "
        f"trong {plan.get('move_count', 0)} bước C3:24 (đã kiểm chứng 100% không va chạm).\n{grp_str}"
    )


def execute_inventory_sort(
    eng: Any,
    cfg: Optional[Dict[str, Any]] = None,
    stop_event: Optional[threading.Event] = None,
    log_cb: Optional[Callable[[str, str], None]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Thực thi trọn quy trình Sắp xếp túi đồ (Phương án 1):
      1. Kiểm tra an toàn (engine ready, không mở Trade/ChaosBox/PersonalShop).
      2. Tạm tắt MuHelper (nếu bật).
      3. Tự động gom chồng Ngọc & Bùa (nếu bật `auto_stack_first`).
      4. Đọc lưới túi đồ từ RAM -> lập kế hoạch 2D + kiểm chứng replay 100%.
      5. Thực thi từng bước `move_inventory_slot_verified(src, dst)` chờ RAM xác nhận.
    """
    conf = copy.deepcopy(DEFAULT_INVENTORY_SORT_CONFIG)
    if isinstance(cfg, dict):
        conf.update(cfg)

    def _log(m: str, lv: str = "INFO"):
        if log_cb:
            try:
                log_cb(m, lv)
            except Exception:
                pass

    def _st(t: str):
        if status_cb:
            try:
                status_cb(t)
            except Exception:
                pass

    if not eng or not getattr(eng, "is_ready", False):
        return {"ok": False, "moved": 0, "reason": "engine_not_ready"}

    _st("KIỂM TRA TÚI ĐỒ")
    if conf.get("pause_helper", True):
        try:
            eng.stop_helper()
        except Exception:
            pass

    # 1. Gom chồng trước khi sắp xếp (nếu bật) để tối ưu ô trống
    stacked_total = 0
    if conf.get("auto_stack_first", True):
        _st("GOM CHỒNG TRƯỚC XẾP")
        if hasattr(eng, "auto_stack_jewels"):
            try:
                r_j = eng.auto_stack_jewels() or {}
                stacked_total += int(r_j.get("moved", 0) or 0)
            except Exception:
                pass
        if hasattr(eng, "stack_talismans"):
            try:
                r_t = eng.stack_talismans(True, True) or {}
                stacked_total += int(r_t.get("moved", 0) or 0)
            except Exception:
                pass
        if stacked_total > 0:
            _log(f"💎 [Xếp Túi] Đã tự động gom chồng {stacked_total} lượt Ngọc/Bùa trước khi sắp xếp.", "INFO")
            time.sleep(0.35)

    # 2. Quét lưới 2D hiện tại trong RAM
    snap = eng.get_inventory_grid_snapshot() if hasattr(eng, "get_inventory_grid_snapshot") else {"ok": False, "error": "rpc_missing"}
    if not snap.get("ok"):
        _log(f"❌ [Xếp Túi] Không đọc được túi đồ từ RAM: {snap.get('error', 'unknown')}", "ERROR")
        return {"ok": False, "moved": 0, "reason": "snapshot_failed", "detail": snap}

    if snap.get("unsafeWindowOpen"):
        blk = snap.get("unsafeReason", "Trade/ChaosBox/Shop")
        _log(f"⚠️ [Xếp Túi] Đang mở cửa sổ {blk} — tạm hủy để đảm bảo an toàn vật phẩm!", "WARN")
        return {"ok": False, "moved": 0, "reason": "unsafe_window_open", "unsafeReason": blk}

    # 3. Lập kế hoạch 2D & kiểm chứng mô phỏng
    plan = plan_inventory_sort(snap, conf)
    if not plan.get("ok"):
        _log(f"⚠️ [Xếp Túi] {plan.get('error', 'Lỗi lập kế hoạch')}", "WARN")
        return {"ok": False, "moved": 0, "reason": "plan_failed", "error": plan.get("error")}

    if plan.get("already_sorted"):
        _log(f"✅ [Xếp Túi] Túi đồ ({plan.get('item_count', 0)} món) đã gọn gàng đúng thứ tự Phương án 1!", "SUCCESS")
        return {
            "ok": True,
            "already_sorted": True,
            "moved": 0,
            "stacked": stacked_total,
            "item_count": plan.get("item_count", 0),
            "plan": plan,
        }

    moves: List[Tuple[int, int]] = plan["moves"]
    step_timeout_ms = int(conf.get("step_timeout_ms", 800) or 800)
    _log(
        f"🗂️ [Xếp Túi] Bắt đầu sắp xếp {plan.get('item_count', 0)} món theo Phương án 1 "
        f"({len(moves)} bước C3:24 đã kiểm chứng 2D)...",
        "INFO",
    )

    executed = 0
    for idx, (src, dst) in enumerate(moves, 1):
        if stop_event is not None and stop_event.is_set():
            _log(f"⏹ [Xếp Túi] Đã dừng theo yêu cầu sau {executed}/{len(moves)} bước.", "WARN")
            return {"ok": False, "moved": executed, "total_planned": len(moves), "reason": "stopped"}

        _st(f"XẾP TÚI ({idx}/{len(moves)})")
        res = eng.move_inventory_slot_verified(int(src), int(dst), step_timeout_ms)
        if not (res and res.get("ok") and res.get("moved")):
            err = (res or {}).get("reason") or (res or {}).get("error") or "move_rejected"
            _log(
                f"⚠️ [Xếp Túi] Dừng an toàn tại bước {idx}/{len(moves)} (ô {src} ➔ {dst}): {err}. "
                f"Đã hoàn tất {executed} bước hợp lệ.",
                "WARN",
            )
            return {
                "ok": False,
                "moved": executed,
                "total_planned": len(moves),
                "stacked": stacked_total,
                "reason": err,
                "failed_step": (src, dst),
            }
        executed += 1

    _log(
        f"✅ [Xếp Túi] Hoàn tất 100%! Đã sắp xếp {plan.get('item_count', 0)} vật phẩm "
        f"qua {executed} bước (gom chồng: {stacked_total}).",
        "SUCCESS",
    )
    return {
        "ok": True,
        "already_sorted": False,
        "moved": executed,
        "total_planned": len(moves),
        "stacked": stacked_total,
        "item_count": plan.get("item_count", 0),
        "plan": plan,
    }
