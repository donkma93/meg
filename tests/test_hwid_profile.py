# -*- coding: utf-8 -*-
"""
Unit tests for deterministic HWID profile generator:
  - FNV-1a 64-bit & SplitMix64 reference vectors
  - Seed normalization, determinism, and domain separation
  - Anti-leak invariants ("Vá các điểm dễ lộ") + negative leak-detection tests
  - Exact 1:1 Python <-> C++ output vector parity (compiles & runs C++17 binary)
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.hwid_profile import (  # noqa: E402
    DEFAULT_SALT,
    FNV1A_64_OFFSET_BASIS,
    MAX_INSTALL_TS,
    SCHEMA_VERSION,
    HwidProfile,
    SplitMix64,
    derive_stream,
    fnv1a_64,
    fnv1a_64_bytes,
    generate_profile,
    normalize_seed,
    validate_profile,
)


def _find_cpp_compiler() -> Optional[str]:
    """Locate a C++17 compiler (g++ or clang++) on Windows or POSIX."""
    for name in ("g++", "clang++"):
        found = shutil.which(name)
        if found:
            return found

    win_candidates = (
        r"C:\msys64\ucrt64\bin\g++.exe",
        r"C:\msys64\mingw64\bin\g++.exe",
        r"C:\mingw64\bin\g++.exe",
        r"C:\MinGW\bin\g++.exe",
        r"C:\Program Files\LLVM\bin\clang++.exe",
    )
    for cand in win_candidates:
        if os.path.isfile(cand):
            return cand
    return None


@pytest.fixture(scope="module")
def cpp_vector_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    compiler = _find_cpp_compiler()
    if not compiler:
        pytest.fail("No C++17 compiler (g++ / clang++) found to run Python<->C++ parity tests")

    src = ROOT_DIR / "native_bridge" / "test_hwid_profile_vectors.cpp"
    include_dir = ROOT_DIR / "native_bridge"
    out_dir = tmp_path_factory.mktemp("hwid_cpp_bin")
    exe_name = "test_hwid_profile_vectors.exe" if os.name == "nt" else "test_hwid_profile_vectors"
    out_bin = out_dir / exe_name

    cmd = [
        compiler,
        "-std=c++17",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-I", str(include_dir),
        str(src),
        "-o", str(out_bin),
    ]
    if os.name == "nt" and "g++" in Path(compiler).name.lower():
        cmd.extend(["-static", "-static-libgcc", "-static-libstdc++"])

    env = os.environ.copy()
    compiler_dir = str(Path(compiler).resolve().parent)
    env["PATH"] = compiler_dir + os.pathsep + env.get("PATH", "")

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, (
        f"C++ compilation failed!\nCMD: {' '.join(cmd)}\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert out_bin.is_file()
    return out_bin


# ==============================================================================
# 1. PRIMITIVES: FNV-1a 64-bit & SplitMix64
# ==============================================================================

def test_fnv1a_64_official_vectors():
    # Official FNV-1a 64-bit specification test vectors (IETF draft-eastlake-fnv)
    assert fnv1a_64("") == 0xCBF29CE484222325
    assert fnv1a_64("a") == 0xAF63DC4C8601EC8C
    assert fnv1a_64("foobar") == 0x85944171F73967E8
    assert fnv1a_64_bytes(b"\x00") == 0xAF63BD4C8601B7DF
    assert fnv1a_64_bytes(b"\xff") == 0xAF64724C8602EB6E


def test_splitmix64_reference_vectors():
    # Reference SplitMix64 sequence from seed=0 (Sebastiano Vigna)
    rng = SplitMix64(0)
    assert rng.next_u64() == 0xE220A8397B1DCDAF
    assert rng.next_u64() == 0x6E789E6AA1B965F4
    assert rng.next_u64() == 0x06C45D188009454F
    assert rng.next_u64() == 0xF88BB8A8724C81EC


def test_normalize_seed_ascii_only():
    assert normalize_seed("  PlayerOne \t\r\n") == "playerone"
    assert normalize_seed("ACC_001") == "acc_001"
    assert normalize_seed("") == ""
    assert normalize_seed("   ") == ""
    # Non-ASCII UTF-8 bytes remain untouched (only ASCII A-Z folded)
    assert normalize_seed("  Tài_Khoản_VIP  ") == "tài_khoản_vip"


# ==============================================================================
# 2. DETERMINISM, SALT SEPARATION & NON-CORRELATION
# ==============================================================================

def test_deterministic_and_case_whitespace_invariant():
    p1 = generate_profile("AccountAlpha")
    p2 = generate_profile("  accountalpha \n")
    p3 = generate_profile("ACCOUNTALPHA")
    assert p1 == p2 == p3
    assert p1.to_canonical_vector() == p2.to_canonical_vector()


def test_salt_changes_entire_profile():
    p_default = generate_profile("acc001")
    p_custom = generate_profile("acc001", salt="megamu:hwid:v1:alt")
    assert p_default.profile_id != p_custom.profile_id
    assert p_default.machine_guid != p_custom.machine_guid
    assert p_default.smbios_uuid != p_custom.smbios_uuid
    assert p_default.mac_address != p_custom.mac_address
    assert p_default.volume_serial != p_custom.volume_serial
    assert p_default.device_unique_identifier != p_custom.device_unique_identifier


def test_adjacent_seeds_uncorrelated_and_unique():
    profiles = [generate_profile(f"acc{i:03d}") for i in range(1, 51)]
    assert len({p.profile_id for p in profiles}) == 50
    assert len({p.machine_guid for p in profiles}) == 50
    assert len({p.smbios_uuid for p in profiles}) == 50
    assert len({p.hw_profile_guid for p in profiles}) == 50
    assert len({p.sqm_machine_id for p in profiles}) == 50
    assert len({p.volume_guid for p in profiles}) == 50
    assert len({p.device_unique_identifier for p in profiles}) == 50
    assert len({p.mac_address for p in profiles}) == 50
    assert len({p.volume_serial for p in profiles}) == 50
    assert len({p.computer_name for p in profiles}) == 50


# ==============================================================================
# 3. ANTI-LEAK INVARIANTS ("Vá các điểm dễ lộ")
# ==============================================================================

def test_anti_leak_invariants_across_250_profiles():
    seeds = [f"megamu_player_{i}" for i in range(200)] + [
        "",
        "a",
        "admin",
        "vmware_user",
        "sandbox_acc",
        "TàiKhoản_Việt_99",
        "x" * 200,
    ] + [f"slot_{i}" for i in range(43)]

    seen_uuids = set()
    for s in seeds:
        p = generate_profile(s)
        errs = validate_profile(p, seed=s)
        assert errs == [], f"Profile for seed={s!r} failed validation: {errs}"
        assert p.schema_version == SCHEMA_VERSION
        # MAC: unicast + globally unique
        assert (p.mac_bytes[0] & 0x03) == 0
        # Install date within plausible bounds
        assert 1663632000 <= p.install_date <= MAX_INSTALL_TS
        # Unity deviceUniqueIdentifier: 40 lowercase hex chars
        assert len(p.device_unique_identifier) == 40
        assert p.device_unique_identifier == p.device_unique_identifier.lower()
        # Cross-profile uniqueness of MachineGuid & SMBIOS UUID
        assert p.machine_guid not in seen_uuids
        assert p.smbios_uuid.lower() not in seen_uuids
        seen_uuids.add(p.machine_guid)
        seen_uuids.add(p.smbios_uuid.lower())


def test_validator_catches_real_leak_vectors():
    base = generate_profile("audit_target_account")
    assert validate_profile(base, seed="audit_target_account") == []

    # 1. VMware OUI leak
    bad_vm_mac = dataclasses.replace(
        base,
        mac_bytes=(0x00, 0x0C, 0x29, 0x11, 0x22, 0x33),
        mac_address="00:0C:29:11:22:33",
        mac_address_dash="00-0C-29-11-22-33",
    )
    assert "mac_vm_oui_detected" in validate_profile(bad_vm_mac)

    # 2. LAA + Multicast MAC bit leak
    bad_laa_mac = dataclasses.replace(
        base,
        mac_bytes=(0x03, 0x1B, 0x21, 0x11, 0x22, 0x33),
        mac_address="03:1B:21:11:22:33",
        mac_address_dash="03-1B-21-11-22-33",
    )
    errs = validate_profile(bad_laa_mac)
    assert "mac_multicast_bit_set" in errs
    assert "mac_laa_bit_set" in errs

    # 3. VM string leak
    bad_vm_board = dataclasses.replace(base, board_manufacturer="VMware, Inc.")
    assert any("vmware" in e for e in validate_profile(bad_vm_board))

    # 4. Placeholder OEM leak
    bad_oem = dataclasses.replace(base, board_serial="To be filled by O.E.M.")
    assert any("to be filled" in e for e in validate_profile(bad_oem))

    # 5. SMBIOS mixed-endian wire mismatch
    bad_smbios_bytes = dataclasses.replace(
        base,
        smbios_uuid_bytes=tuple(reversed(base.smbios_uuid_bytes)),
    )
    assert "smbios_uuid_mixed_endian_mismatch" in validate_profile(bad_smbios_bytes)

    # 6. CPU <-> Socket mismatch (Intel CPU on AM5 board)
    bad_socket = dataclasses.replace(base, cpu_vendor="GenuineIntel", platform_socket="AM5")
    assert "intel_cpu_non_lga_socket" in validate_profile(bad_socket)

    # 7. GPU Vendor <-> PCI Vendor ID mismatch
    bad_gpu = dataclasses.replace(base, gpu_vendor="NVIDIA", gpu_vendor_id=0x1002)
    assert "gpu_vendor_id_mismatch" in validate_profile(bad_gpu)

    # 8. InstallDate before BIOS release date
    bad_ts = dataclasses.replace(base, install_date=1577836800)  # 2020-01-01
    assert "install_date_out_of_coherent_range" in validate_profile(bad_ts)

    # 9. Seed leaked into ComputerName
    bad_cname = dataclasses.replace(base, computer_name="DESKTOP-AUDIT", device_name="DESKTOP-AUDIT")
    assert "seed_leaked_in_computer_name" in validate_profile(bad_cname, seed="audit")

    # 10. Degenerate Volume Serial
    bad_vol = dataclasses.replace(base, volume_serial=0xAAAAAAAA, volume_serial_hex8="AAAAAAAA", volume_serial_hex="AAAA-AAAA")
    assert "degenerate_volume_serial" in validate_profile(bad_vol)

    # 11. Intel CPUID prefix BFEBFBFF leaked onto AMD CPU
    bad_amd_cpuid = dataclasses.replace(base, cpu_vendor="AuthenticAMD", platform_socket="AM5", cpu_id="BFEBFBFF000B0671")
    assert "amd_cpu_id_mismatch" in validate_profile(bad_amd_cpuid)

    # 12. Random fake Intel CPUID suffix (e.g. BFEBFBFFDEADBEEF)
    bad_intel_cpuid = dataclasses.replace(base, cpu_vendor="GenuineIntel", platform_socket="LGA1700", cpu_id="BFEBFBFFDEADBEEF")
    assert "intel_cpu_id_mismatch" in validate_profile(bad_intel_cpuid)

    # 13. Synthetic Player_%04X username signature leak
    bad_player_user = dataclasses.replace(base, user_name="Player_3A9F")
    assert "synthetic_player_username_leak" in validate_profile(bad_player_user)

    # 14. Degenerate slot_tag
    bad_slot = dataclasses.replace(base, slot_tag="S_00000000")
    assert "invalid_slot_tag" in validate_profile(bad_slot)


def test_cfg_mapping_and_multi_adapter_mac_safety():
    p = generate_profile("slot_cfg_test_01")
    cfg = p.to_cfg_dict()

    expected_keys = {
        "slotTag", "volDword", "volHex", "diskSerial", "machineGuid",
        "uuidBytes", "hwProfileGuid", "productId", "macBytes", "macStr",
        "computerName", "userName", "cpuId", "unityDeviceId",
    }
    assert set(cfg.keys()) == expected_keys
    assert cfg["slotTag"].startswith("S_") and len(cfg["slotTag"]) == 10
    assert cfg["volHex"] == f"{cfg['volDword']:08X}"
    assert len(cfg["uuidBytes"]) == 16
    assert len(cfg["macBytes"]) == 6
    assert len(cfg["unityDeviceId"]) == 40
    assert len(cfg["cpuId"]) == 16

    # Multi-adapter MAC derivation: (mac[5] + idx) & 0xFF across all 256 indices
    derived_macs = [p.mac_bytes_for_adapter(i) for i in range(256)]
    assert len(set(derived_macs)) == 256
    for i, m in enumerate(derived_macs):
        assert m[:5] == p.mac_bytes[:5]
        assert m[5] == ((p.mac_bytes[5] + i) & 0xFF)
        assert (m[0] & 0x03) == 0
        assert m[3:] not in ((0, 0, 0), (0xFF, 0xFF, 0xFF))
        assert p.mac_address_for_adapter(i) == ":".join(f"{b:02X}" for b in m)


# ==============================================================================
# 4. PYTHON <-> C++ 1:1 VECTOR PARITY TESTS
# ==============================================================================

def test_cpp_python_fnv1a_parity(cpp_vector_binary: Path):
    test_strings = [
        "",
        "a",
        "foobar",
        "megamu:hwid:v1|acc001|root",
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "special!@#$%^&*()_+-=[]{}|;':,.<>?/",
    ]
    for text in test_strings:
        proc = subprocess.run(
            [str(cpp_vector_binary), "fnv", text],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        cpp_hex = proc.stdout.strip()
        py_hex = f"0x{fnv1a_64(text):016x}"
        assert cpp_hex == py_hex, f"FNV-1a mismatch for {text!r}: C++={cpp_hex} vs Py={py_hex}"


def test_cpp_python_splitmix64_parity(cpp_vector_binary: Path):
    seeds = [0, 1, FNV1A_64_OFFSET_BASIS, 0x123456789ABCDEF0, 0xFFFFFFFFFFFFFFFF]
    for seed in seeds:
        proc = subprocess.run(
            [str(cpp_vector_binary), "splitmix", f"0x{seed:016x}", "64"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        cpp_vals = [line.strip() for line in proc.stdout.strip().splitlines()]
        rng = SplitMix64(seed)
        py_vals = [f"0x{rng.next_u64():016x}" for _ in range(64)]
        assert cpp_vals == py_vals, f"SplitMix64 sequence mismatch for seed=0x{seed:016x}"


def test_cpp_python_full_profile_vector_parity(cpp_vector_binary: Path):
    """
    Compare ALL 65 profile fields between Python and C++ across 45 diverse test vectors
    (empty, single-char, adjacent acc1..acc20, mixed-case/whitespace, UTF-8 Vietnamese,
    emoji, long strings, special punctuation, and custom salts).
    """
    cases: List[Tuple[str, str]] = [
        (DEFAULT_SALT, ""),
        (DEFAULT_SALT, "   "),
        (DEFAULT_SALT, "a"),
        (DEFAULT_SALT, "A"),
        (DEFAULT_SALT, "  PlayerOne  "),
        (DEFAULT_SALT, "playerone"),
        (DEFAULT_SALT, "USER_NAME-123.456@domain"),
        (DEFAULT_SALT, "tài_khoản_Việt_Nam_01"),
        (DEFAULT_SALT, "  TÀI_KHOẢN_VIỆT_NAM_01  "),
        (DEFAULT_SALT, "vip_emoji_🔥_🚀_2026"),
        (DEFAULT_SALT, "long_" + "k" * 180),
        ("custom:salt:v2", "acc001"),
        ("custom:salt:v2", "tài_khoản_02"),
        ("megamu:prod:2026", "guild_master_99"),
        ("s", "x"),
    ]
    cases.extend((DEFAULT_SALT, f"acc{i:03d}") for i in range(1, 31))

    stdin_payload = "\n".join(f"{salt}\t{seed}" for salt, seed in cases) + "\n"
    proc = subprocess.run(
        [str(cpp_vector_binary), "batch"],
        input=stdin_payload.encode("utf-8"),
        capture_output=True,
        timeout=30,
        check=True,
    )

    raw_out = proc.stdout.decode("utf-8")
    blocks: List[str] = []
    current: List[str] = []
    in_block = False
    for line in raw_out.splitlines():
        if line == "===BEGIN===":
            in_block = True
            current = []
        elif line == "===END===":
            in_block = False
            blocks.append("\n".join(current))
        elif in_block:
            current.append(line)

    assert len(blocks) == len(cases), f"Expected {len(cases)} C++ blocks, got {len(blocks)}"

    for (salt, seed), block in zip(cases, blocks):
        lines = block.splitlines()
        assert lines[0] == "cpp_validation_errors=0", (
            f"C++ validator failed for salt={salt!r}, seed={seed!r}: {lines[0]}"
        )
        cpp_mac1 = lines[1]
        cpp_mac5 = lines[2]
        cpp_vector = "\n".join(lines[3:])

        py_profile = generate_profile(seed, salt=salt)
        assert validate_profile(py_profile, seed=seed) == []
        assert cpp_mac1 == f"mac_adapter_1={py_profile.mac_address_for_adapter(1)}"
        assert cpp_mac5 == f"mac_adapter_5={py_profile.mac_address_for_adapter(5)}"
        py_vector = py_profile.to_canonical_vector()

        if cpp_vector != py_vector:
            cpp_lines = cpp_vector.splitlines()
            py_lines = py_vector.splitlines()
            diffs = [
                f"  C++: {c}\n  Py : {p}"
                for c, p in zip(cpp_lines, py_lines)
                if c != p
            ]
            pytest.fail(
                f"Python <-> C++ 1:1 vector mismatch for salt={salt!r}, seed={seed!r}:\n"
                + "\n".join(diffs[:10])
            )
