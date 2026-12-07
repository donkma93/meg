# -*- coding: utf-8 -*-
r"""
MEGAMU Deterministic HWID Profile Generator (Python <-> C++ 1:1 Parity)
=======================================================================
Shared algorithm: FNV-1a 64-bit -> SplitMix64 (domain-separated streams).

Must stay bit-for-bit identical with `native_bridge/hwid_profile.hpp`.

Anti-leak design ("Vá các điểm dễ lộ"):
  1. Authentic consumer NIC OUIs with unicast + globally-unique bits enforced
     ((mac[0] & 0x03) == 0), zero VM OUIs, non-degenerate host bytes, and
     matching NIC adapter description.
  2. Strict RFC 4122 v4 UUIDs (version=4, variant=10xx) with exact Windows
     formatting per source:
       - MachineGuid:      lowercase hyphenated
       - HwProfileGuid:    {lowercase-hyphenated}
       - SMBIOS UUID:      UPPERCASE hyphenated + SMBIOS 2.6+ mixed-endian bytes
       - SQM MachineId:    {UPPERCASE-HYPHENATED}
       - Volume GUID:      \\?\Volume{lowercase-hyphenated}\
     All 5 UUIDs are distinct per profile.
  3. Unity SystemInfo.deviceUniqueIdentifier is 40 lowercase hex chars;
     deviceModel follows Windows Unity "<ProductName> (<Manufacturer>)" format;
     deviceName matches NetBIOS computer_name (<=15 chars, DESKTOP-XXXXXXX)
     and never leaks the account seed.
  4. Hardware cross-coherence: CPU socket/vendor matches motherboard chipset,
     BIOS vendor/version/date matches board era, GPU vendor matches PCI Vendor
     ID (0x10DE / 0x1002) and realistic VRAM/LUID, RAM is standard kit size.
  5. Disk model matches vendor-accurate serial format & capacity; volume serial
     is non-degenerate uint32 synced with XXXX-XXXX string.
  6. OS InstallDate is strictly >= max(OS release date, BIOS release date + 1d)
     and <= plausible upper bound; ProductId matches Windows Home/Pro edition.
  7. Zero VM/sandbox/placeholder strings anywhere in generated profiles.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION: int = 1
DEFAULT_SALT: str = "megamu:hwid:v1"

FNV1A_64_OFFSET_BASIS: int = 0xCBF29CE484222325
FNV1A_64_PRIME: int = 0x100000001B3
MASK64: int = 0xFFFFFFFFFFFFFFFF
MASK32: int = 0xFFFFFFFF

MAX_INSTALL_TS: int = 1767225599  # 2025-12-31T23:59:59Z

_HEX_LOWER = "0123456789abcdef"
_HEX_UPPER = "0123456789ABCDEF"
_UPPER_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_UPPER_ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_DIGITS = "0123456789"


# ==============================================================================
# 1. PRIMITIVES: FNV-1a 64-bit & SplitMix64 (Bit-Exact with C++ uint64_t)
# ==============================================================================

def fnv1a_64_bytes(data: bytes) -> int:
    """Compute 64-bit FNV-1a hash over raw bytes."""
    h = FNV1A_64_OFFSET_BASIS
    for b in data:
        h = ((h ^ b) * FNV1A_64_PRIME) & MASK64
    return h


def fnv1a_64(text: str) -> int:
    """Compute 64-bit FNV-1a hash over UTF-8 encoded string."""
    return fnv1a_64_bytes(text.encode("utf-8"))


class SplitMix64:
    """Sebastiano Vigna's SplitMix64 deterministic 64-bit PRNG."""

    def __init__(self, seed: int) -> None:
        self.state: int = seed & MASK64

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return (z ^ (z >> 31)) & MASK64

    def next_u32(self) -> int:
        return (self.next_u64() >> 32) & MASK32

    def next_range(self, bound: int) -> int:
        """Unbiased integer in [0, bound) matching C++ rejection sampling."""
        if bound <= 1:
            return 0
        threshold = ((1 << 64) - bound) % bound
        while True:
            r = self.next_u64()
            if r >= threshold:
                return r % bound

    def next_int(self, low: int, high: int) -> int:
        """Unbiased integer in inclusive range [low, high]."""
        if high <= low:
            return low
        return low + self.next_range(high - low + 1)

    def next_bytes(self, count: int) -> bytes:
        """Emit `count` bytes in little-endian chunks of 8 from next_u64()."""
        out = bytearray()
        while len(out) < count:
            v = self.next_u64()
            for shift in range(0, 64, 8):
                if len(out) == count:
                    break
                out.append((v >> shift) & 0xFF)
        return bytes(out)

    def pick_chars(self, alphabet: str, count: int) -> str:
        n = len(alphabet)
        return "".join(alphabet[self.next_range(n)] for _ in range(count))


def normalize_seed(seed: str) -> str:
    """
    Canonical seed normalization (ASCII-only trim + ASCII A-Z -> a-z).
    Avoids Unicode locale/case-folding divergence between Python and C++.
    """
    raw = seed.encode("utf-8")
    start = 0
    end = len(raw)
    ws = (0x20, 0x09, 0x0D, 0x0A, 0x0B, 0x0C)
    while start < end and raw[start] in ws:
        start += 1
    while end > start and raw[end - 1] in ws:
        end -= 1
    out = bytearray(end - start)
    for idx, b in enumerate(raw[start:end]):
        if 0x41 <= b <= 0x5A:
            out[idx] = b + 32
        else:
            out[idx] = b
    return out.decode("utf-8")


def derive_stream(normalized_seed: str, salt: str, domain: str) -> SplitMix64:
    """
    Derive an independent SplitMix64 stream for `domain`.
    Placing `|domain` AFTER `normalized_seed` forces FNV-1a to mix additional
    bytes after differing trailing characters (e.g. 'acc1' vs 'acc2'), and
    SplitMix64 provides full 64-bit bijective avalanche on the first draw.
    """
    material = f"{salt}|{normalized_seed}|{domain}"
    return SplitMix64(fnv1a_64(material))


def _civil_to_unix_utc(year: int, month: int, day: int) -> int:
    """Howard Hinnant's exact civil-date to Unix UTC midnight seconds."""
    y = year - (1 if month <= 2 else 0)
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (9 if month <= 2 else -3)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    days = era * 146097 + doe - 719468
    return days * 86400


# ==============================================================================
# 2. CURATED COHERENT HARDWARE CATALOGS (MUST MATCH hwid_profile.hpp 1:1)
# ==============================================================================

