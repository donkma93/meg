#pragma once
// ==============================================================================
// MEGAMU Deterministic HWID Profile Generator (C++17 <-> Python 1:1 Parity)
// ==============================================================================
// Shared algorithm: FNV-1a 64-bit -> SplitMix64 (domain-separated streams).
//
// Must stay bit-for-bit identical with `core/hwid_profile.py`.
// Header-only C++17 with zero external dependencies (standard library only).
// ==============================================================================

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace megamu {
namespace hwid {

inline constexpr int SCHEMA_VERSION = 1;
inline constexpr const char* DEFAULT_SALT = "megamu:hwid:v1";

inline constexpr uint64_t FNV1A_64_OFFSET_BASIS = 0xcbf29ce484222325ULL;
inline constexpr uint64_t FNV1A_64_PRIME        = 0x100000001b3ULL;
inline constexpr int64_t  MAX_INSTALL_TS        = 1767225599LL; // 2025-12-31T23:59:59Z

namespace detail {

inline constexpr const char HEX_LOWER[]   = "0123456789abcdef";
inline constexpr const char HEX_UPPER[]   = "0123456789ABCDEF";
inline constexpr const char UPPER_ALNUM[] = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
inline constexpr const char UPPER_ALPHA[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
inline constexpr const char DIGITS[]      = "0123456789";

inline bool is_ascii_ws(uint8_t b) noexcept {
    return b == 0x20 || b == 0x09 || b == 0x0D || b == 0x0A || b == 0x0B || b == 0x0C;
}

inline int64_t civil_to_unix_utc(int year, int month, int day) noexcept {
    int64_t y = static_cast<int64_t>(year) - (month <= 2 ? 1 : 0);
    int64_t era = (y >= 0 ? y : y - 399) / 400;
    int64_t yoe = y - era * 400;
    int64_t doy = (153 * (month + (month <= 2 ? 9 : -3)) + 2) / 5 + day - 1;
    int64_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    int64_t days = era * 146097 + doe - 719468;
    return days * 86400LL;
}

inline std::string fmt_u64_hex_lower(uint64_t v, int width) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%0*llx", width, static_cast<unsigned long long>(v));
    return std::string(buf);
}

inline std::string fmt_u64_hex_upper(uint64_t v, int width) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%0*llX", width, static_cast<unsigned long long>(v));
    return std::string(buf);
}

inline std::string fmt_dec_padded(int64_t v, int width) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%0*lld", width, static_cast<long long>(v));
    return std::string(buf);
}

inline std::string bytes_to_hex_lower(const uint8_t* data, size_t len) {
    std::string out;
    out.reserve(len * 2);
    for (size_t i = 0; i < len; ++i) {
        out.push_back(HEX_LOWER[(data[i] >> 4) & 0x0F]);
        out.push_back(HEX_LOWER[data[i] & 0x0F]);
    }
    return out;
}

inline std::string ascii_lower(std::string_view s) {
    std::string out;
    out.reserve(s.size());
    for (char c : s) {
        uint8_t b = static_cast<uint8_t>(c);
        if (b >= 0x41 && b <= 0x5A) {
            out.push_back(static_cast<char>(b + 32));
        } else {
            out.push_back(c);
        }
    }
    return out;
}

inline bool is_hex_lower(char c) noexcept {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
}

inline bool is_hex_upper(char c) noexcept {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
}

inline bool match_uuid_v4(std::string_view s, bool uppercase) noexcept {
    if (s.size() != 36) return false;
    for (size_t i = 0; i < 36; ++i) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (s[i] != '-') return false;
        } else if (i == 14) {
            if (s[i] != '4') return false;
        } else if (i == 19) {
            char c = s[i];
            if (uppercase) {
                if (c != '8' && c != '9' && c != 'A' && c != 'B') return false;
            } else {
                if (c != '8' && c != '9' && c != 'a' && c != 'b') return false;
            }
        } else {
            if (uppercase ? !is_hex_upper(s[i]) : !is_hex_lower(s[i])) return false;
        }
    }
    return true;
}

inline bool is_degenerate_volume_serial(uint32_t v) noexcept {
    if (v == 0x00000000U || v == 0xFFFFFFFFU) return true;
    uint16_t hi = static_cast<uint16_t>((v >> 16) & 0xFFFFU);
    uint16_t lo = static_cast<uint16_t>(v & 0xFFFFU);
    if (hi == 0x0000U || hi == 0xFFFFU || lo == 0x0000U || lo == 0xFFFFU) return true;
    uint32_t b0 = v & 0xFFU;
    uint32_t rep = (b0 << 24) | (b0 << 16) | (b0 << 8) | b0;
    return v == rep;
}

} // namespace detail

// ==============================================================================
// 1. PRIMITIVES: FNV-1a 64-bit & SplitMix64 (Bit-Exact with Python)
// ==============================================================================

inline uint64_t fnv1a_64_bytes(const uint8_t* data, size_t len) noexcept {
    uint64_t h = FNV1A_64_OFFSET_BASIS;
    for (size_t i = 0; i < len; ++i) {
        h ^= static_cast<uint64_t>(data[i]);
        h *= FNV1A_64_PRIME;
    }
    return h;
}

inline uint64_t fnv1a_64(std::string_view text) noexcept {
    return fnv1a_64_bytes(reinterpret_cast<const uint8_t*>(text.data()), text.size());
}

class SplitMix64 {
public:
    uint64_t state;

    explicit SplitMix64(uint64_t seed) noexcept : state(seed) {}

    uint64_t next_u64() noexcept {
        state += 0x9e3779b97f4a7c15ULL;
        uint64_t z = state;
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }

    uint32_t next_u32() noexcept {
        return static_cast<uint32_t>(next_u64() >> 32);
    }

    uint64_t next_range(uint64_t bound) noexcept {
        if (bound <= 1ULL) return 0ULL;
        uint64_t threshold = (0ULL - bound) % bound;
        while (true) {
            uint64_t r = next_u64();
            if (r >= threshold) {
                return r % bound;
            }
        }
    }

    int64_t next_int(int64_t low, int64_t high) noexcept {
        if (high <= low) return low;
        uint64_t span = static_cast<uint64_t>(high - low) + 1ULL;
        return low + static_cast<int64_t>(next_range(span));
    }

    std::vector<uint8_t> next_bytes(size_t count) {
        std::vector<uint8_t> out;
        out.reserve(count);
        while (out.size() < count) {
            uint64_t v = next_u64();
            for (int shift = 0; shift < 64 && out.size() < count; shift += 8) {
                out.push_back(static_cast<uint8_t>((v >> shift) & 0xFFULL));
            }
        }
        return out;
    }

    std::string pick_chars(std::string_view alphabet, size_t count) {
        std::string out;
        out.reserve(count);
        uint64_t n = static_cast<uint64_t>(alphabet.size());
        for (size_t i = 0; i < count; ++i) {
            out.push_back(alphabet[static_cast<size_t>(next_range(n))]);
        }
        return out;
    }
};

inline std::string normalize_seed(std::string_view seed) {
    size_t start = 0;
    size_t end = seed.size();
    while (start < end && detail::is_ascii_ws(static_cast<uint8_t>(seed[start]))) {
        ++start;
    }
    while (end > start && detail::is_ascii_ws(static_cast<uint8_t>(seed[end - 1]))) {
        --end;
    }
    std::string out;
    out.reserve(end - start);
    for (size_t i = start; i < end; ++i) {
        uint8_t b = static_cast<uint8_t>(seed[i]);
        if (b >= 0x41 && b <= 0x5A) {
            out.push_back(static_cast<char>(b + 32));
        } else {
            out.push_back(seed[i]);
        }
    }
    return out;
}

inline SplitMix64 derive_stream(
    std::string_view normalized_seed,
    std::string_view salt,
    std::string_view domain
) {
    std::string material;
    material.reserve(salt.size() + 1 + normalized_seed.size() + 1 + domain.size());
    material.append(salt);
    material.push_back('|');
    material.append(normalized_seed);
    material.push_back('|');
    material.append(domain);
    return SplitMix64(fnv1a_64(material));
}

// ==============================================================================
// 2. CURATED COHERENT HARDWARE CATALOGS (MUST MATCH core/hwid_profile.py 1:1)
// ==============================================================================

