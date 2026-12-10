#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for Package 2 comprehensive fixes:
- Quest item pickup verification (no false positives, stop Helper, step <= 1.6, retry, level strictness, full inv warning)
- Quest monster kill radar & patrol in Barracks & Refuge
- AutoTrain obstacle bypass separation, Map 87 DS guard, update_config hot-reload
- Mirror schedule stagger/clock_offset preservation, click_all_mirror_npc, Devil config & trigger, stop_moss(resume_train=False)
- Updater safety, Gate navigator strict match, License cache invalidation, Zero-Offset Leak Gate
"""

import inspect
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import meg_quest_automation as qa
import meg_auto_worker as aw
import meg_dashboard_core as core
import meg_gate_navigator as gn
import updater
import license_client


class FakeQuestEngine:
    def __init__(self, states_seq, pickup_seq=None, monster_seq=None):
        self.is_ready = True
        self._states_seq = list(states_seq)
        self._pickup_seq = list(pickup_seq or [])
        self._monster_seq = list(monster_seq or [])
        self._state_idx = 0
        self._pick_idx = 0
        self._mob_idx = 0
        self.helper_active = True
        self.stop_helper_calls = 0
        self.start_helper_calls = []
        self.move_targets = []
        self.pickup_calls = []
        self.cur_x = 53
        self.cur_y = 93
        self.cur_map = qa.MAP_LOST_TOWER

    def get_quest_state(self):
        idx = min(self._state_idx, len(self._states_seq) - 1)
        st = dict(self._states_seq[idx])
        if self._state_idx < len(self._states_seq) - 1:
            self._state_idx += 1
        st.setdefault("ok", True)
        st.setdefault("map_id", self.cur_map)
        st.setdefault("x", self.cur_x)
        st.setdefault("y", self.cur_y)
        return st

    def get_player_info(self, max_age=0.15):
        return {"mapId": self.cur_map, "x": self.cur_x, "y": self.cur_y}

    def is_helper_active(self):
        return self.helper_active

    def stop_helper(self):
        self.helper_active = False
        self.stop_helper_calls += 1

    def start_helper(self, sx, sy, force_restart=False):
        self.helper_active = True
        self.start_helper_calls.append((sx, sy, force_restart))

    def start_auto_move(self, tx, ty, helper=False):
        self.move_targets.append((tx, ty))
        self.cur_x, self.cur_y = tx, ty

    def stop_auto_move(self):
        pass

    def is_auto_move_active(self):
        return False

    def pickup_ground_quest_items(self, target_ids, max_radius=14.0, item_level=None, keywords=None):
        self.pickup_calls.append((list(target_ids), max_radius, item_level, list(keywords or [])))
        if not self._pickup_seq:
            return {"ok": True, "pickedCount": 0, "foundItems": []}
        idx = min(self._pick_idx, len(self._pickup_seq) - 1)
        res = self._pickup_seq[idx]
        if self._pick_idx < len(self._pickup_seq) - 1:
            self._pick_idx += 1
        return res

    def find_living_monster(self, skin_id=-1, name_sub="", max_dist=55.0):
        if not self._monster_seq:
            return {"found": False, "matchCount": 0}
        idx = min(self._mob_idx, len(self._monster_seq) - 1)
        res = self._monster_seq[idx]
        if self._mob_idx < len(self._monster_seq) - 1:
            self._mob_idx += 1
        return res


class TestQuestPickupFixes(unittest.TestCase):
    def test_has_quest_item_strict_level_for_same_id(self):
        # 7191 lv=0 is Scroll of Emperor; 7191 lv=1 is Ring of Honor (even if base name is Scroll of Emperor!)
        ring_in_inv = [{"id": qa.ITEM_RING_OF_HONOR, "level": 1, "name": "Scroll of Emperor"}]
        scroll_in_inv = [{"id": qa.ITEM_SCROLL_OF_EMPEROR, "level": 0, "name": "Scroll of Emperor"}]

        assert qa._has_scroll_of_emperor(scroll_in_inv) is True
        assert qa._has_scroll_of_emperor(ring_in_inv) is False
        assert qa._has_ring_of_honor(ring_in_inv) is True
        assert qa._has_ring_of_honor(scroll_in_inv) is False

    def test_farm_until_item_stops_helper_walks_close_and_verifies_inventory(self):
        # Item drops 7 tiles away at (60, 93); first pickup attempt puts it in inventory on check #2
        eng = FakeQuestEngine(
            states_seq=[
                {"quest_items": [], "inv_free_slots": 10},  # initial check: not in inv
                {"quest_items": [{"id": qa.ITEM_SCROLL_OF_EMPEROR, "level": 0, "name": "Scroll of Emperor"}], "inv_free_slots": 9},
            ],
            pickup_seq=[
                {"ok": True, "pickedCount": 0, "foundItems": [{"x": 60, "y": 93, "dist": 7.0, "name": "Scroll of Emperor"}]},
                {"ok": True, "pickedCount": 1, "foundItems": [{"x": 60, "y": 93, "dist": 0.0, "name": "Scroll of Emperor"}]},
            ],
        )
        logs = []
        runner = qa.QuestSlotRunner(
            1, lambda: eng, lambda: qa.DEFAULT_QUEST_CONFIG, on_log=lambda m, l: logs.append((m, l))
        )
        runner._sleep = lambda _s: True  # fast deterministic test

        ok = runner._farm_until_item(
            eng, qa.DEFAULT_QUEST_CONFIG, "scroll_emperor",
            qa.ITEM_SCROLL_OF_EMPEROR, "Scroll of Emperor",
            item_level=0, name_keywords=("scroll of emperor",),
        )
        assert ok is True
        assert eng.stop_helper_calls >= 1
        assert (60, 93) in eng.move_targets
        # Scan radius widened to 22.0
        assert eng.pickup_calls[0][1] == 22.0


class TestQuestMonsterKillFixes(unittest.TestCase):
    def test_barracks_radar_chases_living_mob_and_does_not_leash_interrupt_nearby(self):
        # Player in Barracks at (62, 137) — 11 tiles from base spot (51, 137) (> old 8-tile leash!),
        # fighting a living Balram at (64, 137) (dist=2.0). Must NOT stop helper to yank back to (51, 137)!
        eng = FakeQuestEngine(
            states_seq=[
                {"map_id": qa.MAP_BARRACKS, "x": 62, "y": 137, "monster_kills": {"409": 5, "410": 20, "411": 20}},
                {"map_id": qa.MAP_BARRACKS, "x": 62, "y": 137, "monster_kills": {"409": 20, "410": 20, "411": 20}},
            ],
            monster_seq=[
                {"found": True, "x": 64, "y": 137, "dist": 2.0, "skin": 409, "name": "Balram", "matchCount": 1},
            ],
        )
        eng.cur_map = qa.MAP_BARRACKS
        eng.cur_x, eng.cur_y = 62, 137
        runner = qa.QuestSlotRunner(1, lambda: eng, lambda: qa.DEFAULT_QUEST_CONFIG)
        runner._sleep = lambda _s: True

        ok = runner._farm_barracks(eng, qa.DEFAULT_QUEST_CONFIG)
        assert ok is True
        # Should NOT have yanked player back to (51, 137) while mob was at dist=2.0
        assert (51, 137) not in eng.move_targets

    def test_refuge_radar_chases_distant_dark_elf(self):
        eng = FakeQuestEngine(
            states_seq=[
                {"map_id": qa.MAP_REFUGE, "x": 96, "y": 175, "monster_kills": {"412": 0}},
                {"map_id": qa.MAP_REFUGE, "x": 85, "y": 152, "monster_kills": {"412": 1}},
            ],
            monster_seq=[
                {"found": True, "x": 85, "y": 152, "dist": 25.5, "skin": 412, "name": "Dark Elf", "matchCount": 1},
            ],
        )
        eng.cur_map = qa.MAP_REFUGE
        eng.cur_x, eng.cur_y = 96, 175
        runner = qa.QuestSlotRunner(1, lambda: eng, lambda: qa.DEFAULT_QUEST_CONFIG)
        runner._sleep = lambda _s: True

        ok = runner._farm_refuge_dark_elf(eng, qa.DEFAULT_QUEST_CONFIG)
        assert ok is True
        assert (85, 152) in eng.move_targets


class TestCoreAndWorkerFixes(unittest.TestCase):
    def test_auto_worker_ui_coords_do_not_clobber_obstacle_last_px_and_map87_allowed(self):
        src = Path(ROOT / "meg_auto_worker.py").read_text(encoding="utf-8")
        assert "self._ui_last_px" in src and "self._ui_last_py" in src
        assert "82 <= current_map_id <= 90 and current_map_id != 87" in src
        assert 'if "respawn_delay" in new_config:' in src
        assert 'if "evade_on_kill" in new_config:' in src

    def test_mirror_save_preserves_stagger_and_clock_offset(self):
        orig_file = core.MIRROR_CONFIG_FILE
        with tempfile.TemporaryDirectory() as td:
            core.MIRROR_CONFIG_FILE = Path(td) / "mirror.json"
            try:
                core.ConfigPersistenceManager.save_mirror_schedule_config(
                    auto_schedule=True, stagger_ms=-1, clock_offset_ms=145.5, selected_slots=[1, 2]
                )
                # Caller saves slot toggle without passing stagger_ms / clock_offset_ms
                core.ConfigPersistenceManager.save_mirror_schedule_config(
                    auto_schedule=True, selected_slots=[1]
                )
                loaded = core.ConfigPersistenceManager.load_mirror_schedule_config()
                assert loaded["stagger_ms"] == -1
                assert abs(loaded["clock_offset_ms"] - 145.5) < 0.01
                assert loaded["selected_slots"] == [1]
            finally:
                core.MIRROR_CONFIG_FILE = orig_file

    def test_devil_config_round_trip_and_controller_trigger(self):
        orig_dir = core.CONFIG_DIR
        with tempfile.TemporaryDirectory() as td:
            core.CONFIG_DIR = Path(td)
            try:
                assert core.ConfigPersistenceManager.save_devil_config(
                    {"enabled": True, "min_level": 100, "max_level": 400, "spot_x": 140, "spot_y": 95}
                )
                cfg = core.ConfigPersistenceManager.load_devil_config()
                assert cfg["enabled"] is True and cfg["spot_x"] == 140 and cfg["spot_y"] == 95
            finally:
                core.CONFIG_DIR = orig_dir
        assert hasattr(core.SlotController, "enter_devil_square")

    def test_click_all_mirror_npc_starts_thread(self):
        src = inspect.getsource(core.DashboardHeadlessMixin.click_all_mirror_npc)
        assert "threading.Thread(target=_clicker" in src and ".start()" in src

    def test_stop_moss_accepts_resume_train_false(self):
        sig = inspect.signature(core.SlotController.stop_moss)
        assert "resume_train" in sig.parameters

    def test_updater_refuses_python_exe_and_corrupt_zip(self):
        with tempfile.TemporaryDirectory() as td:
            bad_zip = Path(td) / "bad.zip"
            bad_zip.write_bytes(b"not a zip")
            try:
                updater.apply_exe_update_and_restart(bad_zip, current_exe_path=Path(r"C:\Python39\python.exe"))
                assert False, "Should have refused python.exe"
            except RuntimeError as e:
                assert "python.exe" in str(e).lower()

            try:
                updater.apply_exe_update_and_restart(bad_zip, current_exe_path=Path(td) / "MEGAMU Auto Train Dashboard.exe")
                assert False, "Should have failed on bad zip"
            except Exception:
                pass

    def test_gate_navigator_does_not_confuse_atlans_with_abyss_or_devias_with_devias2(self):
        nav = gn.GateCatalog.__new__(gn.GateCatalog)
        mv_abyss = MagicMock(name="Abyss of Atlans 1", gate_id=10, command="/m abyssa1")
        mv_abyss.name = "Abyss of Atlans 1"
        mv_dev2 = MagicMock(name="Devias 2", gate_id=20, command="/m devias2")
        mv_dev2.name = "Devias 2"
        nav.moves_by_norm_name = {
            "abyss of atlans 1": mv_abyss,
            "devias 2": mv_dev2,
        }
        nav.gates_by_id = {}
        nav.get_gate = lambda _gid: None
        # Neither "atlans" nor "devias" should mistakenly match numbered/other maps
        res_a = nav.resolve_target("atlans")
        res_d = nav.resolve_target("devias")
        assert res_a.get("move") is None, res_a
        assert res_d.get("move") is None, res_d

    def test_license_save_invalidates_valid_cache(self):
        src = inspect.getsource(license_client.save_license_data)
        assert "_last_valid_check_time = 0.0" in src

    def test_develop_mode_bypasses_license_while_packaged_enforces_it(self):
        # Running from .py source -> Develop Mode active, full access without license
        assert license_client.is_packaged_app() is False
        assert license_client.is_develop_mode() is True
        assert license_client.is_license_valid() is True
        assert license_client.has_license_module("train") is True
        assert license_client.has_license_module("moss") is True
        assert license_client.has_license_module("mirror") is True
        assert "Develop" in license_client.get_license_display_text()
        assert int(license_client.load_license_data().get("max_slots", 0)) >= 50
        ok_v, msg_v, _ = license_client.verify_license()
        assert ok_v is True and "Develop" in msg_v

        # Simulate frozen packaged .exe -> Develop Mode OFF, license strictly enforced
        orig_frozen = getattr(sys, "frozen", False)
        orig_file = license_client.LICENSE_FILE
        orig_cache_t = license_client._last_valid_check_time
        with tempfile.TemporaryDirectory() as td:
            try:
                sys.frozen = True
                license_client.LICENSE_FILE = Path(td) / "nonexistent_license.json"
                license_client._last_valid_check_time = 0.0
                assert license_client.is_packaged_app() is True
                assert license_client.is_develop_mode() is False
                assert license_client.is_license_valid() is False
                assert license_client.has_license_module("train") is False
                assert license_client.get_licensed_modules() == []
            finally:
                if orig_frozen:
                    sys.frozen = orig_frozen
                elif hasattr(sys, "frozen"):
                    delattr(sys, "frozen")
                license_client.LICENSE_FILE = orig_file
                license_client._last_valid_check_time = orig_cache_t

    def test_auto_report_pk_fixes_in_engine_and_worker(self):
        eng_src = Path(ROOT / "meg_direct_engine.py").read_text(encoding="utf-8")
        # 1. closePkWindow must dereference MWindow at pkWin + 0x20 (not pass MPKWindow directly!)
        assert "var pkMWin = pkWin.add(0x20).readPointer();" in eng_src
        assert "var pkMWinGU = pkWinGU.add(0x20).readPointer();" in eng_src
        assert "nativeWindowHide(pkWin, ptr(0))" not in eng_src
        assert "nativeWindowHide(pkWinGU, ptr(0))" not in eng_src
        # 2. Generic dialog hook must handle Auto Report PK confirm dialogs too
        assert "dialog_generic_confirm_yes" in eng_src
        assert 'source: "dialog_generic_hook"' in eng_src

        # 3 & 4. AutoTrainWorker tracks _last_reported_pk_sig & _last_dead_state (fixes race + dead loop)
        wk_src = Path(ROOT / "meg_auto_worker.py").read_text(encoding="utf-8")
        assert "self._last_reported_pk_sig" in wk_src
        assert "self._last_dead_state" in wk_src
        assert "new_pk_killer_arrived" in wk_src
        assert "death_edge = (cur_death_count > self.last_death_count) or (is_dead and not self._last_dead_state)" in wk_src

    def test_moss_dragon_weapons_sellable_while_dragon_armor_protected(self):
        import subprocess
        eng_src = Path(ROOT / "meg_direct_engine.py").read_text(encoding="utf-8")
        start = eng_src.find("function isDivineOrDragonItem(")
        end = eng_src.find("var nativeGetGameUI = null;", start)
        self.assertGreater(start, 0)
        self.assertGreater(end, start)
        js_block = eng_src[start:end]

        runner = f"""