@dataclass(frozen=True)
class _PlatformSpec:
    cpu_vendor: str
    cpu_name: str
    cpu_id: str  # WMI Win32_Processor.ProcessorId (CPUID EAX=1 EDX+EAX, 16 uppercase hex)
    cpu_cores: int
    cpu_threads: int
    cpu_frequency_mhz: int
    platform_socket: str
    board_manufacturer: str
    board_product: str
    system_manufacturer: str
    system_product_name: str
    bios_vendor: str
    bios_version: str
    bios_year: int
    bios_month: int
    bios_day: int
    serial_style: int  # 0=ASUS, 1=MSI, 2=Gigabyte, 3=ASRock


_PLATFORMS: Tuple[_PlatformSpec, ...] = (
    _PlatformSpec(
        "GenuineIntel", "12th Gen Intel(R) Core(TM) i5-12400F", "BFEBFBFF00090675", 6, 12, 2500, "LGA1700",
        "ASUSTeK COMPUTER INC.", "PRIME B660M-A D4", "ASUS", "PRIME B660M-A D4",
        "American Megatrends Inc.", "2403", 2023, 3, 28, 0,
    ),
    _PlatformSpec(
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i5-13400F", "BFEBFBFF000B0671", 10, 16, 2500, "LGA1700",
        "Micro-Star International Co., Ltd.", "PRO B760M-A WIFI DDR4 (MS-7D99)",
        "Micro-Star International Co., Ltd.", "MS-7D99",
        "American Megatrends International, LLC.", "1.70", 2023, 9, 12, 1,
    ),
    _PlatformSpec(
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i5-13600KF", "BFEBFBFF000B0671", 14, 20, 3500, "LGA1700",
        "ASUSTeK COMPUTER INC.", "TUF GAMING B760M-PLUS WIFI", "ASUS", "TUF GAMING B760M-PLUS WIFI",
        "American Megatrends Inc.", "1604", 2023, 12, 15, 0,
    ),
    _PlatformSpec(
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i7-13700K", "BFEBFBFF000B0671", 16, 24, 3400, "LGA1700",
        "Gigabyte Technology Co., Ltd.", "Z790 AORUS ELITE AX",
        "Gigabyte Technology Co., Ltd.", "Z790 AORUS ELITE AX",
        "American Megatrends International, LLC.", "F9", 2023, 11, 21, 2,
    ),
    _PlatformSpec(
        "GenuineIntel", "14th Gen Intel(R) Core(TM) i5-14400F", "BFEBFBFF000B0671", 10, 16, 2500, "LGA1700",
        "Gigabyte Technology Co., Ltd.", "B760M AORUS ELITE AX",
        "Gigabyte Technology Co., Ltd.", "B760M AORUS ELITE AX",
        "American Megatrends International, LLC.", "F16", 2024, 2, 6, 2,
    ),
    _PlatformSpec(
        "GenuineIntel", "14th Gen Intel(R) Core(TM) i7-14700K", "BFEBFBFF000B0671", 20, 28, 3400, "LGA1700",
        "Micro-Star International Co., Ltd.", "MPG Z790 EDGE WIFI (MS-7D91)",
        "Micro-Star International Co., Ltd.", "MS-7D91",
        "American Megatrends International, LLC.", "H.B0", 2024, 4, 18, 1,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 5 5600 6-Core Processor", "178BFBFF00A20F12", 6, 12, 3500, "AM4",
        "Micro-Star International Co., Ltd.", "B550M PRO-VDH WIFI (MS-7C95)",
        "Micro-Star International Co., Ltd.", "MS-7C95",
        "American Megatrends International, LLC.", "2.J0", 2023, 10, 11, 1,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 5 5600X 6-Core Processor", "178BFBFF00A20F12", 6, 12, 3700, "AM4",
        "ASUSTeK COMPUTER INC.", "TUF GAMING B550M-PLUS", "ASUS", "TUF GAMING B550M-PLUS",
        "American Megatrends Inc.", "3404", 2023, 10, 7, 0,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 7 5700X 8-Core Processor", "178BFBFF00A20F12", 8, 16, 3400, "AM4",
        "Gigabyte Technology Co., Ltd.", "B550 AORUS ELITE V2",
        "Gigabyte Technology Co., Ltd.", "B550 AORUS ELITE V2",
        "American Megatrends International, LLC.", "FE", 2024, 3, 22, 2,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 7 5800X3D 8-Core Processor", "178BFBFF00A20F12", 8, 16, 3400, "AM4",
        "ASRock", "B550M Steel Legend", "ASRock", "B550M Steel Legend",
        "American Megatrends International, LLC.", "P3.40", 2024, 1, 18, 3,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 5 7600 6-Core Processor", "178BFBFF00A60F12", 6, 12, 3800, "AM5",
        "ASRock", "B650M Pro RS", "ASRock", "B650M Pro RS",
        "American Megatrends International, LLC.", "2.10", 2024, 3, 20, 3,
    ),
    _PlatformSpec(
        "AuthenticAMD", "AMD Ryzen 7 7800X3D 8-Core Processor", "178BFBFF00A60F12", 8, 16, 4200, "AM5",
        "Micro-Star International Co., Ltd.", "MAG B650 TOMAHAWK WIFI (MS-7D75)",
        "Micro-Star International Co., Ltd.", "MS-7D75",
        "American Megatrends International, LLC.", "1.G0", 2024, 5, 14, 1,
    ),
)

_RAM_SIZES_MB: Tuple[int, ...] = (16384, 16384, 16384, 32768, 32768, 8192, 65536)


@dataclass(frozen=True)
class _GpuSpec:
    name: str
    vendor: str
    vendor_id: int
    device_id: int
    vram_mb: int
    subsys_vendor_id: int
    subsys_device_id: int
    revision: int


_GPUS: Tuple[_GpuSpec, ...] = (
    _GpuSpec("NVIDIA GeForce GTX 1660 SUPER", "NVIDIA", 0x10DE, 0x21C4, 6144, 0x1043, 0x8740, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 2060", "NVIDIA", 0x10DE, 0x1F08, 6144, 0x1462, 0x3752, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 3060", "NVIDIA", 0x10DE, 0x2504, 12288, 0x1043, 0x8816, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 3060 Ti", "NVIDIA", 0x10DE, 0x2489, 8192, 0x1458, 0x4074, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 3070", "NVIDIA", 0x10DE, 0x2484, 8192, 0x1462, 0x3901, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 4060", "NVIDIA", 0x10DE, 0x2882, 8192, 0x1043, 0x88E5, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 4060 Ti", "NVIDIA", 0x10DE, 0x2803, 8192, 0x1462, 0x5150, 0xA1),
    _GpuSpec("NVIDIA GeForce RTX 4070", "NVIDIA", 0x10DE, 0x2786, 12288, 0x1458, 0x40F0, 0xA1),
    _GpuSpec("AMD Radeon RX 6600", "AMD", 0x1002, 0x73FF, 8192, 0x1DA2, 0xE447, 0xC7),
    _GpuSpec("AMD Radeon RX 6700 XT", "AMD", 0x1002, 0x73DF, 12288, 0x1DA2, 0xE445, 0xC1),
    _GpuSpec("AMD Radeon RX 7600", "AMD", 0x1002, 0x7480, 8192, 0x1458, 0x2410, 0xCF),
    _GpuSpec("AMD Radeon RX 7700 XT", "AMD", 0x1002, 0x747E, 12288, 0x1462, 0x5170, 0xC8),
)