namespace catalog {

struct PlatformSpec {
    const char* cpu_vendor;
    const char* cpu_name;
    const char* cpu_id; // WMI Win32_Processor.ProcessorId (CPUID EAX=1 EDX+EAX)
    int cpu_cores;
    int cpu_threads;
    int cpu_frequency_mhz;
    const char* platform_socket;
    const char* board_manufacturer;
    const char* board_product;
    const char* system_manufacturer;
    const char* system_product_name;
    const char* bios_vendor;
    const char* bios_version;
    int bios_year;
    int bios_month;
    int bios_day;
    int serial_style;
};

inline constexpr std::array<PlatformSpec, 12> PLATFORMS = {{
    {
        "GenuineIntel", "12th Gen Intel(R) Core(TM) i5-12400F", "BFEBFBFF00090675", 6, 12, 2500, "LGA1700",
        "ASUSTeK COMPUTER INC.", "PRIME B660M-A D4", "ASUS", "PRIME B660M-A D4",
        "American Megatrends Inc.", "2403", 2023, 3, 28, 0
    },
    {
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i5-13400F", "BFEBFBFF000B0671", 10, 16, 2500, "LGA1700",
        "Micro-Star International Co., Ltd.", "PRO B760M-A WIFI DDR4 (MS-7D99)",
        "Micro-Star International Co., Ltd.", "MS-7D99",
        "American Megatrends International, LLC.", "1.70", 2023, 9, 12, 1
    },
    {
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i5-13600KF", "BFEBFBFF000B0671", 14, 20, 3500, "LGA1700",
        "ASUSTeK COMPUTER INC.", "TUF GAMING B760M-PLUS WIFI", "ASUS", "TUF GAMING B760M-PLUS WIFI",
        "American Megatrends Inc.", "1604", 2023, 12, 15, 0
    },
    {
        "GenuineIntel", "13th Gen Intel(R) Core(TM) i7-13700K", "BFEBFBFF000B0671", 16, 24, 3400, "LGA1700",
        "Gigabyte Technology Co., Ltd.", "Z790 AORUS ELITE AX",
        "Gigabyte Technology Co., Ltd.", "Z790 AORUS ELITE AX",
        "American Megatrends International, LLC.", "F9", 2023, 11, 21, 2
    },
    {
        "GenuineIntel", "14th Gen Intel(R) Core(TM) i5-14400F", "BFEBFBFF000B0671", 10, 16, 2500, "LGA1700",
        "Gigabyte Technology Co., Ltd.", "B760M AORUS ELITE AX",
        "Gigabyte Technology Co., Ltd.", "B760M AORUS ELITE AX",
        "American Megatrends International, LLC.", "F16", 2024, 2, 6, 2
    },
    {
        "GenuineIntel", "14th Gen Intel(R) Core(TM) i7-14700K", "BFEBFBFF000B0671", 20, 28, 3400, "LGA1700",
        "Micro-Star International Co., Ltd.", "MPG Z790 EDGE WIFI (MS-7D91)",
        "Micro-Star International Co., Ltd.", "MS-7D91",
        "American Megatrends International, LLC.", "H.B0", 2024, 4, 18, 1
    },
    {
        "AuthenticAMD", "AMD Ryzen 5 5600 6-Core Processor", "178BFBFF00A20F12", 6, 12, 3500, "AM4",
        "Micro-Star International Co., Ltd.", "B550M PRO-VDH WIFI (MS-7C95)",
        "Micro-Star International Co., Ltd.", "MS-7C95",
        "American Megatrends International, LLC.", "2.J0", 2023, 10, 11, 1
    },
    {
        "AuthenticAMD", "AMD Ryzen 5 5600X 6-Core Processor", "178BFBFF00A20F12", 6, 12, 3700, "AM4",
        "ASUSTeK COMPUTER INC.", "TUF GAMING B550M-PLUS", "ASUS", "TUF GAMING B550M-PLUS",
        "American Megatrends Inc.", "3404", 2023, 10, 7, 0
    },
    {
        "AuthenticAMD", "AMD Ryzen 7 5700X 8-Core Processor", "178BFBFF00A20F12", 8, 16, 3400, "AM4",
        "Gigabyte Technology Co., Ltd.", "B550 AORUS ELITE V2",
        "Gigabyte Technology Co., Ltd.", "B550 AORUS ELITE V2",
        "American Megatrends International, LLC.", "FE", 2024, 3, 22, 2
    },
    {
        "AuthenticAMD", "AMD Ryzen 7 5800X3D 8-Core Processor", "178BFBFF00A20F12", 8, 16, 3400, "AM4",
        "ASRock", "B550M Steel Legend", "ASRock", "B550M Steel Legend",
        "American Megatrends International, LLC.", "P3.40", 2024, 1, 18, 3
    },
    {
        "AuthenticAMD", "AMD Ryzen 5 7600 6-Core Processor", "178BFBFF00A60F12", 6, 12, 3800, "AM5",
        "ASRock", "B650M Pro RS", "ASRock", "B650M Pro RS",
        "American Megatrends International, LLC.", "2.10", 2024, 3, 20, 3
    },
    {
        "AuthenticAMD", "AMD Ryzen 7 7800X3D 8-Core Processor", "178BFBFF00A60F12", 8, 16, 4200, "AM5",
        "Micro-Star International Co., Ltd.", "MAG B650 TOMAHAWK WIFI (MS-7D75)",
        "Micro-Star International Co., Ltd.", "MS-7D75",
        "American Megatrends International, LLC.", "1.G0", 2024, 5, 14, 1
    },
}};

inline constexpr std::array<int, 7> RAM_SIZES_MB = {
    16384, 16384, 16384, 32768, 32768, 8192, 65536
};

struct GpuSpec {
    const char* name;
    const char* vendor;
    uint16_t vendor_id;
    uint16_t device_id;
    int vram_mb;
    uint16_t subsys_vendor_id;
    uint16_t subsys_device_id;
    uint8_t revision;
};

inline constexpr std::array<GpuSpec, 12> GPUS = {{
    {"NVIDIA GeForce GTX 1660 SUPER", "NVIDIA", 0x10DE, 0x21C4, 6144,  0x1043, 0x8740, 0xA1},
    {"NVIDIA GeForce RTX 2060",       "NVIDIA", 0x10DE, 0x1F08, 6144,  0x1462, 0x3752, 0xA1},
    {"NVIDIA GeForce RTX 3060",       "NVIDIA", 0x10DE, 0x2504, 12288, 0x1043, 0x8816, 0xA1},
    {"NVIDIA GeForce RTX 3060 Ti",    "NVIDIA", 0x10DE, 0x2489, 8192,  0x1458, 0x4074, 0xA1},
    {"NVIDIA GeForce RTX 3070",       "NVIDIA", 0x10DE, 0x2484, 8192,  0x1462, 0x3901, 0xA1},
    {"NVIDIA GeForce RTX 4060",       "NVIDIA", 0x10DE, 0x2882, 8192,  0x1043, 0x88E5, 0xA1},
    {"NVIDIA GeForce RTX 4060 Ti",    "NVIDIA", 0x10DE, 0x2803, 8192,  0x1462, 0x5150, 0xA1},
    {"NVIDIA GeForce RTX 4070",       "NVIDIA", 0x10DE, 0x2786, 12288, 0x1458, 0x40F0, 0xA1},
    {"AMD Radeon RX 6600",            "AMD",    0x1002, 0x73FF, 8192,  0x1DA2, 0xE447, 0xC7},
    {"AMD Radeon RX 6700 XT",         "AMD",    0x1002, 0x73DF, 12288, 0x1DA2, 0xE445, 0xC1},
    {"AMD Radeon RX 7600",            "AMD",    0x1002, 0x7480, 8192,  0x1458, 0x2410, 0xCF},
    {"AMD Radeon RX 7700 XT",         "AMD",    0x1002, 0x747E, 12288, 0x1462, 0x5170, 0xC8},
}};

struct DiskSpec {
    const char* model;
    const char* firmware;
    int size_gb;
    int serial_style;
};

inline constexpr std::array<DiskSpec, 10> DISKS = {{
    {"Samsung SSD 970 EVO Plus 1TB", "2B2QEXM7", 1000, 0},
    {"Samsung SSD 980 PRO 1TB",      "5B2QGXA7", 1000, 1},
    {"Samsung SSD 980 500GB",        "2B4QFXO7", 500,  2},
    {"WD_BLACK SN770 1TB",           "731120WD", 1000, 3},
    {"WD Blue SN580 1TB",            "281050WD", 1000, 4},
    {"KINGSTON SNV2S1000G",          "ELFK0S.6", 1000, 5},
    {"KINGSTON SNV2S500G",           "ELFK0S.6", 500,  5},
    {"CT1000P3PSSD8",                "P9CR40A",  1000, 6},
    {"SK hynix Platinum P41 1TB",    "51060A20", 1000, 7},
    {"KIOXIA-EXCERIA G2 SSD",        "ECFA17.3", 500,  8},
}};

inline constexpr std::array<const char*, 5> VOLUME_LABELS = {
    "", "Windows", "OS", "System", ""
};

struct NicSpec {
    uint8_t oui0;
    uint8_t oui1;
    uint8_t oui2;
    const char* vendor;
    const char* description;
};

inline constexpr std::array<NicSpec, 14> NICS = {{
    {0x00, 0x1B, 0x21, "Intel",    "Intel(R) Ethernet Connection (17) I219-V"},
    {0x3C, 0x97, 0x0E, "Intel",    "Intel(R) Ethernet Controller (3) I225-V"},
    {0x40, 0xB0, 0x34, "Intel",    "Intel(R) Wi-Fi 6E AX211 160MHz"},
    {0x8C, 0x8D, 0x28, "Intel",    "Intel(R) Ethernet Controller (3) I225-V"},
    {0xA4, 0xBB, 0x6D, "Intel",    "Intel(R) Wi-Fi 6 AX201 160MHz"},
    {0x00, 0xE0, 0x4C, "Realtek",  "Realtek PCIe GbE Family Controller"},
    {0x04, 0xD4, 0xC4, "ASUSTeK",  "Realtek PCIe 2.5GbE Family Controller"},
    {0xD4, 0x5D, 0x64, "ASUSTeK",  "Intel(R) Ethernet Controller (3) I225-V"},
    {0x1C, 0x1B, 0x0D, "Gigabyte", "Realtek PCIe 2.5GbE Family Controller"},
    {0x74, 0xD4, 0x35, "Gigabyte", "Realtek PCIe GbE Family Controller"},
    {0x2C, 0xF0, 0x5D, "MSI",      "Realtek Gaming 2.5GbE Family Controller"},
    {0x4C, 0xCC, 0x6A, "MSI",      "Realtek PCIe GbE Family Controller"},
    {0x70, 0x85, 0xC2, "ASRock",   "Realtek PCIe 2.5GbE Family Controller"},
    {0xA8, 0xA1, 0x59, "ASRock",   "Intel(R) Ethernet Connection (17) I219-V"},
}};

struct OsSpec {
    const char* product_name;
    const char* display_version;
    const char* current_build;
    int ubr;
    const char* unity_os_string;
    const char* product_id_prefix;
    int64_t min_install_ts;
};

inline constexpr std::array<OsSpec, 6> OS_BUILDS = {{
    {"Windows 10 Pro",  "22H2", "19045", 4651, "Windows 10  (10.0.19045) 64bit", "00330-80000-00000-AA", 1666051200LL},
    {"Windows 10 Home", "22H2", "19045", 5011, "Windows 10  (10.0.19045) 64bit", "00326-10000-00000-AA", 1666051200LL},
    {"Windows 11 Pro",  "22H2", "22621", 3880, "Windows 11  (10.0.22621) 64bit", "00330-80000-00000-AA", 1663632000LL},
    {"Windows 11 Home", "23H2", "22631", 4169, "Windows 11  (10.0.22631) 64bit", "00326-10000-00000-AA", 1698710400LL},
    {"Windows 11 Pro",  "23H2", "22631", 4317, "Windows 11  (10.0.22631) 64bit", "00330-80000-00000-AA", 1698710400LL},
    {"Windows 11 Pro",  "24H2", "26100", 2033, "Windows 11  (10.0.26100) 64bit", "00330-80000-00000-AA", 1727740800LL},
}};

inline constexpr std::array<const char*, 16> USER_NAMES = {
    "Admin", "User", "PC", "Owner",
    "Minh", "Tuan", "Huy", "Nam",
    "Linh", "Khoa", "Alex", "David",
    "Chris", "Daniel", "Kevin", "Ryan"
};

struct DisplaySpec {
    int width;
    int height;
    int refresh_hz;
    const char* edid_vendor;
    const char* monitor_model;
};

inline constexpr std::array<DisplaySpec, 8> DISPLAYS = {{
    {1920, 1080, 60,  "DEL", "DELL P2422H"},
    {1920, 1080, 75,  "SAM", "S24R350"},
    {1920, 1080, 144, "AOC", "24G2W1G4"},
    {1920, 1080, 165, "AUS", "VG249Q1A"},
    {2560, 1440, 144, "GSM", "LG ULTRAGEAR"},
    {2560, 1440, 165, "MSI", "MAG274QRF-QD"},
    {1920, 1080, 144, "BNQ", "ZOWIE XL LCD"},
    {1920, 1080, 120, "ACI", "ASUS VG259Q"},
}};

} // namespace catalog

