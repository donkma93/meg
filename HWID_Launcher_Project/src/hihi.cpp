#ifdef UNICODE
#undef UNICODE
#endif
#ifdef _UNICODE
#undef _UNICODE
#endif

#include <windows.h>
#include <tlhelp32.h>
#include <vector>
#include <string>
#include <iostream>
#include <cstring>
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <algorithm>

// ============================================================================
// Cấu trúc Shared Memory
// Kích thước: 0x44 (68 bytes) — đối tượng kernel: "Local\HWIDTool_SlotCfg_%lu"
// ============================================================================
typedef struct SlotConfig {
    char seed[64];     // offset 0x00..0x3F: chuỗi seed (mặc định "Slot_01", copy giới hạn 64 byte)
    int  bypassMutex;  // offset 0x40..0x43: cờ bật/tắt cô lập mutex (mặc định 1)
} SlotConfig;
static_assert(sizeof(SlotConfig) == 0x44, "SlotConfig size must be 0x44 bytes");

// ============================================================================
// Hàm tiện ích
// ============================================================================
void log_msg(const char* format, ...) {
    va_list args;
    va_start(args, format);
    vprintf(format, args);
    va_end(args);
}

void print_usage() {
    printf("Usage:\n");
    printf("  HWIDTool.exe --pid <PID> <dllPath> [slotSeed] [bypassMutex]\n");
    printf("  HWIDTool.exe --launch <exePath> <dllPath> [slotSeed] [waitMs] [targetProcName] [bypassMutex]\n");
    printf("\nArguments:\n");
    printf("  PID            : Process ID để nạp DLL vào.\n");
    printf("  dllPath        : Đường dẫn đầy đủ đến file DLL cần nạp.\n");
    printf("  slotSeed       : Chuỗi seed cho shared memory (mặc định: \"Slot_01\").\n");
    printf("  bypassMutex    : 1 để bật bỏ qua mutex, 0 để tắt (mặc định: 1).\n");
    printf("  exePath        : Đường dẫn đầy đủ đến file thực thi cần khởi chạy.\n");
    printf("  waitMs         : Thời gian chờ (ms) trước khi nạp DLL (mặc định: 200, tối đa: 2000).\n");
    printf("  targetProcName : Tên tiến trình con cần theo dõi (tùy chọn, dùng cho Launcher).\n");
}

// ============================================================================
// 0x140002080: Liệt kê các PID đang chạy khớp tên (không phân biệt hoa/thường)
// ============================================================================
std::vector<DWORD> FindPidsByName(const char* procName) {
    std::vector<DWORD> pids;
    if (!procName || procName[0] == '\0')
        return pids;

    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE)
        return pids;

    PROCESSENTRY32 pe = {};
    pe.dwSize = sizeof(PROCESSENTRY32);
    if (Process32First(snap, &pe)) {
        do {
            if (_stricmp(pe.szExeFile, procName) == 0) {
                pids.push_back(pe.th32ProcessID);
            }
        } while (Process32Next(snap, &pe));
    }
    CloseHandle(snap);
    return pids;
}

// ============================================================================
// 0x1400021b0: Quét mỗi 25ms để bắt PID mới không nằm trong existingPids
// ============================================================================
DWORD WaitForNewProcess(const char* procName,
                        const std::vector<DWORD>& existingPids,
                        int timeoutSec) {
    // (timeoutSec * 5) << 3 == timeoutSec * 40 lần lặp * 25ms = timeoutSec giây
    int maxAttempts = timeoutSec * 40;
    for (int i = 0; i < maxAttempts; ++i) {
        std::vector<DWORD> current = FindPidsByName(procName);
        for (DWORD pid : current) {
            if (std::find(existingPids.begin(), existingPids.end(), pid) == existingPids.end()) {
                return pid; // Trả về ngay PID mới đầu tiên phát hiện
            }
        }
        Sleep(25); // 0x19 ms
    }
    return 0; // Hết thời gian chờ
}