@dataclass(frozen=True)
class _DiskSpec:
    model: str
    firmware: str
    size_gb: int
    serial_style: int  # 0=Samsung970, 1=Samsung980Pro, 2=Samsung980, 3=WD23, 4=WD24, 5=Kingston, 6=Crucial, 7=SKHynix, 8=Kioxia


_DISKS: Tuple[_DiskSpec, ...] = (
    _DiskSpec("Samsung SSD 970 EVO Plus 1TB", "2B2QEXM7", 1000, 0),
    _DiskSpec("Samsung SSD 980 PRO 1TB", "5B2QGXA7", 1000, 1),
    _DiskSpec("Samsung SSD 980 500GB", "2B4QFXO7", 500, 2),
    _DiskSpec("WD_BLACK SN770 1TB", "731120WD", 1000, 3),
    _DiskSpec("WD Blue SN580 1TB", "281050WD", 1000, 4),
    _DiskSpec("KINGSTON SNV2S1000G", "ELFK0S.6", 1000, 5),
    _DiskSpec("KINGSTON SNV2S500G", "ELFK0S.6", 500, 5),
    _DiskSpec("CT1000P3PSSD8", "P9CR40A", 1000, 6),
    _DiskSpec("SK hynix Platinum P41 1TB", "51060A20", 1000, 7),
    _DiskSpec("KIOXIA-EXCERIA G2 SSD", "ECFA17.3", 500, 8),
)

_VOLUME_LABELS: Tuple[str, ...] = ("", "Windows", "OS", "System", "")


@dataclass(frozen=True)
class _NicSpec:
    oui0: int
    oui1: int
    oui2: int
    vendor: str
    description: str


# Every OUI here is verified consumer hardware with (oui0 & 0x03) == 0 (unicast, globally unique).
_NICS: Tuple[_NicSpec, ...] = (
    _NicSpec(0x00, 0x1B, 0x21, "Intel", "Intel(R) Ethernet Connection (17) I219-V"),
    _NicSpec(0x3C, 0x97, 0x0E, "Intel", "Intel(R) Ethernet Controller (3) I225-V"),
    _NicSpec(0x40, 0xB0, 0x34, "Intel", "Intel(R) Wi-Fi 6E AX211 160MHz"),
    _NicSpec(0x8C, 0x8D, 0x28, "Intel", "Intel(R) Ethernet Controller (3) I225-V"),
    _NicSpec(0xA4, 0xBB, 0x6D, "Intel", "Intel(R) Wi-Fi 6 AX201 160MHz"),
    _NicSpec(0x00, 0xE0, 0x4C, "Realtek", "Realtek PCIe GbE Family Controller"),
    _NicSpec(0x04, 0xD4, 0xC4, "ASUSTeK", "Realtek PCIe 2.5GbE Family Controller"),
    _NicSpec(0xD4, 0x5D, 0x64, "ASUSTeK", "Intel(R) Ethernet Controller (3) I225-V"),
    _NicSpec(0x1C, 0x1B, 0x0D, "Gigabyte", "Realtek PCIe 2.5GbE Family Controller"),
    _NicSpec(0x74, 0xD4, 0x35, "Gigabyte", "Realtek PCIe GbE Family Controller"),
    _NicSpec(0x2C, 0xF0, 0x5D, "MSI", "Realtek Gaming 2.5GbE Family Controller"),
    _NicSpec(0x4C, 0xCC, 0x6A, "MSI", "Realtek PCIe GbE Family Controller"),
    _NicSpec(0x70, 0x85, 0xC2, "ASRock", "Realtek PCIe 2.5GbE Family Controller"),
    _NicSpec(0xA8, 0xA1, 0x59, "ASRock", "Intel(R) Ethernet Connection (17) I219-V"),
)


@dataclass(frozen=True)
class _OsSpec:
    product_name: str
    display_version: str
    current_build: str
    ubr: int
    unity_os_string: str
    product_id_prefix: str
    min_install_ts: int


_OS_BUILDS: Tuple[_OsSpec, ...] = (
    _OsSpec("Windows 10 Pro", "22H2", "19045", 4651, "Windows 10  (10.0.19045) 64bit", "00330-80000-00000-AA", 1666051200),
    _OsSpec("Windows 10 Home", "22H2", "19045", 5011, "Windows 10  (10.0.19045) 64bit", "00326-10000-00000-AA", 1666051200),
    _OsSpec("Windows 11 Pro", "22H2", "22621", 3880, "Windows 11  (10.0.22621) 64bit", "00330-80000-00000-AA", 1663632000),
    _OsSpec("Windows 11 Home", "23H2", "22631", 4169, "Windows 11  (10.0.22631) 64bit", "00326-10000-00000-AA", 1698710400),
    _OsSpec("Windows 11 Pro", "23H2", "22631", 4317, "Windows 11  (10.0.22631) 64bit", "00330-80000-00000-AA", 1698710400),
    _OsSpec("Windows 11 Pro", "24H2", "26100", 2033, "Windows 11  (10.0.26100) 64bit", "00330-80000-00000-AA", 1727740800),
)

_USER_NAMES: Tuple[str, ...] = (
    "Admin", "User", "PC", "Owner",
    "Minh", "Tuan", "Huy", "Nam",
    "Linh", "Khoa", "Alex", "David",
    "Chris", "Daniel", "Kevin", "Ryan",
)


@dataclass(frozen=True)
class _DisplaySpec:
    width: int
    height: int
    refresh_hz: int
    edid_vendor: str
    monitor_model: str


_DISPLAYS: Tuple[_DisplaySpec, ...] = (
    _DisplaySpec(1920, 1080, 60, "DEL", "DELL P2422H"),
    _DisplaySpec(1920, 1080, 75, "SAM", "S24R350"),
    _DisplaySpec(1920, 1080, 144, "AOC", "24G2W1G4"),
    _DisplaySpec(1920, 1080, 165, "AUS", "VG249Q1A"),
    _DisplaySpec(2560, 1440, 144, "GSM", "LG ULTRAGEAR"),
    _DisplaySpec(2560, 1440, 165, "MSI", "MAG274QRF-QD"),
    _DisplaySpec(1920, 1080, 144, "BNQ", "ZOWIE XL LCD"),
    _DisplaySpec(1920, 1080, 120, "ACI", "ASUS VG259Q"),
)


