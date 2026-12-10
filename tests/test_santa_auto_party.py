#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Auto Party in meg_santa_rea_gui.py."""

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import meg_santa_rea_gui as santa


def _acc(
    pid: int,
    name: str,
    map_id: int = 62,
    x: int = 225,
    y: int = 198,
    in_party: bool = False,
    is_leader: bool = False,
    leader_name: str = "",
    member_count: int = 0,
    members=None,
):
    return {
        "ok": True,
        "pid": pid,
        "player": name,
        "mapId": map_id,
        "x": x,
        "y": y,
        "party": {
            "inParty": in_party,
            "isLeader": is_leader,
            "leaderName": leader_name,
            "memberCount": member_count,
            "members": list(members or []),
        },
    }


class TestMapEligibility(unittest.TestCase):
    def test_santa_only(self):
        assert santa.is_map_eligible_for_auto_pt(62, "santa_only") is True
        assert santa.is_map_eligible_for_auto_pt(0, "santa_only") is False
        assert santa.is_map_eligible_for_auto_pt(40, "santa_only") is False
        assert santa.is_map_eligible_for_auto_pt(65, "santa_only") is False
        assert santa.is_map_eligible_for_auto_pt(-1, "santa_only") is False

    def test_santa_and_lor(self):
        assert santa.is_map_eligible_for_auto_pt(62, "santa_and_lor") is True
        assert santa.is_map_eligible_for_auto_pt(0, "santa_and_lor") is True
        assert santa.is_map_eligible_for_auto_pt(2, "santa_and_lor") is False
        assert santa.is_map_eligible_for_auto_pt(40, "santa_and_lor") is False

    def test_any_map_excludes_event_square(self):
        assert santa.is_map_eligible_for_auto_pt(62, "any_map") is True
        assert santa.is_map_eligible_for_auto_pt(0, "any_map") is True
        assert santa.is_map_eligible_for_auto_pt(37, "any_map") is True
        assert santa.is_map_eligible_for_auto_pt(40, "any_map") is False
        assert santa.is_map_eligible_for_auto_pt(65, "any_map") is False
        assert santa.is_map_eligible_for_auto_pt(-1, "any_map") is False


