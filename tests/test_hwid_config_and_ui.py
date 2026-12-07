# -*- coding: utf-8 -*-
"""
Unit tests for:
  - core/hwid_config.py (`config/hwid_profiles.json` persistence, overrides, reset)
  - meg_account_manager.py (`_REGISTRY_WRITE_LOCK` serialization & `spawn_client_for_slot`)
  - ui_qt/train_tab.py & ui_qt/dialogs.py (`Mở` / `Mở Nhóm` / `HwidProfileConfigDialogQt`)
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.hwid_config import HwidConfigManager, MAX_HWID_SLOTS, slot_key_for_index  # noqa: E402
from core.hwid_profile import validate_profile  # noqa: E402


def test_hwid_config_manager_persistence_override_and_reset(tmp_path: Path):
    cfg_file = tmp_path / "hwid_profiles.json"
    mgr = HwidConfigManager(config_path=cfg_file)

    assert cfg_file.is_file()
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert raw["enabled"] is True
    assert raw["mode"] == "frida"
    assert len(raw["slots"]) == MAX_HWID_SLOTS
    assert "Slot_01" in raw["slots"] and "Slot_50" in raw["slots"]

    # Deterministic profile for Slot_01
    p1_initial = mgr.get_profile_for_slot(1)
    assert validate_profile(p1_initial) == []
    assert p1_initial == mgr.get_profile_for_slot(1)

    # Override Slot_03 seed and reload from disk
    mgr.set_slot_override(3, "custom_slot3_seed")
    mgr.update_settings(enabled=False, mode="native_dll", redirect_game_registry=True)

    mgr2 = HwidConfigManager(config_path=cfg_file)
    assert mgr2.enabled is False
    assert mgr2.mode == "native_dll"
    assert mgr2.redirect_game_registry is True
    assert mgr2.get_slot_config(3)["seed_override"] == "custom_slot3_seed"
    assert mgr2.resolve_slot_seed(3) == "custom_slot3_seed"

    # Reset Slot_01 rotates ONLY Slot_01 and leaves Slot_02 untouched
    p2_before = mgr2.get_profile_for_slot(2)
    new_epoch = mgr2.reset_slot_seed(1)
    assert new_epoch == 1
    p1_after = mgr2.get_profile_for_slot(1)
    assert p1_after.profile_id != p1_initial.profile_id
    assert p1_after.machine_guid != p1_initial.machine_guid
    assert mgr2.get_profile_for_slot(2) == p2_before


def test_registry_write_lock_serializes_concurrent_calls():
    import meg_account_manager as mam

    active_inside = 0
    max_concurrent = 0
    counter_lock = threading.Lock()

    class _FakeKey:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    def _fake_open_key(*args, **kwargs):
        nonlocal active_inside, max_concurrent
        with counter_lock:
            active_inside += 1
            max_concurrent = max(max_concurrent, active_inside)
        time.sleep(0.02)
        with counter_lock:
            active_inside -= 1
        return _FakeKey()

    with patch.object(mam.winreg, "OpenKey", side_effect=_fake_open_key), \
         patch.object(mam.winreg, "QueryValueEx", return_value=(b"{}\x00", 3)), \
         patch.object(mam.winreg, "SetValueEx", return_value=None):
        threads = [
            threading.Thread(target=mam.configure_megamu_registry_for_server, args=(i + 1, f"u{i}", f"c{i}"))
            for i in range(6)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

    assert max_concurrent == 1, f"Expected serialized registry access (max=1), got {max_concurrent}"


def test_spawn_client_for_slot_uses_lock_and_returns_pid(tmp_path: Path):
    import meg_account_manager as mam

    fake_exe = tmp_path / "MEGAMU.exe"
    fake_exe.write_bytes(b"MZ")

    mgr = mam.AccountManager.__new__(mam.AccountManager)
    mgr._lock = threading.Lock()
    mgr.accounts = [{"username": "hero01", "character": "Knight", "server": 4, "preferred_slot": 2}]
    mgr.exe_path = str(fake_exe)
    mgr.spot_config = dict(mam.DEFAULT_SPOT_CONFIG)

    fake_proc = SimpleNamespace(pid=42424)
    logs = []
    with patch.object(mam, "configure_megamu_registry_for_server", return_value=True) as mock_reg, \
         patch.object(mam.subprocess, "Popen", return_value=fake_proc) as mock_popen:
        pid = mgr.spawn_client_for_slot(2, on_log=logs.append)

    assert pid == 42424
    mock_reg.assert_called_once_with(server=4, username="hero01", character="Knight")
    mock_popen.assert_called_once_with([str(fake_exe)], cwd=str(tmp_path))
    assert any("42424" in m for m in logs)


def test_qt_train_tab_and_hwid_dialog_offscreen(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    PySide6 = pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from ui_qt.train_tab import TrainTabQt
    from ui_qt.dialogs import HwidProfileConfigDialogQt

    app = QApplication.instance() or QApplication([])

    launched_slots = []
    batch_called = []
    hwid_called = []
    fake_ctrls = [
        SimpleNamespace(slot_idx=1, profile_index=1, respawn_delay=15.0, auto_add_point=False),
        SimpleNamespace(slot_idx=2, profile_index=2, respawn_delay=20.0, auto_add_point=True),
    ]

    tab = TrainTabQt(
        controllers=fake_ctrls,
        on_launch_slot=lambda s: launched_slots.append(s),
        on_launch_batch=lambda: batch_called.append(True),
        on_hwid_config=lambda: hwid_called.append(True),
    )

    assert 1 in tab._rows and 2 in tab._rows
    assert "btn_launch" in tab._rows[1]
    tab._rows[2]["btn_launch"].click()
    assert launched_slots == [2]

    # Verify HwidProfileConfigDialogQt initializes, previews, and saves cleanly
    cfg_mgr = HwidConfigManager(config_path=tmp_path / "hwid_profiles.json")
    dlg = HwidProfileConfigDialogQt(config_mgr=cfg_mgr, slot_count=10)
    assert "slotTag" in dlg.txt_preview.toPlainText()
    dlg.ed_override.setText("qa_seed_slot1")
    dlg._save_all()
    assert cfg_mgr.get_slot_config(1)["seed_override"] == "qa_seed_slot1"
    tab.close()
    dlg.close()
    app.processEvents()
