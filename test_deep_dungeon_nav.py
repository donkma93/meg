#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests verifying Deep Dungeon 1..5 navigation fixes:
  1. GateCatalog does NOT misclassify Deep Dungeon 1..4 (or Kubera/Dungeon/Atlans/Icarus/Kanturu/Raklion/Crywolf)
     return portals as [Gate] destinations that eject the player back to Lorencia / previous floors.
  2. Only the 6 real [Gate] staging maps (Alkmar, Ubaid, Debenter, Uruk, Nars, Nixies) resolve portal_gate_id > 0.
  3. MapResolver resolves Deep Dungeon 1..5, Swamp of Darkness, Kubera Mine, Abyss of Atlans 1..3
     with exact /move <command> (matching MEGAMU MTeleportWindow) and exact MapIDs (116..120, 122, 123, 128..130).
  4. AutoTrainWorker already inside Deep Dungeon 1..5 walks directly to target coordinates without
     calling enter_gate(543) or sending back to Lorencia, and disarms Auto-Confirm Gate.
  5. Map 120 (Deep Dungeon 5) is NOT misclassified as Devil Square in meg_auto_worker.py or meg_direct_engine.py.
"""

import os
import pathlib
import unittest

from meg_auto_worker import AutoTrainWorker, MapResolver
from meg_gate_navigator import GateCatalog


class TestDeepDungeonNavigation(unittest.TestCase):
    def test_gate_catalog_no_false_return_portals_on_normal_maps(self):
        if not os.path.exists("config/world_gates_cache.json"):
            self.skipTest("Missing config/world_gates_cache.json")
        cat = GateCatalog()
        self.assertGreater(cat.load_cache(), 500)

        # Deep Dungeon 1..5 must resolve to their true map_ids with portal_gate_id == -1
        dd_expected = {
            "Deep Dungeon 1": 116,
            "Deep Dungeon 2": 117,
            "Deep Dungeon 2 [Ruud]": 117,
            "Deep Dungeon 3": 118,
            "Deep Dungeon 4": 119,
            "Deep Dungeon 5": 120,
            "Swamp of Darkness": 122,
            "Kubera Mine": 123,
            "Dungeon": 1,
            "Atlans [Ruud]": 7,
            "Icarus": 10,
            "Kanturu": 37,
            "Kanturu Relics": 38,
            "Raklion [Ruud]": 57,
            "Crywolf [G]": 34,
        }
        for name, exp_map in dd_expected.items():
            res = cat.resolve_target(name)
            self.assertTrue(res["ok"], f"resolve_target failed for {name}")
            self.assertEqual(res["portal_gate_id"], -1, f"{name} wrongly matched portal #{res['portal_gate_id']}")
            self.assertEqual(res["map_id"], exp_map, f"{name} expected map {exp_map}, got {res['map_id']}")

        # Audit ALL moves in cache: ONLY the 6 real [Gate] staging maps may return portal_gate_id > 0
        allowed_staging = {
            "Alkmar [Gate]",
            "Ubaid [Gate]",
            "Debenter [Gate]",
            "Uruk M. [Gate]",
            "Nars [Gate]",
            "Nixies Lake [Ruud]",
        }
        detected_staging = set()
        for mv in cat.moves:
            res = cat.resolve_target(mv.name)
            if res.get("portal_gate_id", -1) > 0:
                detected_staging.add(mv.name)
        self.assertEqual(detected_staging, allowed_staging)

    def test_map_resolver_deep_dungeon_commands_and_ids(self):
        mr = MapResolver(os.path.abspath("config/map_commands.json"))
        cases = [
            ("Deep Dungeon 1", "/move Deep Dungeon 1", "/m Deep Dungeon 1", 116),
            ("Deep Dungeon 2", "/move Deep Dungeon 2", "/m Deep Dungeon 2", 117),
            ("Deep Dungeon 3", "/move Deep Dungeon 3", "/m Deep Dungeon 3", 118),
            ("Deep Dungeon 4", "/move Deep Dungeon 4", "/m Deep Dungeon 4", 119),
            ("Deep Dungeon 5", "/move Deep Dungeon 5", "/m Deep Dungeon 5", 120),
            ("Swamp of Darkness", "/move Swamp of Darkness", "/m Swamp of Darkness", 122),
            ("Kubera Mine", "/move Kubera Mine", "/m Kubera Mine", 123),
            ("Abyss of Atlans 1", "/move Atlans Abyss 1", "/m Atlans Abyss 1", 128),
            ("Abyss of Atlans 2", "/move Atlans Abyss 2", "/m Atlans Abyss 2", 129),
            ("Abyss of Atlans 3", "/move Atlans Abyss 3", "/m Atlans Abyss 3", 130),
            # Single-word maps keep /m prefix
            ("Lorencia", "/m lorencia", "/m lorencia", 0),
            ("Atlans 2", "/m atlans2", "/m atlans2", 7),
        ]
        for name, exp_cmd, exp_alt, exp_id in cases:
            self.assertEqual(mr.resolve(name), exp_cmd, f"resolve({name})")
            self.assertEqual(mr.resolve(name, alternate=True), exp_alt, f"resolve_alt({name})")
            self.assertEqual(mr.expected_map_id(name), exp_id, f"expected_map_id({name})")

    def test_worker_in_deep_dungeon_1_walks_to_spot_never_enters_lorencia_portal(self):
        if not os.path.exists("config/world_gates_cache.json"):
            self.skipTest("Missing config/world_gates_cache.json")

        class MockCore:
            def __init__(self):
                self.auto_gate_confirm = True
                self.chats = []
                self.gates_entered = []
                self.auto_moves = []

            def set_auto_gate_confirm(self, enabled=True):
                self.auto_gate_confirm = bool(enabled)
                return {"ok": True, "enabled": self.auto_gate_confirm}

            def is_helper_active(self, force_refresh=False):
                return False

            def stop_helper(self):
                return True

            def cancel_move(self):
                return True

            def send_chat(self, cmd):
                self.chats.append(cmd)
                return True

            def enter_gate(self, gid, x=-1, y=-1):
                self.gates_entered.append((gid, x, y))
                return {"ok": True}

            def start_auto_move(self, tx, ty, helper=False):
                self.auto_moves.append((tx, ty, helper))
                return True

        worker = AutoTrainWorker.__new__(AutoTrainWorker)
        worker.pid = 88888
        worker.slot_idx = 1
        worker.config = {}
        worker.log_callback = None
        worker.progress_callback = None
        worker.core = MockCore()
        worker.map_resolver = MapResolver(os.path.abspath("config/map_commands.json"))
        worker.gate_catalog = None
        worker._gate_auto_confirm_armed = True
        worker.last_gate_c11c_time = 0.0
        worker.last_gate_walk_time = 0.0
        worker.last_px = 120
        worker.last_py = 126
        worker.route_map_name = ""
        worker.expected_map_id = None
        worker.current_target = None
        worker.map_move_sent = False
        worker.map_wait_active = False
        worker.map_command_sent_at = 0.0
        worker.map_id_before_command = None
        worker.map_unknown_fallback_at = 0.0
        worker.map_soft_verify_at = 0.0
        worker.arrived_at_spot = False
        worker.respawn_armed = False
        worker.last_dist = None
        worker.last_move_issue = 0.0
        worker.last_stride_time = 0.0
        worker.last_moved_time = 0.0
        worker.bypass_angle_offset = 0.0
        worker.map_sensor_trusted = False
        worker.map_sensor_suspect = False
        worker.map_retry_count = 0
        worker.next_map_retry_at = 0.0
        worker.state_text = ""

        stage = {"map_name": "Deep Dungeon 1", "x": 150, "y": 80, "min_level": 800, "max_level": 1100}

        # Character is ALREADY standing at Deep Dungeon 1 spawn (Map 116, 120, 126) right next to Lorencia portal #543
        worker._go_to_stage(stage, "Start DD1", current_map_id=116, current_coords=(120, 126))
        busy = worker._route_map_gate(stage, current_map_id=116, current_coords=(120, 126))

        self.assertFalse(busy)
        self.assertEqual(worker.core.gates_entered, [], "Must NEVER call enter_gate(543) to Lorencia!")
        self.assertEqual(worker.core.chats, [], "Already on Map 116; must NOT re-send move command!")
        self.assertEqual(worker.core.auto_moves, [(150, 80, False)])
        self.assertFalse(worker.core.auto_gate_confirm, "Auto-Confirm Gate must be disarmed on normal maps!")

    def test_worker_warps_from_lorencia_to_deep_dungeon_with_move_cmd(self):
        class MockCore:
            def __init__(self):
                self.chats = []
                self.gates_entered = []
                self.auto_moves = []

            def set_auto_gate_confirm(self, enabled=True):
                return {"ok": True}

            def is_helper_active(self, force_refresh=False):
                return False

            def stop_helper(self):
                return True

            def cancel_move(self):
                return True

            def send_chat(self, cmd):
                self.chats.append(cmd)
                return True

            def enter_gate(self, gid, x=-1, y=-1):
                self.gates_entered.append((gid, x, y))
                return {"ok": True}

            def start_auto_move(self, tx, ty, helper=False):
                self.auto_moves.append((tx, ty, helper))
                return True

        worker = AutoTrainWorker.__new__(AutoTrainWorker)
        worker.pid = 88889
        worker.slot_idx = 1
        worker.config = {}
        worker.log_callback = None
        worker.progress_callback = None
        worker.core = MockCore()
        worker.map_resolver = MapResolver(os.path.abspath("config/map_commands.json"))
        worker.gate_catalog = None
        worker._gate_auto_confirm_armed = False
        worker.last_gate_c11c_time = 0.0
        worker.last_gate_walk_time = 0.0
        worker.last_px = 125
        worker.last_py = 125
        worker.route_map_name = ""
        worker.expected_map_id = None
        worker.current_target = None
        worker.map_move_sent = False
        worker.map_wait_active = False
        worker.map_command_sent_at = 0.0
        worker.map_id_before_command = None
        worker.map_unknown_fallback_at = 0.0
        worker.map_soft_verify_at = 0.0
        worker.arrived_at_spot = False
        worker.respawn_armed = False
        worker.last_dist = None
        worker.last_move_issue = 0.0
        worker.last_stride_time = 0.0
        worker.last_moved_time = 0.0
        worker.bypass_angle_offset = 0.0
        worker.map_sensor_trusted = False
        worker.map_sensor_suspect = False
        worker.map_retry_count = 0
        worker.next_map_retry_at = 0.0
        worker.state_text = ""

        stage = {"map_name": "Deep Dungeon 1", "x": 150, "y": 80, "min_level": 800, "max_level": 1100}
        worker._go_to_stage(stage, "Start DD1", current_map_id=0, current_coords=(125, 125))
        self.assertEqual(worker.core.chats, ["/move Deep Dungeon 1"])
        self.assertEqual(worker.expected_map_id, 116)
        self.assertEqual(worker.core.gates_entered, [])

    def test_map_120_not_treated_as_devil_square(self):
        worker_src = pathlib.Path("meg_auto_worker.py").read_text(encoding="utf-8")
        engine_src = pathlib.Path("meg_direct_engine.py").read_text(encoding="utf-8")
        self.assertNotIn("current_map_id in (9, 32, 87, 120, 209)", worker_src)
        self.assertNotIn("info.mapId === 120", engine_src)


if __name__ == "__main__":
    unittest.main()