// ============================================================================
// 0x140002330: Thiết lập shared memory, kiểm tra tiến trình đích và nạp DLL
// ============================================================================
bool InjectDllIntoPid(DWORD pid, const char* dllPath,
                      const char* slotSeed, int bypassMutex) {
    if (pid == 0 || !dllPath || dllPath[0] == '\0') {
        log_msg("[ERROR] Invalid PID (%lu) or empty dllPath.\n", pid);
        return false;
    }

    // Chuẩn hóa sang đường dẫn tuyệt đối và kiểm tra file DLL tồn tại
    char fullDllPath[MAX_PATH] = { 0 };
    DWORD pathLen = GetFullPathNameA(dllPath, MAX_PATH, fullDllPath, NULL);
    if (pathLen == 0 || pathLen >= MAX_PATH) {
        log_msg("[ERROR] Invalid dllPath '%s' (err=%lu).\n", dllPath, GetLastError());
        return false;
    }
    DWORD attrs = GetFileAttributesA(fullDllPath);
    if (attrs == INVALID_FILE_ATTRIBUTES || (attrs & FILE_ATTRIBUTE_DIRECTORY)) {
        log_msg("[ERROR] DLL file not found: '%s'\n", fullDllPath);
        return false;
    }

    // 1. Tạo và ghi cấu hình vào Shared Memory "Local\HWIDTool_SlotCfg_<pid>"
    char mapName[64] = { 0 };
    sprintf_s(mapName, sizeof(mapName), "Local\\HWIDTool_SlotCfg_%lu", pid);
    HANDLE hMap = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, 0x44, mapName);
    if (hMap) {
        SlotConfig* cfg = (SlotConfig*)MapViewOfFile(hMap, FILE_MAP_WRITE, 0, 0, 0x44);
        if (cfg) {
            memset(cfg, 0, sizeof(SlotConfig));
            strncpy_s(cfg->seed, sizeof(cfg->seed), slotSeed ? slotSeed : "Slot_01", _TRUNCATE);
            cfg->bypassMutex = bypassMutex;
            UnmapViewOfFile(cfg);
        } else {
            log_msg("[WARN] MapViewOfFile failed for '%s' (err=%lu).\n", mapName, GetLastError());
        }
    } else {
        log_msg("[WARN] CreateFileMappingA failed for '%s' (err=%lu).\n", mapName, GetLastError());
    }

    // 2. Mở handle tiến trình đích với quyền PROCESS_ALL_ACCESS (0x1FFFFF)
    HANDLE hProc = OpenProcess(PROCESS_ALL_ACCESS, FALSE, pid);
    if (!hProc) {
        log_msg("[ERROR] OpenProcess failed (PID=%lu, err=%lu). Run as Administrator!\n", pid, GetLastError());
        if (hMap) CloseHandle(hMap);
        return false;
    }

    // 3. Kiểm tra tiến trình còn sống hay đã thoát (STILL_ACTIVE == 0x103)
    DWORD exitCode = 0;
    if (GetExitCodeProcess(hProc, &exitCode) && exitCode != STILL_ACTIVE) {
        log_msg("[ERROR] Process PID=%lu already exited (exitCode=%lu). Neu la Launcher...\n", pid, exitCode);
        CloseHandle(hProc);
        if (hMap) CloseHandle(hMap);
        return false;
    }

    // Kiểm tra tương thích kiến trúc (32-bit vs 64-bit)
    BOOL selfWow64 = FALSE, targetWow64 = FALSE;
    if (IsWow64Process(GetCurrentProcess(), &selfWow64) &&
        IsWow64Process(hProc, &targetWow64) &&
        selfWow64 != targetWow64) {
        log_msg("[ERROR] Architecture mismatch between injector and PID=%lu (32-bit vs 64-bit).\n", pid);
        CloseHandle(hProc);
        if (hMap) CloseHandle(hMap);
        return false;
    }

    // 4. Chờ tối đa 2 giây (100 lần * 20ms) cho tới khi tiến trình đích nạp xong kernel32.dll
    bool hasKernel32 = false;
    for (int i = 0; i < 100; ++i) {
        if (GetExitCodeProcess(hProc, &exitCode) && exitCode != STILL_ACTIVE) {
            log_msg("[ERROR] Process PID=%lu exited while waiting for kernel32.dll (exitCode=%lu).\n", pid, exitCode);
            CloseHandle(hProc);
            if (hMap) CloseHandle(hMap);
            return false;
        }
        HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid);
        if (snap != INVALID_HANDLE_VALUE) {
            MODULEENTRY32 me = {};
            me.dwSize = sizeof(MODULEENTRY32);
            if (Module32First(snap, &me)) {
                do {
                    if (_stricmp(me.szModule, "kernel32.dll") == 0) {
                        hasKernel32 = true;
                        break;
                    }
                } while (Module32Next(snap, &me));
            }
            CloseHandle(snap);
        }
        if (hasKernel32) break;
        Sleep(20);
    }
    if (!hasKernel32) {
        log_msg("[WARN] Timed out waiting for kernel32.dll in PID=%lu, attempting injection anyway...\n", pid);
    }

    // 5. Chuỗi nạp DLL từ xa vào tiến trình đích (hiện thực hóa chi tiết)
    SIZE_T len = strlen(fullDllPath) + 1;
    LPVOID remoteBuf = VirtualAllocEx(hProc, NULL, len, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    bool ok = false;
    bool safeToFreeRemoteBuf = true;

    if (remoteBuf) {
        if (WriteProcessMemory(hProc, remoteBuf, fullDllPath, len, NULL)) {
            HMODULE hKernel32 = GetModuleHandleA("kernel32.dll");
            if (hKernel32) {
                LPTHREAD_START_ROUTINE loadLibAddr = (LPTHREAD_START_ROUTINE)GetProcAddress(hKernel32, "LoadLibraryA");
                if (loadLibAddr) {
                    HANDLE hThread = CreateRemoteThread(hProc, NULL, 0, loadLibAddr, remoteBuf, 0, NULL);
                    if (hThread) {
                        DWORD waitRes = WaitForSingleObject(hThread, 10000); // 10s timeout
                        if (waitRes == WAIT_OBJECT_0) {
                            DWORD threadExit = 0;
                            if (GetExitCodeThread(hThread, &threadExit)) {
                                if (threadExit != 0) {
                                    ok = true;
                                } else {
                                    log_msg("[ERROR] LoadLibraryA returned NULL in PID=%lu (anti-inject or incompatible DLL).\n", pid);
                                }
                            } else {
                                log_msg("[ERROR] GetExitCodeThread failed (err=%lu).\n", GetLastError());
                            }
                        } else {
                            if (waitRes == WAIT_TIMEOUT) {
                                safeToFreeRemoteBuf = false;
                            }
                            DWORD procExit = 0;
                            if (GetExitCodeProcess(hProc, &procExit) && procExit != STILL_ACTIVE) {
                                log_msg("[ERROR] Target PID=%lu exited during LoadLibrary (exitCode=%lu).\n", pid, procExit);
                            } else {
                                log_msg("[ERROR] WaitForSingleObject timeout/fail (wr=%lu, err=%lu)\n", waitRes, GetLastError());
                            }
                        }
                        CloseHandle(hThread);
                    } else {
                        log_msg("[ERROR] CreateRemoteThread failed (err=%lu)\n", GetLastError());
                    }
                } else {
                    log_msg("[ERROR] GetProcAddress failed for LoadLibraryA (err=%lu)\n", GetLastError());
                }
            } else {
                log_msg("[ERROR] GetModuleHandleA failed for kernel32.dll (err=%lu)\n", GetLastError());
            }
        } else {
            log_msg("[ERROR] WriteProcessMemory failed (err=%lu)\n", GetLastError());
        }
        // 6. Giải phóng bộ nhớ đệm từ xa (chỉ giải phóng nếu thread từ xa không còn chạy)
        if (safeToFreeRemoteBuf) {
            VirtualFreeEx(hProc, remoteBuf, 0, MEM_RELEASE);
        }
    } else {
        log_msg("[ERROR] VirtualAllocEx failed (err=%lu)\n", GetLastError());
    }

    // Đóng các handle
    CloseHandle(hProc);
    if (hMap) CloseHandle(hMap);
    return ok;
}