// ==============================================================================
// 3. PROFILE STRUCT
// ==============================================================================

struct HwidProfile {
    int schema_version = SCHEMA_VERSION;
    uint64_t profile_seed_u64 = 0;
    std::string profile_id;
    std::string slot_tag;              // S_%08X (per-slot Mutex isolation suffix)

    // Windows & SMBIOS & Unity identifiers
    std::string machine_guid;
    std::string hw_profile_guid;
    std::string smbios_uuid;
    std::array<uint8_t, 16> smbios_uuid_bytes{};
    std::string sqm_machine_id;
    std::string volume_guid;
    std::string device_unique_identifier;

    // Platform: CPU + Motherboard + BIOS + RAM
    std::string cpu_vendor;
    std::string cpu_name;
    std::string cpu_id;                // 16 uppercase hex (Win32_Processor.ProcessorId)
    int cpu_cores = 0;
    int cpu_threads = 0;
    int cpu_frequency_mhz = 0;
    std::string platform_socket;
    std::string board_manufacturer;
    std::string board_product;
    std::string board_serial;
    std::string system_manufacturer;
    std::string system_product_name;
    std::string system_serial;
    std::string bios_vendor;
    std::string bios_version;
    std::string bios_release_date;
    int ram_mb = 0;

    // GPU / DXGI
    std::string gpu_name;
    std::string gpu_vendor;
    uint16_t gpu_vendor_id = 0;
    uint16_t gpu_device_id = 0;
    uint32_t gpu_subsys_id = 0;
    uint8_t gpu_revision = 0;
    int gpu_vram_mb = 0;
    uint32_t gpu_luid_low = 0;
    uint32_t gpu_luid_high = 0;

    // Disk & Volume
    std::string disk_model;
    std::string disk_serial;
    std::string disk_firmware;
    int disk_size_gb = 0;
    uint32_t volume_serial = 0;
    std::string volume_serial_hex8;    // %08X (volHex / WMI VolumeSerialNumber)
    std::string volume_serial_hex;     // XXXX-XXXX
    std::string volume_label;

    // Network / NIC
    std::array<uint8_t, 6> mac_bytes{};
    std::string mac_address;
    std::string mac_address_dash;
    std::string nic_vendor;
    std::string nic_description;
    std::string nic_adapter_guid;

    // Windows OS & Host Identity
    std::string os_product_name;
    std::string os_display_version;
    std::string os_current_build;
    int os_ubr = 0;
    std::string os_unity_string;
    std::string product_id;
    int64_t install_date = 0;
    std::string computer_name;
    std::string device_name;
    std::string device_model;
    std::string user_name;

    // Display / Monitor
    int screen_width = 0;
    int screen_height = 0;
    int screen_refresh_hz = 0;
    std::string monitor_edid_vendor;
    std::string monitor_model;
    std::string monitor_serial;

    // Multi-adapter MAC derivation: (mac[5] + adapter_idx) & 0xFF
    std::array<uint8_t, 6> mac_bytes_for_adapter(int adapter_idx) const noexcept {
        uint8_t idx = static_cast<uint8_t>(adapter_idx & 0xFF);
        return {{
            mac_bytes[0],
            mac_bytes[1],
            mac_bytes[2],
            mac_bytes[3],
            mac_bytes[4],
            static_cast<uint8_t>((mac_bytes[5] + idx) & 0xFFU)
        }};
    }

