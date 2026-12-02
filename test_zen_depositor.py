#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for MEGAMU Auto Zen Depositor (meg_zen_depositor.py):
  1. Exact allocation math (2B -> 999,999,999 + 999,000,001, keeping exact 1,000,000 Zen).
  2. Multi-vault sequence ordering (starts from current_vault when inside range, respects start/end).
  3. Full end-to-end mock deposit from 2,000,000,000 Zen across Vault 0 & Vault 1 (keeping Vault 1 active!).
  4. Partial vault top-up (Vault 0 already has 800,000,000 -> tops up 199,999,999, Vault 1 gets 999,999,999, Vault 2 gets rest).
  5. All-vaults-full detection (marks all_vaults_full=True without infinite loop).
  6. Config roundtrip + sanitization + Zero-Offset policy check.
"""

import os
import pathlib
import re
import tempfile
import unittest

from meg_zen_depositor import (
    DEFAULT_KEEP_ZEN,
    DEFAULT_MAX_VAULT_ZEN,
    DEFAULT_TRIGGER_ZEN,
    ZenDepositConfigManager,
    build_vault_sequence,
    compute_deposit_amount,
    execute_auto_zen_deposit,
)


class FakeZenCore:
    def __init__(self, player_zen: int, vaults: dict, start_vault: int = 0, map_id: int = 116):
        self.is_ready = True
        self.player_zen = int(player_zen)
        self.vaults = {int(k): int(v) for k, v in vaults.items()}
        self.current_vault = int(start_vault)
        self.map_id = int(map_id)
        self.x = 120
        self.y = 126
        self.warehouse_open = False
        self.chats = []
        self.switched_vaults = []
        self.deposit_calls = []
        self.closed_warehouse = 0
        self.locked_vaults = set()

    def get_player_info(self, max_age=0.2):
        return {"mapId": self.map_id, "tileX": self.x, "tileY": self.y, "level": 900}

    def get_player_zen(self):
        return self.player_zen

    def stop_helper(self):
        return True

    def cancel_move(self):
        return True

    def stop_auto_move(self):
        return True

    def send_chat(self, cmd):
        self.chats.append(cmd)
        low = cmd.strip().lower()
        if low.startswith("/m lorencia"):
            self.map_id, self.x, self.y = 0, 145, 110
            self.player_zen = max(0, self.player_zen - 2000)  # mô phỏng phí warp về thành 2k Zen
        elif low.startswith("/bau "):
            try:
                v = int(low.split()[1])
                if v in self.vaults:
                    self.current_vault = v
            except Exception:
                pass
        return True

    def find_vault_keeper_npc(self):
        if self.map_id == 0:
            return {"found": True, "ptr": "0xVAULTNPC", "skin": 240, "name": "Vault Keeper", "x": 146, "y": 110, "dist": 1.0}
        return {"found": False}

    def talk_to_npc_by_ptr(self, ptr_str):
        if ptr_str == "0xVAULTNPC":
            self.warehouse_open = True
            return True
        return False

    def close_warehouse_window(self):
        self.warehouse_open = False
        self.closed_warehouse += 1
        return True

    def get_warehouse_zen_info(self):
        vz = self.vaults.get(self.current_vault, 0) if self.warehouse_open else -1
        return {
            "ok": True,
            "warehouseOpen": self.warehouse_open,
            "playerZen": self.player_zen,
            "vaultZen": vz,
            "vaultZenRaw": f"{vz:,}" if vz >= 0 else "",
            "currentVault": self.current_vault,
            "unlockedVaults": sorted(self.vaults.keys()),
            "canNativeDeposit": True,
            "canNativeSwitch": True,
        }

    def switch_warehouse_vault(self, vault_index):
        vi = int(vault_index)
        self.switched_vaults.append(vi)
        if vi in self.vaults:
            self.current_vault = vi
            return {"ok": True, "queued": True, "vaultIndex": vi}
        return {"ok": False}

    def deposit_warehouse_zen(self, amount):
        amt = int(amount)
        self.deposit_calls.append((self.current_vault, amt))
        if not self.warehouse_open or self.current_vault in self.locked_vaults:
            return {"ok": True, "queued": True, "amount": amt}  # server ignores locked vault
        cur_v = self.vaults.get(self.current_vault, 0)
        if amt <= self.player_zen and cur_v + amt <= DEFAULT_MAX_VAULT_ZEN:
            self.player_zen -= amt
            self.vaults[self.current_vault] = cur_v + amt
        return {"ok": True, "queued": True, "amount": amt}


class TestZenDepositor(unittest.TestCase):
    def test_compute_deposit_amount_math(self):
        # Tròn 2 tỷ, thùng trống -> cất tối đa 999,999,999
        amt, dep, room = compute_deposit_amount(2_000_000_000, 0)
        self.assertEqual((amt, dep, room), (999_999_999, 1_999_000_000, 999_999_999))

        # Phần còn lại 1,000,000,001 -> cất 999,000,001, chừa đúng 1,000,000!
        amt2, dep2, room2 = compute_deposit_amount(1_000_000_001, 0)
        self.assertEqual((amt2, dep2, room2), (999_000_001, 999_000_001, 999_999_999))
        self.assertEqual(1_000_000_001 - amt2, DEFAULT_KEEP_ZEN)

        # Thùng đã đầy 999,999,999 -> amount = 0
        amt3, _, room3 = compute_deposit_amount(2_000_000_000, 999_999_999)
        self.assertEqual((amt3, room3), (0, 0))

        # Nhân vật chỉ còn <= 1 triệu -> không cất
        amt4, dep4, _ = compute_deposit_amount(1_000_000, 0)
        self.assertEqual((amt4, dep4), (0, 0))

    def test_build_vault_sequence(self):
        self.assertEqual(build_vault_sequence([0, 1, 2, 3], current_vault=0, start_vault=0, end_vault=-1), [0, 1, 2, 3])
        # Tiếp nối thùng đang đứng (Vault 1) trước rồi tới 2, 3, vòng lại 0
        self.assertEqual(build_vault_sequence([0, 1, 2, 3], current_vault=1, start_vault=0, end_vault=-1), [1, 2, 3, 0])
        # Giới hạn dải [1..2]
        self.assertEqual(build_vault_sequence([0, 1, 2, 3], current_vault=0, start_vault=1, end_vault=2), [1, 2])

    def test_full_2b_deposit_across_two_vaults_keeps_1m_and_stays_on_last_vault(self):
        core = FakeZenCore(
            player_zen=2_000_000_000,
            vaults={0: 0, 1: 0, 2: 0},
            start_vault=0,
            map_id=116,
        )
        res = execute_auto_zen_deposit(core, cfg={"enabled": True, "town": "lorencia"})
        self.assertTrue(res["ok"])
        self.assertFalse(res.get("all_vaults_full"))
        # Sau phí warp 2,000 Zen: còn 1,999,998,000 -> chừa đúng 1,000,000 -> cất 1,998,998,000!
        self.assertEqual(core.player_zen, DEFAULT_KEEP_ZEN)
        self.assertEqual(core.vaults[0], 999_999_999)
        self.assertEqual(core.vaults[1], 998_998_001)
        self.assertEqual(core.vaults[2], 0)
        # Giữ nguyên ở Thùng #1 (KHÔNG chuyển lại về Thùng #0!)
        self.assertEqual(core.current_vault, 1)
        self.assertEqual(res["last_vault"], 1)
        self.assertGreaterEqual(core.closed_warehouse, 1)

    def test_partial_vault_overflow_into_three_vaults(self):
        core = FakeZenCore(
            player_zen=2_000_000_000,
            vaults={0: 800_000_000, 1: 0, 2: 0},
            start_vault=0,
            map_id=0,  # đã ở Lorencia -> 0 phí warp
        )
        res = execute_auto_zen_deposit(core, cfg={"enabled": True, "town": "lorencia"})
        self.assertTrue(res["ok"])
        self.assertEqual(core.player_zen, 1_000_000)
        self.assertEqual(core.vaults[0], 999_999_999)
        self.assertEqual(core.vaults[1], 999_999_999)
        self.assertEqual(core.vaults[2], 799_000_002)
        self.assertEqual(core.current_vault, 2)

    def test_all_vaults_full_sets_flag(self):
        core = FakeZenCore(
            player_zen=2_000_000_000,
            vaults={0: 999_999_999, 1: 999_999_999},
            start_vault=0,
            map_id=0,
        )
        res = execute_auto_zen_deposit(core, cfg={"enabled": True, "town": "lorencia"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["all_vaults_full"])
        self.assertEqual(res["total_deposited"], 0)
        self.assertEqual(core.deposit_calls, [])

    def test_below_trigger_skips_unless_forced(self):
        core = FakeZenCore(player_zen=1_500_000_000, vaults={0: 0}, map_id=0)
        r_skip = execute_auto_zen_deposit(core, cfg={"enabled": True, "trigger_zen": DEFAULT_TRIGGER_ZEN}, force=False)
        self.assertTrue(r_skip["ok"])
        self.assertTrue(r_skip["skipped"])
        self.assertEqual(r_skip["reason"], "below_trigger")
        self.assertEqual(core.deposit_calls, [])

    def test_walk_waypoints_when_vault_keeper_not_immediately_visible(self):
        core = FakeZenCore(player_zen=2_000_000_000, vaults={0: 0, 1: 0}, map_id=0)
        core.x, core.y = 125, 125
        moves = []

        def _auto_move(tx, ty, helper=False):
            moves.append((tx, ty))
            core.x, core.y = int(tx), int(ty)
            return True

        def _find_npc():
            # Chỉ thấy Thủ Kho khi đã đi tới gần waypoint (147, 145)
            if abs(core.x - 147) <= 3 and abs(core.y - 145) <= 3:
                return {"found": True, "ptr": "0xVAULTNPC", "skin": 240, "name": "Vault Keeper", "x": 147, "y": 145, "dist": 1.0}
            return {"found": False}

        core.start_auto_move = _auto_move
        core.find_vault_keeper_npc = _find_npc

        res = execute_auto_zen_deposit(core, cfg={"enabled": True, "town": "lorencia"})
        self.assertTrue(res["ok"])
        self.assertIn((147, 145), moves)
        self.assertEqual(core.player_zen, DEFAULT_KEEP_ZEN)
        self.assertEqual(core.vaults[0], 999_999_999)
        self.assertEqual(core.vaults[1], 999_000_001)

    def test_config_roundtrip_and_zero_offset_policy(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = ZenDepositConfigManager(pathlib.Path(td))
            saved = mgr.save({"enabled": True, "trigger_zen": 2_000_000_000, "keep_zen": 1_000_000, "max_vault_zen": 999_999_999, "town": "davias"})
            loaded = mgr.load()
            self.assertEqual(loaded["enabled"], True)
            self.assertEqual(loaded["town"], "devias")
            self.assertEqual(loaded["keep_zen"], 1_000_000)
            self.assertEqual(loaded["max_vault_zen"], 999_999_999)

        # Zero-Offset Leak Gate on meg_zen_depositor.py
        src = pathlib.Path("meg_zen_depositor.py").read_text(encoding="utf-8")
        for lineno, line in enumerate(src.splitlines(), 1):
            code = line.split("#")[0]
            self.assertEqual(re.findall(r"\b0x[0-9A-Fa-f]{6,8}\b", code), [], f"Hardcoded RVA at L{lineno}")


if __name__ == "__main__":
    unittest.main()
