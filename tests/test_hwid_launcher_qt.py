# -*- coding: utf-8 -*-
"""Headless Qt6 & functional unit tests for HWID_Launcher_Project/hwid_launcher.py."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
PROJ_DIR = ROOT_DIR / "HWID_Launcher_Project"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(PROJ_DIR) not in sys.path:
    sys.path.insert(0, str(PROJ_DIR))

import hwid_launcher as hl  # noqa: E402
import meg_account_manager as mam  # noqa: E402


class _FakeAccountManager:
    """In-memory / temp-file AccountManager isolation double for Qt6 tests."""

    def __init__(self, json_path: Path, initial_accounts=None, exe_path: str = ""):
        self.json_path = json_path
        self.exe_path = exe_path
        self.accounts = list(initial_accounts or [])
        self.login_calls = []

    def load_accounts(self):
        if self.json_path.is_file():
            self.accounts = json.loads(self.json_path.read_text(encoding="utf-8")).get("accounts", [])
        return self.accounts

    def save_accounts(self):
        self.json_path.write_text(
            json.dumps({"exe_path": self.exe_path, "accounts": self.accounts}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def add_account(self, username, password="", character="", server=3, slot=None, category="Chung"):
        if any(a["username"].lower() == username.lower() for a in self.accounts):
            return False
        self.accounts.append(
            {
                "username": username,
                "password": password,
                "token": "",
                "character": character,
                "characters_list": [character] if character else [],
                "server": int(server),
                "enabled": True,
                "category": category or "Chung",
                "preferred_slot": slot,
            }
        )
        self.save_accounts()
        return True

    def update_account(self, username, password=None, character=None, server=None, new_username=None, slot=..., token=None, category=None, spot_map=None, spot_x=None, spot_y=None, spot_profile=None, cycle_minutes=None, offattack_delay_sec=None, spot_mode=None):
        for a in self.accounts:
            if a["username"].lower() == username.lower():
                if new_username:
                    a["username"] = new_username
                if password is not None:
                    a["password"] = password
                if character is not None:
                    a["character"] = character
                if server is not None:
                    a["server"] = int(server)
                if slot is not ...:
                    a["preferred_slot"] = slot
                if token is not None:
                    tok = str(token).strip()
                    if tok:
                        a["token"] = tok
                    else:
                        a.pop("token", None)
                if category is not None:
                    a["category"] = category
                if spot_profile is not None:
                    if str(spot_profile).strip():
                        a["spot_profile"] = str(spot_profile).strip()
                    else:
                        a.pop("spot_profile", None)
                if spot_map is not None:
                    if str(spot_map).strip():
                        a["spot_map"] = str(spot_map).strip()
                    else:
                        a.pop("spot_map", None)
                if spot_x is not None:
                    if int(spot_x) >= 0:
                        a["spot_x"] = int(spot_x)
                    else:
                        a.pop("spot_x", None)
                if spot_y is not None:
                    if int(spot_y) >= 0:
                        a["spot_y"] = int(spot_y)
                    else:
                        a.pop("spot_y", None)
                if cycle_minutes is not None:
                    if int(cycle_minutes) > 0:
                        a["cycle_minutes"] = int(cycle_minutes)
                    else:
                        a.pop("cycle_minutes", None)
                if offattack_delay_sec is not None:
                    if int(offattack_delay_sec) >= 0:
                        a["offattack_delay_sec"] = int(offattack_delay_sec)
                    else:
                        a.pop("offattack_delay_sec", None)
                if spot_mode is not None:
                    sm_clean = str(spot_mode).strip()
                    if sm_clean in ("spot_off", "spot_only", "none"):
                        a["spot_mode"] = sm_clean
                    else:
                        a.pop("spot_mode", None)
                self.save_accounts()
                return True
        return False

    def remove_account(self, username):
        before = len(self.accounts)
        self.accounts = [a for a in self.accounts if a["username"].lower() != username.lower()]
        self.save_accounts()
        return len(self.accounts) < before

    def remove_accounts_batch(self, usernames):
        low = {u.lower() for u in usernames}
        before = len(self.accounts)
        self.accounts = [a for a in self.accounts if a["username"].lower() not in low]
        self.save_accounts()
        return before - len(self.accounts)

    def import_from_txt(self, text_or_path):
        added = 0
        for line in str(text_or_path).splitlines():
            parts = [p.strip() for p in line.strip().split("|")]
            if parts and parts[0]:
                u = parts[0]
                pw = parts[1] if len(parts) > 1 else ""
                ch = parts[2] if len(parts) > 2 else ""
                sv = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 3
                if self.add_account(u, pw, ch, sv):
                    added += 1
        return added

    def export_to_txt(self, file_path):
        lines = [f"{a['username']}|{a.get('password', '')}|{a.get('character', '')}|{a.get('server', 3)}" for a in self.accounts]
        Path(file_path).write_text("\n".join(lines), encoding="utf-8")
        return True

    def login_existing_pid(self, pid, acc, on_log=None):
        self.login_calls.append((pid, dict(acc)))
        if on_log:
            on_log(f"🎉 [PID {pid} - {acc['username']}] ĐÃ VÀO THẾ GIỚI GAME THÀNH CÔNG!")
        return True


def _make_win(tmp_path: Path, accounts=None, slot_accounts=None, auto_login_enabled=True):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    fake_tool = tmp_path / "HWIDTool.exe"
    fake_tool.write_bytes(b"MZ")
    fake_dll = tmp_path / "HWIDTool_x64.dll"
    fake_dll.write_bytes(b"MZ")
    fake_game = tmp_path / "MEGAMU.exe"
    fake_game.write_bytes(b"MZ")

    cfg = {
        "tool_path": str(fake_tool),
        "exe_path": str(fake_game),
        "dll_path": str(fake_dll),
        "wait_ms": 250,
        "target_proc_name": "",
        "bypass_mutex": True,
        "auto_login_enabled": auto_login_enabled,
        "slot_accounts": dict(slot_accounts or {}),
        "slots": ["Slot_01", "Slot_02", "Slot_03"],
    }
    monitors = [
        ("Màn hình 1 [Chính] (1920x1040)", (0, 0, 1920, 1040)),
        ("Màn hình 2 (1280x1024)", (1920, 0, 3200, 1024)),
    ]
    fake_mgr = _FakeAccountManager(tmp_path / "megamu_accounts.json", initial_accounts=accounts, exe_path=str(fake_game))
    app = QApplication.instance() or QApplication([])
    app, win = hl._build_hwid_window_and_app(
        existing_app=app,
        initial_cfg=cfg,
        initial_monitors=monitors,
        initial_account_mgr=fake_mgr,
    )
    return app, win, fake_tool, fake_dll, fake_game, fake_mgr


class TestHwidLauncherQt6(unittest.TestCase):
    def test_qt_instantiation_tabs_and_settings_badges(self):
        with tempfile.TemporaryDirectory() as td:
            app, win, *_ = _make_win(Path(td))
            win.show()
            app.processEvents()

            # Starts on Main workspace (tab 0) so table gets maximum space
            self.assertEqual(win.stack.currentIndex(), 0)
            self.assertTrue(win.btn_tab_main.isChecked())
            self.assertFalse(win.btn_tab_accounts.isChecked())
            self.assertFalse(win.btn_tab_settings.isChecked())
            self.assertEqual(win.table.rowCount(), 3)
            self.assertEqual(win.get_table_slots(), ["Slot_01", "Slot_02", "Slot_03"])
            self.assertIn("0 / 3", win.lbl_chip_slots.text())
            self.assertIn("x64 ✓", win.lbl_chip_engine.text())
            self.assertEqual(win.cb_monitor.count(), 2)
            self.assertEqual(win.lbl_st_tool.text(), "✓ Sẵn sàng")
            self.assertEqual(win.lbl_st_exe.text(), "✓ Hợp lệ")
            self.assertEqual(win.lbl_st_dll.text(), "✓ Sẵn sàng")

            # Switch to Auto Login Accounts tab (tab 1)
            win.switch_tab(1)
            app.processEvents()
            self.assertEqual(win.stack.currentIndex(), 1)
            self.assertTrue(win.btn_tab_accounts.isChecked())
            self.assertFalse(win.btn_tab_main.isChecked())
            self.assertFalse(win.btn_tab_settings.isChecked())

            # Switch to dedicated Settings tab (tab 2) and back
            win.switch_tab(2)
            app.processEvents()
            self.assertEqual(win.stack.currentIndex(), 2)
            self.assertTrue(win.btn_tab_settings.isChecked())
            self.assertFalse(win.btn_tab_main.isChecked())
            self.assertFalse(win.btn_tab_accounts.isChecked())

            win.sp_wait.setValue(450)
            self.assertIn("450ms", win.lbl_cfg_summary.text())
            win._on_reset_defaults()
            self.assertEqual(win.sp_wait.value(), hl.DEFAULT_CONFIG["wait_ms"])

            win.switch_tab(0)
            app.processEvents()
            self.assertEqual(win.stack.currentIndex(), 0)

            # Polling while closing must be a no-op and closeEvent stops the timer
            self.assertTrue(win._pid_timer.isActive())
            win.close()
            app.processEvents()

    def test_slot_add_delete_icon_patch_and_save_config(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            app, win, *_ = _make_win(tmp_path)
            cfg_path = tmp_path / "hwid_config.json"

            with patch.object(hl, "_CONFIG_FILE", cfg_path):
                # Select-all button selects all rows without checkboxes, and toggles off cleanly
                win.btn_select_all.click()
                self.assertEqual(win._get_target_slots(selected_only=True), ["Slot_01", "Slot_02", "Slot_03"])
                win.btn_select_all.click()
                self.assertEqual(win._get_target_slots(selected_only=True), [])

                win._apply_row_patch(
                    "Slot_02",
                    {
                        "status": "● Đang chạy",
                        "pid": "4242",
                        "mutex": "Bật",
                        "hwid": "OK (Slot_02 | HWIDTool_x64.dll)",
                        "hwid_tooltip": "Seed: Slot_02\nMachineGuid: 1111-2222",
                    },
                )
                meta2 = win._rows["Slot_02"]
                self.assertEqual(meta2["it_pid"].text(), "4242")
                self.assertEqual(meta2["btn_toggle"].text(), "⏹ Đóng")
                self.assertIn("1111-2222", meta2["it_hwid"].toolTip())
                self.assertIn("1 / 3", win.lbl_chip_slots.text())

                win._apply_row_patch("Slot_02", {"status": "● Đã thoát", "pid": "-", "hwid": "-"})
                self.assertEqual(meta2["btn_toggle"].text(), "▶ Mở")
                self.assertIn("0 / 3", win.lbl_chip_slots.text())

                win.chk_bypass.setChecked(False)
                self.assertEqual(win._rows["Slot_01"]["it_mutex"].text(), "Tắt")

                # Adding slots must NOT prompt QInputDialog — auto-increments immediately
                with patch("PySide6.QtWidgets.QInputDialog.getText", side_effect=AssertionError("Must not prompt on add")):
                    win._on_add_slot()
                    win._on_add_slot()
                self.assertEqual(win.get_table_slots(), ["Slot_01", "Slot_02", "Slot_03", "Slot_04", "Slot_05"])

                # Clicking delete icon at the start of Slot_02 deletes it immediately without prompt
                win._rows["Slot_02"]["btn_del"].click()
                self.assertEqual(win.get_table_slots(), ["Slot_01", "Slot_03", "Slot_04", "Slot_05"])
                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["slots"], ["Slot_01", "Slot_03", "Slot_04", "Slot_05"])
                self.assertEqual(saved["wait_ms"], 250)
                self.assertFalse(saved["bypass_mutex"])

            win.close()
            app.processEvents()

    def test_window_arrange_and_state_actions(self):
        with tempfile.TemporaryDirectory() as td:
            app, win, *_ = _make_win(Path(td))
            win._apply_row_patch("Slot_01", {"status": "● Đang chạy", "pid": "101"})
            win._apply_row_patch("Slot_02", {"status": "● Đang chạy", "pid": "202"})

            arranged_calls = []
            state_calls = []

            with patch.object(hl, "is_pid_alive", return_value=True), \
                 patch.object(hl, "get_monitors", return_value=[("Màn hình 1 (1920x1040)", (0, 0, 1920, 1040))]), \
                 patch.object(hl, "find_windows_for_pids", return_value={101: 1001, 202: 2002}), \
                 patch.object(hl, "arrange_windows", side_effect=lambda hw, area, mode="grid", fixed_size=None, grid_shape=None: arranged_calls.append((hw, mode, fixed_size, grid_shape)) or len(hw)), \
                 patch.object(hl, "set_windows_state", side_effect=lambda hw, minimize: state_calls.append((hw, minimize)) or len(hw)):

                win._on_preset_grid(2, 2)
                self.assertEqual(arranged_calls[-1], ([1001, 2002], "grid", None, (2, 2)))
                self.assertEqual((win.sp_cols.value(), win.sp_rows.value()), (2, 2))

                win.chk_arrange_selected.setChecked(True)
                win.table.selectRow(win._rows["Slot_02"]["row"])
                win._on_preset_fixed(800, 600)
                self.assertEqual(arranged_calls[-1], ([2002], "fixed", (800, 600), None))

                win._on_win_state(True)
                self.assertEqual(state_calls[-1], ([2002], True))

            win.close()
            app.processEvents()

    def test_autologin_slot_binding_crud_and_auto_assign(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg_path = tmp_path / "hwid_config.json"
            accounts = [
                {"username": "acc_alpha", "password": "p1", "character": "CharA", "characters_list": ["CharA"], "server": 3, "category": "Farm", "preferred_slot": 2},
                {"username": "acc_beta", "password": "p2", "character": "CharB", "characters_list": [], "server": 5, "category": "Boss", "preferred_slot": None},
            ]
            app, win, *_args, mgr = _make_win(tmp_path, accounts=accounts)
            with patch.object(hl, "_CONFIG_FILE", cfg_path):
                # preferred_slot=2 seeds Slot_02 automatically on first load
                self.assertEqual(win._rows["Slot_02"]["cb_acc"].currentData(), "acc_alpha")
                self.assertEqual(win._rows["Slot_01"]["cb_acc"].currentData(), "")
                self.assertEqual(win.acc_table.rowCount(), 2)

                # Change Slot_01 combo manually -> persists to slot_accounts; assigned acc_alpha is hidden
                cb1 = win._rows["Slot_01"]["cb_acc"]
                self.assertEqual(cb1.findData("acc_alpha"), -1)
                idx_beta = cb1.findData("acc_beta")
                self.assertGreater(idx_beta, 0)
                cb1.setCurrentIndex(idx_beta)
                app.processEvents()
                # Once acc_beta is assigned to Slot_01, Slot_03 combo must not list acc_beta or acc_alpha
                cb3 = win._rows["Slot_03"]["cb_acc"]
                self.assertEqual(cb3.findData("acc_beta"), -1)
                self.assertEqual(cb3.findData("acc_alpha"), -1)

                # Running PID locks Slot_01 (AutoLogin) AND Slot_03 (manual login with no AutoLogin account)
                win._apply_row_patch("Slot_01", {"pid": "8801", "status": "🎉 Trong game"})
                self.assertFalse(cb1.isEnabled())
                win._apply_row_patch("Slot_03", {"pid": "9901", "status": "● Đang chạy"})
                self.assertFalse(cb3.isEnabled())
                win._apply_row_patch("Slot_01", {"pid": "-", "status": "● Đã đóng"})
                win._apply_row_patch("Slot_03", {"pid": "-", "status": "● Đã đóng"})
                self.assertTrue(cb1.isEnabled())
                self.assertTrue(cb3.isEnabled())

                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["slot_accounts"]["Slot_01"], "acc_beta")
                self.assertEqual(saved["slot_accounts"]["Slot_02"], "acc_alpha")

                # Import TXT adds acc_gamma, then Auto Assign assigns it to empty Slot_03
                mgr.import_from_txt("acc_gamma|p3|CharC|6\n")
                win._on_accounts_synced_from_engine()
                self.assertEqual(win.acc_table.rowCount(), 3)
                win._on_auto_assign_slots()
                self.assertEqual(win._rows["Slot_03"]["cb_acc"].currentData(), "acc_gamma")

                # Real AccountManager.update_account accepts token= without TypeError
                import meg_account_manager as mam
                with patch.object(mam, "ACCOUNTS_CONFIG_FILE", tmp_path / "real_accounts.json"):
                    real_mgr = mam.AccountManager()
                    real_mgr.accounts = [{"username": "acc_alpha", "password": "p1", "character": "CharA", "server": 3}]
                    self.assertTrue(
                        real_mgr.update_account(
                            username="acc_alpha",
                            password="p1",
                            character="CharA",
                            server=3,
                            new_username="acc_alpha",
                            slot=2,
                            token="tok_abc_123",
                            category="Farm",
                        )
                    )
                    self.assertEqual(real_mgr.accounts[0].get("token"), "tok_abc_123")
                    self.assertTrue(real_mgr.update_account(username="acc_alpha", token=""))
                    self.assertNotIn("token", real_mgr.accounts[0])

                # FakeAccountManager parity check
                self.assertTrue(
                    mgr.update_account(
                        username="acc_alpha",
                        password="p1",
                        character="CharA",
                        server=3,
                        new_username="acc_alpha",
                        slot=2,
                        token="tok_abc_123",
                        category="Farm",
                    )
                )
                self.assertEqual(win._find_account("acc_alpha").get("token"), "tok_abc_123")
                self.assertTrue(mgr.update_account(username="acc_alpha", token=""))
                self.assertNotIn("token", win._find_account("acc_alpha"))

                # Search filter narrows Accounts table without mutating slot bindings
                win.ed_acc_search.setText("CharC")
                app.processEvents()
                self.assertEqual(win.acc_table.rowCount(), 1)
                self.assertEqual(win.acc_table.item(0, 1).text(), "acc_gamma")
                win.ed_acc_search.clear()

                # Removing Slot_01 also clears Slot_01 from slot_accounts
                win._rows["Slot_01"]["btn_del"].click()
                saved2 = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertNotIn("Slot_01", saved2["slot_accounts"])

            win.close()
            app.processEvents()

    def test_launch_slots_configures_registry_and_runs_autologin_per_slot(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg_path = tmp_path / "hwid_config.json"
            accounts = [
                {"username": "farm_01", "password": "pw1", "character": "Knight1", "characters_list": [], "server": 3, "category": "Farm"},
                {"username": "farm_02", "password": "pw2", "character": "Elf2", "characters_list": [], "server": 7, "category": "Farm"},
            ]
            app, win, *_args, mgr = _make_win(
                tmp_path,
                accounts=accounts,
                slot_accounts={"Slot_01": "farm_01", "Slot_02": "farm_02"},
                auto_login_enabled=True,
            )

            launch_seeds = []
            reg_calls = []

            def _fake_launch(self_l, exe_path, dll_path, slot_seed, wait_ms=200, target_proc_name=None, bypass_mutex=True):
                launch_seeds.append(slot_seed)
                pid = 5001 if slot_seed == "Slot_01" else 5002
                return hl.LaunchResult(
                    success=True,
                    returncode=0,
                    pid=pid,
                    seed=slot_seed,
                    stdout=f"[OK] {slot_seed} PID={pid}",
                    stderr="",
                )

            def _fake_reg(server=3, username="", character=""):
                reg_calls.append((server, username, character))
                return True

            def _fake_login(pid, acc, on_log=None):
                acc["characters_list"] = [acc.get("character") or "Hero"]
                mgr.save_accounts()
                mgr.login_calls.append((pid, acc["username"], int(acc["server"])))
                if on_log:
                    on_log(f"🎉 [PID {pid} - {acc['username']}] ĐÃ VÀO THẾ GIỚI GAME THÀNH CÔNG!")
                return True

            mgr.login_existing_pid = _fake_login
            orig_sleep = time.sleep

            with patch.object(hl, "_CONFIG_FILE", cfg_path), \
                 patch.object(hl.HWIDLauncher, "launch", _fake_launch), \
                 patch.object(hl, "inspect_process_hwid", side_effect=lambda p, d: {"alive": True, "dll_loaded": True, "dll_name": "HWIDTool_x64.dll", "seed": "Slot_01" if p == 5001 else "Slot_02"}), \
                 patch.object(hl, "is_pid_alive", return_value=True), \
                 patch.object(mam, "configure_megamu_registry_for_server", side_effect=_fake_reg), \
                 patch.object(hl.time, "sleep"):

                win._launch_slots(["Slot_01", "Slot_02"])
                deadline = time.time() + 4.0
                while time.time() < deadline and (win._busy_launching or len(mgr.login_calls) < 2):
                    app.processEvents()
                    orig_sleep(0.02)
                for _ in range(10):
                    app.processEvents()
                    orig_sleep(0.01)

                self.assertEqual(launch_seeds, ["Slot_01", "Slot_02"])
                self.assertEqual(reg_calls, [(3, "farm_01", "Knight1"), (7, "farm_02", "Elf2")])
                self.assertEqual(sorted(mgr.login_calls), [(5001, "farm_01", 3), (5002, "farm_02", 7)])
                self.assertEqual(win._rows["Slot_01"]["it_pid"].text(), "5001")
                self.assertEqual(win._rows["Slot_02"]["it_pid"].text(), "5002")
                self.assertEqual(win._rows["Slot_01"]["it_status"].text(), "🎉 Trong game")
                self.assertEqual(win._rows["Slot_02"]["it_status"].text(), "🎉 Trong game")

                # Re-calling _launch_slots on already-running Slot_01 / Slot_02 must skip them
                prev_launches = len(launch_seeds)
                win._launch_slots(["Slot_01", "Slot_02"])
                self.assertEqual(len(launch_seeds), prev_launches)

                # Closing Slot_01 allows Slot_01 to be launched again while Slot_02 stays skipped
                win._apply_row_patch("Slot_01", {"pid": "-", "status": "● Đã đóng"})
                win._launch_slots(["Slot_01", "Slot_02"])
                deadline2 = time.time() + 4.0
                while time.time() < deadline2 and (win._busy_launching or len(launch_seeds) < prev_launches + 1):
                    app.processEvents()
                    orig_sleep(0.02)
                self.assertEqual(launch_seeds[prev_launches:], ["Slot_01"])

            win.close()
            app.processEvents()

    def test_spot_dispatch_and_offattack_after_autologin_and_manual(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg_path = tmp_path / "hwid_config.json"
            accounts = [
                {"username": "farm_01", "password": "p1", "character": "Char1", "server": 3},
                {"username": "farm_02", "password": "p2", "character": "Char2", "server": 4, "spot_map": "kanturu3", "spot_x": 88, "spot_y": 144},
            ]
            app, win, *_args, mgr = _make_win(
                tmp_path,
                accounts=accounts,
                slot_accounts={"Slot_01": "farm_01", "Slot_02": "farm_02"},
                auto_login_enabled=True,
            )

            dispatch_calls = []

            def _fake_dispatch(pid, map_name="arena", target_x=125, target_y=125, enable_helper=True, auto_offattack=False, offattack_delay_sec=60.0, throttle_fps=True, target_fps=15, on_log=None, cancel_check=None, on_offattack_countdown=None):
                dispatch_calls.append((pid, map_name, target_x, target_y, enable_helper, auto_offattack, throttle_fps, target_fps))
                if on_log:
                    on_log(f"💤 [PID {pid}] Đã gửi lệnh /offattack tại bãi ({target_x}, {target_y})!")
                return True

            mgr.dispatch_account_to_spot = _fake_dispatch

            with patch.object(hl, "_CONFIG_FILE", cfg_path), \
                 patch.object(hl, "is_pid_alive", return_value=True):
                win.cb_spot_map.setCurrentText("icarus")
                win.sp_spot_x.setValue(77)
                win.sp_spot_y.setValue(190)
                win.chk_spot_helper.setChecked(True)
                win.chk_spot_offattack.setChecked(True)
                win.chk_spot_fps.setChecked(True)
                win.sp_spot_fps.setValue(12)
                win.chk_auto_spot.setChecked(True)
                app.processEvents()

                cfg = win.current_cfg()
                self.assertTrue(cfg["auto_spot_enabled"])
                self.assertEqual(cfg["spot_map"], "icarus")
                self.assertEqual((cfg["spot_x"], cfg["spot_y"]), (77, 190))
                self.assertTrue(cfg["spot_auto_offattack"])

                win._run_autologin_for_pid("Slot_01", 6101, accounts[0])
                win._run_autologin_for_pid("Slot_02", 6102, accounts[1])
                app.processEvents()

                self.assertEqual(
                    dispatch_calls,
                    [
                        (6101, "icarus", 77, 190, True, True, True, 12),
                        (6102, "kanturu3", 88, 144, True, True, True, 12),
                    ],
                )
                self.assertEqual(win._rows["Slot_01"]["it_status"].text(), "💤 OffAttack (Đã đóng)")
                self.assertEqual(win._rows["Slot_02"]["it_status"].text(), "💤 OffAttack (Đã đóng)")
                self.assertEqual(win._rows["Slot_01"]["it_pid"].text(), "-")
                self.assertEqual(win._rows["Slot_02"]["it_pid"].text(), "-")

                reopened = []
                with patch.object(
                    win,
                    "_launch_slots",
                    side_effect=lambda slots, force_autologin=False, force_autospot=False: reopened.append(
                        (list(slots), force_autologin, force_autospot)
                    ),
                ):
                    win._slot_next_cycle_at["Slot_01"] = time.time() - 1.0
                    win._slot_next_cycle_at["Slot_02"] = time.time() - 1.0
                    win._on_spot_cycle_tick()
                self.assertEqual(reopened, [(["Slot_01", "Slot_02"], True, True)])

                import meg_direct_engine as mde
                import meg_auto_worker as maw
                sent_chats = []

                class _FakeEng:
                    is_ready = True
                    def get_scene_state(self): return {"type": 4, "worldReady": True}
                    def get_player_info(self, allow_blocking=True): return {"mapId": 0, "x": 77, "y": 190, "isMoving": False, "name": "Char1"}
                    def start_auto_move(self, x, y, helper=True): return True
                    def stop_auto_move(self): return True
                    def is_helper_active(self): return True
                    def stop_helper(self): return True
                    def start_helper(self, x=None, y=None, force_restart=False): return True
                    def send_chat(self, cmd): sent_chats.append(cmd); return True
                    def set_target_fps(self, fps): return True

                with patch.object(mam, "ACCOUNTS_CONFIG_FILE", tmp_path / "real_acc.json"), \
                     patch.object(mam.psutil, "pid_exists", return_value=True), \
                     patch.object(mam.time, "sleep"), \
                     patch.object(mde.MegDirectEngine, "get_engine", return_value=_FakeEng()):
                    real_mgr = mam.AccountManager()
                    ok = real_mgr.dispatch_account_to_spot(
                        pid=6101,
                        map_name="arena",
                        target_x=77,
                        target_y=190,
                        enable_helper=True,
                        auto_offattack=True,
                        offattack_delay_sec=0,
                        throttle_fps=True,
                        target_fps=15,
                    )
                    self.assertTrue(ok)
                    self.assertIn("/m arena", sent_chats)
                    self.assertIn("/offattack", sent_chats)

                # Test full map list from config/map_commands.json + 60s stability + PK recovery
                maps_all = hl._load_megamu_map_names()
                self.assertGreaterEqual(len(maps_all), 50)
                self.assertIn("Arena", maps_all)
                self.assertIn("Swamp of Darkness", maps_all)

                fake_clock = [1000.0]
                pk_chats = []
                pk_moves = []
                step = [0]

                class _FakePkEng:
                    is_ready = True
                    def get_scene_state(self): return {"type": 4, "worldReady": True}
                    def get_player_info(self, allow_blocking=True):
                        step[0] += 1
                        # Step 5 (during 60s wait) & Step 6 (inside _ensure_at_spot): still in safe zone Map 0 after PK
                        if step[0] in (5, 6):
                            return {"mapId": 0, "x": 10, "y": 10, "hp": 0, "maxHp": 1000, "isMoving": False, "name": "Char1"}
                        # Step 7+: back on Arena at spot (77,190)
                        return {"mapId": 6, "x": 77, "y": 190, "hp": 1000, "maxHp": 1000, "isMoving": False, "name": "Char1"}
                    def start_auto_move(self, x, y, helper=True): pk_moves.append((x, y)); return True
                    def stop_auto_move(self): return True
                    def is_helper_active(self): return True
                    def stop_helper(self): return True
                    def start_helper(self, x=None, y=None, force_restart=False): return True
                    def send_chat(self, cmd): pk_chats.append(cmd); return True
                    def set_target_fps(self, fps): return True

                def _adv_sleep(dt):
                    fake_clock[0] += float(dt)

                with patch.object(mam, "ACCOUNTS_CONFIG_FILE", tmp_path / "real_acc2.json"), \
                     patch.object(mam.psutil, "pid_exists", return_value=True), \
                     patch.object(mam.time, "sleep", side_effect=_adv_sleep), \
                     patch.object(mam.time, "time", side_effect=lambda: fake_clock[0]), \
                     patch.object(mde.MegDirectEngine, "get_engine", return_value=_FakePkEng()):
                    real_mgr2 = mam.AccountManager()
                    ok2 = real_mgr2.dispatch_account_to_spot(
                        pid=6101,
                        map_name="Arena",
                        target_x=77,
                        target_y=190,
                        enable_helper=True,
                        auto_offattack=True,
                        offattack_delay_sec=60.0,
                        throttle_fps=True,
                        target_fps=15,
                    )
                    self.assertTrue(ok2)
                    # Warped back after PK, waited 60s stable, then sent /offattack
                    self.assertIn("/m arena", pk_chats)
                    self.assertEqual(pk_chats[-1], "/offattack")
                    self.assertGreaterEqual(fake_clock[0] - 1000.0, 60.0)

            win.close()
            app.processEvents()

    def test_multi_spot_profiles_and_periodic_cycle(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg_path = tmp_path / "hwid_config.json"
            accounts = [
                {"username": "farm_01", "password": "p1", "character": "Char1", "server": 3},
                {"username": "farm_02", "password": "p2", "character": "Char2", "server": 4},
            ]
            app, win, *_args, mgr = _make_win(
                tmp_path,
                accounts=accounts,
                slot_accounts={"Slot_01": "farm_01", "Slot_02": "farm_02"},
                auto_login_enabled=True,
            )

            dispatch_calls = []
            relaunch_calls = []

            def _fake_dispatch(pid, map_name="arena", target_x=125, target_y=125, enable_helper=True, auto_offattack=False, offattack_delay_sec=60.0, throttle_fps=True, target_fps=15, on_log=None, cancel_check=None, on_offattack_countdown=None):
                dispatch_calls.append((pid, map_name, target_x, target_y, enable_helper, auto_offattack))
                return True

            mgr.dispatch_account_to_spot = _fake_dispatch

            with patch.object(hl, "_CONFIG_FILE", cfg_path):
                # Create two distinct Spot Profiles
                win.cb_spot_profile.setCurrentText("Bãi Icarus")
                win.cb_spot_map.setCurrentText("icarus")
                win.sp_spot_x.setValue(42)
                win.sp_spot_y.setValue(188)
                win.chk_spot_helper.setChecked(True)
                win.chk_spot_offattack.setChecked(True)
                win._on_save_spot_profile()

                win.cb_spot_profile.setCurrentText("Bãi Kanturu3")
                win.cb_spot_map.setCurrentText("kanturu3")
                win.sp_spot_x.setValue(99)
                win.sp_spot_y.setValue(111)
                win.chk_spot_helper.setChecked(False)
                win.chk_spot_offattack.setChecked(True)
                win._on_save_spot_profile()

                # Assign different profile & per-account cycle_minutes to farm_01
                win._on_account_spot_profile_changed("farm_01", "Bãi Icarus")
                mgr.update_account("farm_01", cycle_minutes=7)
                win._on_account_spot_profile_changed("farm_02", "Bãi Kanturu3")
                win.chk_auto_spot.setChecked(True)
                win.chk_spot_cycle.setChecked(True)
                win.sp_spot_cycle_min.setValue(15)
                win._refresh_all_spot_cells()
                app.processEvents()

                self.assertIn("icarus (42,188)", win._rows["Slot_01"]["lbl_spot"].text())
                self.assertIn("kanturu3 (99,111)", win._rows["Slot_02"]["lbl_spot"].text())

                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_autologin_for_pid("Slot_01", 7001, accounts[0])
                    win._run_autologin_for_pid("Slot_02", 7002, accounts[1])
                app.processEvents()

                self.assertEqual(
                    dispatch_calls,
                    [
                        (7001, "icarus", 42, 188, True, True),
                        (7002, "kanturu3", 99, 111, False, True),
                    ],
                )
                self.assertIn("Slot_01", win._slot_next_cycle_at)
                self.assertIn("Slot_02", win._slot_next_cycle_at)
                # farm_01 uses 7m (<= 420s), farm_02 uses global 15m (> 420s)
                rem1 = win._slot_next_cycle_at["Slot_01"] - time.time()
                rem2 = win._slot_next_cycle_at["Slot_02"] - time.time()
                self.assertLessEqual(rem1, 425)
                self.assertGreater(rem2, 600)
                win._refresh_all_spot_cells()
                self.assertIn("⏳", win._rows["Slot_01"]["lbl_spot"].text())
                self.assertIn("icarus (42,188)", win._rows["Slot_01"]["lbl_spot"].text())

                # Inline per-account Map/X/Y/OffAttack/Relog edit updates Tab 0 & resolves separately
                win._on_account_inline_spot_changed("farm_01", spot_map="vulcanus", spot_x=155, spot_y=66, cycle_minutes=12, offattack_delay_sec=180)
                sp_res = win._resolve_spot_cfg_for_account(win._find_account("farm_01"))
                self.assertEqual(sp_res["offattack_delay_sec"], 180)
                self.assertEqual(sp_res["cycle_minutes"], 12)
                self.assertIn("vulcanus (155,66)", win._rows["Slot_01"]["lbl_spot"].text())
                win._on_account_inline_spot_changed("farm_01", spot_map="", spot_x=-1, spot_y=-1, cycle_minutes=7, offattack_delay_sec=-1)

                # Simulate cycle expiry: Slot_01 dead (re-launches), Slot_02 alive in scene=4 (re-dispatches + offattack)
                win._apply_row_patch("Slot_01", {"pid": "-"})
                win._apply_row_patch("Slot_02", {"pid": "7002"})
                win._slot_next_cycle_at["Slot_01"] = time.time() - 5.0
                win._slot_next_cycle_at["Slot_02"] = time.time() - 5.0

                import meg_direct_engine as mde

                class _FakeCycleEng:
                    is_ready = True
                    def get_scene_state(self): return {"type": 4, "worldReady": True}

                orig_sleep = time.sleep
                with patch.object(win, "_launch_slots", side_effect=lambda t, force_autologin=False, force_autospot=False: relaunch_calls.append((t, force_autologin, force_autospot))), \
                     patch.object(hl, "is_pid_alive", side_effect=lambda p: int(p) == 7002), \
                     patch.object(mde.MegDirectEngine, "get_engine", return_value=_FakeCycleEng()):
                    win._on_spot_cycle_tick()
                    deadline = time.time() + 2.0
                    while time.time() < deadline and (len(dispatch_calls) < 3 or "Slot_02" in win._slot_cycle_busy):
                        app.processEvents()
                        orig_sleep(0.02)

                self.assertEqual(relaunch_calls, [(["Slot_01"], True, True)])
                self.assertEqual(dispatch_calls[-1], (7002, "kanturu3", 99, 111, False, True))

                # PK / Wrong-Map Watchdog detects player on wrong map (0 != 37 Kanturu3) and auto-dispatches back
                class _FakeWrongMapEng:
                    is_ready = True
                    def get_scene_state(self): return {"type": 4, "worldReady": True}
                    def get_player_info(self, allow_blocking=True): return {"mapId": 0, "x": 125, "y": 125, "hp": 1000, "maxHp": 1000}

                with patch.object(hl, "is_pid_alive", return_value=True), \
                     patch.object(mde.MegDirectEngine, "get_engine", return_value=_FakeWrongMapEng()):
                    win._check_slot_pk_or_wrong_map("Slot_02", 7002, accounts[1], win.current_cfg())
                self.assertEqual(len(dispatch_calls), 4)
                self.assertEqual(dispatch_calls[-1], (7002, "kanturu3", 99, 111, False, True))

                # When killerName is detected on PK, execute_pk_report runs before returning to spot
                import meg_pk_reporter as mpr
                report_calls = []

                class _FakePkKilledEng(_FakeWrongMapEng):
                    def get_pk_report_status(self):
                        return {"ok": True, "killerName": "BadPKer", "isDead": False}

                with patch.object(hl, "is_pid_alive", return_value=True), \
                     patch.object(mde.MegDirectEngine, "get_engine", return_value=_FakePkKilledEng()), \
                     patch.object(mpr, "execute_pk_report", side_effect=lambda eng, **kw: report_calls.append(kw.get("killer_name")) or {"ok": True}):
                    win._check_slot_pk_or_wrong_map("Slot_02", 7002, accounts[1], win.current_cfg())
                self.assertEqual(report_calls, ["BadPKer"])
                self.assertEqual(len(dispatch_calls), 5)

                # Unchecking chk_auto_spot skips spot/offattack config even with cycle_minutes set
                win.chk_auto_spot.setChecked(False)
                app.processEvents()
                prev_cnt = len(dispatch_calls)
                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_autologin_for_pid("Slot_01", 7001, accounts[0], cfg=win.current_cfg())
                self.assertEqual(len(dispatch_calls), prev_cnt)
                self.assertIn("Chưa bật Ra bãi", win._rows["Slot_01"]["lbl_spot"].text())

                # Per-account spot_mode="none" skips spot/offattack; "spot_only" runs spot without /offattack
                win.chk_auto_spot.setChecked(True)
                mgr.update_account("farm_01", spot_mode="none")
                mgr.update_account("farm_02", spot_mode="spot_only")
                app.processEvents()
                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_autologin_for_pid("Slot_01", 7001, accounts[0], cfg=win.current_cfg())
                    win._run_autologin_for_pid("Slot_02", 7002, accounts[1], cfg=win.current_cfg())
                self.assertEqual(len(dispatch_calls), prev_cnt + 1)
                self.assertEqual(dispatch_calls[-1], (7002, "kanturu3", 99, 111, False, False))
                self.assertIn("Tắt riêng", win._rows["Slot_01"]["lbl_spot"].text())

                # Manual-login Slot_03: default has no spot/offattack; optional _slot_spots setup enables it
                win._refresh_all_spot_cells()
                self.assertIn("Đăng nhập ngoài", win._rows["Slot_03"]["lbl_spot"].text())
                self.assertFalse(win._resolve_spot_cfg_for_account(None, win.current_cfg(), slot_name="Slot_03")["spot_enabled"])
                win._slot_spots["Slot_03"] = {
                    "spot_mode": "spot_off",
                    "spot_profile": "",
                    "spot_map": "Aida 1",
                    "spot_x": 55,
                    "spot_y": 77,
                    "offattack_delay_sec": 45,
                    "cycle_minutes": 10,
                }
                win._refresh_all_spot_cells()
                self.assertIn("Aida 1 (55,77)", win._rows["Slot_03"]["lbl_spot"].text())
                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_spot_dispatch_for_pid("Slot_03", 7003, acc=None, cfg=win.current_cfg())
                self.assertEqual(dispatch_calls[-1], (7003, "Aida 1", 55, 77, False, True))

                # force_autospot must NOT override spot_mode="none"
                cnt_before_none = len(dispatch_calls)
                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_autologin_for_pid("Slot_01", 7001, accounts[0], force_autospot=True, cfg=win.current_cfg())
                self.assertEqual(len(dispatch_calls), cnt_before_none)

                # Per-row btn_pause pauses only that slot without affecting other slots
                row_pause_btn = win._rows["Slot_02"]["btn_pause"]
                row_pause_btn.setChecked(True)
                app.processEvents()
                self.assertTrue(win._is_slot_paused("Slot_02"))
                self.assertFalse(win._is_slot_paused("Slot_03"))
                self.assertEqual(row_pause_btn.text(), "▶")
                self.assertIn("Tạm dừng", win._rows["Slot_02"]["lbl_spot"].text())
                with patch.object(hl, "is_pid_alive", return_value=True):
                    win._run_autologin_for_pid("Slot_02", 7002, accounts[1], force_autospot=True)
                    win._run_spot_dispatch_for_pid("Slot_02", 7002, acc=accounts[1])
                self.assertEqual(len(dispatch_calls), cnt_before_none)
                row_pause_btn.setChecked(False)
                app.processEvents()
                self.assertFalse(win._is_slot_paused("Slot_02"))
                self.assertEqual(row_pause_btn.text(), "⏸")

            win.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
