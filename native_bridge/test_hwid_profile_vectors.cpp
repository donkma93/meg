// ==============================================================================
// C++17 Vector Emitter & Self-Test Harness for native_bridge/hwid_profile.hpp
// Used by tests/test_hwid_profile.py to verify exact 1:1 Python <-> C++ parity.
// ==============================================================================

#include "hwid_profile.hpp"

#include <cstdint>
#include <cstdio>
#include <iostream>
#include <string>
#include <vector>

static void print_hex_u64(uint64_t v) {
    char buf[24];
    std::snprintf(buf, sizeof(buf), "0x%016llx", static_cast<unsigned long long>(v));
    std::cout << buf;
}

int main(int argc, char* argv[]) {
    using namespace megamu::hwid;

    if (argc < 2) {
        std::cerr << "Usage:\n"
                  << "  test_hwid_profile_vectors fnv <text>\n"
                  << "  test_hwid_profile_vectors splitmix <hex_seed> <count>\n"
                  << "  test_hwid_profile_vectors profile <seed> [salt]\n"
                  << "  test_hwid_profile_vectors batch\n";
        return 2;
    }

    std::string mode = argv[1];

    if (mode == "fnv") {
        std::string input = (argc >= 3) ? argv[2] : "";
        print_hex_u64(fnv1a_64(input));
        std::cout << "\n";
        return 0;
    }

    if (mode == "splitmix") {
        if (argc < 4) return 2;
        uint64_t seed = std::stoull(argv[2], nullptr, 0);
        int count = std::stoi(argv[3]);
        SplitMix64 rng(seed);
        for (int i = 0; i < count; ++i) {
            print_hex_u64(rng.next_u64());
            std::cout << "\n";
        }
        return 0;
    }

    if (mode == "profile") {
        std::string seed = (argc >= 3) ? argv[2] : "";
        std::string salt = (argc >= 4) ? argv[3] : DEFAULT_SALT;
        HwidProfile p = generate_profile(seed, salt);
        auto errs = validate_profile(p, seed);
        if (!errs.empty()) {
            std::cerr << "VALIDATION_FAILED:";
            for (const auto& e : errs) std::cerr << " " << e;
            std::cerr << "\n";
            return 3;
        }
        std::cout << p.to_canonical_vector() << "\n";
        return 0;
    }

    if (mode == "binary") {
        std::string seed = (argc >= 3) ? argv[2] : "";
        std::string salt = (argc >= 4) ? argv[3] : DEFAULT_SALT;
        uint32_t slot_idx = (argc >= 5) ? static_cast<uint32_t>(std::stoul(argv[4])) : 1U;
        uint32_t flags = (argc >= 6) ? static_cast<uint32_t>(std::stoul(argv[5])) : SPOOF_FLAG_DEFAULT;
        HwidProfile p = generate_profile(seed, salt);
        SpoofProfileBinary bin = to_binary_struct(p, slot_idx, flags);
        if (!verify_binary_struct(bin)) {
            std::cerr << "BINARY_VERIFY_FAILED\n";
            return 4;
        }
        std::cout << "size=" << sizeof(SpoofProfileBinary) << "\n";
        std::cout << "hex=" << detail::bytes_to_hex_lower(
            reinterpret_cast<const uint8_t*>(&bin), sizeof(SpoofProfileBinary)
        ) << "\n";
        return 0;
    }

    if (mode == "batch") {
        // Read lines from stdin: "<salt>\t<seed>" (UTF-8 safe, supports empty & Unicode!)
        std::string line;
        while (std::getline(std::cin, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            size_t tab = line.find('\t');
            std::string salt = (tab == std::string::npos) ? std::string(DEFAULT_SALT) : line.substr(0, tab);
            std::string seed = (tab == std::string::npos) ? line : line.substr(tab + 1);
            if (salt.empty()) salt = DEFAULT_SALT;

            HwidProfile p = generate_profile(seed, salt);
            auto errs = validate_profile(p, seed);
            std::cout << "===BEGIN===\n";
            std::cout << "cpp_validation_errors=" << errs.size() << "\n";
            std::cout << "mac_adapter_1=" << p.mac_address_for_adapter(1) << "\n";
            std::cout << "mac_adapter_5=" << p.mac_address_for_adapter(5) << "\n";
            std::cout << p.to_canonical_vector() << "\n";
            std::cout << "===END===\n";
        }
        return 0;
    }

    std::cerr << "Unknown mode: " << mode << "\n";
    return 2;
}