# ==============================================================================
# 3. PROFILE DATACLASS
# ==============================================================================

@dataclass(frozen=True)
class HwidProfile:
    schema_version: int
    profile_seed_u64: int
    profile_id: str
    slot_tag: str                      # S_%08X (per-slot Mutex isolation suffix)

    # Windows & SMBIOS & Unity identifiers
    machine_guid: str                  # lowercase RFC4122 v4 (HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid)
    hw_profile_guid: str               # {lowercase RFC4122 v4} (HwProfileGuid)
    smbios_uuid: str                   # UPPERCASE RFC4122 v4 (Win32_ComputerSystemProduct.UUID)
    smbios_uuid_bytes: Tuple[int, ...] # 16 bytes in SMBIOS 2.6+ mixed-endian wire layout
    sqm_machine_id: str                # {UPPERCASE RFC4122 v4} (SQMClient\MachineId)
    volume_guid: str                   # \\?\Volume{lowercase RFC4122 v4}\
    device_unique_identifier: str      # 40 lowercase hex chars (Unity SystemInfo.deviceUniqueIdentifier)

    # Platform: CPU + Motherboard + BIOS + RAM
    cpu_vendor: str
    cpu_name: str
    cpu_id: str                        # 16 uppercase hex (Win32_Processor.ProcessorId: BFEBFBFF... / 178BFBFF...)
    cpu_cores: int
    cpu_threads: int
    cpu_frequency_mhz: int
    platform_socket: str
    board_manufacturer: str
    board_product: str
    board_serial: str
    system_manufacturer: str
    system_product_name: str
    system_serial: str
    bios_vendor: str
    bios_version: str
    bios_release_date: str             # MM/DD/YYYY (SMBIOS Type 0 format)
    ram_mb: int

    # GPU / DXGI
    gpu_name: str
    gpu_vendor: str
    gpu_vendor_id: int
    gpu_device_id: int
    gpu_subsys_id: int
    gpu_revision: int
    gpu_vram_mb: int
    gpu_luid_low: int
    gpu_luid_high: int

    # Disk & Volume
    disk_model: str
    disk_serial: str
    disk_firmware: str
    disk_size_gb: int
    volume_serial: int                 # uint32 (GetVolumeInformation / volDword)
    volume_serial_hex8: str            # %08X (WMI Win32_LogicalDisk.VolumeSerialNumber / volHex)
    volume_serial_hex: str             # XXXX-XXXX (formatted)
    volume_label: str

    # Network / NIC
    mac_bytes: Tuple[int, ...]         # 6 bytes, unicast & globally unique
    mac_address: str                   # XX:XX:XX:XX:XX:XX
    mac_address_dash: str              # XX-XX-XX-XX-XX-XX
    nic_vendor: str
    nic_description: str
    nic_adapter_guid: str              # {UPPERCASE RFC4122 v4}

    # Windows OS & Host Identity
    os_product_name: str
    os_display_version: str
    os_current_build: str
    os_ubr: int
    os_unity_string: str               # SystemInfo.operatingSystem
    product_id: str                    # 5-5-5-5 Windows ProductId
    install_date: int                  # Unix epoch UTC seconds
    computer_name: str                 # NetBIOS <=15 chars (DESKTOP-XXXXXXX)
    device_name: str                   # Unity SystemInfo.deviceName (== computer_name)
    device_model: str                  # Unity SystemInfo.deviceModel ("<Product> (<Manufacturer>)")
    user_name: str

    # Display / Monitor
    screen_width: int
    screen_height: int
    screen_refresh_hz: int
    monitor_edid_vendor: str
    monitor_model: str
    monitor_serial: str

    def mac_bytes_for_adapter(self, adapter_idx: int) -> Tuple[int, ...]:
        """
        Per-adapter MAC address derivation for multi-NIC enumeration:
        (mac[5] + adapter_idx) & 0xFF so multiple adapters in the same process
        never share duplicate MACs while keeping valid unicast/global OUI bits.
        """
        idx = int(adapter_idx) & 0xFF
        return (
            self.mac_bytes[0],
            self.mac_bytes[1],
            self.mac_bytes[2],
            self.mac_bytes[3],
            self.mac_bytes[4],
            (self.mac_bytes[5] + idx) & 0xFF,
        )

    def mac_address_for_adapter(self, adapter_idx: int, sep: str = ":") -> str:
        return sep.join(f"{b:02X}" for b in self.mac_bytes_for_adapter(adapter_idx))

    def to_cfg_dict(self) -> Dict[str, Any]:
        """Export compact CFG field mapping matching native hook struct naming."""
        return {
            "slotTag": self.slot_tag,
            "volDword": self.volume_serial,
            "volHex": self.volume_serial_hex8,
            "diskSerial": self.disk_serial,
            "machineGuid": self.machine_guid,
            "uuidBytes": list(self.smbios_uuid_bytes),
            "hwProfileGuid": self.hw_profile_guid,
            "productId": self.product_id,
            "macBytes": list(self.mac_bytes),
            "macStr": self.mac_address,
            "computerName": self.computer_name,
            "userName": self.user_name,
            "cpuId": self.cpu_id,
            "unityDeviceId": self.device_unique_identifier,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_seed_u64": f"0x{self.profile_seed_u64:016x}",
            "profile_id": self.profile_id,
            "slot_tag": self.slot_tag,
            "machine_guid": self.machine_guid,
            "hw_profile_guid": self.hw_profile_guid,
            "smbios_uuid": self.smbios_uuid,
            "smbios_uuid_bytes": "".join(f"{b:02x}" for b in self.smbios_uuid_bytes),
            "sqm_machine_id": self.sqm_machine_id,
            "volume_guid": self.volume_guid,
            "device_unique_identifier": self.device_unique_identifier,
            "cpu_vendor": self.cpu_vendor,
            "cpu_name": self.cpu_name,
            "cpu_id": self.cpu_id,
            "cpu_cores": self.cpu_cores,
            "cpu_threads": self.cpu_threads,
            "cpu_frequency_mhz": self.cpu_frequency_mhz,
            "platform_socket": self.platform_socket,
            "board_manufacturer": self.board_manufacturer,
            "board_product": self.board_product,
            "board_serial": self.board_serial,
            "system_manufacturer": self.system_manufacturer,
            "system_product_name": self.system_product_name,
            "system_serial": self.system_serial,
            "bios_vendor": self.bios_vendor,
            "bios_version": self.bios_version,
            "bios_release_date": self.bios_release_date,
            "ram_mb": self.ram_mb,
            "gpu_name": self.gpu_name,
            "gpu_vendor": self.gpu_vendor,
            "gpu_vendor_id": f"0x{self.gpu_vendor_id:04X}",
            "gpu_device_id": f"0x{self.gpu_device_id:04X}",
            "gpu_subsys_id": f"0x{self.gpu_subsys_id:08X}",
            "gpu_revision": f"0x{self.gpu_revision:02X}",
            "gpu_vram_mb": self.gpu_vram_mb,
            "gpu_luid_low": f"0x{self.gpu_luid_low:08X}",
            "gpu_luid_high": f"0x{self.gpu_luid_high:08X}",
            "disk_model": self.disk_model,
            "disk_serial": self.disk_serial,
            "disk_firmware": self.disk_firmware,
            "disk_size_gb": self.disk_size_gb,
            "volume_serial": f"0x{self.volume_serial:08X}",
            "volume_serial_hex8": self.volume_serial_hex8,
            "volume_serial_hex": self.volume_serial_hex,
            "volume_label": self.volume_label,
            "mac_bytes": "".join(f"{b:02x}" for b in self.mac_bytes),
            "mac_address": self.mac_address,
            "mac_address_dash": self.mac_address_dash,
            "nic_vendor": self.nic_vendor,
            "nic_description": self.nic_description,
            "nic_adapter_guid": self.nic_adapter_guid,
            "os_product_name": self.os_product_name,
            "os_display_version": self.os_display_version,
            "os_current_build": self.os_current_build,
            "os_ubr": self.os_ubr,
            "os_unity_string": self.os_unity_string,
            "product_id": self.product_id,
            "install_date": self.install_date,
            "computer_name": self.computer_name,
            "device_name": self.device_name,
            "device_model": self.device_model,
            "user_name": self.user_name,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "screen_refresh_hz": self.screen_refresh_hz,
            "monitor_edid_vendor": self.monitor_edid_vendor,
            "monitor_model": self.monitor_model,
            "monitor_serial": self.monitor_serial,
        }

    def to_canonical_vector(self) -> str:
        """Deterministic key=value lines for exact 1:1 Python <-> C++ diffing."""
        d = self.to_dict()
        return "\n".join(f"{k}={v}" for k, v in d.items())

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