// ============================================================================
// 0x140002850: Hàm main
// ============================================================================
int main(int argc, char** argv) {
    // 1. Xin bật đặc quyền SeDebugPrivilege cho tiến trình hiện tại (bỏ qua nếu thất bại)
    HANDLE hToken = NULL;
    if (OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &hToken)) {
        LUID luid = {};
        if (LookupPrivilegeValueA(NULL, "SeDebugPrivilege", &luid)) {
            TOKEN_PRIVILEGES tp = { 1, { { luid, SE_PRIVILEGE_ENABLED } } };
            AdjustTokenPrivileges(hToken, FALSE, &tp, sizeof(tp), NULL, NULL);
        }
        CloseHandle(hToken);
    }

    if (argc < 4) {
        print_usage();
        return 1;
    }

    // 2. Chế độ --pid <PID> <dllPath> [slotSeed] [bypassMutex]
    if (strcmp(argv[1], "--pid") == 0) {
        char* endPtr = NULL;
        unsigned long parsedPid = strtoul(argv[2], &endPtr, 10);
        if (argv[2][0] == '\0' || argv[2][0] == '-' || !endPtr || *endPtr != '\0' || parsedPid == 0) {
            log_msg("[ERROR] Invalid PID: '%s'\n", argv[2]);
            return 1;
        }
        DWORD pid = (DWORD)parsedPid;
        const char* dll = argv[3];
        const char* seed = (argc >= 5 && argv[4][0]) ? argv[4] : "Slot_01";
        int bypassMutex = (argc >= 6 && argv[5][0]) ? (atoi(argv[5]) != 0 ? 1 : 0) : 1;

        if (InjectDllIntoPid(pid, dll, seed, bypassMutex)) {
            log_msg("[OK] Injected HWIDTool into PID=%lu Seed=%s\n", pid, seed);
            return 0;
        }
        return 1;
    }

    // 3. Chế độ --launch <exePath> <dllPath> [slotSeed] [waitMs] [targetProcName] [bypassMutex]
    if (strcmp(argv[1], "--launch") == 0) {
        const char* exePath = argv[2];
        const char* dllPath = argv[3];
        const char* slotSeed = (argc >= 5 && argv[4][0]) ? argv[4] : "Slot_01";

        int waitMs = 200; // 0xC8
        if (argc >= 6 && argv[5][0]) {
            waitMs = atoi(argv[5]);
            if (waitMs < 0) waitMs = 0;
            if (waitMs > 2000) waitMs = 2000;
        }
        const char* targetProc = (argc >= 7 && argv[6][0]) ? argv[6] : NULL;
        int bypassMutex = (argc >= 8 && argv[7][0]) ? (atoi(argv[7]) != 0 ? 1 : 0) : 1;

        // Truyền biến môi trường để tiến trình con kế thừa ngay từ lúc khởi tạo
        SetEnvironmentVariableA("HWID_SLOT_SEED", slotSeed);
        SetEnvironmentVariableA("HWID_BYPASS_MUTEX", bypassMutex ? "1" : "0");

        // Tách thư mục làm việc (workDir) và tên file thực thi (exeName) theo dấu '\' hoặc '/' cuối cùng
        char workDir[MAX_PATH] = { 0 };
        strncpy_s(workDir, MAX_PATH, exePath, _TRUNCATE);
        char* lastBackslash = strrchr(workDir, '\\');
        char* lastFwdSlash = strrchr(workDir, '/');
        char* lastSlash = (lastBackslash && lastFwdSlash)
            ? (lastBackslash > lastFwdSlash ? lastBackslash : lastFwdSlash)
            : (lastBackslash ? lastBackslash : lastFwdSlash);

        const char* exeName = exePath;
        const char* lpCurrentDir = NULL;
        if (lastSlash) {
            exeName = lastSlash + 1;
            // Giữ lại '\' nếu là thư mục gốc ổ đĩa (ví dụ "C:\")
            if (lastSlash == workDir + 2 && workDir[1] == ':') {
                lastSlash[1] = '\0';
            } else if (lastSlash == workDir) {
                lastSlash[1] = '\0';
            } else {
                *lastSlash = '\0';
            }
            lpCurrentDir = workDir;
        }

        // Nếu targetProc có chứa đường dẫn, chỉ lấy phần tên file để so sánh với pe.szExeFile
        if (targetProc) {
            const char* tpBack = strrchr(targetProc, '\\');
            const char* tpFwd = strrchr(targetProc, '/');
            const char* tpSlash = (tpBack && tpFwd) ? (tpBack > tpFwd ? tpBack : tpFwd) : (tpBack ? tpBack : tpFwd);
            if (tpSlash && tpSlash[1] != '\0') {
                targetProc = tpSlash + 1;
            }
        }

        // Nếu targetProc khác tên exeName => theo dõi tiến trình con khác (ví dụ launcher gọi main.exe)
        const char* watchName = targetProc ? targetProc : exeName;
        bool watchChild = (targetProc != NULL && _stricmp(targetProc, exeName) != 0);

        // Chụp danh sách PID cũ trước khi khởi chạy để phân biệt tiến trình mới
        std::vector<DWORD> existingPids = FindPidsByName(watchName);

        // Khởi chạy game: cmdLine = "\"<exePath>\"", flags = 0x210 (CREATE_NEW_PROCESS_GROUP | CREATE_NEW_CONSOLE)
        STARTUPINFOA si = {};
        si.cb = sizeof(si);
        PROCESS_INFORMATION pi = {};

        std::string cmdLineStr = std::string("\"") + exePath + "\"";
        std::vector<char> cmdLine(cmdLineStr.begin(), cmdLineStr.end());
        cmdLine.push_back('\0'); // Đảm bảo null-terminated cho CreateProcessA

        if (!CreateProcessA(exePath, cmdLine.data(), NULL, NULL, FALSE,
                            CREATE_NEW_PROCESS_GROUP | CREATE_NEW_CONSOLE,
                            NULL, lpCurrentDir, &si, &pi)) {
            log_msg("[ERROR] CreateProcess failed (err=%lu)\n", GetLastError());
            return 1;
        }
        existingPids.push_back(pi.dwProcessId);

        DWORD targetPid = 0;
        if (watchChild) {
            // Chờ tối đa 45 giây (0x2D) cho tiến trình con xuất hiện
            targetPid = WaitForNewProcess(watchName, existingPids, 45);
            if (targetPid == 0) {
                log_msg("[ERROR] Khong thay tien trinh con '%s' xuat hien sau 45s!\n", watchName);
                CloseHandle(pi.hThread);
                CloseHandle(pi.hProcess);
                return 1;
            }
            if (waitMs > 0) Sleep(waitMs);
        } else {
            targetPid = pi.dwProcessId;
            if (waitMs > 0) Sleep(waitMs);

            // Nếu tiến trình vừa chạy tự thoát (cơ chế launcher/game tự restart), chờ 30 giây (0x1E) bắt PID mới
            DWORD code = 0;
            if (GetExitCodeProcess(pi.hProcess, &code) && code != STILL_ACTIVE) {
                log_msg("[INFO] PID=%lu da thoat (exitCode=%lu), dang doi '%s' khoi dong lai...\n",
                    pi.dwProcessId, code, watchName);
                DWORD respawnPid = WaitForNewProcess(watchName, existingPids, 30);
                if (respawnPid == 0) {
                    log_msg("[ERROR] Khong thay '%s' khoi dong lai sau 30s!\n", watchName);
                    CloseHandle(pi.hThread);
                    CloseHandle(pi.hProcess);
                    return 1;
                }
                targetPid = respawnPid;
                if (waitMs > 0) Sleep(waitMs);
            }
        }

        bool ok = InjectDllIntoPid(targetPid, dllPath, slotSeed, bypassMutex);
        log_msg("%s PID=%lu Seed=%s\n", ok ? "[OK]" : "[FAIL]", targetPid, slotSeed);

        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return ok ? 0 : 1;
    }

    print_usage();
    return 1;
} 