    std::string mac_address_for_adapter(int adapter_idx, char sep = ':') const {
        auto m = mac_bytes_for_adapter(adapter_idx);
        std::string out;
        out.reserve(17);
        for (size_t i = 0; i < 6; ++i) {
            if (i > 0) out.push_back(sep);
            out.push_back(detail::HEX_UPPER[(m[i] >> 4) & 0x0F]);
            out.push_back(detail::HEX_UPPER[m[i] & 0x0F]);
        }
        return out;
    }

    std::string to_canonical_vector() const {
        std::ostringstream o;
        o << "schema_version=" << schema_version << "\n"
          << "profile_seed_u64=0x" << detail::fmt_u64_hex_lower(profile_seed_u64, 16) << "\n"
          << "profile_id=" << profile_id << "\n"
          << "slot_tag=" << slot_tag << "\n"
          << "machine_guid=" << machine_guid << "\n"
          << "hw_profile_guid=" << hw_profile_guid << "\n"
          << "smbios_uuid=" << smbios_uuid << "\n"
          << "smbios_uuid_bytes=" << detail::bytes_to_hex_lower(smbios_uuid_bytes.data(), smbios_uuid_bytes.size()) << "\n"
          << "sqm_machine_id=" << sqm_machine_id << "\n"
          << "volume_guid=" << volume_guid << "\n"
          << "device_unique_identifier=" << device_unique_identifier << "\n"
          << "cpu_vendor=" << cpu_vendor << "\n"
          << "cpu_name=" << cpu_name << "\n"
          << "cpu_id=" << cpu_id << "\n"
          << "cpu_cores=" << cpu_cores << "\n"
          << "cpu_threads=" << cpu_threads << "\n"
          << "cpu_frequency_mhz=" << cpu_frequency_mhz << "\n"
          << "platform_socket=" << platform_socket << "\n"
          << "board_manufacturer=" << board_manufacturer << "\n"
          << "board_product=" << board_product << "\n"
          << "board_serial=" << board_serial << "\n"
          << "system_manufacturer=" << system_manufacturer << "\n"
          << "system_product_name=" << system_product_name << "\n"
          << "system_serial=" << system_serial << "\n"
          << "bios_vendor=" << bios_vendor << "\n"
          << "bios_version=" << bios_version << "\n"
          << "bios_release_date=" << bios_release_date << "\n"
          << "ram_mb=" << ram_mb << "\n"
          << "gpu_name=" << gpu_name << "\n"
          << "gpu_vendor=" << gpu_vendor << "\n"
          << "gpu_vendor_id=0x" << detail::fmt_u64_hex_upper(gpu_vendor_id, 4) << "\n"
          << "gpu_device_id=0x" << detail::fmt_u64_hex_upper(gpu_device_id, 4) << "\n"
          << "gpu_subsys_id=0x" << detail::fmt_u64_hex_upper(gpu_subsys_id, 8) << "\n"
          << "gpu_revision=0x" << detail::fmt_u64_hex_upper(gpu_revision, 2) << "\n"
          << "gpu_vram_mb=" << gpu_vram_mb << "\n"
          << "gpu_luid_low=0x" << detail::fmt_u64_hex_upper(gpu_luid_low, 8) << "\n"
          << "gpu_luid_high=0x" << detail::fmt_u64_hex_upper(gpu_luid_high, 8) << "\n"
          << "disk_model=" << disk_model << "\n"
          << "disk_serial=" << disk_serial << "\n"
          << "disk_firmware=" << disk_firmware << "\n"
          << "disk_size_gb=" << disk_size_gb << "\n"
          << "volume_serial=0x" << detail::fmt_u64_hex_upper(volume_serial, 8) << "\n"
          << "volume_serial_hex8=" << volume_serial_hex8 << "\n"
          << "volume_serial_hex=" << volume_serial_hex << "\n"
          << "volume_label=" << volume_label << "\n"
          << "mac_bytes=" << detail::bytes_to_hex_lower(mac_bytes.data(), mac_bytes.size()) << "\n"
          << "mac_address=" << mac_address << "\n"
          << "mac_address_dash=" << mac_address_dash << "\n"
          << "nic_vendor=" << nic_vendor << "\n"
          << "nic_description=" << nic_description << "\n"
          << "nic_adapter_guid=" << nic_adapter_guid << "\n"
          << "os_product_name=" << os_product_name << "\n"
          << "os_display_version=" << os_display_version << "\n"
          << "os_current_build=" << os_current_build << "\n"
          << "os_ubr=" << os_ubr << "\n"
          << "os_unity_string=" << os_unity_string << "\n"
          << "product_id=" << product_id << "\n"
          << "install_date=" << install_date << "\n"
          << "computer_name=" << computer_name << "\n"
          << "device_name=" << device_name << "\n"
          << "device_model=" << device_model << "\n"
          << "user_name=" << user_name << "\n"
          << "screen_width=" << screen_width << "\n"
          << "screen_height=" << screen_height << "\n"
          << "screen_refresh_hz=" << screen_refresh_hz << "\n"
          << "monitor_edid_vendor=" << monitor_edid_vendor << "\n"
          << "monitor_model=" << monitor_model << "\n"
          << "monitor_serial=" << monitor_serial;
        return o.str();
    }
};

// ==============================================================================
// 4. GENERATION HELPERS (IDENTICAL LOGIC TO core/hwid_profile.py)
// ==============================================================================

namespace detail {

inline std::array<uint8_t, 16> make_uuid_v4_bytes(SplitMix64& rng) {
    std::vector<uint8_t> raw = rng.next_bytes(16);
    std::array<uint8_t, 16> out{};
    for (size_t i = 0; i < 16; ++i) out[i] = raw[i];
    out[6] = static_cast<uint8_t>((out[6] & 0x0FU) | 0x40U); // RFC 4122 version 4
    out[8] = static_cast<uint8_t>((out[8] & 0x3FU) | 0x80U); // RFC 4122 variant 10xx
    return out;
}

inline std::string format_uuid(const std::array<uint8_t, 16>& raw16, bool uppercase = false) {
    const char* digits = uppercase ? HEX_UPPER : HEX_LOWER;
    std::string out;
    out.reserve(36);
    for (size_t i = 0; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) out.push_back('-');
        out.push_back(digits[(raw16[i] >> 4) & 0x0F]);
        out.push_back(digits[raw16[i] & 0x0F]);
    }
    return out;
}

inline std::array<uint8_t, 16> to_smbios_mixed_endian(const std::array<uint8_t, 16>& raw16) noexcept {
    return {{
        raw16[3], raw16[2], raw16[1], raw16[0],
        raw16[5], raw16[4],
        raw16[7], raw16[6],
        raw16[8], raw16[9], raw16[10], raw16[11],
        raw16[12], raw16[13], raw16[14], raw16[15]
    }};
}

inline std::string gen_board_serial(SplitMix64& rng, int style) {
    if (style == 0) {
        int64_t yy = 22 + static_cast<int64_t>(rng.next_range(3));
        int64_t mm = 1 + static_cast<int64_t>(rng.next_range(12));
        std::string p1 = rng.pick_chars(DIGITS, 10);
        std::string p2 = rng.pick_chars(UPPER_ALPHA, 2);
        return fmt_dec_padded(yy, 2) + fmt_dec_padded(mm, 2) + p1 + p2;
    }
    if (style == 1) {
        std::string p1 = rng.pick_chars(UPPER_ALNUM, 5);
        std::string p2 = rng.pick_chars(UPPER_ALNUM, 10);
        return "07" + p1 + "_" + p2;
    }
    if (style == 2) {
        int64_t yy = 22 + static_cast<int64_t>(rng.next_range(3));
        int64_t ww = 1 + static_cast<int64_t>(rng.next_range(52));
        std::string p1 = rng.pick_chars(DIGITS, 8);
        return "SN" + fmt_dec_padded(yy, 2) + fmt_dec_padded(ww, 2) + p1;
    }
    std::string p1 = rng.pick_chars(UPPER_ALPHA, 1);
    std::string p2 = rng.pick_chars(DIGITS, 10);
    return "M80-" + p1 + p2;
}