# ==============================================================================
# 4. GENERATION HELPERS (IDENTICAL LOGIC IN hwid_profile.hpp)
# ==============================================================================

def _make_uuid_v4_bytes(rng: SplitMix64) -> bytes:
    raw = bytearray(rng.next_bytes(16))
    raw[6] = (raw[6] & 0x0F) | 0x40  # RFC 4122 version 4
    raw[8] = (raw[8] & 0x3F) | 0x80  # RFC 4122 variant 10xx
    return bytes(raw)


def _format_uuid(raw16: bytes, uppercase: bool = False) -> str:
    digits = _HEX_UPPER if uppercase else _HEX_LOWER
    out: List[str] = []
    for idx, b in enumerate(raw16):
        if idx in (4, 6, 8, 10):
            out.append("-")
        out.append(digits[(b >> 4) & 0x0F])
        out.append(digits[b & 0x0F])
    return "".join(out)


def _to_smbios_mixed_endian(raw16: bytes) -> Tuple[int, ...]:
    """Convert canonical big-endian UUID bytes to SMBIOS 2.6+ mixed-endian wire layout."""
    return (
        raw16[3], raw16[2], raw16[1], raw16[0],
        raw16[5], raw16[4],
        raw16[7], raw16[6],
        raw16[8], raw16[9], raw16[10], raw16[11],
        raw16[12], raw16[13], raw16[14], raw16[15],
    )


def _gen_board_serial(rng: SplitMix64, style: int) -> str:
    if style == 0:
        # ASUS style: 14 digits + 2 upper alpha, e.g. 23081940210482AB
        yy = 22 + rng.next_range(3)  # 22..24
        mm = 1 + rng.next_range(12)
        return f"{yy:02d}{mm:02d}" + rng.pick_chars(_DIGITS, 10) + rng.pick_chars(_UPPER_ALPHA, 2)
    if style == 1:
        # MSI style: 07D9911_N21E482910
        return "07" + rng.pick_chars(_UPPER_ALNUM, 5) + "_" + rng.pick_chars(_UPPER_ALNUM, 10)
    if style == 2:
        # Gigabyte style: SN233441082914
        yy = 22 + rng.next_range(3)
        ww = 1 + rng.next_range(52)
        return f"SN{yy:02d}{ww:02d}" + rng.pick_chars(_DIGITS, 8)
    # ASRock style: M80-G4018200491
    return "M80-" + rng.pick_chars(_UPPER_ALPHA, 1) + rng.pick_chars(_DIGITS, 10)


def _gen_disk_serial(rng: SplitMix64, style: int) -> str:
    if style == 0:
        return "S4EWNF0R" + rng.pick_chars(_DIGITS, 6) + rng.pick_chars(_UPPER_ALPHA, 1)
    if style == 1:
        return "S5GXNX0T" + rng.pick_chars(_DIGITS, 6) + rng.pick_chars(_UPPER_ALPHA, 1)
    if style == 2:
        return "S64DNX0R" + rng.pick_chars(_DIGITS, 6) + rng.pick_chars(_UPPER_ALPHA, 1)
    if style == 3:
        return "23" + rng.pick_chars(_DIGITS, 2) + rng.pick_chars(_HEX_UPPER, 2) + "80" + rng.pick_chars(_DIGITS, 4)
    if style == 4:
        return "24" + rng.pick_chars(_DIGITS, 2) + rng.pick_chars(_HEX_UPPER, 2) + "80" + rng.pick_chars(_DIGITS, 4)
    if style == 5:
        return "50026B768" + rng.pick_chars(_HEX_UPPER, 7)
    if style == 6:
        return "23" + rng.pick_chars(_DIGITS, 2) + "E6" + rng.pick_chars(_HEX_UPPER, 6)
    if style == 7:
        return "AD" + rng.pick_chars(_DIGITS, 2) + "N" + rng.pick_chars(_DIGITS, 4) + "1" + rng.pick_chars(_HEX_UPPER, 6)
    return "Y2" + rng.pick_chars(_DIGITS, 2) + "P" + rng.pick_chars(_HEX_UPPER, 6) + "5"


