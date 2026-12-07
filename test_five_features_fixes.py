#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for Gom Ngoc, Gom Bua, Auto PT, Auto Report, and Cong Point fixes."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent


class TestFiveFeaturesFixes(unittest.TestCase):
    def test_01_three_offset_files_synced_and_real_item_storage_move(self):
        p1 = ROOT / "config" / "megamu_offsets.json"
        p2 = ROOT / "megamu_offsets.json"
        p3 = ROOT / "license-server" / "storage" / "app" / "private" / "game_offsets.json"

        d1 = json.loads(p1.read_text(encoding="utf-8"))
        d2 = json.loads(p2.read_text(encoding="utf-8"))
        d3 = json.loads(p3.read_text(encoding="utf-8"))

        self.assertEqual(d1, d2, "Root megamu_offsets.json out of sync with config/megamu_offsets.json")
        self.assertEqual(d1, d3, "license-server game_offsets.json out of sync with config/megamu_offsets.json")
        self.assertEqual(d1["item_storage_move"].upper(), "0X232D3B0")

    def test_02_engine_sync_imports_from_meg_dashboard_core(self):
        import ui.engine_sync as es
        self.assertIsNotNone(es._gui_char_from_title)
        self.assertIsNotNone(es._gui_srv_from_title)
        self.assertGreater(len(es._GUI_CLASS_ID_TO_CODE), 0)
        src = (ROOT / "ui" / "engine_sync.py").read_text(encoding="utf-8")
        self.assertNotIn("from meg_gui import", src)

    def test_03_frida_js_parses_in_node_and_has_fifo_queue_and_hook_guard(self):
        from meg_direct_engine import FRIDA_AGENT_JS

        self.assertIn("pendingCommandQueue", FRIDA_AGENT_JS)
        self.assertIn("f|a|v|e|c|re|repass", FRIDA_AGENT_JS)
        self.assertIn("_sameAsReplacedConfirm", FRIDA_AGENT_JS)

        # Verify valid JavaScript syntax in Node.js
        node_check = (
            "const fs = require('fs'); const vm = require('vm'); "
            "const code = fs.readFileSync(process.argv[1], 'utf8'); "
            "new vm.Script(code); console.log('JS_SYNTAX_OK');"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(FRIDA_AGENT_JS)
            tmp_js = tf.name
        try:
            proc = subprocess.run(
                ["node", "-e", node_check, tmp_js],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"Node JS syntax error: {proc.stderr}")
            self.assertIn("JS_SYNTAX_OK", proc.stdout)
        finally:
            try:
                os.unlink(tmp_js)
            except OSError:
                pass

    def test_04_party_manager_execute_sync_no_unbound_local_and_auto_attaches(self):
        from services.party_manager import PartyManager

        pm = PartyManager.__new__(PartyManager)
        pm.config = {
            "enabled": True,
            "mode": "auto_5",
            "leader_slot": 1,
            "party_pass": "1234",
            "auto_re_pass": True,
            "auto_reconnect": True,
            "sync_interval_sec": 8.0,
            "parties": [],
        }
        pm._is_syncing = False
        pm._last_tick_time = 0.0
        pm._last_invite_times = {}
        pm._party_cache = {}
        pm._sync_lock = __import__("threading").Lock()

        eng1 = MagicMock()
        eng1.is_ready = False
        eng1.attach.side_effect = lambda: setattr(eng1, "is_ready", True) or True
        eng1.invite_party_by_name.return_value = {"ok": True}

        eng2 = MagicMock()
        eng2.is_ready = False
        eng2.attach.side_effect = lambda: setattr(eng2, "is_ready", True) or True

        c1 = SimpleNamespace(slot_idx=1, assigned_pid=1001, char_name="---", engine=None)
        c2 = SimpleNamespace(slot_idx=2, assigned_pid=1002, char_name="MemberTwo", engine=None)

        def fake_get_engine(pid):
            return eng1 if pid == 1001 else eng2

        def fake_read_party(pid):
            return {"in_party": False, "is_leader": False, "leader_name": "", "member_count": 0, "members": []}

        def fake_read_name(pid):
            return "LeaderOne" if pid == 1001 else "MemberTwo"

        with patch("meg_direct_engine.MegDirectEngine.get_engine", side_effect=fake_get_engine), \
             patch("meg_navigator.ProcessMemoryReader.read_party_info", side_effect=fake_read_party), \
             patch("meg_navigator.ProcessMemoryReader.read_character_name", side_effect=fake_read_name), \
             patch("meg_navigator.ProcessMemoryReader.read_live_state", return_value=(0, "Lorencia", 125, 125)), \
             patch("services.party_manager.time.sleep", return_value=None):
            ok, msg = pm._execute_sync([c1, c2])

        self.assertTrue(ok, f"Expected sync ok, got: {msg}")
        eng1.attach.assert_called_once()
        eng2.attach.assert_called_once()
        eng1.set_auto_confirm_party.assert_called_with(True)
        eng2.set_auto_confirm_party.assert_called_with(True)
        eng1.invite_party_by_name.assert_called_with("MemberTwo")

    def test_05_party_dialog_qt_save_calls_update_config(self):
        from PySide6.QtWidgets import QApplication
        from ui_qt.dialogs import PartyConfigDialogQt

        app = QApplication.instance() or QApplication([])
        pm = MagicMock()
        pm.is_enabled = False
        pm.auto_re_pass = True
        pm.party_pass = "1234"
        pm.sync_interval = 10.0
        pm.get_parties.return_value = []

        called_saved = []
        dlg = PartyConfigDialogQt(pm, [], on_saved=lambda: called_saved.append(True))
        dlg.cb_enabled.setChecked(True)
        dlg.cb_repass.setChecked(False)
        dlg.ed_pass.setText("9999")
        dlg.spin_interval.setValue(12)
        dlg._save()

        pm.update_config.assert_called_once_with(
            enabled=True,
            auto_re_pass=False,
            party_pass="9999",
            sync_interval_sec=12.0,
        )
        pm.save_config.assert_not_called()
        self.assertEqual(called_saved, [True])
        dlg.close()

    def test_06_point_persistence_hot_reload_and_distribute(self):
        import meg_dashboard_core as core
        from PySide6.QtWidgets import QApplication
        from ui_qt.dialogs import PointConfigDialogQt

        app = QApplication.instance() or QApplication([])

        with tempfile.TemporaryDirectory() as td:
            tmp_evt = Path(td) / "event_slots_config.json"
            with patch.object(core, "EVENT_CONFIG_FILE", tmp_evt):
                # Seed Devil/Reset settings for slot 1
                core.ConfigPersistenceManager.save_event_config(
                    slot_idx=1,
                    auto_devil=True,
                    auto_reset=True,
                    reset_level=390,
                    auto_add_point=False,
                )

                # Save Point settings via PointConfigDialogQt
                fake_worker = MagicMock()
                fake_app = MagicMock()
                ctrl = core.SlotController.__new__(core.SlotController)
                ctrl.slot_idx = 1
                ctrl.app = fake_app
                ctrl.assigned_pid = os.getpid()
                ctrl.char_name = "TestDK"
                ctrl.class_id = 1
                ctrl.class_code = "DK"
                ctrl.auto_add_point = False
                ctrl.stat_mode = "auto_class"
                ctrl.custom_class = ""
                ctrl.stat_ratio = {"str": 0.5, "agi": 0.4, "vit": 0.1, "ene": 0.0, "cmd": 0.0}
                ctrl.worker = fake_worker
                ctrl.engine = None

                dlg = PointConfigDialogQt([ctrl], core.ConfigPersistenceManager, on_trigger_all=lambda: None)
                dlg.cb_auto.setChecked(True)
                idx_custom = dlg.combo_mode.findData("custom")
                dlg.combo_mode.setCurrentIndex(idx_custom)
                dlg.spins["str"].setValue(60)
                dlg.spins["agi"].setValue(30)
                dlg.spins["vit"].setValue(10)
                dlg.spins["ene"].setValue(0)
                dlg.spins["cmd"].setValue(0)
                dlg._save_slot()
                dlg.close()

                # Verify disk persistence preserved auto_devil/auto_reset AND saved new point config
                loaded = core.ConfigPersistenceManager.load_event_configs()[1]
                self.assertTrue(loaded["auto_devil"])
                self.assertTrue(loaded["auto_reset"])
                self.assertEqual(loaded["reset_level"], 390)
                self.assertTrue(loaded["auto_add_point"])
                self.assertEqual(loaded["stat_mode"], "custom")
                self.assertAlmostEqual(loaded["stat_ratio"]["str"], 0.6, places=3)
                self.assertAlmostEqual(loaded["stat_ratio"]["agi"], 0.3, places=3)
                self.assertAlmostEqual(loaded["stat_ratio"]["vit"], 0.1, places=3)

                # Verify hot-reload to worker
                fake_worker.update_config.assert_called_once()
                upd_arg = fake_worker.update_config.call_args[0][0]
                self.assertTrue(upd_arg["auto_add_point"])
                self.assertEqual(upd_arg["stat_mode"], "custom")

                # Verify auto_distribute_points attaches engine and distributes exact 100 pts (60/30/10)
                fake_eng = MagicMock()
                fake_eng.is_ready = False
                fake_eng.attach.side_effect = lambda: setattr(fake_eng, "is_ready", True) or True
                fake_eng.get_player_info.return_value = {"points": 100, "classId": 1}
                fake_eng.add_stats.return_value = True

                with patch.object(core.MegDirectEngine, "get_engine", return_value=fake_eng):
                    res = ctrl.auto_distribute_points()

                self.assertTrue(res["ok"])
                self.assertTrue(res["distributed"])
                self.assertEqual(res["points"], 100)
                fake_eng.attach.assert_called_once()
                fake_eng.add_stats.assert_called_once_with(60, 30, 10, 0, 0)

    def test_07_qt_ensure_ctrl_engine_attaches_for_talisman_and_pk_report(self):
        import meg_gui_qt as qtmod

        fake_eng = MagicMock()
        fake_eng.is_ready = False
        fake_eng.attach.side_effect = lambda: setattr(fake_eng, "is_ready", True) or True
        ctrl = SimpleNamespace(slot_idx=1, assigned_pid=os.getpid(), engine=None)
        dummy_win = SimpleNamespace()

        with patch.object(qtmod.MegDirectEngine, "get_engine", return_value=fake_eng):
            eng = qtmod.DashboardAppQt._ensure_ctrl_engine(dummy_win, ctrl)

        self.assertIs(eng, fake_eng)
        self.assertIs(ctrl.engine, fake_eng)
        fake_eng.attach.assert_called_once()


if __name__ == "__main__":
    unittest.main()