inline std::string gen_disk_serial(SplitMix64& rng, int style) {
    if (style == 0) {
        std::string p1 = rng.pick_chars(DIGITS, 6);
        std::string p2 = rng.pick_chars(UPPER_ALPHA, 1);
        return "S4EWNF0R" + p1 + p2;
    }
    if (style == 1) {
        std::string p1 = rng.pick_chars(DIGITS, 6);
        std::string p2 = rng.pick_chars(UPPER_ALPHA, 1);
        return "S5GXNX0T" + p1 + p2;
    }
    if (style == 2) {
        std::string p1 = rng.pick_chars(DIGITS, 6);
        std::string p2 = rng.pick_chars(UPPER_ALPHA, 1);
        return "S64DNX0R" + p1 + p2;
    }
    if (style == 3) {
        std::string p1 = rng.pick_chars(DIGITS, 2);
        std::string p2 = rng.pick_chars(HEX_UPPER, 2);
        std::string p3 = rng.pick_chars(DIGITS, 4);
        return "23" + p1 + p2 + "80" + p3;
    }
    if (style == 4) {
        std::string p1 = rng.pick_chars(DIGITS, 2);
        std::string p2 = rng.pick_chars(HEX_UPPER, 2);
        std::string p3 = rng.pick_chars(DIGITS, 4);
        return "24" + p1 + p2 + "80" + p3;
    }
    if (style == 5) {
        return "50026B768" + rng.pick_chars(HEX_UPPER, 7);
    }
    if (style == 6) {
        std::string p1 = rng.pick_chars(DIGITS, 2);
        std::string p2 = rng.pick_chars(HEX_UPPER, 6);
        return "23" + p1 + "E6" + p2;
    }
    if (style == 7) {
        std::string p1 = rng.pick_chars(DIGITS, 2);
        std::string p2 = rng.pick_chars(DIGITS, 4);
        std::string p3 = rng.pick_chars(HEX_UPPER, 6);
        return "AD" + p1 + "N" + p2 + "1" + p3;
    }
    std::string p1 = rng.pick_chars(DIGITS, 2);
    std::string p2 = rng.pick_chars(HEX_UPPER, 6);
    return "Y2" + p1 + "P" + p2 + "5";
}

inline std::string format_mac(const std::array<uint8_t, 6>& mac, char sep) {
    std::string out;
    out.reserve(17);
    for (size_t i = 0; i < 6; ++i) {
        if (i > 0) out.push_back(sep);
        out.push_back(HEX_UPPER[(mac[i] >> 4) & 0x0F]);
        out.push_back(HEX_UPPER[mac[i] & 0x0F]);
    }
    return out;
}

} // namespace detail

inline HwidProfile generate_profile(
    std::string_view seed,
    std::string_view salt = DEFAULT_SALT
) {
    std::string norm = normalize_seed(seed);
    HwidProfile p;
    p.schema_version = SCHEMA_VERSION;

    // 1. Root stream
    {
        std::string root_mat;
        root_mat.reserve(salt.size() + 1 + norm.size() + 5);
        root_mat.append(salt);
        root_mat.push_back('|');
        root_mat.append(norm);
        root_mat.append("|root");
        p.profile_seed_u64 = fnv1a_64(root_mat);
        SplitMix64 rng_root(p.profile_seed_u64);
        p.profile_id = detail::fmt_u64_hex_upper(rng_root.next_u64(), 16);
        uint32_t slot_u32 = 0;
        while (slot_u32 == 0) {
            slot_u32 = rng_root.next_u32();
        }
        p.slot_tag = "S_" + detail::fmt_u64_hex_upper(slot_u32, 8);
    }

    // 2. Identifiers stream
    {
        SplitMix64 rng_id = derive_stream(norm, salt, "identifiers");
        auto u_machine = detail::make_uuid_v4_bytes(rng_id);
        auto u_hwprof  = detail::make_uuid_v4_bytes(rng_id);
        auto u_smbios  = detail::make_uuid_v4_bytes(rng_id);
        auto u_sqm     = detail::make_uuid_v4_bytes(rng_id);
        auto u_vol     = detail::make_uuid_v4_bytes(rng_id);

        p.machine_guid      = detail::format_uuid(u_machine, false);
        p.hw_profile_guid   = "{" + detail::format_uuid(u_hwprof, false) + "}";
        p.smbios_uuid       = detail::format_uuid(u_smbios, true);
        p.smbios_uuid_bytes = detail::to_smbios_mixed_endian(u_smbios);
        p.sqm_machine_id    = "{" + detail::format_uuid(u_sqm, true) + "}";
        p.volume_guid       = "\\\\?\\Volume{" + detail::format_uuid(u_vol, false) + "}\\";

        std::vector<uint8_t> unity_raw = rng_id.next_bytes(20);
        p.device_unique_identifier = detail::bytes_to_hex_lower(unity_raw.data(), unity_raw.size());
    }

    // 3. Platform stream
    int64_t bios_release_ts = 0;
    {
        SplitMix64 rng_plat = derive_stream(norm, salt, "platform");
        const auto& plat = catalog::PLATFORMS[static_cast<size_t>(rng_plat.next_range(catalog::PLATFORMS.size()))];
        p.ram_mb = catalog::RAM_SIZES_MB[static_cast<size_t>(rng_plat.next_range(catalog::RAM_SIZES_MB.size()))];
        p.cpu_vendor          = plat.cpu_vendor;
        p.cpu_name            = plat.cpu_name;
        p.cpu_id              = plat.cpu_id;
        p.cpu_cores           = plat.cpu_cores;
        p.cpu_threads         = plat.cpu_threads;
        p.cpu_frequency_mhz   = plat.cpu_frequency_mhz;
        p.platform_socket     = plat.platform_socket;
        p.board_manufacturer  = plat.board_manufacturer;
        p.board_product       = plat.board_product;
        p.board_serial        = detail::gen_board_serial(rng_plat, plat.serial_style);
        p.system_manufacturer = plat.system_manufacturer;
        p.system_product_name = plat.system_product_name;
        p.system_serial       = "SYS" + rng_plat.pick_chars(detail::UPPER_ALNUM, 11);
        p.bios_vendor         = plat.bios_vendor;
        p.bios_version        = plat.bios_version;
        p.bios_release_date   = detail::fmt_dec_padded(plat.bios_month, 2) + "/"
                              + detail::fmt_dec_padded(plat.bios_day, 2) + "/"
                              + detail::fmt_dec_padded(plat.bios_year, 4);
        bios_release_ts = detail::civil_to_unix_utc(plat.bios_year, plat.bios_month, plat.bios_day);
    }

    // 4. GPU stream
    {
        SplitMix64 rng_gpu = derive_stream(norm, salt, "gpu");
        const auto& gpu = catalog::GPUS[static_cast<size_t>(rng_gpu.next_range(catalog::GPUS.size()))];
        p.gpu_name      = gpu.name;
        p.gpu_vendor    = gpu.vendor;
        p.gpu_vendor_id = gpu.vendor_id;
        p.gpu_device_id = gpu.device_id;
        p.gpu_subsys_id = (static_cast<uint32_t>(gpu.subsys_device_id) << 16)
                        | static_cast<uint32_t>(gpu.subsys_vendor_id);
        p.gpu_revision  = gpu.revision;
        p.gpu_vram_mb   = gpu.vram_mb;
        p.gpu_luid_low  = static_cast<uint32_t>(rng_gpu.next_int(0x0000D000LL, 0x0001FFFFLL));
        p.gpu_luid_high = 0U;
    }

    // 5. Disk & Volume stream
    {
        SplitMix64 rng_disk = derive_stream(norm, salt, "disk");
        const auto& disk = catalog::DISKS[static_cast<size_t>(rng_disk.next_range(catalog::DISKS.size()))];
        p.disk_model    = disk.model;
        p.disk_serial   = detail::gen_disk_serial(rng_disk, disk.serial_style);
        p.disk_firmware = disk.firmware;
        p.disk_size_gb  = disk.size_gb;

        uint32_t vol_ser = 0;
        while (true) {
            vol_ser = rng_disk.next_u32();
            if (!detail::is_degenerate_volume_serial(vol_ser)) break;
        }
        p.volume_serial = vol_ser;
        p.volume_serial_hex8 = detail::fmt_u64_hex_upper(vol_ser, 8);
        p.volume_serial_hex = detail::fmt_u64_hex_upper((vol_ser >> 16) & 0xFFFFU, 4)
                            + "-" + detail::fmt_u64_hex_upper(vol_ser & 0xFFFFU, 4);
        p.volume_label = catalog::VOLUME_LABELS[static_cast<size_t>(rng_disk.next_range(catalog::VOLUME_LABELS.size()))];
    }

    // 6. Network stream
    {
        SplitMix64 rng_net = derive_stream(norm, salt, "network");
        const auto& nic = catalog::NICS[static_cast<size_t>(rng_net.next_range(catalog::NICS.size()))];
        std::vector<uint8_t> hb;
        while (true) {
            hb = rng_net.next_bytes(3);
            bool zero_prefix = (hb[0] == 0x00 && hb[1] == 0x00);
            bool ff_prefix   = (hb[0] == 0xFF && hb[1] == 0xFF);
            if (!zero_prefix && !ff_prefix) break;
        }
        p.mac_bytes = {{
            static_cast<uint8_t>(nic.oui0 & 0xFCU),
            nic.oui1,
            nic.oui2,
            hb[0], hb[1], hb[2]
        }};
        p.mac_address      = detail::format_mac(p.mac_bytes, ':');
        p.mac_address_dash = detail::format_mac(p.mac_bytes, '-');
        p.nic_vendor       = nic.vendor;
        p.nic_description  = nic.description;
        auto u_nic         = detail::make_uuid_v4_bytes(rng_net);
        p.nic_adapter_guid = "{" + detail::format_uuid(u_nic, true) + "}";
    }

    // 7. OS & Host stream
    {
        SplitMix64 rng_os = derive_stream(norm, salt, "os");
        const auto& os_spec = catalog::OS_BUILDS[static_cast<size_t>(rng_os.next_range(catalog::OS_BUILDS.size()))];
        int64_t pid_suffix = static_cast<int64_t>(rng_os.next_range(1000));
        p.os_product_name    = os_spec.product_name;
        p.os_display_version = os_spec.display_version;
        p.os_current_build   = os_spec.current_build;
        p.os_ubr             = os_spec.ubr;
        p.os_unity_string    = os_spec.unity_os_string;
        p.product_id         = std::string(os_spec.product_id_prefix) + detail::fmt_dec_padded(pid_suffix, 3);
        int64_t min_ts       = std::max(os_spec.min_install_ts, bios_release_ts + 86400LL);
        p.install_date       = rng_os.next_int(min_ts, MAX_INSTALL_TS);
        p.computer_name      = "DESKTOP-" + rng_os.pick_chars(detail::UPPER_ALNUM, 7);
        p.device_name        = p.computer_name;
        p.device_model       = p.system_product_name + " (" + p.system_manufacturer + ")";
        p.user_name          = catalog::USER_NAMES[static_cast<size_t>(rng_os.next_range(catalog::USER_NAMES.size()))];
    }

    // 8. Display / Monitor stream
    {
        SplitMix64 rng_disp = derive_stream(norm, salt, "display");
        const auto& disp = catalog::DISPLAYS[static_cast<size_t>(rng_disp.next_range(catalog::DISPLAYS.size()))];
        p.screen_width        = disp.width;
        p.screen_height       = disp.height;
        p.screen_refresh_hz   = disp.refresh_hz;
        p.monitor_edid_vendor = disp.edid_vendor;
        p.monitor_model       = disp.monitor_model;
        p.monitor_serial      = std::string(disp.edid_vendor) + rng_disp.pick_chars(detail::UPPER_ALNUM, 9);
    }

    return p;
}