def _is_degenerate_volume_serial(v: int) -> bool:
    if v == 0 or v == 0xFFFFFFFF:
        return True
    hi = (v >> 16) & 0xFFFF
    lo = v & 0xFFFF
    if hi in (0x0000, 0xFFFF) or lo in (0x0000, 0xFFFF):
        return True
    b0 = v & 0xFF
    if v == ((b0 << 24) | (b0 << 16) | (b0 << 8) | b0):
        return True
    return False


def generate_profile(seed: str, *, salt: str = DEFAULT_SALT) -> HwidProfile:
    """Generate a complete, coherent, anti-leak HWID profile deterministically."""
    norm = normalize_seed(seed)

    # 1. Root stream
    root_seed = fnv1a_64(f"{salt}|{norm}|root")
    rng_root = SplitMix64(root_seed)
    profile_id = f"{rng_root.next_u64():016X}"
    while True:
        slot_u32 = rng_root.next_u32()
        if slot_u32 != 0:
            break
    slot_tag = f"S_{slot_u32:08X}"

    # 2. Identifiers stream (5 distinct RFC4122 v4 UUIDs + 40-char Unity deviceUniqueIdentifier)
    rng_id = derive_stream(norm, salt, "identifiers")
    u_machine = _make_uuid_v4_bytes(rng_id)
    u_hwprof = _make_uuid_v4_bytes(rng_id)
    u_smbios = _make_uuid_v4_bytes(rng_id)
    u_sqm = _make_uuid_v4_bytes(rng_id)
    u_vol = _make_uuid_v4_bytes(rng_id)

    machine_guid = _format_uuid(u_machine, uppercase=False)
    hw_profile_guid = "{" + _format_uuid(u_hwprof, uppercase=False) + "}"
    smbios_uuid = _format_uuid(u_smbios, uppercase=True)
    smbios_uuid_bytes = _to_smbios_mixed_endian(u_smbios)
    sqm_machine_id = "{" + _format_uuid(u_sqm, uppercase=True) + "}"
    volume_guid = "\\\\?\\Volume{" + _format_uuid(u_vol, uppercase=False) + "}\\"

    unity_raw = rng_id.next_bytes(20)
    device_unique_identifier = "".join(
        _HEX_LOWER[(b >> 4) & 0x0F] + _HEX_LOWER[b & 0x0F] for b in unity_raw
    )

    # 3. Platform stream (CPU + Motherboard + BIOS + RAM)
    rng_plat = derive_stream(norm, salt, "platform")
    plat = _PLATFORMS[rng_plat.next_range(len(_PLATFORMS))]
    ram_mb = _RAM_SIZES_MB[rng_plat.next_range(len(_RAM_SIZES_MB))]
    board_serial = _gen_board_serial(rng_plat, plat.serial_style)
    system_serial = "SYS" + rng_plat.pick_chars(_UPPER_ALNUM, 11)
    bios_release_date = f"{plat.bios_month:02d}/{plat.bios_day:02d}/{plat.bios_year:04d}"
    bios_release_ts = _civil_to_unix_utc(plat.bios_year, plat.bios_month, plat.bios_day)

    # 4. GPU stream
    rng_gpu = derive_stream(norm, salt, "gpu")
    gpu = _GPUS[rng_gpu.next_range(len(_GPUS))]
    gpu_subsys_id = ((gpu.subsys_device_id & 0xFFFF) << 16) | (gpu.subsys_vendor_id & 0xFFFF)
    gpu_luid_low = rng_gpu.next_int(0x0000D000, 0x0001FFFF)
    gpu_luid_high = 0

    # 5. Disk & Volume stream
    rng_disk = derive_stream(norm, salt, "disk")
    disk = _DISKS[rng_disk.next_range(len(_DISKS))]
    disk_serial = _gen_disk_serial(rng_disk, disk.serial_style)
    while True:
        volume_serial = rng_disk.next_u32()
        if not _is_degenerate_volume_serial(volume_serial):
            break
    volume_serial_hex8 = f"{volume_serial:08X}"
    volume_serial_hex = f"{(volume_serial >> 16) & 0xFFFF:04X}-{volume_serial & 0xFFFF:04X}"
    volume_label = _VOLUME_LABELS[rng_disk.next_range(len(_VOLUME_LABELS))]

    # 6. Network stream (consumer OUI, unicast & globally unique, non-degenerate across all 256 adapter offsets)
    rng_net = derive_stream(norm, salt, "network")
    nic = _NICS[rng_net.next_range(len(_NICS))]
    while True:
        hb = rng_net.next_bytes(3)
        # Ensure (hb[0], hb[1]) is neither (00,00) nor (FF,FF) so (mac[5] + idx) & 0xFF
        # can NEVER produce 00:00:00 or FF:FF:FF for any adapter index 0..255.
        if (hb[0], hb[1]) != (0x00, 0x00) and (hb[0], hb[1]) != (0xFF, 0xFF):
            break
    mac_bytes = (nic.oui0 & 0xFC, nic.oui1, nic.oui2, hb[0], hb[1], hb[2])
    mac_address = ":".join(f"{b:02X}" for b in mac_bytes)
    mac_address_dash = "-".join(f"{b:02X}" for b in mac_bytes)
    u_nic = _make_uuid_v4_bytes(rng_net)
    nic_adapter_guid = "{" + _format_uuid(u_nic, uppercase=True) + "}"

    # 7. OS & Host stream
    rng_os = derive_stream(norm, salt, "os")
    os_spec = _OS_BUILDS[rng_os.next_range(len(_OS_BUILDS))]
    pid_suffix = rng_os.next_range(1000)
    product_id = f"{os_spec.product_id_prefix}{pid_suffix:03d}"
    min_install_ts = max(os_spec.min_install_ts, bios_release_ts + 86400)
    install_date = rng_os.next_int(min_install_ts, MAX_INSTALL_TS)
    computer_name = "DESKTOP-" + rng_os.pick_chars(_UPPER_ALNUM, 7)
    device_name = computer_name
    device_model = f"{plat.system_product_name} ({plat.system_manufacturer})"
    user_name = _USER_NAMES[rng_os.next_range(len(_USER_NAMES))]

    # 8. Display / Monitor stream
    rng_disp = derive_stream(norm, salt, "display")
    disp = _DISPLAYS[rng_disp.next_range(len(_DISPLAYS))]
    monitor_serial = disp.edid_vendor + rng_disp.pick_chars(_UPPER_ALNUM, 9)

    return HwidProfile(
        schema_version=SCHEMA_VERSION,
        profile_seed_u64=root_seed,
        profile_id=profile_id,
        slot_tag=slot_tag,
        machine_guid=machine_guid,
        hw_profile_guid=hw_profile_guid,
        smbios_uuid=smbios_uuid,
        smbios_uuid_bytes=smbios_uuid_bytes,
        sqm_machine_id=sqm_machine_id,
        volume_guid=volume_guid,
        device_unique_identifier=device_unique_identifier,
        cpu_vendor=plat.cpu_vendor,
        cpu_name=plat.cpu_name,
        cpu_id=plat.cpu_id,
        cpu_cores=plat.cpu_cores,
        cpu_threads=plat.cpu_threads,
        cpu_frequency_mhz=plat.cpu_frequency_mhz,
        platform_socket=plat.platform_socket,
        board_manufacturer=plat.board_manufacturer,
        board_product=plat.board_product,
        board_serial=board_serial,
        system_manufacturer=plat.system_manufacturer,
        system_product_name=plat.system_product_name,
        system_serial=system_serial,
        bios_vendor=plat.bios_vendor,
        bios_version=plat.bios_version,
        bios_release_date=bios_release_date,
        ram_mb=ram_mb,
        gpu_name=gpu.name,
        gpu_vendor=gpu.vendor,
        gpu_vendor_id=gpu.vendor_id,
        gpu_device_id=gpu.device_id,
        gpu_subsys_id=gpu_subsys_id,
        gpu_revision=gpu.revision,
        gpu_vram_mb=gpu.vram_mb,
        gpu_luid_low=gpu_luid_low,
        gpu_luid_high=gpu_luid_high,
        disk_model=disk.model,
        disk_serial=disk_serial,
        disk_firmware=disk.firmware,
        disk_size_gb=disk.size_gb,
        volume_serial=volume_serial,
        volume_serial_hex8=volume_serial_hex8,
        volume_serial_hex=volume_serial_hex,
        volume_label=volume_label,
        mac_bytes=mac_bytes,
        mac_address=mac_address,
        mac_address_dash=mac_address_dash,
        nic_vendor=nic.vendor,
        nic_description=nic.description,
        nic_adapter_guid=nic_adapter_guid,
        os_product_name=os_spec.product_name,
        os_display_version=os_spec.display_version,
        os_current_build=os_spec.current_build,
        os_ubr=os_spec.ubr,
        os_unity_string=os_spec.unity_os_string,
        product_id=product_id,
        install_date=install_date,
        computer_name=computer_name,
        device_name=device_name,
        device_model=device_model,
        user_name=user_name,
        screen_width=disp.width,
        screen_height=disp.height,
        screen_refresh_hz=disp.refresh_hz,
        monitor_edid_vendor=disp.edid_vendor,
        monitor_model=disp.monitor_model,
        monitor_serial=monitor_serial,
    )


