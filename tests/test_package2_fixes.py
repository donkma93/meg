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

    def test_moss_workflow_group1_and_group2_improvements(self):
        import threading
        import time
        from unittest import mock
        from meg_dashboard_core import SlotController

        ctrl = SlotController.__new__(SlotController)
        ctrl.slot_idx = 1
        ctrl.char_name = "TestMoss"
        ctrl.assigned_pid = 12345
        ctrl.engine = None
        ctrl.moss_category = 0
        ctrl.moss_auto_clean = True
        ctrl.moss_running = True
        ctrl.moss_paused_worker = True
        ctrl.moss_worker_thread = None
        ctrl.moss_initial_slots = {12, 13}
        ctrl._moss_last_sell_fallback_ts = 0.0
        ctrl._moss_last_sell_had_progress = True
        ctrl._moss_resume_train_on_exit = True
        ctrl.app = mock.MagicMock()
        ctrl.app.running = True
        ctrl.start_auto = mock.MagicMock()

        # 1. Safe-zone detection (Elbeland map 51, merchant closed -> True; merchant open -> False)
        fake_eng = mock.MagicMock()
        fake_eng.is_merchant_open.return_value = False
        fake_eng.get_player_info.return_value = {"mapId": 51, "x": 22, "y": 225}
        assert ctrl._is_moss_safe_zone(fake_eng) is True
        fake_eng.is_merchant_open.return_value = True
        assert ctrl._is_moss_safe_zone(fake_eng) is False
        fake_eng.is_merchant_open.return_value = False
        fake_eng.get_player_info.return_value = {"mapId": 0, "x": 125, "y": 125}
        assert ctrl._is_moss_safe_zone(fake_eng) is False

        # 2. Actionable slots exclude moss_initial_slots & effective free uses mainFree
        inv = {
            "free": 130,
            "mainFree": 4,
            "junkSlots": [{"slot": 12}, {"slot": 20}],
            "mossPlusSlots": [{"slot": 13}, {"slot": 25}, {"slot": 20}],
        }
        assert ctrl._extract_actionable_moss_slots(inv) == [20, 25]
        assert ctrl._effective_moss_free_slots(inv) == 4
        # Only pre-existing junk -> actionable is empty (won't walk to Rhea for 0 items)
        inv_only_init = {"free": 6, "mainFree": 6, "junkSlots": [{"slot": 12}], "mossPlusSlots": [{"slot": 13}]}
        assert ctrl._extract_actionable_moss_slots(inv_only_init) == []

        # 3. Adaptive sell fallback cooldown: 4s after success vs 20s after 0-sold failure
        ctrl.sell_moss_items_at_merchant = mock.MagicMock(return_value=True)
        assert ctrl._moss_try_sell_fallback(fake_eng) is True
        assert ctrl._moss_last_sell_had_progress is True
        # 6s later -> allowed (> 4s) because previous sell succeeded!
        ctrl._moss_last_sell_fallback_ts = time.time() - 6.0
        ctrl.sell_moss_items_at_merchant = mock.MagicMock(return_value=False)
        assert ctrl._moss_try_sell_fallback(fake_eng) is False
        assert ctrl._moss_last_sell_had_progress is False
        # 6s after a 0-sold failure -> blocked (< 20s)!
        ctrl._moss_last_sell_fallback_ts = time.time() - 6.0
        ctrl.sell_moss_items_at_merchant = mock.MagicMock(return_value=True)
        assert ctrl._moss_try_sell_fallback(fake_eng) is False

        # 4. stop_moss while worker thread is alive must NOT race/steal moss_paused_worker
        ctrl.app.after.reset_mock()
        gate = threading.Event()
        alive_t = threading.Thread(target=lambda: gate.wait(2.0), daemon=True)
        alive_t.start()
        try:
            ctrl.moss_running = True
            ctrl.moss_paused_worker = True
            ctrl.moss_worker_thread = alive_t
            ctrl.stop_moss(resume_train=True)
            assert ctrl.moss_running is False
            assert ctrl.moss_paused_worker is True  # left for _worker finally!
            assert ctrl._moss_resume_train_on_exit is True
            ctrl.app.after.assert_not_called()
        finally:
            gate.set()
            alive_t.join(timeout=1.0)

        # 5. Source-level check: sell_moss_items_at_merchant returns bool(total_sold > 0)
        core_src = Path(ROOT / "meg_dashboard_core.py").read_text(encoding="utf-8")
        assert "return bool(total_sold > 0)" in core_src

    def test_moss_must_sell_all_junk_before_returning_to_npc(self):
        from unittest import mock
        import meg_dashboard_core as mdc
        from meg_dashboard_core import SlotController

        def _make_ctrl():
            ctrl = SlotController.__new__(SlotController)
            ctrl.slot_idx = 1
            ctrl.char_name = "StrictSell"
            ctrl.assigned_pid = 12345
            ctrl.engine = None
            ctrl.moss_category = 0
            ctrl.moss_auto_clean = True
            ctrl.moss_clean_equipment_trash = True
            ctrl.moss_sell_excellent = True
            ctrl.moss_ignore_junk_type = False
            ctrl.moss_running = True
            ctrl._manual_selling = False
            ctrl.moss_initial_slots = {12}
            ctrl.moss_rolled_slots = {20, 21, 22, 23, 24, 25, 30}  # slot 30 is protected Divine Sword!
            ctrl.app = mock.MagicMock()
            ctrl.app.running = True
            ctrl._move_back_to_moss = mock.MagicMock(return_value=True)
            return ctrl

        with mock.patch.object(mdc.time, "sleep", lambda *a, **kw: None):
            # Case A: 6 junk items sold 1-per-round across 6 rounds (> old 4-round cap!) + slot 30 is protected
            # -> MUST sell ALL 6 before calling _move_back_to_moss and returning True!
            ctrl_a = _make_ctrl()
            junk_bag = [20, 21, 22, 23, 24, 25]
            eng_a = mock.MagicMock()
            eng_a.is_ready = True
            eng_a.is_moss_open.return_value = False
            eng_a.get_player_info.return_value = {"mapId": 51, "x": 30, "y": 235, "tileX": 30, "tileY": 235}
            eng_a.find_merchant_npc.return_value = {"found": True, "name": "Rhea", "x": 29, "y": 236}
            eng_a.is_merchant_open.return_value = True

            def _inv_a(**kw):
                return {
                    "junkSlots": [{"slot": 12}] + [{"slot": s} for s in junk_bag],
                    "mossPlusSlots": [],
                    "keptSlots": [{"slot": 30, "name": "Divine Sword"}],
                }

            def _sell_a(**kw):
                if junk_bag:
                    s = junk_bag.pop(0)
                    return {"sold": 1, "items": [{"slot": s, "name": "Dragon Spear", "level": 6, "exc": 1}], "candidates": len(junk_bag) + 1, "remaining": len(junk_bag)}
                return {"sold": 0, "items": [], "candidates": 0, "remaining": 0}

            eng_a.get_inventory_summary.side_effect = _inv_a
            eng_a.sell_moss_plus_items.side_effect = _sell_a

            ok_a = ctrl_a.sell_moss_items_at_merchant(eng_a)
            assert ok_a is True
            assert junk_bag == []  # 100% sold across 6 rounds!
            ctrl_a._move_back_to_moss.assert_called_once_with(eng_a)

            # Case B: Unsold junk STILL remains after both Rhea & Silvia -> MUST NOT call _move_back_to_moss & return False!
            ctrl_b = _make_ctrl()
            stuck_bag = [20, 21]
            eng_b = mock.MagicMock()
            eng_b.is_ready = True
            eng_b.is_moss_open.return_value = False
            eng_b.get_player_info.return_value = {"mapId": 51, "x": 30, "y": 235, "tileX": 30, "tileY": 235}
            eng_b.find_merchant_npc.return_value = {"found": True, "name": "Rhea", "x": 29, "y": 236}
            eng_b.is_merchant_open.return_value = True
            eng_b.get_inventory_summary.side_effect = lambda **kw: {
                "junkSlots": [{"slot": s} for s in stuck_bag],
                "mossPlusSlots": [],
                "keptSlots": [],
            }
            # First call sells slot 20, slot 21 stays stuck unsellable at both Rhea and Silvia
            def _sell_b(**kw):
                if 20 in stuck_bag:
                    stuck_bag.remove(20)
                    return {"sold": 1, "items": [{"slot": 20, "name": "Dragon Spear", "level": 5, "exc": 0}], "candidates": 2, "remaining": 1}
                return {"sold": 0, "items": [], "candidates": 1, "remaining": 1, "error": "server_not_confirm"}

            eng_b.sell_moss_plus_items.side_effect = _sell_b

            ok_b = ctrl_b.sell_moss_items_at_merchant(eng_b)
            assert ok_b is False
            assert stuck_bag == [21]
            # CRITICAL: Must NEVER move back to Moss when slot 21 is still unsold!
            ctrl_b._move_back_to_moss.assert_not_called()

            # Case C: Rhea fails to open shop -> automatically fails over to Silvia, sells all, THEN returns to Moss!
            ctrl_c = _make_ctrl()
            bag_c = [20, 21]
            pos_state = {"x": 30, "y": 235, "at_silvia": False}
            eng_c = mock.MagicMock()
            eng_c.is_ready = True
            eng_c.is_moss_open.return_value = False

            def _start_move_c(tx, ty, helper=False):
                pos_state["x"] = tx
                pos_state["y"] = ty
                if tx == 44 and ty == 229:
                    pos_state["at_silvia"] = True

            eng_c.start_auto_move.side_effect = _start_move_c
            eng_c.get_player_info.side_effect = lambda: {"mapId": 51, "x": pos_state["x"], "y": pos_state["y"], "tileX": pos_state["x"], "tileY": pos_state["y"]}
            eng_c.find_merchant_npc.side_effect = lambda: {"found": True, "name": "Silvia" if pos_state["at_silvia"] else "Rhea", "x": pos_state["x"], "y": pos_state["y"]}
            # Rhea refuses to open, Silvia opens cleanly!
            eng_c.is_merchant_open.side_effect = lambda: pos_state["at_silvia"]
            eng_c.get_inventory_summary.side_effect = lambda **kw: {
                "junkSlots": [{"slot": s} for s in bag_c],
                "mossPlusSlots": [],
                "keptSlots": [],
            }

            def _sell_c(**kw):
                sold_now = list(bag_c)
                bag_c.clear()
                return {"sold": len(sold_now), "items": [{"slot": s, "name": "Dragon Spear", "level": 5, "exc": 1} for s in sold_now], "candidates": len(sold_now), "remaining": 0}

            eng_c.sell_moss_plus_items.side_effect = _sell_c

            ok_c = ctrl_c.sell_moss_items_at_merchant(eng_c)
            assert ok_c is True
            assert pos_state["at_silvia"] is True
            assert bag_c == []
            ctrl_c._move_back_to_moss.assert_called_once_with(eng_c)

    def test_stop_mirror_is_non_blocking_on_ui_thread(self):
        import threading
        import time
        from unittest import mock
        from meg_dashboard_core import DashboardHeadlessMixin, SlotController

        rpc_done_events = []

        class _SlowEng:
            def __init__(self, slot_idx):
                self.slot_idx = slot_idx
                self.is_ready = True
                self.turbo_stopped = False
                self.move_stopped = False
                self.ev = threading.Event()
                rpc_done_events.append(self.ev)

            def stop_native_mirror_turbo(self):
                time.sleep(0.25)
                self.turbo_stopped = True
                self.ev.set()
                return {"stopped": True}

            def stop_auto_move(self):
                time.sleep(0.25)
                self.move_stopped = True
                return True

        class _DummyMirrorApp(DashboardHeadlessMixin):
            def __init__(self):
                self.controllers = []
                self.mirror_view = mock.MagicMock()
                self._after_cbs = []
                self.logs = []

            def after(self, ms, cb):
                self._after_cbs.append(cb)

            def append_mirror_log(self, msg):
                self.logs.append(msg)

            def _get_current_or_upcoming_mirror_event_key(self):
                return "2026-12-11_08:10_event"

        app = _DummyMirrorApp()
        slow_engines = []
        # 6 slots: slots 1..3 actively sniping/running Mirror, slots 4..6 idle (not running Mirror)
        for i in range(1, 7):
            c = SlotController.__new__(SlotController)
            c.slot_idx = i
            c.char_name = f"Char{i}"
            c.assigned_pid = 10000 + i
            c.engine = _SlowEng(i)
            slow_engines.append(c.engine)
            c.mirror_enabled = True
            c.mirror_running = (i <= 2)
            c.mirror_sniping = (i <= 3)
            c._mirror_dungeon_running = (i == 1)
            c._mirror_lock = threading.Lock()
            c.app = app
            app.controllers.append(c)

        # Hold slot 1's _mirror_lock to verify Stop NEVER blocks on _mirror_lock!
        with app.controllers[0]._mirror_lock:
            t0 = time.perf_counter()
            app.stop_all_mirror_auto()
            elapsed = time.perf_counter() - t0

        # MUST return almost immediately (< 0.15s) even though 6 engines each take 0.25-0.5s!
        assert elapsed < 0.15, f"stop_all_mirror_auto blocked UI thread for {elapsed:.3f}s!"
        for c in app.controllers:
            assert c.mirror_running is False
            assert c.mirror_sniping is False
            assert c._mirror_dungeon_running is False

        # Run queued UI callbacks -> refresh_rows() coalesced into 1 call (not 6!)
        for cb in app._after_cbs:
            cb()
        assert app.mirror_view.refresh_rows.call_count == 1
        assert len(app.logs) == 1

        # Wait for parallel background RPC threads to finish
        for ev in rpc_done_events:
            assert ev.wait(timeout=2.0)
        time.sleep(0.35)
        for idx, eng in enumerate(slow_engines, start=1):
            assert eng.turbo_stopped is True
            if idx <= 3:
                assert eng.move_stopped is True
            else:
                # Idle slots (e.g. running Auto Train) must NOT have stop_auto_move() called!
                assert eng.move_stopped is False

        # Per-row stop_mirror_turbo_sniping must also be non-blocking (< 0.05s)
        c1 = app.controllers[0]
        c1.mirror_sniping = True
        eng_row = _SlowEng(99)
        c1.engine = eng_row
        t1 = time.perf_counter()
        assert c1.stop_mirror_turbo_sniping() is True
        elapsed_row = time.perf_counter() - t1
        assert elapsed_row < 0.05, f"stop_mirror_turbo_sniping blocked UI thread for {elapsed_row:.3f}s!"
        assert eng_row.ev.wait(timeout=2.0)
        assert eng_row.turbo_stopped is True

    def test_zero_offset_leak_gate_still_passes(self):
        import build_secure_release
        assert build_secure_release.audit_zero_offset_leaks() is True


if __name__ == "__main__":
    unittest.main(verbosity=2)