// ==============================================================================
// 5. ANTI-LEAK SELF-AUDIT VALIDATOR
// ==============================================================================

inline std::vector<std::string> validate_profile(
    const HwidProfile& p,
    std::string_view seed = ""
) {
    std::vector<std::string> errors;

    static constexpr std::array<const char*, 15> FORBIDDEN = {
        "vmware", "virtualbox", "vbox", "qemu", "hyper-v", "bochs",
        "parallels", "innotek", "sandbox", "to be filled", "default string",
        "o.e.m.", "spoof", "megamu", "bot-"
    };

    const std::array<std::string_view, 21> str_fields = {
        p.cpu_vendor, p.cpu_name, p.board_manufacturer,
        p.board_product, p.board_serial, p.system_manufacturer,
        p.system_product_name, p.system_serial, p.bios_vendor,
        p.bios_version, p.gpu_name, p.gpu_vendor,
        p.disk_model, p.disk_serial, p.nic_vendor,
        p.nic_description, p.computer_name, p.device_name,
        p.device_model, p.user_name, p.monitor_model
    };

    for (auto val : str_fields) {
        std::string low = detail::ascii_lower(val);
        for (const char* bad : FORBIDDEN) {
            if (low.find(bad) != std::string::npos) {
                errors.push_back(std::string("forbidden_substring:") + bad);
            }
        }
    }

    if (!seed.empty()) {
        std::string norm = normalize_seed(seed);
        if (norm.size() >= 4) {
            if (detail::ascii_lower(p.computer_name).find(norm) != std::string::npos) {
                errors.push_back("seed_leaked_in_computer_name");
            }
            if (detail::ascii_lower(p.device_name).find(norm) != std::string::npos) {
                errors.push_back("seed_leaked_in_device_name");
            }
        }
    }

    // UUID format & SMBIOS mixed-endian consistency
    if (!detail::match_uuid_v4(p.machine_guid, false)) errors.push_back("invalid_machine_guid");
    if (p.hw_profile_guid.size() != 38 || p.hw_profile_guid.front() != '{' || p.hw_profile_guid.back() != '}'
        || !detail::match_uuid_v4(std::string_view(p.hw_profile_guid).substr(1, 36), false)) {
        errors.push_back("invalid_hw_profile_guid");
    }
    if (!detail::match_uuid_v4(p.smbios_uuid, true)) errors.push_back("invalid_smbios_uuid");
    if (p.sqm_machine_id.size() != 38 || p.sqm_machine_id.front() != '{' || p.sqm_machine_id.back() != '}'
        || !detail::match_uuid_v4(std::string_view(p.sqm_machine_id).substr(1, 36), true)) {
        errors.push_back("invalid_sqm_machine_id");
    }
    if (p.volume_guid.size() != 49 || p.volume_guid.rfind("\\\\?\\Volume{", 0) != 0
        || p.volume_guid.substr(47) != "}\\"
        || !detail::match_uuid_v4(std::string_view(p.volume_guid).substr(11, 36), false)) {
        errors.push_back("invalid_volume_guid");
    }
    if (p.nic_adapter_guid.size() != 38 || p.nic_adapter_guid.front() != '{' || p.nic_adapter_guid.back() != '}'
        || !detail::match_uuid_v4(std::string_view(p.nic_adapter_guid).substr(1, 36), true)) {
        errors.push_back("invalid_nic_adapter_guid");
    }

    // Reconstruct big-endian UUID from SMBIOS mixed-endian wire bytes
    std::array<uint8_t, 16> be = {{
        p.smbios_uuid_bytes[3], p.smbios_uuid_bytes[2], p.smbios_uuid_bytes[1], p.smbios_uuid_bytes[0],
        p.smbios_uuid_bytes[5], p.smbios_uuid_bytes[4],
        p.smbios_uuid_bytes[7], p.smbios_uuid_bytes[6],
        p.smbios_uuid_bytes[8], p.smbios_uuid_bytes[9], p.smbios_uuid_bytes[10], p.smbios_uuid_bytes[11],
        p.smbios_uuid_bytes[12], p.smbios_uuid_bytes[13], p.smbios_uuid_bytes[14], p.smbios_uuid_bytes[15]
    }};
    if (detail::format_uuid(be, true) != p.smbios_uuid) {
        errors.push_back("smbios_uuid_mixed_endian_mismatch");
    }

    // All 6 UUIDs must be strictly distinct
    {
        std::array<std::string, 6> uuids = {
            detail::ascii_lower(p.machine_guid),
            p.hw_profile_guid.size() == 38 ? detail::ascii_lower(std::string_view(p.hw_profile_guid).substr(1, 36)) : "",
            detail::ascii_lower(p.smbios_uuid),
            p.sqm_machine_id.size() == 38 ? detail::ascii_lower(std::string_view(p.sqm_machine_id).substr(1, 36)) : "",
            p.volume_guid.size() == 49 ? detail::ascii_lower(std::string_view(p.volume_guid).substr(11, 36)) : "",
            p.nic_adapter_guid.size() == 38 ? detail::ascii_lower(std::string_view(p.nic_adapter_guid).substr(1, 36)) : ""
        };
        bool dup = false;
        for (size_t i = 0; i < uuids.size() && !dup; ++i) {
            for (size_t j = i + 1; j < uuids.size(); ++j) {
                if (uuids[i] == uuids[j]) {
                    dup = true;
                    break;
                }
            }
        }
        if (dup) errors.push_back("duplicate_uuids_in_profile");
    }

    // Unity deviceUniqueIdentifier: 40 lowercase hex chars
    if (p.device_unique_identifier.size() != 40) {
        errors.push_back("invalid_device_unique_identifier");
    } else {
        for (char c : p.device_unique_identifier) {
            if (!detail::is_hex_lower(c)) {
                errors.push_back("invalid_device_unique_identifier");
                break;
            }
        }
    }

    // MAC anti-leak checks (unicast, globally unique, non-VM OUI, non-degenerate)
    static constexpr std::array<std::array<uint8_t, 3>, 9> VM_OUIS = {{
        {{0x00, 0x05, 0x69}}, {{0x00, 0x0C, 0x29}}, {{0x00, 0x1C, 0x14}},
        {{0x00, 0x50, 0x56}}, {{0x08, 0x00, 0x27}}, {{0x52, 0x54, 0x00}},
        {{0x00, 0x15, 0x5D}}, {{0x00, 0x16, 0x3E}}, {{0x00, 0x1C, 0x42}}
    }};
    if ((p.mac_bytes[0] & 0x01U) != 0) errors.push_back("mac_multicast_bit_set");
    if ((p.mac_bytes[0] & 0x02U) != 0) errors.push_back("mac_laa_bit_set");
    for (const auto& vm : VM_OUIS) {
        if (p.mac_bytes[0] == vm[0] && p.mac_bytes[1] == vm[1] && p.mac_bytes[2] == vm[2]) {
            errors.push_back("mac_vm_oui_detected");
            break;
        }
    }
    if ((p.mac_bytes[3] == 0 && p.mac_bytes[4] == 0 && p.mac_bytes[5] == 0)
        || (p.mac_bytes[3] == 0xFF && p.mac_bytes[4] == 0xFF && p.mac_bytes[5] == 0xFF)) {
        errors.push_back("mac_degenerate_host_bytes");
    }
    if (p.mac_address != detail::format_mac(p.mac_bytes, ':')
        || p.mac_address_dash != detail::format_mac(p.mac_bytes, '-')) {
        errors.push_back("mac_string_mismatch");
    }

    // Hardware coherence: slot_tag, CPU <-> Socket <-> ProcessorId, GPU <-> Vendor ID, RAM
    if (p.slot_tag.size() != 10 || p.slot_tag.rfind("S_", 0) != 0 || p.slot_tag == "S_00000000") {
        errors.push_back("invalid_slot_tag");
    } else {
        for (size_t i = 2; i < 10; ++i) {
            if (!detail::is_hex_upper(p.slot_tag[i])) {
                errors.push_back("invalid_slot_tag");
                break;
            }
        }
    }
    if (p.cpu_id.size() != 16) {
        errors.push_back("invalid_cpu_id");
    } else {
        for (char c : p.cpu_id) {
            if (!detail::is_hex_upper(c)) {
                errors.push_back("invalid_cpu_id");
                break;
            }
        }
    }
    if (p.cpu_vendor == "GenuineIntel") {
        if (p.platform_socket.rfind("LGA", 0) != 0) errors.push_back("intel_cpu_non_lga_socket");
        if (p.cpu_id.rfind("BFEBFBFF000", 0) != 0) errors.push_back("intel_cpu_id_mismatch");
    }
    if (p.cpu_vendor == "AuthenticAMD") {
        if (p.platform_socket.rfind("AM", 0) != 0) errors.push_back("amd_cpu_non_am_socket");
        if (p.cpu_id.rfind("178BFBFF00A", 0) != 0) errors.push_back("amd_cpu_id_mismatch");
    }
    if (p.cpu_cores <= 0 || p.cpu_threads < p.cpu_cores) {
        errors.push_back("invalid_cpu_topology");
    }
    if (p.gpu_vendor == "NVIDIA" && p.gpu_vendor_id != 0x10DE) errors.push_back("gpu_vendor_id_mismatch");
    if (p.gpu_vendor == "AMD" && p.gpu_vendor_id != 0x1002) errors.push_back("gpu_vendor_id_mismatch");
    if (p.gpu_luid_low == 0 && p.gpu_luid_high == 0) errors.push_back("gpu_luid_zero");
    if (p.ram_mb < 8192 || (p.ram_mb % 4096) != 0) errors.push_back("unrealistic_ram_mb");
    if (detail::is_degenerate_volume_serial(p.volume_serial)) errors.push_back("degenerate_volume_serial");
    if (p.volume_serial_hex8 != detail::fmt_u64_hex_upper(p.volume_serial, 8)) {
        errors.push_back("volume_serial_hex8_mismatch");
    }
    {
        std::string exp_vol = detail::fmt_u64_hex_upper((p.volume_serial >> 16) & 0xFFFFU, 4)
                            + "-" + detail::fmt_u64_hex_upper(p.volume_serial & 0xFFFFU, 4);
        if (p.volume_serial_hex != exp_vol) errors.push_back("volume_serial_hex_mismatch");
    }
    if (p.device_name != p.computer_name) errors.push_back("device_name_computer_name_mismatch");
    if (p.device_model != (p.system_product_name + " (" + p.system_manufacturer + ")")) {
        errors.push_back("device_model_mismatch");
    }
    {
        std::string low_user = detail::ascii_lower(p.user_name);
        if (low_user.size() == 11 && low_user.rfind("player_", 0) == 0) {
            bool all_hex = true;
            for (size_t i = 7; i < 11; ++i) {
                if (!detail::is_hex_lower(low_user[i])) {
                    all_hex = false;
                    break;
                }
            }
            if (all_hex) errors.push_back("synthetic_player_username_leak");
        }
    }
    if (p.os_product_name.find("Home") != std::string::npos && p.product_id.rfind("00326-", 0) != 0) {
        errors.push_back("os_edition_product_id_mismatch");
    }
    if (p.os_product_name.find("Pro") != std::string::npos && p.product_id.rfind("00330-", 0) != 0) {
        errors.push_back("os_edition_product_id_mismatch");
    }
    if (p.bios_release_date.size() != 10 || p.bios_release_date[2] != '/' || p.bios_release_date[5] != '/') {
        errors.push_back("invalid_bios_release_date");
    } else {
        int bm = std::stoi(p.bios_release_date.substr(0, 2));
        int bd = std::stoi(p.bios_release_date.substr(3, 2));
        int by = std::stoi(p.bios_release_date.substr(6, 4));
        int64_t bios_ts = detail::civil_to_unix_utc(by, bm, bd);
        if (p.install_date < bios_ts + 86400LL || p.install_date > MAX_INSTALL_TS) {
            errors.push_back("install_date_out_of_coherent_range");
        }
    }

    return errors;
}