class TestPlanPartyInvites(unittest.TestCase):
    def test_solos_elect_lowest_pid_and_emit_one_invite(self):
        accs = [
            _acc(300, "AccC"),
            _acc(100, "AccA"),
            _acc(200, "AccB"),
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16)
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 100
        assert plan[0]["leader_name"] == "AccA"
        assert plan[0]["target_pid"] == 200
        assert plan[0]["target_name"] == "AccB"
        assert plan[0]["map_id"] == 62

    def test_existing_open_leader_fills_before_new_party(self):
        accs = [
            _acc(100, "AccA", in_party=True, is_leader=True, leader_name="AccA", member_count=2, members=["AccA", "AccB"]),
            _acc(200, "AccB", in_party=True, is_leader=False, leader_name="AccA", member_count=2, members=["AccA", "AccB"]),
            _acc(300, "AccC", in_party=False),
            _acc(400, "AccD", in_party=False),
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16)
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 100
        assert plan[0]["target_pid"] == 300

    def test_full_party_allows_overflow_solos_to_form_second_party(self):
        members_pt1 = ["A1", "A2", "A3", "A4", "A5"]
        accs = [
            _acc(101, "A1", in_party=True, is_leader=True, leader_name="A1", member_count=5, members=members_pt1),
            _acc(102, "A2", in_party=True, is_leader=False, leader_name="A1", member_count=5, members=members_pt1),
            _acc(106, "A6", in_party=False),
            _acc(107, "A7", in_party=False),
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16)
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 106
        assert plan[0]["target_pid"] == 107

    def test_far_away_existing_leader_does_not_block_distant_solo_pair(self):
        accs = [
            _acc(101, "LeadFar", x=30, y=30, in_party=True, is_leader=True, leader_name="LeadFar", member_count=2, members=["LeadFar", "MemFar"]),
            _acc(201, "Solo1", x=225, y=198),
            _acc(202, "Solo2", x=227, y=198),
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16)
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 201
        assert plan[0]["target_pid"] == 202

    def test_preferred_leader_used_when_present_and_respected_when_absent(self):
        accs = [_acc(100, "AccA"), _acc(200, "AccB"), _acc(300, "AccC")]
        plan = santa.plan_party_invites(accs, scope="santa_only", preferred_leader="AccC", max_dist=16)
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 300
        assert plan[0]["target_pid"] == 100

        # Preferred leader currently in Lorencia resetting -> Map 62 solos wait
        accs_away = [
            _acc(100, "AccA", map_id=62),
            _acc(200, "AccB", map_id=62),
            _acc(300, "AccC", map_id=0),
        ]
        plan_away = santa.plan_party_invites(accs_away, scope="santa_only", preferred_leader="AccC", max_dist=16)
        assert plan_away == []

    def test_cooldown_skips_busy_target(self):
        accs = [_acc(100, "AccA"), _acc(200, "AccB"), _acc(300, "AccC")]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16, busy_target_pids={200})
        assert len(plan) == 1
        assert plan[0]["leader_pid"] == 100
        assert plan[0]["target_pid"] == 300

    def test_multi_map_independence(self):
        accs = [
            _acc(101, "Santa1", map_id=62, x=225, y=198),
            _acc(102, "Santa2", map_id=62, x=226, y=198),
            _acc(201, "Lor1", map_id=0, x=70, y=147),
            _acc(202, "Lor2", map_id=0, x=72, y=147),
        ]
        plan = santa.plan_party_invites(accs, scope="santa_and_lor", max_dist=16)
        assert len(plan) == 2
        by_map = {p["map_id"]: p for p in plan}
        assert by_map[62]["leader_pid"] == 101 and by_map[62]["target_pid"] == 102
        assert by_map[0]["leader_pid"] == 201 and by_map[0]["target_pid"] == 202


class TestFridaScriptAndManager(unittest.TestCase):
    def test_frida_js_contains_party_exports_and_guards(self):
        js = santa.build_snowman_frida_js(santa.load_offsets())
        for token in (
            "countStarsInInventory",
            "STAR_ITEM_ID = 7179",
            "STAR_ITEM_LEVEL = 1",
            "starCount: starCount",
            "il2cpp_gc_collect",
            "nativeSetTargetFps",
            "nativeSetVSyncCount",
            "queueSetEcoFps",
            "queueRestoreFps",
            "queueGcCollect",
            "if (!hasWork && !needPtScan) return;",
            "readPartyInfo",
            "findPlayerKeyInViewport",
            "confirmMDialogYes",
            "nativePartyInviteByKey",
            "queuePartyInvite",
            "setAutoPartyAccept",
            "markExpectedPartyInvite",
            "mt_party_invite",
            "mt_party_confirm",
            'plow.indexOf("leave")',
            'plow.indexOf("remove")',
        ):
            assert token in js, f"Missing {token} in generated Frida JS"

    def test_manager_coordinates_invite_with_mock_scripts(self):
        mgr = santa.SnowmanManager(santa.load_offsets())
        sc1 = MagicMock()
        sc2 = MagicMock()
        now = time.time()
        mgr._workers[1001] = MagicMock()
        mgr._workers[1002] = MagicMock()
        mgr._sessions[1001] = (MagicMock(), sc1)
        mgr._sessions[1002] = (MagicMock(), sc2)
        s1 = _acc(1001, "HeroOne")
        s1["_ts"] = now
        s2 = _acc(1002, "HeroTwo")
        s2["_ts"] = now
        mgr._live_snapshots[1001] = s1
        mgr._live_snapshots[1002] = s2

        opts = {
            "auto_pt_enabled": True,
            "auto_pt_scope": "santa_only",
            "auto_pt_leader": "",
            "auto_pt_max_dist": 16,
        }
        mgr._maybe_coordinate_auto_party(opts)
        sc2.exports_sync.mark_expected_party_invite.assert_called_once_with(10000)
        sc1.exports_sync.queue_party_invite.assert_called_once_with("HeroTwo")

        # Immediate second call is throttled (no duplicate invite)
        mgr._maybe_coordinate_auto_party(opts)
        assert sc1.exports_sync.queue_party_invite.call_count == 1