# ==============================================================================
# 5. ANTI-LEAK SELF-AUDIT VALIDATOR
# ==============================================================================

_FORBIDDEN_SUBSTRINGS: Tuple[str, ...] = (
    "vmware", "virtualbox", "vbox", "qemu", "hyper-v", "bochs",
    "parallels", "innotek", "sandbox", "to be filled", "default string",
    "o.e.m.", "spoof", "megamu", "bot-",
)

_VM_OUIS: Tuple[Tuple[int, int, int], ...] = (
    (0x00, 0x05, 0x69),  # VMware
    (0x00, 0x0C, 0x29),  # VMware
    (0x00, 0x1C, 0x14),  # VMware
    (0x00, 0x50, 0x56),  # VMware
    (0x08, 0x00, 0x27),  # VirtualBox
    (0x52, 0x54, 0x00),  # QEMU/KVM
    (0x00, 0x15, 0x5D),  # Hyper-V
    (0x00, 0x16, 0x3E),  # Xen
    (0x00, 0x1C, 0x42),  # Parallels
)

_RE_UUID_V4_LOWER = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_RE_UUID_V4_UPPER = re.compile(
    r"^[0-9A-F]{8}-[0-9A-F]{4}-4[0-9A-F]{3}-[89AB][0-9A-F]{3}-[0-9A-F]{12}$"
)
_RE_UNITY_DUID = re.compile(r"^[0-9a-f]{40}$")
_RE_NETBIOS = re.compile(r"^[A-Z0-9][A-Z0-9\-]{0,14}$")
_RE_PRODUCT_ID = re.compile(r"^\d{5}-\d{5}-\d{5}-AA\d{3}$")
_RE_SLOT_TAG = re.compile(r"^S_[0-9A-F]{8}$")
_RE_CPU_ID = re.compile(r"^[0-9A-F]{16}$")
_RE_SYNTHETIC_PLAYER_USER = re.compile(r"^player_[0-9a-f]{4}$", re.IGNORECASE)