// ==============================================================================
// 6. BINARY SHARED MEMORY ABI (Local\MEG_HWID_CFG_<PID>)
//    Exact 1:1 packed layout shared between Python ctypes and C++ DLL.
// ==============================================================================

inline constexpr uint32_t SPOOF_CFG_MAGIC   = 0x4D454748U; // "MEGH"
inline constexpr uint32_t SPOOF_CFG_VERSION = 1U;

inline constexpr uint32_t SPOOF_FLAG_REDIRECT_GAME_REGISTRY = 1U << 0;
inline constexpr uint32_t SPOOF_FLAG_HOOK_UNITY_ICALL       = 1U << 1;
inline constexpr uint32_t SPOOF_FLAG_ISOLATE_MUTEX          = 1U << 2;
inline constexpr uint32_t SPOOF_FLAG_DEFAULT =
    SPOOF_FLAG_HOOK_UNITY_ICALL | SPOOF_FLAG_ISOLATE_MUTEX;

#pragma pack(push, 1)
struct SpoofProfileBinary {
    uint32_t magic;
    uint32_t version;
    uint32_t struct_size;
    uint32_t flags;
    uint32_t slot_index;
    uint32_t volume_serial;
    uint32_t ram_mb;
    uint32_t gpu_vendor_id;
    uint32_t gpu_device_id;
    uint32_t gpu_subsys_id;
    uint32_t gpu_vram_mb;
    uint32_t gpu_luid_low;
    uint32_t gpu_luid_high;
    int64_t  install_date;
    uint8_t  smbios_uuid_bytes[16];
    uint8_t  mac_bytes[6];
    uint8_t  reserved_mac[2];