function getItemName(ptr) {{ return (ptr && ptr.name) ? ptr.name : ""; }}
{js_block}
function assertEq(lbl, got, exp) {{
    if (got !== exp) {{
        console.error("FAIL [" + lbl + "]: expected=" + exp + " got=" + got);
        process.exit(1);
    }}
}}
// Moss Dragon weapons & shields (sec 0..6) must be sellable (normal & Exc <= +7)
const sellable = [
    ["Dragon Spear Normal +5", 3*512+10, "Dragon Spear", 5, 0, false],
    ["Dragon Spear Exc +7", 3*512+10, "Dragon Spear", 7, 1, true],
    ["Dragon Lance Exc +6", 3*512+2, "Dragon Lance", 6, 1, true],
    ["Chaos Dragon Axe (1,6) Exc +5", 1*512+6, "Chaos Dragon Axe", 5, 1, true],
    ["Chaos Dragon Axe (2,6) Exc +5", 2*512+6, "Chaos Dragon Axe", 5, 1, true],
    ["Dragon Soul Staff Exc +7", 5*512+9, "Dragon Soul Staff", 7, 1, true],
    ["Dragon Slayer Shield Exc +6", 6*512+5, "Dragon Slayer Shield", 6, 1, true],
    ["Dragon Shield Exc +6", 6*512+13, "Dragon Shield", 6, 1, true],
];
for (const [lbl, idx, nm, lvl, exc, allowExc] of sellable) {{
    assertEq(lbl, itemProtectionReason({{ name: nm }}, idx, lvl, exc, 0, 0, 0, 1, -1, 7, false, true, allowExc), null);
}}
// Dragon Spear safety guards still apply
assertEq("Dragon Spear Exc allowExc=false", itemProtectionReason({{ name: "Dragon Spear" }}, 3*512+10, 6, 1, 0, 0, 0, 1, -1, 7, false, true, false), "excellent");
assertEq("Dragon Spear +8", itemProtectionReason({{ name: "Dragon Spear" }}, 3*512+10, 8, 0, 0, 0, 0, 1, -1, 7, false, true, true), "level_over_max");
assertEq("Dragon Spear Ancient", itemProtectionReason({{ name: "Dragon Spear" }}, 3*512+10, 5, 0, 5, 0, 0, 1, -1, 7, false, true, true), "ancient");
// Dragon Armor Sets (sec 7..11) and Divine/Archangel remain strictly protected
const protectedItems = [
    ["Dragon Helm (7,1)", 7*512+1, "Dragon Helm", "dragon_item"],
    ["Black Dragon Armor (8,16)", 8*512+16, "Black Dragon Armor", "dragon_item"],
    ["Great Dragon Pants (9,21)", 9*512+21, "Great Dragon Pants", "dragon_item"],
    ["Dragon Knight Gloves (10,29)", 10*512+29, "Dragon Knight Gloves", "dragon_item"],
    ["Divine Sword (0,19)", 0*512+19, "Divine Sword of Archangel", "divine_or_dragon"],
];
for (const [lbl, idx, nm, exp] of protectedItems) {{
    assertEq(lbl, itemProtectionReason({{ name: nm }}, idx, 6, 1, 0, 0, 0, 1, -1, 7, true, true, true), exp);
}}
console.log("MOSS_DRAGON_WEAPON_RULE_OK");
"""
        proc = subprocess.run(["node", "-e", runner], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, f"Node test failed:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("MOSS_DRAGON_WEAPON_RULE_OK", proc.stdout)

    def test_zero_offset_leak_gate_still_passes(self):
        import build_secure_release
        assert build_secure_release.audit_zero_offset_leaks() is True


if __name__ == "__main__":
    unittest.main(verbosity=2)