def validate_profile(profile: HwidProfile, *, seed: Optional[str] = None) -> List[str]:
    """
    Validate anti-leak invariants on an HwidProfile.
    Returns an empty list if every check passes; otherwise returns violation descriptions.
    """
    errors: List[str] = []

    # 1. Forbidden VM / placeholder strings
    str_fields = (
        profile.cpu_vendor, profile.cpu_name, profile.board_manufacturer,
        profile.board_product, profile.board_serial, profile.system_manufacturer,
        profile.system_product_name, profile.system_serial, profile.bios_vendor,
        profile.bios_version, profile.gpu_name, profile.gpu_vendor,
        profile.disk_model, profile.disk_serial, profile.nic_vendor,
        profile.nic_description, profile.computer_name, profile.device_name,
        profile.device_model, profile.user_name, profile.monitor_model,
    )
    for val in str_fields:
        low = val.lower()
        for bad in _FORBIDDEN_SUBSTRINGS:
            if bad in low:
                errors.append(f"forbidden_substring:{bad!r}_in_{val!r}")

    # 2. Seed non-leakage in computer_name / user_name / device_name
    if seed:
        norm = normalize_seed(seed)
        if len(norm) >= 4:
            if norm in profile.computer_name.lower():
                errors.append("seed_leaked_in_computer_name")
            if norm in profile.device_name.lower():
                errors.append("seed_leaked_in_device_name")

    # 3. UUID format, version 4, variant 10xx, and distinctness
    if not _RE_UUID_V4_LOWER.match(profile.machine_guid):
        errors.append("invalid_machine_guid")
    if not (profile.hw_profile_guid.startswith("{") and profile.hw_profile_guid.endswith("}")
            and _RE_UUID_V4_LOWER.match(profile.hw_profile_guid[1:-1])):
        errors.append("invalid_hw_profile_guid")
    if not _RE_UUID_V4_UPPER.match(profile.smbios_uuid):
        errors.append("invalid_smbios_uuid")
    if not (profile.sqm_machine_id.startswith("{") and profile.sqm_machine_id.endswith("}")
            and _RE_UUID_V4_UPPER.match(profile.sqm_machine_id[1:-1])):
        errors.append("invalid_sqm_machine_id")
    if not (profile.volume_guid.startswith("\\\\?\\Volume{") and profile.volume_guid.endswith("}\\")
            and _RE_UUID_V4_LOWER.match(profile.volume_guid[11:-2])):
        errors.append("invalid_volume_guid")
    if not (profile.nic_adapter_guid.startswith("{") and profile.nic_adapter_guid.endswith("}")
            and _RE_UUID_V4_UPPER.match(profile.nic_adapter_guid[1:-1])):
        errors.append("invalid_nic_adapter_guid")

    # Verify SMBIOS mixed-endian wire bytes match text smbios_uuid
    if len(profile.smbios_uuid_bytes) != 16:
        errors.append("invalid_smbios_uuid_bytes_len")
    else:
        b = profile.smbios_uuid_bytes
        reconstructed_be = bytes((
            b[3], b[2], b[1], b[0],
            b[5], b[4],
            b[7], b[6],
            b[8], b[9], b[10], b[11],
            b[12], b[13], b[14], b[15],
        ))
        if _format_uuid(reconstructed_be, uppercase=True) != profile.smbios_uuid:
            errors.append("smbios_uuid_mixed_endian_mismatch")

    all_uuids = {
        profile.machine_guid.lower(),
        profile.hw_profile_guid[1:-1].lower(),
        profile.smbios_uuid.lower(),
        profile.sqm_machine_id[1:-1].lower(),
        profile.volume_guid[11:-2].lower(),
        profile.nic_adapter_guid[1:-1].lower(),
    }
    if len(all_uuids) != 6:
        errors.append("duplicate_uuids_in_profile")

    # 4. Unity deviceUniqueIdentifier
    if not _RE_UNITY_DUID.match(profile.device_unique_identifier):
        errors.append("invalid_device_unique_identifier")

    # 5. MAC address anti-leak checks
    if len(profile.mac_bytes) != 6:
        errors.append("invalid_mac_length")
    else:
        if (profile.mac_bytes[0] & 0x01) != 0:
            errors.append("mac_multicast_bit_set")
        if (profile.mac_bytes[0] & 0x02) != 0:
            errors.append("mac_laa_bit_set")
        if tuple(profile.mac_bytes[:3]) in _VM_OUIS:
            errors.append("mac_vm_oui_detected")
        if tuple(profile.mac_bytes[3:]) in ((0, 0, 0), (255, 255, 255)):
            errors.append("mac_degenerate_host_bytes")
        expected_colon = ":".join(f"{x:02X}" for x in profile.mac_bytes)
        expected_dash = "-".join(f"{x:02X}" for x in profile.mac_bytes)
        if profile.mac_address != expected_colon or profile.mac_address_dash != expected_dash:
            errors.append("mac_string_mismatch")

    # 6. Hardware coherence: CPU <-> Socket <-> ProcessorId, GPU <-> Vendor ID, RAM
    if not _RE_SLOT_TAG.match(profile.slot_tag) or profile.slot_tag == "S_00000000":
        errors.append("invalid_slot_tag")
    if not _RE_CPU_ID.match(profile.cpu_id):
        errors.append("invalid_cpu_id")
    if profile.cpu_vendor == "GenuineIntel":
        if not profile.platform_socket.startswith("LGA"):
            errors.append("intel_cpu_non_lga_socket")
        if not profile.cpu_id.startswith("BFEBFBFF000"):
            errors.append("intel_cpu_id_mismatch")
    if profile.cpu_vendor == "AuthenticAMD":
        if not profile.platform_socket.startswith("AM"):
            errors.append("amd_cpu_non_am_socket")
        if not profile.cpu_id.startswith("178BFBFF00A"):
            errors.append("amd_cpu_id_mismatch")
    if profile.cpu_cores <= 0 or profile.cpu_threads < profile.cpu_cores:
        errors.append("invalid_cpu_topology")
    if profile.gpu_vendor == "NVIDIA" and profile.gpu_vendor_id != 0x10DE:
        errors.append("gpu_vendor_id_mismatch")
    if profile.gpu_vendor == "AMD" and profile.gpu_vendor_id != 0x1002:
        errors.append("gpu_vendor_id_mismatch")
    if profile.gpu_luid_low == 0 and profile.gpu_luid_high == 0:
        errors.append("gpu_luid_zero")
    if profile.ram_mb < 8192 or (profile.ram_mb % 4096) != 0:
        errors.append("unrealistic_ram_mb")

    # 7. Volume serial coherence
    if _is_degenerate_volume_serial(profile.volume_serial):
        errors.append("degenerate_volume_serial")
    if profile.volume_serial_hex8 != f"{profile.volume_serial:08X}":
        errors.append("volume_serial_hex8_mismatch")
    exp_vol_hex = f"{(profile.volume_serial >> 16) & 0xFFFF:04X}-{profile.volume_serial & 0xFFFF:04X}"
    if profile.volume_serial_hex != exp_vol_hex:
        errors.append("volume_serial_hex_mismatch")

    # 8. OS / Host / Timeline coherence
    if not _RE_NETBIOS.match(profile.computer_name):
        errors.append("invalid_computer_name")
    if _RE_SYNTHETIC_PLAYER_USER.match(profile.user_name):
        errors.append("synthetic_player_username_leak")
    if profile.device_name != profile.computer_name:
        errors.append("device_name_computer_name_mismatch")
    if profile.device_model != f"{profile.system_product_name} ({profile.system_manufacturer})":
        errors.append("device_model_mismatch")
    if not _RE_PRODUCT_ID.match(profile.product_id):
        errors.append("invalid_product_id")
    if "Home" in profile.os_product_name and not profile.product_id.startswith("00326-"):
        errors.append("os_edition_product_id_mismatch")
    if "Pro" in profile.os_product_name and not profile.product_id.startswith("00330-"):
        errors.append("os_edition_product_id_mismatch")

    # Check install_date >= bios_release_date + 1 day and <= MAX_INSTALL_TS
    parts = profile.bios_release_date.split("/")
    if len(parts) != 3:
        errors.append("invalid_bios_release_date")
    else:
        bm, bd, by = int(parts[0]), int(parts[1]), int(parts[2])
        bios_ts = _civil_to_unix_utc(by, bm, bd)
        if profile.install_date < bios_ts + 86400 or profile.install_date > MAX_INSTALL_TS:
            errors.append("install_date_out_of_coherent_range")

    return errors


__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_SALT",
    "FNV1A_64_OFFSET_BASIS",
    "FNV1A_64_PRIME",
    "SplitMix64",
    "HwidProfile",
    "fnv1a_64",
    "fnv1a_64_bytes",
    "normalize_seed",
    "derive_stream",
    "generate_profile",
    "validate_profile",
]