class TestPerAccountResetLevel(unittest.TestCase):
    def test_custom_reset_level_overrides_table_and_fixed(self):
        eff, is_custom = santa.resolve_effective_reset_level(
            custom_reset_level=380,
            reset_level_mode="auto_table",
            tbl_req_lv=400,
            fixed_reset_lv=390,
        )
        assert eff == 380 and is_custom is True

        eff2, is_custom2 = santa.resolve_effective_reset_level(
            custom_reset_level=350,
            reset_level_mode="fixed",
            tbl_req_lv=400,
            fixed_reset_lv=380,
        )
        assert eff2 == 350 and is_custom2 is True

    def test_fallback_to_table_or_fixed_when_no_custom(self):
        eff_tbl, is_c1 = santa.resolve_effective_reset_level(
            custom_reset_level=None,
            reset_level_mode="auto_table",
            tbl_req_lv=395,
            fixed_reset_lv=380,
        )
        assert eff_tbl == 395 and is_c1 is False

        eff_fix, is_c2 = santa.resolve_effective_reset_level(
            custom_reset_level=None,
            reset_level_mode="fixed",
            tbl_req_lv=395,
            fixed_reset_lv=380,
        )
        assert eff_fix == 380 and is_c2 is False


class TestMultiPartyGroupsAndCoords(unittest.TestCase):
    def test_normalize_enforces_unique_membership_and_valid_leader(self):
        raw = [
            {
                "id": "pt_1",
                "name": "Party 1",
                "leader": "AccA",
                "santa_x": 300,
                "santa_y": -5,
                "members": ["AccA", "AccB", "acca"],
            },
            {
                "id": "pt_1",  # duplicate id -> auto-uniqued
                "name": "Party 2",
                "leader": "AccA",  # AccA already claimed by pt_1 -> cleared
                "santa_x": 180,
                "santa_y": 150,
                "use_custom_lor": True,
                "lor_x": 110,
                "lor_y": 175,
                "members": ["AccA", "AccC", "AccD"],
            },
        ]
        norm = santa.normalize_party_groups(raw)
        assert len(norm) == 2
        assert norm[0]["id"] == "pt_1"
        assert norm[0]["santa_x"] == 255 and norm[0]["santa_y"] == 0
        assert norm[0]["members"] == ["AccA", "AccB"]
        assert norm[0]["leader"] == "AccA"
        assert norm[1]["id"] != norm[0]["id"]
        assert norm[1]["members"] == ["AccC", "AccD"]
        assert norm[1]["leader"] == ""
        assert norm[1]["use_custom_lor"] is True and norm[1]["lor_x"] == 110

    def test_coord_resolution_hierarchy_custom_over_party_over_default(self):
        cfg = {
            "santa_dest_x": 205,
            "santa_dest_y": 25,
            "lorencia_x": 74,
            "lorencia_y": 140,
            "per_account_dest": {"AccB": {"x": 226, "y": 199}},
            "party_groups": [
                {
                    "id": "pt_1",
                    "name": "Party 1",
                    "santa_x": 225,
                    "santa_y": 198,
                    "use_custom_lor": False,
                    "lor_x": 90,
                    "lor_y": 90,
                    "members": ["AccA", "AccB"],
                },
                {
                    "id": "pt_2",
                    "name": "Party 2",
                    "santa_x": 180,
                    "santa_y": 150,
                    "use_custom_lor": True,
                    "lor_x": 115,
                    "lor_y": 175,
                    "members": ["AccC"],
                },
            ],
        }
        # Party 1 default member -> party coord
        x, y, src, grp = santa.resolve_char_santa_dest("acca", cfg)
        assert (x, y, src) == (225, 198, "party") and grp["id"] == "pt_1"
        # Party 1 member with custom override -> per_account_dest wins
        x2, y2, src2, grp2 = santa.resolve_char_santa_dest("AccB", cfg)
        assert (x2, y2, src2) == (226, 199, "custom") and grp2["id"] == "pt_1"
        # Party 2 member -> party 2 coord
        x3, y3, src3, grp3 = santa.resolve_char_santa_dest("AccC", cfg)
        assert (x3, y3, src3) == (180, 150, "party") and grp3["id"] == "pt_2"
        # Unassigned -> global default
        x4, y4, src4, grp4 = santa.resolve_char_santa_dest("SoloX", cfg)
        assert (x4, y4, src4) == (205, 25, "default") and grp4 is None

        # Lorencia coords: Party 1 uses default, Party 2 uses custom lor
        lx1, ly1, lsrc1, _ = santa.resolve_char_lorencia_dest("AccA", cfg)
        assert (lx1, ly1, lsrc1) == (74, 140, "default")
        lx2, ly2, lsrc2, _ = santa.resolve_char_lorencia_dest("AccC", cfg)
        assert (lx2, ly2, lsrc2) == (115, 175, "party")

    def test_allowed_party_names_strict_group_isolation(self):
        groups = [
            {"id": "pt_1", "name": "Party 1", "members": ["A1", "A2"]},
            {"id": "pt_2", "name": "Party 2", "members": ["B1", "B2"]},
        ]
        all_names = ["A1", "A2", "B1", "B2", "Free1", "Free2"]
        assert set(santa.resolve_allowed_party_names("A1", all_names, groups)) == {"A1", "A2"}
        assert set(santa.resolve_allowed_party_names("b2", all_names, groups)) == {"B1", "B2"}
        assert set(santa.resolve_allowed_party_names("Free1", all_names, groups)) == {"Free1", "Free2"}
        # Empty groups -> backward compatible
        assert santa.resolve_allowed_party_names("A1", all_names, []) == all_names

    def test_auto_split_preserves_existing_party_coords(self):
        existing = [
            {"id": "pt_1", "name": "Bãi Trên", "santa_x": 225, "santa_y": 198, "members": ["Old1"]},
            {"id": "pt_2", "name": "Bãi Dưới", "santa_x": 160, "santa_y": 120, "members": ["Old2"]},
        ]
        chars = [f"Char{i}" for i in range(1, 13)]
        res = santa.auto_split_accounts_into_parties(chars, existing, default_santa_x=205, default_santa_y=25)
        assert len(res) == 3
        assert len(res[0]["members"]) == 5 and res[0]["santa_x"] == 225 and res[0]["name"] == "Bãi Trên"
        assert len(res[1]["members"]) == 5 and res[1]["santa_x"] == 160 and res[1]["name"] == "Bãi Dưới"
        assert len(res[2]["members"]) == 2 and res[2]["santa_x"] == 205 and res[2]["name"] == "Party 3"

    def test_plan_party_invites_isolates_groups_even_at_same_spot(self):
        # All 6 accounts standing right on top of each other at Santa entrance (205, 25)
        accs = [
            _acc(101, "A1", map_id=62, x=205, y=25),
            _acc(102, "A2", map_id=62, x=205, y=25),
            _acc(201, "B1", map_id=62, x=205, y=25),
            _acc(202, "B2", map_id=62, x=205, y=25),
            _acc(301, "Free1", map_id=62, x=205, y=25),
            _acc(302, "Free2", map_id=62, x=205, y=25),
        ]
        groups = [
            {"id": "pt_1", "name": "Party 1", "leader": "", "santa_x": 225, "santa_y": 198, "members": ["A1", "A2"]},
            {"id": "pt_2", "name": "Party 2", "leader": "B2", "santa_x": 180, "santa_y": 150, "members": ["B1", "B2"]},
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16, party_groups=groups)
        assert len(plan) == 3
        by_pair = {(p["leader_name"], p["target_name"]): p.get("group_id", "") for p in plan}
        assert by_pair[("A1", "A2")] == "pt_1"
        assert by_pair[("B2", "B1")] == "pt_2"  # respects Party 2's leader B2!
        assert by_pair[("Free1", "Free2")] == ""

    def test_plan_party_invites_group_leader_absent_does_not_block_other_groups(self):
        accs = [
            _acc(101, "A1", map_id=62, x=225, y=198),
            _acc(102, "A2", map_id=62, x=226, y=198),
            _acc(201, "B1", map_id=62, x=180, y=150),
            _acc(202, "B2", map_id=62, x=181, y=150),
            _acc(203, "BLead", map_id=0, x=74, y=140),  # BLead resetting in Lorencia
        ]
        groups = [
            {"id": "pt_1", "name": "Party 1", "leader": "", "members": ["A1", "A2"]},
            {"id": "pt_2", "name": "Party 2", "leader": "BLead", "members": ["BLead", "B1", "B2"]},
        ]
        plan = santa.plan_party_invites(accs, scope="santa_only", max_dist=16, party_groups=groups)
        assert len(plan) == 1
        assert plan[0]["leader_name"] == "A1" and plan[0]["target_name"] == "A2"

    def test_manager_dispatches_parallel_isolated_group_invites(self):
        mgr = santa.SnowmanManager(santa.load_offsets())
        now = time.time()
        scripts = {}
        for pid, nm in ((101, "A1"), (102, "A2"), (201, "B1"), (202, "B2")):
            sc = MagicMock()
            scripts[pid] = sc
            mgr._workers[pid] = MagicMock()
            mgr._sessions[pid] = (MagicMock(), sc)
            snap = _acc(pid, nm, map_id=62, x=205, y=25)
            snap["_ts"] = now
            mgr._live_snapshots[pid] = snap

        opts = {
            "auto_pt_enabled": True,
            "auto_pt_scope": "santa_only",
            "auto_pt_leader": "",
            "auto_pt_max_dist": 16,
            "party_groups": [
                {"id": "pt_1", "name": "Party 1", "members": ["A1", "A2"]},
                {"id": "pt_2", "name": "Party 2", "members": ["B1", "B2"]},
            ],
        }
        mgr._maybe_coordinate_auto_party(opts)
        scripts[101].exports_sync.queue_party_invite.assert_called_once_with("A2")
        scripts[102].exports_sync.mark_expected_party_invite.assert_called_once_with(10000)
        scripts[201].exports_sync.queue_party_invite.assert_called_once_with("B2")
        scripts[202].exports_sync.mark_expected_party_invite.assert_called_once_with(10000)

    def test_normalize_sanitizes_ev_mode(self):
        raw = [
            {"id": "pt_1", "name": "Party 1", "ev_mode": "EV", "members": ["A1"]},
            {"id": "pt_2", "name": "Party 2", "ev_mode": " evm ", "members": ["B1"]},
            {"id": "pt_3", "name": "Party 3", "ev_mode": "invalid_xyz", "members": ["C1"]},
            {"id": "pt_4", "name": "Party 4", "members": ["D1"]},
        ]
        norm = santa.normalize_party_groups(raw)
        assert [g["ev_mode"] for g in norm] == ["ev", "evm", "default", "default"]

    def test_event_map_resolution_per_party_and_global_fallback(self):
        cfg = {
            "ev_cmd_index": 0,  # Global default = /m ev (Map 40)
            "party_groups": [
                {"id": "pt_1", "name": "Party 1", "ev_mode": "ev", "members": ["A1", "A2"]},
                {"id": "pt_2", "name": "Party 2", "ev_mode": "evm", "members": ["B1", "B2"]},
                {"id": "pt_3", "name": "Party 3", "ev_mode": "default", "members": ["C1"]},
            ],
        }
        cmd1, map1, src1, grp1 = santa.resolve_char_event_map("a1", cfg)
        assert (cmd1, map1, src1) == ("/m ev", 40, "party") and grp1["id"] == "pt_1"

        cmd2, map2, src2, grp2 = santa.resolve_char_event_map("B2", cfg)
        assert (cmd2, map2, src2) == ("/m evm", 65, "party") and grp2["id"] == "pt_2"

        cmd3, map3, src3, grp3 = santa.resolve_char_event_map("C1", cfg)
        assert (cmd3, map3, src3) == ("/m ev", 40, "default") and grp3["id"] == "pt_3"

        cmd4, map4, src4, grp4 = santa.resolve_char_event_map("SoloX", cfg)
        assert (cmd4, map4, src4) == ("/m ev", 40, "default") and grp4 is None

        # Switch global default to /m evm (Map 65): Party 1 still stays /m ev (Map 40),
        # Party 2 stays /m evm (Map 65), Party 3 & SoloX switch to /m evm (Map 65).
        cfg["ev_cmd_index"] = 1
        assert santa.resolve_char_event_map("A1", cfg)[:3] == ("/m ev", 40, "party")
        assert santa.resolve_char_event_map("B1", cfg)[:3] == ("/m evm", 65, "party")
        assert santa.resolve_char_event_map("C1", cfg)[:3] == ("/m evm", 65, "default")
        assert santa.resolve_char_event_map("SoloX", cfg)[:3] == ("/m evm", 65, "default")

    def test_auto_split_preserves_existing_ev_mode(self):
        existing = [
            {"id": "pt_1", "name": "PT EV", "ev_mode": "ev", "santa_x": 225, "santa_y": 198, "members": ["Old1"]},
            {"id": "pt_2", "name": "PT Master", "ev_mode": "evm", "santa_x": 160, "santa_y": 120, "members": ["Old2"]},
        ]
        chars = [f"Char{i}" for i in range(1, 13)]
        res = santa.auto_split_accounts_into_parties(chars, existing)
        assert [g["ev_mode"] for g in res] == ["ev", "evm", "default"]


