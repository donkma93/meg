# -*- coding: utf-8 -*-
"""
MEGAMU HWID Profile Configuration Store (`config/hwid_profiles.json`)
=====================================================================
Manages persistent HWID spoofing settings:
  - enabled: bool
  - mode: "frida" | "native_dll"
  - machine_salt: str (deterministic salt for this installation)
  - redirect_game_registry: bool (optional Software\\MEGAMU_<slotTag> isolation)
  - slots: Slot_01 .. Slot_50 (seed_override, seed_epoch)
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from core.hwid_profile import DEFAULT_SALT, HwidProfile, generate_profile

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config" / "hwid_profiles.json"

MAX_HWID_SLOTS = 50
VALID_MODES = ("frida", "native_dll")


def slot_key_for_index(slot_idx: int) -> str:
    idx = max(1, min(MAX_HWID_SLOTS, int(slot_idx)))
    return f"Slot_{idx:02d}"


def _build_default_config(machine_salt: Optional[str] = None) -> Dict[str, Any]:
    salt = machine_salt or f"{DEFAULT_SALT}:{secrets.token_hex(8)}"
    slots = {
        slot_key_for_index(i): {"seed_override": "", "seed_epoch": 0}
        for i in range(1, MAX_HWID_SLOTS + 1)
    }
    return {
        "schema_version": 1,
        "enabled": True,
        "mode": "frida",
        "machine_salt": salt,
        "redirect_game_registry": False,
        "slots": slots,
    }


class HwidConfigManager:
    """Thread-safe atomic manager for `config/hwid_profiles.json`."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = _build_default_config()
        self.load()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if not self.config_path.is_file():
                self._data = _build_default_config()
                self.save()
                return dict(self._data)
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raw = {}
            except Exception:
                raw = {}

            base = _build_default_config(
                machine_salt=str(raw.get("machine_salt") or "").strip() or None
            )
            base["enabled"] = bool(raw.get("enabled", True))
            mode = str(raw.get("mode", "frida")).strip().lower()
            base["mode"] = mode if mode in VALID_MODES else "frida"
            base["redirect_game_registry"] = bool(raw.get("redirect_game_registry", False))

            raw_slots = raw.get("slots")
            if isinstance(raw_slots, dict):
                for i in range(1, MAX_HWID_SLOTS + 1):
                    k = slot_key_for_index(i)
                    entry = raw_slots.get(k)
                    if isinstance(entry, dict):
                        base["slots"][k] = {
                            "seed_override": str(entry.get("seed_override", "") or "").strip(),
                            "seed_epoch": max(0, int(entry.get("seed_epoch", 0) or 0)),
                        }
            self._data = base
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._data, indent=2, ensure_ascii=False)
            tmp = self.config_path.with_suffix(".json.tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(str(tmp), str(self.config_path))

    @property
    def enabled(self) -> bool:
        with self._lock:
            return bool(self._data.get("enabled", True))

    @property
    def mode(self) -> str:
        with self._lock:
            m = str(self._data.get("mode", "frida")).strip().lower()
            return m if m in VALID_MODES else "frida"

    @property
    def machine_salt(self) -> str:
        with self._lock:
            return str(self._data.get("machine_salt") or DEFAULT_SALT)

    @property
    def redirect_game_registry(self) -> bool:
        with self._lock:
            return bool(self._data.get("redirect_game_registry", False))

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def update_settings(
        self,
        *,
        enabled: Optional[bool] = None,
        mode: Optional[str] = None,
        machine_salt: Optional[str] = None,
        redirect_game_registry: Optional[bool] = None,
    ) -> None:
        with self._lock:
            if enabled is not None:
                self._data["enabled"] = bool(enabled)
            if mode is not None:
                m = str(mode).strip().lower()
                if m in VALID_MODES:
                    self._data["mode"] = m
            if machine_salt is not None:
                s = str(machine_salt).strip()
                if s:
                    self._data["machine_salt"] = s
            if redirect_game_registry is not None:
                self._data["redirect_game_registry"] = bool(redirect_game_registry)
            self.save()

    def get_slot_config(self, slot_idx: int) -> Dict[str, Any]:
        with self._lock:
            k = slot_key_for_index(slot_idx)
            entry = self._data.setdefault("slots", {}).setdefault(
                k, {"seed_override": "", "seed_epoch": 0}
            )
            return dict(entry)

    def set_slot_override(self, slot_idx: int, seed_override: str) -> None:
        with self._lock:
            k = slot_key_for_index(slot_idx)
            entry = self._data.setdefault("slots", {}).setdefault(
                k, {"seed_override": "", "seed_epoch": 0}
            )
            entry["seed_override"] = str(seed_override or "").strip()
            self.save()

    def reset_slot_seed(self, slot_idx: int) -> int:
        """Rotate a single slot to a fresh deterministic hardware identity."""
        with self._lock:
            k = slot_key_for_index(slot_idx)
            entry = self._data.setdefault("slots", {}).setdefault(
                k, {"seed_override": "", "seed_epoch": 0}
            )
            entry["seed_override"] = ""
            entry["seed_epoch"] = int(entry.get("seed_epoch", 0) or 0) + 1
            new_epoch = entry["seed_epoch"]
            self.save()
            return new_epoch

    def resolve_slot_seed(self, slot_idx: int, account_name: str = "") -> str:
        with self._lock:
            k = slot_key_for_index(slot_idx)
            entry = self.get_slot_config(slot_idx)
            override = str(entry.get("seed_override", "") or "").strip()
            epoch = int(entry.get("seed_epoch", 0) or 0)
            if override:
                base = override
            else:
                acc = str(account_name or "").strip()
                base = f"{k}:{acc}" if acc else k
            return f"{base}#r{epoch}" if epoch > 0 else base

    def get_profile_for_slot(self, slot_idx: int, account_name: str = "") -> HwidProfile:
        seed = self.resolve_slot_seed(slot_idx, account_name=account_name)
        return generate_profile(seed, salt=self.machine_salt)


_DEFAULT_MANAGER: Optional[HwidConfigManager] = None
_DEFAULT_MANAGER_LOCK = threading.Lock()


def get_hwid_config_manager() -> HwidConfigManager:
    global _DEFAULT_MANAGER
    with _DEFAULT_MANAGER_LOCK:
        if _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = HwidConfigManager()
        return _DEFAULT_MANAGER


__all__ = [
    "DEFAULT_CONFIG_PATH",
    "MAX_HWID_SLOTS",
    "VALID_MODES",
    "slot_key_for_index",
    "HwidConfigManager",
    "get_hwid_config_manager",
]
