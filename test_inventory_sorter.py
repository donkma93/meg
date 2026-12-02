#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit & Integration Tests cho Inventory Auto-Sorter — Phương án 1 (meg_inventory_sorter + meg_direct_engine + Qt6 UI).
"""

import re
import tempfile
import unittest
from pathlib import Path

import meg_inventory_sorter as mis

BASE_DIR = Path(__file__).resolve().parent


class StrictFake2DInventoryEngine:
    """
    Mô phỏng nghiêm ngặt máy chủ MU Online 2D Inventory (C3:24):
    - Từ chối ngay lập tức nếu ô nguồn rỗng, ô đích nằm ngoài biên, hoặc bất kỳ ô W×H đích nào
      đang bị chiếm bởi vật phẩm khác HOẶC chính footprint cũ của vật phẩm đang di chuyển (no self-overlap!).
    """

    def __init__(self, items, ext_count: int = 1, unsafe_open: bool = False, fail_at_step: int = -1):
        self.is_ready = True
        self.ext_count = ext_count
        self.unsafe_open = unsafe_open
        self.fail_at_step = fail_at_step
        self.items = [dict(it) for it in items]
        self.moves_executed = []
        self.stopped_helper = False
        self.stack_called = 0

    def _pages(self):
        pgs = [mis.PAGE_MAIN]
        if self.ext_count >= 1:
            pgs.append(mis.PAGE_EXT1)
        if self.ext_count >= 2:
            pgs.append(mis.PAGE_EXT2)
        return pgs

    def stop_helper(self):
        self.stopped_helper = True
        return True

    def auto_stack_jewels(self):
        self.stack_called += 1
        return {"ok": True, "moved": 0}

    def stack_talismans(self, inc_luck=True, inc_chaos=True):
        self.stack_called += 1
        return {"ok": True, "moved": 0}

    def get_inventory_grid_snapshot(self):
        return {
            "ok": True,
            "extCount": self.ext_count,
            "unsafeWindowOpen": self.unsafe_open,
            "unsafeReason": "TradeWindow" if self.unsafe_open else "",
            "items": [dict(it) for it in self.items],
        }

    def move_inventory_slot_verified(self, from_slot: int, to_slot: int, timeout_ms: int = 800):
        step_no = len(self.moves_executed) + 1
        if self.fail_at_step > 0 and step_no == self.fail_at_step:
            return {"ok": False, "moved": False, "fromSlot": from_slot, "toSlot": to_slot, "reason": "server_ack_timeout"}

        pages = self._pages()
        src_item = next((it for it in self.items if it["slot"] == from_slot), None)
        if src_item is None:
            return {"ok": False, "moved": False, "reason": "src_slot_empty"}

        dst_pg = mis._find_page_for_slot(to_slot, pages)
        if dst_pg is None:
            return {"ok": False, "moved": False, "reason": "dst_out_of_pages"}
        dst_fp = dst_pg.footprint(to_slot, int(src_item["w"]), int(src_item["h"]))
        if dst_fp is None:
            return {"ok": False, "moved": False, "reason": "dst_out_of_bounds"}

        # Kiểm tra toàn bộ lưới hiện tại (cấm cả self-overlap!)
        occupied = set()
        for it in self.items:
            pg = mis._find_page_for_slot(it["slot"], pages)
            fp = pg.footprint(it["slot"], int(it["w"]), int(it["h"]))
            occupied.update(fp)

        for c in dst_fp:
            if c in occupied:
                return {"ok": False, "moved": False, "reason": f"collision_at_{c}"}

        src_item["slot"] = to_slot
        self.moves_executed.append((from_slot, to_slot))
        return {"ok": True, "moved": True, "fromSlot": from_slot, "toSlot": to_slot, "elapsedMs": 45}


class TestInventorySorterMethod1(unittest.TestCase):
    def test_01_method1_group_classification_order(self):
        bless = {"id": 14 * 512 + 13, "name": "Jewel of Bless", "w": 1, "h": 1, "level": 0, "count": 50, "slot": 40}
        t_luck = {"id": 7221, "name": "Talisman of Luck", "w": 1, "h": 1, "level": 0, "count": 5, "slot": 41}
        t_chaos = {"id": 7264, "name": "Talisman of Chaos Assembly", "w": 1, "h": 1, "level": 0, "count": 1, "slot": 42}
        ticket = {"id": 14 * 512 + 111, "name": "Mirror Dimension Ticket", "w": 1, "h": 1, "level": 0, "count": 1, "slot": 43}
        potion = {"id": 14 * 512 + 3, "name": "Large Healing Potion", "w": 1, "h": 1, "level": 0, "count": 100, "slot": 44}
        sword = {"id": 0 * 512 + 19, "name": "Divine Sword of Archangel", "w": 2, "h": 4, "level": 13, "count": 1, "slot": 45}
        shield = {"id": 6 * 512 + 14, "name": "Legendary Shield", "w": 2, "h": 2, "level": 11, "count": 1, "slot": 46}
        armor = {"id": 8 * 512 + 5, "name": "Leather Armor", "w": 2, "h": 3, "level": 9, "count": 1, "slot": 47}
        ring = {"id": 13 * 512 + 8, "name": "Ring of Ice", "w": 1, "h": 1, "level": 0, "count": 1, "slot": 48}
        misc = {"id": 15 * 512 + 1, "name": "Scroll of Meteorite", "w": 1, "h": 2, "level": 0, "count": 1, "slot": 49}

        self.assertEqual(mis.classify_sort_group(bless)[0], 0)
        self.assertEqual(mis.classify_sort_group(t_luck)[0], 1)
        self.assertEqual(mis.classify_sort_group(t_chaos)[0], 1)  # Không bị nhầm sang Jewel of Chaos (0)!
        self.assertEqual(mis.classify_sort_group(ticket)[0], 2)
        self.assertEqual(mis.classify_sort_group(potion)[0], 3)
        self.assertEqual(mis.classify_sort_group(sword)[0], 4)
        self.assertEqual(mis.classify_sort_group(shield)[0], 4)
        self.assertEqual(mis.classify_sort_group(armor)[0], 4)
        self.assertEqual(mis.classify_sort_group(ring)[0], 4)
        self.assertEqual(mis.classify_sort_group(misc)[0], 2)  # "scroll of" thuộc nhóm Vé/Scroll (2)

        ordered = sorted(
            [ring, armor, shield, sword, potion, ticket, t_chaos, t_luck, bless],
            key=mis.sort_key_method1,
        )
        names = [x["name"] for x in ordered]
        self.assertEqual(
            names,
            [
                "Jewel of Bless",
                "Talisman of Luck",
                "Talisman of Chaos Assembly",
                "Mirror Dimension Ticket",
                "Large Healing Potion",
                "Divine Sword of Archangel",
                "Legendary Shield",
                "Leather Armor",
                "Ring of Ice",
            ],
        )

    def test_02_config_manager_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = mis.InventorySortConfigManager(Path(td))
            d = mgr.load()
            self.assertEqual(d["mode"], "group")
            self.assertEqual(d["scope"], "per_page")
            self.assertTrue(d["auto_stack_first"])

            self.assertTrue(mgr.save({"scope": "combined", "auto_stack_first": False, "step_timeout_ms": 1200}))
            d2 = mgr.load()
            self.assertEqual(d2["scope"], "combined")
            self.assertFalse(d2["auto_stack_first"])
            self.assertEqual(d2["step_timeout_ms"], 1200)

    def test_03_2d_scrambled_inventory_full_execution_zero_collision(self):
        # Túi đồ lộn xộn gồm đồ 2x4, 2x3, 2x2, 1x2 và 1x1 rải khắp Main (12..75)
        scrambled = [
            {"slot": 12, "id": 0 * 512 + 19, "name": "Archangel Sword", "w": 2, "h": 4, "level": 13, "count": 1},
            {"slot": 14, "id": 8 * 512 + 10, "name": "Dragon Armor", "w": 2, "h": 3, "level": 11, "count": 1},
            {"slot": 16, "id": 7 * 512 + 10, "name": "Dragon Helm", "w": 2, "h": 2, "level": 9, "count": 1},
            {"slot": 55, "id": 14 * 512 + 13, "name": "Jewel of Bless", "w": 1, "h": 1, "level": 0, "count": 40},
            {"slot": 62, "id": 14 * 512 + 14, "name": "Jewel of Soul", "w": 1, "h": 1, "level": 0, "count": 25},
            {"slot": 70, "id": 7221, "name": "Talisman of Luck", "w": 1, "h": 1, "level": 0, "count": 8},
            {"slot": 71, "id": 7264, "name": "Talisman of Chaos Assembly", "w": 1, "h": 1, "level": 0, "count": 1},
            {"slot": 74, "id": 14 * 512 + 3, "name": "Large Healing Potion", "w": 1, "h": 1, "level": 0, "count": 100},
            {"slot": 75, "id": 14 * 512 + 111, "name": "Devil Ticket", "w": 1, "h": 1, "level": 0, "count": 1},
        ]
        eng = StrictFake2DInventoryEngine(scrambled, ext_count=0)
        res = mis.execute_inventory_sort(eng, cfg={"scope": "main_only", "auto_stack_first": True})

        self.assertTrue(res["ok"], res)
        self.assertGreater(res["moved"], 0)
        self.assertTrue(eng.stopped_helper)

        # Kiểm tra kết quả cuối cùng: Ngọc -> Bùa -> Vé -> Máu nằm ngay đầu hàng 0 (slot 12..17)
        by_slot = {it["slot"]: it["name"] for it in eng.items}
        self.assertEqual(by_slot[12], "Jewel of Bless")
        self.assertEqual(by_slot[13], "Jewel of Soul")
        self.assertEqual(by_slot[14], "Talisman of Luck")
        self.assertEqual(by_slot[15], "Talisman of Chaos Assembly")
        self.assertEqual(by_slot[16], "Devil Ticket")
        self.assertEqual(by_slot[17], "Large Healing Potion")

        # Chạy lần 2 phải báo already_sorted (0 bước di chuyển)!
        res2 = mis.execute_inventory_sort(eng, cfg={"scope": "main_only", "auto_stack_first": False})
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["already_sorted"])
        self.assertEqual(res2["moved"], 0)

    def test_04_cycle_and_self_overlap_2x3_swap_stress(self):
        # 2 áo 2x3 ở đúng vị trí đổi chỗ cho nhau (slot 12 là +9, slot 14 là +15 -> cần đổi chỗ)
        # và 1 kiếm 2x4 ở slot 13 bị dịch chuyển chồng footprint -> bắt buộc dùng ô tạm!
        items = [
            {"slot": 12, "id": 8 * 512 + 5, "name": "Armor +9", "w": 2, "h": 3, "level": 9, "count": 1},
            {"slot": 14, "id": 8 * 512 + 5, "name": "Armor +15", "w": 2, "h": 3, "level": 15, "count": 1},
            {"slot": 16, "id": 0 * 512 + 19, "name": "Sword +13", "w": 2, "h": 4, "level": 13, "count": 1},
        ]
        eng = StrictFake2DInventoryEngine(items, ext_count=0)
        res = mis.execute_inventory_sort(eng, cfg={"scope": "main_only", "auto_stack_first": False})
        self.assertTrue(res["ok"], res)
        by_slot = {it["slot"]: it["name"] for it in eng.items}
        # Vũ khí (sub 0) phải lên slot 12, Armor +15 lên slot 14, Armor +9 lên slot 16
        self.assertEqual(by_slot[12], "Sword +13")
        self.assertEqual(by_slot[14], "Armor +15")
        self.assertEqual(by_slot[16], "Armor +9")

    def test_05_combined_scope_pulls_from_ext1_into_main(self):
        items = [
            {"slot": 76, "id": 14 * 512 + 13, "name": "Jewel of Bless", "w": 1, "h": 1, "level": 0, "count": 50},
            {"slot": 12, "id": 0 * 512 + 19, "name": "Sword", "w": 2, "h": 4, "level": 13, "count": 1},
        ]
        eng = StrictFake2DInventoryEngine(items, ext_count=1)
        res = mis.execute_inventory_sort(eng, cfg={"scope": "combined", "auto_stack_first": False})
        self.assertTrue(res["ok"], res)
        by_slot = {it["slot"]: it["name"] for it in eng.items}
        self.assertEqual(by_slot[12], "Jewel of Bless")
        self.assertEqual(by_slot[13], "Sword")

    def test_06_unsafe_window_and_server_rejection_stop_safely(self):
        items = [
            {"slot": 20, "id": 14 * 512 + 13, "name": "Jewel of Bless", "w": 1, "h": 1, "level": 0, "count": 10},
        ]
        eng_unsafe = StrictFake2DInventoryEngine(items, ext_count=0, unsafe_open=True)
        r1 = mis.execute_inventory_sort(eng_unsafe, cfg={"scope": "main_only", "auto_stack_first": False})
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["reason"], "unsafe_window_open")
        self.assertEqual(eng_unsafe.moves_executed, [])

        eng_fail = StrictFake2DInventoryEngine(items, ext_count=0, fail_at_step=1)
        r2 = mis.execute_inventory_sort(eng_fail, cfg={"scope": "main_only", "auto_stack_first": False})
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["reason"], "server_ack_timeout")
        self.assertEqual(r2["moved"], 0)

    def test_07_zero_offset_leak_and_engine_exports(self):
        src = (BASE_DIR / "meg_inventory_sorter.py").read_text(encoding="utf-8")
        rvas = re.findall(r"\b0x[0-9a-fA-F]{6,8}\b", src)
        self.assertEqual(rvas, [], f"Leaked RVA in meg_inventory_sorter.py: {rvas}")

        eng_src = (BASE_DIR / "meg_direct_engine.py").read_text(encoding="utf-8")
        for sym in (
            "getInventoryGridSnapshot: function()",
            "moveInventorySlotVerified: function(",
            "def get_inventory_grid_snapshot(",
            "def move_inventory_slot_verified(",
        ):
            self.assertIn(sym, eng_src, f"Missing {sym} in meg_direct_engine.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