class TestAntiDisconnectPacketSafety(unittest.TestCase):
    def test_no_illegal_d00a_and_safe_rate_limits_in_frida_js(self):
        assert "leave_santa_d00a" not in santa.EXTRA_RVAS
        js = santa.build_snowman_frida_js(santa.load_offsets())
        for forbidden in ("nativeLeaveSantaD00A", "queueLeaveSanta", "pendingLeaveSanta", "mt_leave_santa"):
            assert forbidden not in js, f"Forbidden disconnect-prone token still present: {forbidden}"
        for required in (
            "CHAT_PACE_MS = 1150",
            "HELPER_PACKET_COOLDOWN_MS = 1800",
            "NPC_TALK_COOLDOWN_MS = 1200",
            "PARTY_INVITE_COOLDOWN_MS = 2500",
            "nativeChatFrameSend(cf, str, 0, ptr(0))",
            "isGsDisconnected(game)",
            "không có kết nối",
            "curMidTalk === 40 || curMidTalk === 65",
        ):
            assert required in js, f"Missing anti-disconnect safeguard in Frida JS: {required}"

    def test_auto_party_skips_disconnected_clients(self):
        mgr = santa.SnowmanManager(santa.load_offsets())
        now = time.time()
        sc1, sc2 = MagicMock(), MagicMock()
        for pid, sc, nm, dc in ((101, sc1, "A1", False), (102, sc2, "A2", True)):
            mgr._workers[pid] = MagicMock()
            mgr._sessions[pid] = (MagicMock(), sc)
            snap = _acc(pid, nm, map_id=62, x=225, y=198)
            snap["disconnected"] = dc
            snap["_ts"] = now
            mgr._live_snapshots[pid] = snap

        mgr._maybe_coordinate_auto_party({
            "auto_pt_enabled": True,
            "auto_pt_scope": "santa_only",
            "auto_pt_leader": "",
            "auto_pt_max_dist": 16,
        })
        sc1.exports_sync.queue_party_invite.assert_not_called()

    def test_auto_party_skips_transitioning_clients(self):
        mgr = santa.SnowmanManager(santa.load_offsets())
        now = time.time()
        sc1, sc2 = MagicMock(), MagicMock()
        for pid, sc, nm, tr in ((101, sc1, "A1", False), (102, sc2, "A2", True)):
            mgr._workers[pid] = MagicMock()
            mgr._sessions[pid] = (MagicMock(), sc)
            snap = _acc(pid, nm, map_id=62, x=225, y=198)
            snap["transitioning"] = tr
            snap["_ts"] = now
            mgr._live_snapshots[pid] = snap

        mgr._maybe_coordinate_auto_party({
            "auto_pt_enabled": True,
            "auto_pt_scope": "santa_only",
            "auto_pt_leader": "",
            "auto_pt_max_dist": 16,
        })
        sc1.exports_sync.queue_party_invite.assert_not_called()