    char slot_tag[16];
    char vol_hex[16];
    char vol_hex_dash[16];
    char disk_model[64];
    char disk_serial[32];
    char machine_guid[40];
    char hw_profile_guid[44];
    char smbios_uuid[40];
    char sqm_machine_id[44];
    char volume_guid[56];
    char product_id[32];
    char mac_str[20];
    char mac_str_dash[20];
    char nic_description[96];
    char computer_name[32];
    char user_name[32];
    char cpu_vendor[24];
    char cpu_name[64];
    char cpu_id[24];
    char board_manufacturer[64];
    char board_product[64];
    char board_serial[32];
    char bios_vendor[64];
    char bios_version[32];
    char bios_release_date[16];
    char gpu_name[64];
    char os_product_name[48];
    char os_display_version[16];
    char os_current_build[16];
    char os_unity_string[64];
    char device_model[96];
    char unity_device_id[48];

    uint64_t checksum_fnv64;
};
#pragma pack(pop)

namespace detail {

inline void copy_cstr_zero(char* dst, size_t cap, std::string_view src) noexcept {
    if (!dst || cap == 0) return;
    for (size_t i = 0; i < cap; ++i) dst[i] = '\0';
    size_t n = std::min(cap - 1, src.size());
    for (size_t i = 0; i < n; ++i) dst[i] = src[i];
}

} // namespace detail

inline SpoofProfileBinary to_binary_struct(
    const HwidProfile& p,
    uint32_t slot_index = 1,
    uint32_t flags = SPOOF_FLAG_DEFAULT
) noexcept {
    SpoofProfileBinary bin{};
    bin.magic         = SPOOF_CFG_MAGIC;
    bin.version       = SPOOF_CFG_VERSION;
    bin.struct_size   = static_cast<uint32_t>(sizeof(SpoofProfileBinary));
    bin.flags         = flags;
    bin.slot_index    = slot_index;
    bin.volume_serial = p.volume_serial;
    bin.ram_mb        = static_cast<uint32_t>(p.ram_mb);
    bin.gpu_vendor_id = static_cast<uint32_t>(p.gpu_vendor_id);
    bin.gpu_device_id = static_cast<uint32_t>(p.gpu_device_id);
    bin.gpu_subsys_id = p.gpu_subsys_id;
    bin.gpu_vram_mb   = static_cast<uint32_t>(p.gpu_vram_mb);
    bin.gpu_luid_low  = p.gpu_luid_low;
    bin.gpu_luid_high = p.gpu_luid_high;
    bin.install_date  = p.install_date;

    for (size_t i = 0; i < 16; ++i) bin.smbios_uuid_bytes[i] = p.smbios_uuid_bytes[i];
    for (size_t i = 0; i < 6; ++i) bin.mac_bytes[i] = p.mac_bytes[i];

    detail::copy_cstr_zero(bin.slot_tag,           sizeof(bin.slot_tag),           p.slot_tag);
    detail::copy_cstr_zero(bin.vol_hex,            sizeof(bin.vol_hex),            p.volume_serial_hex8);
    detail::copy_cstr_zero(bin.vol_hex_dash,       sizeof(bin.vol_hex_dash),       p.volume_serial_hex);
    detail::copy_cstr_zero(bin.disk_model,         sizeof(bin.disk_model),         p.disk_model);
    detail::copy_cstr_zero(bin.disk_serial,        sizeof(bin.disk_serial),        p.disk_serial);
    detail::copy_cstr_zero(bin.machine_guid,       sizeof(bin.machine_guid),       p.machine_guid);
    detail::copy_cstr_zero(bin.hw_profile_guid,    sizeof(bin.hw_profile_guid),    p.hw_profile_guid);
    detail::copy_cstr_zero(bin.smbios_uuid,        sizeof(bin.smbios_uuid),        p.smbios_uuid);
    detail::copy_cstr_zero(bin.sqm_machine_id,     sizeof(bin.sqm_machine_id),     p.sqm_machine_id);
    detail::copy_cstr_zero(bin.volume_guid,        sizeof(bin.volume_guid),        p.volume_guid);
    detail::copy_cstr_zero(bin.product_id,         sizeof(bin.product_id),         p.product_id);
    detail::copy_cstr_zero(bin.mac_str,            sizeof(bin.mac_str),            p.mac_address);
    detail::copy_cstr_zero(bin.mac_str_dash,       sizeof(bin.mac_str_dash),       p.mac_address_dash);
    detail::copy_cstr_zero(bin.nic_description,    sizeof(bin.nic_description),    p.nic_description);
    detail::copy_cstr_zero(bin.computer_name,      sizeof(bin.computer_name),      p.computer_name);
    detail::copy_cstr_zero(bin.user_name,          sizeof(bin.user_name),          p.user_name);
    detail::copy_cstr_zero(bin.cpu_vendor,         sizeof(bin.cpu_vendor),         p.cpu_vendor);
    detail::copy_cstr_zero(bin.cpu_name,           sizeof(bin.cpu_name),           p.cpu_name);
    detail::copy_cstr_zero(bin.cpu_id,             sizeof(bin.cpu_id),             p.cpu_id);
    detail::copy_cstr_zero(bin.board_manufacturer, sizeof(bin.board_manufacturer), p.board_manufacturer);
    detail::copy_cstr_zero(bin.board_product,      sizeof(bin.board_product),      p.board_product);
    detail::copy_cstr_zero(bin.board_serial,       sizeof(bin.board_serial),       p.board_serial);
    detail::copy_cstr_zero(bin.bios_vendor,        sizeof(bin.bios_vendor),        p.bios_vendor);
    detail::copy_cstr_zero(bin.bios_version,       sizeof(bin.bios_version),       p.bios_version);
    detail::copy_cstr_zero(bin.bios_release_date,  sizeof(bin.bios_release_date),  p.bios_release_date);
    detail::copy_cstr_zero(bin.gpu_name,           sizeof(bin.gpu_name),           p.gpu_name);
    detail::copy_cstr_zero(bin.os_product_name,    sizeof(bin.os_product_name),    p.os_product_name);
    detail::copy_cstr_zero(bin.os_display_version, sizeof(bin.os_display_version), p.os_display_version);
    detail::copy_cstr_zero(bin.os_current_build,   sizeof(bin.os_current_build),   p.os_current_build);
    detail::copy_cstr_zero(bin.os_unity_string,    sizeof(bin.os_unity_string),    p.os_unity_string);
    detail::copy_cstr_zero(bin.device_model,       sizeof(bin.device_model),       p.device_model);
    detail::copy_cstr_zero(bin.unity_device_id,    sizeof(bin.unity_device_id),    p.device_unique_identifier);

    const size_t payload_len = offsetof(SpoofProfileBinary, checksum_fnv64);
    bin.checksum_fnv64 = fnv1a_64_bytes(reinterpret_cast<const uint8_t*>(&bin), payload_len);
    return bin;
}

inline bool verify_binary_struct(const SpoofProfileBinary& bin) noexcept {
    if (bin.magic != SPOOF_CFG_MAGIC) return false;
    if (bin.version != SPOOF_CFG_VERSION) return false;
    if (bin.struct_size != static_cast<uint32_t>(sizeof(SpoofProfileBinary))) return false;
    const size_t payload_len = offsetof(SpoofProfileBinary, checksum_fnv64);
    uint64_t expected = fnv1a_64_bytes(reinterpret_cast<const uint8_t*>(&bin), payload_len);
    return bin.checksum_fnv64 == expected;
}

} // namespace hwid
} // namespace megamu