class TestSantaEntrySpotMoveAndSceneSafety(unittest.TestCase):
    def test_dynamic_eco_fps_only_throttles_when_settled_farming(self):
        assert santa.should_apply_eco_fps(
            eco_fps_enabled=True, transitioning=False, settled_farming=True
        ) is True
        assert santa.should_apply_eco_fps(
            eco_fps_enabled=True, transitioning=True, settled_farming=True
        ) is False
        assert santa.should_apply_eco_fps(
            eco_fps_enabled=True, transitioning=False, settled_farming=False
        ) is False
        assert santa.should_apply_eco_fps(
            eco_fps_enabled=False, transitioning=False, settled_farming=True
        ) is False

    def test_auto_add_points_blocks_event_square_reset_and_transition(self):
        assert santa.should_auto_add_points(
            phase="lorencia_leveling", map_id=0, auto_add_point=True, points=250, min_add_points=200, transitioning=False
        ) is True
        assert santa.should_auto_add_points(
            phase="santa", map_id=62, auto_add_point=True, points=250, min_add_points=200, transitioning=False
        ) is True
        # Must NOT spam /f /a /e /c inside Event Square (40/65), during need_reset, or while scene loading
        assert santa.should_auto_add_points(
            phase="santa", map_id=40, auto_add_point=True, points=500, min_add_points=200, transitioning=False
        ) is False
        assert santa.should_auto_add_points(
            phase="santa", map_id=65, auto_add_point=True, points=500, min_add_points=200, transitioning=False
        ) is False
        assert santa.should_auto_add_points(
            phase="need_reset", map_id=0, auto_add_point=True, points=500, min_add_points=200, transitioning=False
        ) is False
        assert santa.should_auto_add_points(
            phase="santa", map_id=62, auto_add_point=True, points=500, min_add_points=200, transitioning=True
        ) is False

    def test_stall_offset_picks_exact_then_cycles_neighbors_clamped(self):
        assert santa.pick_move_target_with_stall_offset(199, 161, 0, tolerance=2) == (199, 161)
        assert santa.pick_move_target_with_stall_offset(199, 161, 1, tolerance=2) == (200, 161)
        assert santa.pick_move_target_with_stall_offset(199, 161, 2, tolerance=2) == (198, 161)
        assert santa.pick_move_target_with_stall_offset(255, 0, 1, tolerance=2) == (255, 0)
        assert santa.pick_move_target_with_stall_offset(255, 0, 4, tolerance=2) == (255, 0)

    def test_frida_js_contains_scene_guards_instant_confirm_and_native_automove(self):
        js = santa.build_snowman_frida_js(santa.load_offsets())
        for token in (
            "nativeStartAutoMove",
            "nativeNpcCloseTalk",
            "nativeWindowHide",
            "readSceneTransitionState",
            "getLiveRemoteWindow",
            "pruneTimeMap",
            "sceneSt.transitioning",
            "nativeStopAutoMove(player, 1, ptr(0))",
            "queuePriorityChat",
            "clearChatQueue",
            "setAutoConfirmSanta",
            "needSantaDlgScan",
            "confirmMDialogYes(d.ptr)",
            "lastDialogConfirmAgeMs",
        ):
            assert token in js, f"Missing optimization/safety token in Frida JS: {token}"


if __name__ == "__main__":
    unittest.main(verbosity=2)
