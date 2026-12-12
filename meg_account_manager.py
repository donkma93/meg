# -*- coding: utf-8 -*-
"""
MEGAMU MULTI-ACCOUNT MANAGER & AUTO LOGIN ENGINE
Hệ thống quản lý không giới hạn tài khoản và tự động khởi chạy + login đồng loạt.
"""

import os
import sys
import json
import time
import psutil
import winreg
import subprocess
import threading
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable

CONFIG_DIR = Path(__file__).resolve().parent / "config"
ACCOUNTS_CONFIG_FILE = CONFIG_DIR / "megamu_accounts.json"

DEFAULT_SPOT_CONFIG = {
    "auto_dispatch": True,
    "map": "arena",
    "x": 125,
    "y": 125,
    "auto_helper": True,
    "auto_offattack": False,
    "offattack_delay_sec": 60,
    "batch_size": 5,
    "delay_sec": 2.5,
    "throttle_fps": True,
    "target_fps": 15
}

DEFAULT_MEGAMU_PATHS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MEGAMU" / "bin" / "MEGAMU.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MEGAMU" / "MEGAMU.exe",
    Path("C:/MEGAMU/MEGAMU.exe"),
    Path("D:/MEGAMU/MEGAMU.exe"),
]


def find_megamu_exe_path() -> Optional[str]:
    """Tìm đường dẫn tệp thực thi MEGAMU.exe trên máy tính."""
    for p in DEFAULT_MEGAMU_PATHS:
        try:
            if p.is_file():
                return str(p.resolve())
        except Exception:
            pass

    # Thử tìm qua Registry nếu có
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\MEGAMU") as key:
            try:
                val, _ = winreg.QueryValueEx(key, "InstallLocation")
                if val and os.path.exists(val):
                    exe = os.path.join(val, "bin", "MEGAMU.exe")
                    if os.path.exists(exe):
                        return exe
            except Exception:
                pass
    except Exception:
        pass
    return None


def configure_megamu_registry_for_server(server: int = 3, username: str = "", character: str = "") -> bool:
    """Cập nhật Registry Settings_h649772672 của MEGAMU trước khi khởi chạy game,
    đảm bảo MEGAMU luôn tự động kết nối chính xác 100% vào đúng Server chỉ định (Sv1..Sv8)."""
    try:
        key_path = r"Software\MEGAMU\MEGAMU"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                val, _ = winreg.QueryValueEx(key, "Settings_h649772672")
                raw_bytes = bytes(val[:-1]) if (val and val[-1] == 0) else bytes(val)
                settings = json.loads(raw_bytes.decode('utf-8'))
            except Exception:
                settings = {}

            s_num = int(server or 3)
            # MEGAMU Port mapping: Sv1=55502, Sv2=55504, Sv3=55506, Sv4=55508, Sv5=55510, Sv6=55512, Sv7=55514, Sv8=55516...
            port = 55500 + s_num * 2
            label = f"Sv{s_num}"

            settings["LastServerPort"] = port
            settings["LastServerLabel"] = label
            settings["AutoSelectServer"] = True
            # QUAN TRỌNG: AutoSelectAccount và AutoSelectCharacter phải là False
            # để khi mở nhiều tài khoản cùng lúc, các cửa sổ không tự động cướp tài khoản/nhân vật của nhau
            # qua Registry dùng chung của Windows. Việc đăng nhập chính xác 100% do Frida Hook thực thi!
            settings["AutoSelectAccount"] = False
            settings["AutoSelectCharacter"] = False
            if username:
                settings["LastUsername"] = username
            if character and character != "(Mặc định)":
                settings["LastCharacter"] = character

            new_raw = json.dumps(settings, separators=(',', ':')).encode('utf-8') + b'\x00'
            winreg.SetValueEx(key, "Settings_h649772672", 0, winreg.REG_BINARY, new_raw)
            return True
    except Exception as e:
        return False


def read_accounts_from_registry() -> List[Dict[str, Any]]:
    """Đã tắt chức năng đọc tài khoản từ Registry."""
    return []


class AccountManager:
    """Quản lý danh sách tài khoản không giới hạn số lượng và thực thi AutoLogin."""

    def __init__(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.accounts: List[Dict[str, Any]] = []
        self.exe_path = find_megamu_exe_path() or ""
        self.spot_config: Dict[str, Any] = dict(DEFAULT_SPOT_CONFIG)
        self.load_accounts()

    def load_accounts(self) -> List[Dict[str, Any]]:
        """Tải cấu hình tài khoản từ file JSON."""
        if ACCOUNTS_CONFIG_FILE.exists():
            try:
                with open(ACCOUNTS_CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.accounts = data.get("accounts", [])
                    saved_exe = data.get("exe_path", "")
                    if saved_exe and os.path.isfile(saved_exe):
                        self.exe_path = saved_exe
                    if "spot_config" in data and isinstance(data["spot_config"], dict):
                        self.spot_config = dict(DEFAULT_SPOT_CONFIG)
                        self.spot_config.update(data["spot_config"])
            except Exception as e:
                print(f"[AccountManager] Lỗi đọc config: {e}")

        return self.accounts

    def save_accounts(self):
        """Lưu toàn bộ danh sách tài khoản ra file JSON."""
        try:
            with self._lock:
                with open(ACCOUNTS_CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump({
                        "exe_path": self.exe_path,
                        "spot_config": self.spot_config,
                        "accounts": self.accounts
                    }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[AccountManager] Lỗi lưu config: {e}")

    def import_from_registry(self) -> int:
        """Đã tắt chức năng đọc tài khoản từ Registry."""
        return 0

    def add_account(
        self,
        username: str,
        password: str = "",
        character: str = "",
        server: int = 3,
        slot: Optional[int] = None,
        category: str = "Chung"
    ) -> bool:
        """Thêm tài khoản mới không giới hạn (hỗ trợ lưu mật khẩu và phân loại tài khoản)."""
        username = username.strip()
        if not username:
            return False
        cat_clean = category.strip() if category else "Chung"
        for a in self.accounts:
            if a["username"].lower() == username.lower():
                if password:
                    a["password"] = password
                a["character"] = character
                a["server"] = server
                a["enabled"] = True
                a["category"] = cat_clean
                if slot is not None and slot > 0:
                    a["preferred_slot"] = slot
                self.save_accounts()
                return True
        acc_data = {
            "username": username,
            "nickname": username,
            "character": character,
            "characters_list": [character] if character else [],
            "server": server,
            "enabled": True,
            "source": "manual",
            "category": cat_clean
        }
        if password:
            acc_data["password"] = password
        if slot is not None and slot > 0:
            acc_data["preferred_slot"] = slot
        self.accounts.append(acc_data)
        self.save_accounts()
        return True

    def remove_account(self, username: str) -> bool:
        """Xóa một tài khoản khỏi danh sách."""
        initial_len = len(self.accounts)
        self.accounts = [a for a in self.accounts if a["username"].lower() != username.lower()]
        if len(self.accounts) < initial_len:
            self.save_accounts()
            return True
        return False

    def remove_accounts_batch(self, usernames: List[str]) -> int:
        """Xóa hàng loạt tài khoản theo danh sách username."""
        u_set = {u.strip().lower() for u in usernames if u and u.strip()}
        if not u_set:
            return 0
        initial_len = len(self.accounts)
        self.accounts = [a for a in self.accounts if a.get("username", "").strip().lower() not in u_set]
        removed_cnt = initial_len - len(self.accounts)
        if removed_cnt > 0:
            self.save_accounts()
        return removed_cnt

    def update_account(
        self,
        username: str,
        password: Optional[str] = None,
        character: Optional[str] = None,
        server: Optional[int] = None,
        new_username: Optional[str] = None,
        slot: Optional[int] = None,
        spot_map: Optional[str] = None,
        spot_x: Optional[int] = None,
        spot_y: Optional[int] = None,
        category: Optional[str] = None,
        token: Optional[str] = None,
        spot_profile: Optional[str] = None,
        cycle_minutes: Optional[int] = None,
        offattack_delay_sec: Optional[int] = None,
        spot_mode: Optional[str] = None,
    ) -> bool:
        """Cập nhật mật khẩu, token, tên tài khoản mới, nhân vật, server, slot, tọa độ hoặc phân loại mục đích của tài khoản."""
        for a in self.accounts:
            if a["username"].lower() == username.lower():
                if new_username and new_username.strip():
                    new_u = new_username.strip()
                    a["username"] = new_u
                    if a.get("nickname") == username or not a.get("nickname"):
                        a["nickname"] = new_u
                if password is not None:
                    if password == "":
                        a.pop("password", None)
                    else:
                        a["password"] = password
                if token is not None:
                    tok_clean = token.strip()
                    if not tok_clean:
                        a.pop("token", None)
                    else:
                        a["token"] = tok_clean
                if character is not None:
                    a["character"] = character
                    if character and character not in a.get("characters_list", []):
                        a.setdefault("characters_list", []).append(character)
                if server is not None:
                    a["server"] = int(server)
                if slot is not None:
                    if slot > 0:
                        a["preferred_slot"] = slot
                    else:
                        a.pop("preferred_slot", None)
                if category is not None:
                    a["category"] = category.strip() or "Chung"
                if spot_profile is not None:
                    sp_clean = spot_profile.strip()
                    if not sp_clean:
                        a.pop("spot_profile", None)
                    else:
                        a["spot_profile"] = sp_clean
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
                if spot_map is not None:
                    if not spot_map.strip():
                        a.pop("spot_map", None)
                    else:
                        a["spot_map"] = spot_map.strip()
                if spot_x is not None:
                    if spot_x < 0:
                        a.pop("spot_x", None)
                    else:
                        a["spot_x"] = spot_x
                if spot_y is not None:
                    if spot_y < 0:
                        a.pop("spot_y", None)
                    else:
                        a["spot_y"] = spot_y
                self.save_accounts()
                return True
        return False

    def get_categories(self) -> List[str]:
        """Lấy danh sách các nhóm phân loại tài khoản hiện có kèm các nhóm mặc định."""
        defaults = ["Chung", "Chỉ Moss", "Chỉ Mirror", "Cày cấp", "Săn Boss"]
        cats = set(defaults)
        for a in self.accounts:
            c = (a.get("category") or "Chung").strip()
            if c:
                cats.add(c)
        # Sắp xếp có thứ tự ưu tiên
        ordered = ["Chung", "Chỉ Moss", "Chỉ Mirror", "Cày cấp", "Săn Boss"]
        extras = sorted([c for c in cats if c not in ordered])
        return ordered + extras

    def get_category_counts(self) -> Dict[str, int]:
        """Thống kê số lượng tài khoản theo từng phân loại (kèm tổng số)."""
        counts = {"Tất cả": len(self.accounts)}
        for c in self.get_categories():
            counts[c] = 0
        for a in self.accounts:
            c = (a.get("category") or "Chung").strip()
            counts[c] = counts.get(c, 0) + 1
        return counts

    def get_accounts_by_category(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lấy danh sách tài khoản theo nhóm phân loại chỉ định."""
        if not category or category in ("Tất cả", "All", "*"):
            return self.accounts
        c_low = category.strip().lower()
        return [a for a in self.accounts if (a.get("category") or "Chung").strip().lower() == c_low]

    def set_account_category(self, username: str, category: str) -> bool:
        """Đổi nhóm phân loại cho một tài khoản cụ thể."""
        return self.update_account(username, category=category)

    def batch_set_category(self, usernames: List[str], category: str) -> int:
        """Đổi nhóm phân loại hàng loạt cho nhiều tài khoản."""
        u_set = {u.strip().lower() for u in usernames if u and u.strip()}
        if not u_set:
            return 0
        cat_clean = category.strip() or "Chung"
        cnt = 0
        for a in self.accounts:
            if a.get("username", "").strip().lower() in u_set:
                a["category"] = cat_clean
                cnt += 1
        if cnt > 0:
            self.save_accounts()
        return cnt

    def toggle_all(self, enabled: bool, category: Optional[str] = None):
        """Bật hoặc tắt toàn bộ tài khoản (hoặc chỉ trong một phân loại cụ thể)."""
        c_low = category.strip().lower() if (category and category not in ("Tất cả", "All", "*")) else None
        for a in self.accounts:
            if c_low is None or (a.get("category") or "Chung").strip().lower() == c_low:
                a["enabled"] = enabled
        self.save_accounts()

    def set_exe_path(self, path: str):
        """Cập nhật đường dẫn MEGAMU.exe."""
        if path and os.path.isfile(path):
            self.exe_path = path
            self.save_accounts()

    def get_enabled_accounts(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Lấy tất cả các tài khoản đang được kích hoạt (hỗ trợ lọc theo phân loại)."""
        c_low = category.strip().lower() if (category and category not in ("Tất cả", "All", "*")) else None
        if c_low is None:
            return [a for a in self.accounts if a.get("enabled", True)]
        return [a for a in self.accounts if a.get("enabled", True) and (a.get("category") or "Chung").strip().lower() == c_low]

    def import_from_txt(self, text_or_path: str) -> int:
        """
        Nhập danh sách tài khoản hàng loạt (hỗ trợ tới 200+ tài khoản) từ file TXT hoặc chuỗi văn bản.
        Hỗ trợ các định dạng dòng:
          username|password|character|server
          username:password:character:server
          username|password
          username password
        """
        lines = []
        if os.path.isfile(text_or_path):
            try:
                with open(text_or_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
            except Exception as e:
                print(f"[AccountManager] Lỗi đọc file txt: {e}")
                return 0
        else:
            lines = text_or_path.splitlines()

        added_or_updated = 0
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue

            delim = None
            for d in ["|", "	", ",", ":"]:
                if d in line:
                    delim = d
                    break

            parts = [p.strip() for p in line.split(delim)] if delim else line.split()
            if not parts:
                continue

            u = parts[0]
            p = parts[1] if len(parts) > 1 else ""
            c = parts[2] if len(parts) > 2 else ""
            s = 1
            if len(parts) > 3:
                try:
                    s = int(parts[3].replace("Server", "").replace("server", "").strip())
                except Exception:
                    s = 1

            if self.add_account(username=u, password=p, character=c, server=s):
                added_or_updated += 1

        return added_or_updated

    def export_to_txt(self, file_path: str) -> int:
        """Xuất toàn bộ danh sách tài khoản ra file văn bản chuẩn (username|password|character|server)."""
        cnt = 0
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                for a in self.accounts:
                    u = a.get("username", "")
                    p = a.get("password", "")
                    c = a.get("character", "")
                    s = a.get("server", 1)
                    f.write(f"{u}|{p}|{c}|{s}\n")
                    cnt += 1
        except Exception as e:
            print(f"[AccountManager] Lỗi xuất file txt: {e}")
        return cnt

    def get_waves(self, batch_size: int = 5) -> List[Dict[str, Any]]:
        """Chia toàn bộ danh sách tài khoản thành các đợt (waves) đánh số thứ tự."""
        if batch_size < 1:
            batch_size = 5
        waves = []
        total = len(self.accounts)
        if total == 0:
            return waves
        for i in range(0, total, batch_size):
            chunk = self.accounts[i:i + batch_size]
            wave_num = (i // batch_size) + 1
            start_num = i + 1
            end_num = min(i + batch_size, total)
            label = f"Đợt {wave_num:02d} (Acc {start_num} - {end_num})"
            waves.append({
                "wave_num": wave_num,
                "label": label,
                "start_idx": i,
                "end_idx": end_num,
                "accounts": chunk
            })
        return waves

    def select_wave(self, wave_num: int, batch_size: int = 5):
        """Chỉ kích hoạt (enabled=True) các tài khoản thuộc Đợt chỉ định, tắt các đợt khác."""
        waves = self.get_waves(batch_size=batch_size)
        target_wave = None
        for w in waves:
            if w["wave_num"] == wave_num:
                target_wave = w
                break
        if not target_wave:
            return

        target_usernames = {a["username"].lower() for a in target_wave["accounts"]}
        for a in self.accounts:
            a["enabled"] = (a["username"].lower() in target_usernames)
        self.save_accounts()

    def spawn_client(self) -> Optional[int]:
        """Khởi chạy ngay 1 client MEGAMU.exe và trả về PID tức thì (non-blocking)."""
        exe = self.exe_path or find_megamu_exe_path()
        if not exe or not os.path.isfile(exe):
            print(f"[AccountManager] ❌ Không tìm thấy tệp MEGAMU.exe tại '{exe}'!")
            return None
        try:
            work_dir = os.path.dirname(exe)
            proc = subprocess.Popen([exe], cwd=work_dir)
            return proc.pid
        except Exception as ex:
            print(f"[AccountManager] ❌ Lỗi khởi chạy tiến trình MEGAMU.exe: {ex}")
            return None

    def launch_single_account(self, acc: Dict[str, Any], on_log: Optional[Callable[[str], None]] = None) -> Optional[int]:
        """
        Khởi chạy 1 client MEGAMU và tự động đăng nhập vào tài khoản + nhân vật đã chỉ định.
        Returns: PID của tiến trình MEGAMU mới tạo hoặc None nếu thất bại.
        """
        username = acc.get("username", "")
        def _log(msg: str):
            if on_log:
                on_log(msg)
            else:
                print(msg)

        # Cấu hình Windows Registry Settings_h649772672 của MEGAMU để vào đúng Server chỉ định
        target_srv = int(acc.get("server", 3))
        target_char = acc.get("character", "")
        configure_megamu_registry_for_server(server=target_srv, username=username, character=target_char)

        _log(f"🚀 [Account: {username}] Đang khởi chạy MEGAMU.exe vào Server {target_srv}...")
        pid = self.spawn_client()
        if not pid:
            _log(f"❌ [Account: {username}] Không thể khởi chạy tiến trình MEGAMU.exe!")
            return None

        _log(f"   → Đã tạo tiến trình PID {pid}. Bắt đầu kết nối engine và auto-login...")
        self.login_existing_pid(pid, acc, on_log=on_log)
        return pid

    def login_existing_pid(self, pid: int, acc: Dict[str, Any], on_log: Optional[Callable[[str], None]] = None) -> bool:
        """
        Thực hiện toàn bộ quy trình AutoLogin native trên Unity Main Thread cho một PID MEGAMU:
        - Đợi GameAssembly.dll nạp và attach Frida
        - Gửi lệnh auto_login với credentials (password hoặc token)
        - Đọc danh sách nhân vật (Lobby Scene 3), đồng bộ vào config
        - Tự động click vào thẳng nhân vật mục tiêu
        - Theo dõi cho đến khi vào hẳn thế giới game (Scene 4)
        """
        username = acc.get("username", "")
        password = acc.get("password", "")
        token = acc.get("token", "")
        character = acc.get("character", "")
        server = int(acc.get("server", 3))

        def _log(msg: str):
            if on_log:
                on_log(msg)
            else:
                print(msg)

        if not pid or not psutil.pid_exists(pid):
            _log(f"❌ Tiến trình PID {pid} không tồn tại!")
            return False

        # Chờ GameAssembly.dll và Unity hoàn tất khởi tạo ban đầu để tránh lỗi Boehm GC:
        # "Fatal error in GC: Collecting from unknown thread"
        _log(f"⏳ [PID {pid} - {username}] Đang đợi game nạp hoàn tất GameAssembly.dll & Boehm GC runtime...")
        start_init = time.time()
        time.sleep(3.0)
        while time.time() - start_init < 12.0:
            if not psutil.pid_exists(pid):
                _log(f"❌ [PID {pid}] Tiến trình game đã bị đóng!")
                return False
            try:
                p_proc = psutil.Process(pid)
                # Kiểm tra working set memory siêu tốc (0.01ms thay vì quét toàn bộ memory_maps tốn CPU):
                # Khi GameAssembly.dll nạp xong, RSS của MEGAMU luôn đạt trên 30MB
                if p_proc.memory_info().rss >= 30 * 1024 * 1024:
                    break
            except Exception:
                pass
            time.sleep(0.5)

        time.sleep(0.5)

        try:
            from meg_direct_engine import MegDirectEngine
            eng = MegDirectEngine.get_engine(pid)
            if not eng:
                _log(f"⚠️ [PID {pid}] Không tạo được Direct Engine!")
                return False

            attached = False
            for _ in range(10):
                if not psutil.pid_exists(pid):
                    _log(f"❌ [PID {pid}] Tiến trình game đã bị đóng!")
                    return False
                if eng.attach():
                    attached = True
                    break
                time.sleep(0.8)

            if not attached:
                _log(f"⚠️ [PID {pid}] Game chưa sẵn sàng để attach Frida. Vui lòng thử lại sau.")
                return False

            has_pwd = bool(password)
            has_tok = bool(token)
            if has_pwd:
                auth_tag = " (Đăng nhập Form & Mật khẩu)"
            elif has_tok:
                auth_tag = " (Đăng nhập Token)"
            else:
                auth_tag = " (Chưa có mật khẩu / token)"
            _log(f"🔑 [PID {pid}] Đã gắn Hook thành công! Đang kích hoạt AutoLogin{auth_tag} (Server: {server}, Acc: '{username}', NV: '{character}')...")
            eng.auto_login(server=server, account=username, character=character, password=password, token=token)

            _log(f"⏳ [PID {pid}] Đang chờ game nạp màn hình MLoginUI trên Main Thread (tối đa 40s)...")
            start_wait = time.time()
            submitted = False
            last_logged_stage = None
            chars_synced = False
            while time.time() - start_wait < 40.0:
                if not psutil.pid_exists(pid):
                    _log(f"❌ [PID {pid}] Tiến trình game đã bị đóng!")
                    return False
                if hasattr(eng, "pop_autologin_logs"):
                    for j_msg in eng.pop_autologin_logs():
                        _log(f"🩺 [PID {pid}] {j_msg}")
                status = eng.get_autologin_status()
                stage = status.get("stage", "")

                # Đọc danh sách nhân vật ngay khi game tải xong Lobby (Scene 3)
                chars = eng.get_autologin_characters() if hasattr(eng, "get_autologin_characters") else []
                if chars and not chars_synced:
                    chars_synced = True
                    login_acc = eng.get_autologin_account() if hasattr(eng, "get_autologin_account") else ""
                    if login_acc and username and login_acc.lower() != username.lower():
                        _log(f"⚠️ [PID {pid}] Bỏ qua cập nhật nhân vật: Cửa sổ này đang mở tài khoản '{login_acc}', không phải '{username}'.")
                    else:
                        char_names = [c["name"] for c in chars if c.get("name")]
                        if char_names:
                            acc["characters_list"] = char_names
                            if not acc.get("character") or acc.get("character") not in char_names:
                                acc["character"] = char_names[0]
                            self.save_accounts()
                            _log(f"📋 [PID {pid} - {username}] Đã nhận diện {len(char_names)} nhân vật từ Game: [{', '.join(char_names)}]. Tự động chọn và vào thẳng nhân vật '{acc['character']}'...")

                if status.get("submitted") or status.get("done") or stage == "connecting_server":
                    if status.get("submitted") or status.get("done"):
                        submitted = True
                    if stage != last_logged_stage:
                        last_logged_stage = stage
                        if stage == "submitted_password":
                            _log(f"✅ [PID {pid} - {username}] ĐÃ ĐIỀN FORM VÀ SUBMIT MẬT KHẨU THÀNH CÔNG trên Main Thread! Game đang chuyển màn hình...")
                        elif stage == "connecting_server":
                            _log(f"🌐 [PID {pid} - {username}] Đang kết nối vào Server {status.get('server', server)}...")
                        elif stage == "submitted_token":
                            _log(f"✅ [PID {pid} - {username}] ĐÃ ĐĂNG NHẬP BẰNG TOKEN THÀNH CÔNG trên Main Thread! Game đang vào nhân vật...")
                        elif stage == "waiting_character_list":
                            _log(f"⏳ [PID {pid} - {username}] Đã vào Lobby, đang đợi GameServer tải danh sách nhân vật...")
                        elif stage == "selected_character":
                            sel_char = status.get("character", character or acc.get("character"))
                            _log(f"⚡ [PID {pid} - {username}] ĐÃ GỬI LỆNH VÀO THẲNG NHÂN VẬT: '{sel_char}' (Slot {status.get('slot', 0)})...")
                        elif stage == "in_game_world":
                            in_world_char = status.get("character", character or acc.get("character"))
                            _log(f"🎉 [PID {pid} - {username}] ĐÃ VÀO THẾ GIỚI GAME THÀNH CÔNG! (Nhân vật '{in_world_char}')")
                            return True
                        elif stage == "need_credentials":
                            _log(f"⚠️ [PID {pid} - {username}] Tài khoản chưa có Mật khẩu và chưa có Token! Vui lòng nhập mật khẩu vào bảng tài khoản.")
                            break

                if status.get("done") or stage in ["in_game_world", "need_credentials"]:
                    break
                time.sleep(0.3)

            if not submitted:
                try:
                    sc_end = eng.get_scene_state() or {}
                    if sc_end.get("type") == 4:
                        submitted = True
                except Exception:
                    pass
            if not submitted:
                final_status = eng.get_autologin_status() or {}
                _log(f"⚠️ [PID {pid} - {username}] Hết 40s chờ AutoLogin (stage='{final_status.get('stage', '')}')")
            return submitted
        except Exception as eE:
            _log(f"⚠️ [PID {pid}] Lỗi khi gọi AutoLogin: {eE}")
            return False

    def launch_all_enabled(
        self,
        delay_sec: float = 3.0,
        on_log: Optional[Callable[[str], None]] = None,
        on_launched: Optional[Callable[[Dict[str, Any], int], None]] = None
    ) -> List[int]:
        """
        Khởi chạy và tự động đăng nhập TẤT CẢ các tài khoản đang bật (KHÔNG GIỚI HẠN SỐ LƯỢNG).
        delay_sec: Thời gian giãn cách giữa các lần mở game để chống nghẽn CPU/RAM.
        """
        def _log(msg: str):
            if on_log:
                on_log(msg)
            else:
                print(msg)

        enabled = self.get_enabled_accounts()
        if not enabled:
            _log("⚠️ Không có tài khoản nào được chọn để mở! Vui lòng tích chọn tài khoản trước.")
            return []

        _log(f"🌟 BẮT ĐẦU KHỞI CHẠY & AUTO LOGIN {len(enabled)} TÀI KHOẢN ĐỒNG LOẠT (Giãn cách {delay_sec}s)...")
        pids = []
        for idx, acc in enumerate(enabled):
            u = acc.get("username", "")
            c = acc.get("character", "")
            _log(f"\n[{idx+1}/{len(enabled)}] Đang xử lý tài khoản: {u} (Nhân vật: {c})")
            pid = self.launch_single_account(acc, on_log=on_log)
            if pid:
                pids.append(pid)
                if on_launched:
                    try:
                        on_launched(acc, pid)
                    except Exception:
                        pass
            if idx < len(enabled) - 1:
                _log(f"⏳ Đang chờ {delay_sec}s trước khi mở tài khoản kế tiếp...")
                time.sleep(delay_sec)

        _log(f"\n🎉 HOÀN TẤT! Đã mở và gửi lệnh AutoLogin cho {len(pids)}/{len(enabled)} tài khoản thành công!")
        return pids

    def update_spot_config(self, **kwargs):
        """Cập nhật các thông số cấu hình ra bãi tự động và lưu file JSON."""
        self.spot_config.update(kwargs)
        self.save_accounts()

    def dispatch_account_to_spot(
        self,
        pid: int,
        map_name: str = "arena",
        target_x: int = 125,
        target_y: int = 125,
        enable_helper: bool = True,
        auto_offattack: bool = False,
        offattack_delay_sec: float = 60.0,
        throttle_fps: bool = True,
        target_fps: int = 15,
        on_log: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        on_offattack_countdown: Optional[Callable[[int], None]] = None,
        auto_pk_report: bool = False,
        pk_report_town: str = "auto",
    ) -> bool:
        """
        Tự động đưa nhân vật đã login ra bãi train:
        1. Chờ SceneHandler.Type == 4 (Playing) & worldReady (tối đa 40s)
        2. Dịch chuyển (/m <map_name>) nếu chưa ở đúng map
        3. Dùng Unity NavMesh chạy tự động tới tọa độ (X, Y)
        4. Tự động kích hoạt MuHelper khi đến bãi
        5. Giảm FPS xuống 15 để tiết kiệm CPU/GPU
        """
        def _log(msg: str):
            if on_log:
                on_log(msg)
            else:
                print(msg)

        if not pid or not psutil.pid_exists(pid):
            _log(f"❌ [PID {pid}] Tiến trình game không tồn tại!")
            return False

        try:
            from meg_direct_engine import MegDirectEngine
            eng = MegDirectEngine.get_engine(pid)
            if not eng.is_ready:
                if not eng.attach():
                    _log(f"⚠️ [PID {pid}] Không thể kết nối Frida engine!")
                    return False

            _log(f"⏳ [PID {pid}] Đang chờ game vào thế giới (In-Game World)...")
            start_wait = time.time()
            in_world = False
            while time.time() - start_wait < 40.0:
                if cancel_check and cancel_check():
                    _log(f"⏹️ [PID {pid}] Đã dừng theo yêu cầu của người dùng.")
                    return False
                if not psutil.pid_exists(pid):
                    _log(f"❌ [PID {pid}] Game đã bị đóng!")
                    return False

                sc = eng.get_scene_state()
                p_info = eng.get_player_info(allow_blocking=False)
                # Type 4 = Playing & tọa độ/map đã sẵn sàng
                if sc.get("type") == 4 and sc.get("worldReady") and (
                    not p_info or p_info.get("mapId", -1) >= 0
                ):
                    in_world = True
                    break

                # Fallback kiểm tra qua player info
                if p_info and p_info.get("mapId", -1) >= 0 and (p_info.get("x", 0) > 0 or p_info.get("y", 0) > 0):
                    in_world = True
                    break

                time.sleep(0.6)

            if not in_world:
                _log(f"⚠️ [PID {pid}] Hết 40s chờ vào game. Thử gửi lệnh di chuyển...")

            # 2. Helper chuẩn hóa Warp + NavMesh + MuHelper (dùng cho cả lần đầu và phục hồi khi bị PK / lệch bãi)
            map_name_clean = str(map_name or "arena").strip()
            from meg_auto_worker import MapResolver
            resolver = MapResolver.get_instance()
            cmd = resolver.resolve(map_name_clean)
            if not cmd:
                cmd = f"/m {map_name_clean}" if not map_name_clean.startswith("/") else map_name_clean
            target_map_id = resolver.expected_map_id(map_name_clean)

            def _ensure_at_spot() -> bool:
                cur_info = eng.get_player_info()
                cur_map_id = cur_info.get("mapId", -1) if cur_info else -1
                cx0 = cur_info.get("x", 0) if cur_info else 0
                cy0 = cur_info.get("y", 0) if cur_info else 0
                dist0 = ((cx0 - target_x) ** 2 + (cy0 - target_y) ** 2) ** 0.5

                need_warp = (target_map_id is None) or (cur_map_id != target_map_id)
                if not need_warp:
                    _log(f"🗺️ [PID {pid}] Nhân vật đã ở sẵn Map '{map_name_clean}' (MapID {cur_map_id}). Không cần warp.")
                else:
                    for warp_try in range(1, 4):
                        if cancel_check and cancel_check():
                            return False
                        if not psutil.pid_exists(pid):
                            return False
                        _log(f"⚡ [PID {pid}] Đang dịch chuyển đến Map '{map_name_clean}' (lần {warp_try}/3) bằng lệnh: {cmd}...")
                        eng.send_chat(cmd)
                        time.sleep(1.5)
                        for _ in range(15):
                            if cancel_check and cancel_check():
                                return False
                            sc_w = eng.get_scene_state()
                            if sc_w.get("worldReady"):
                                break
                            time.sleep(0.4)
                        cur_info = eng.get_player_info()
                        if cur_info:
                            cur_map_id = cur_info.get("mapId", -1)
                            cx0 = cur_info.get("x", 0)
                            cy0 = cur_info.get("y", 0)
                            dist0 = ((cx0 - target_x) ** 2 + (cy0 - target_y) ** 2) ** 0.5
                        if target_map_id is None or cur_map_id == target_map_id:
                            break
                        _log(f"⚠️ [PID {pid}] Vẫn đang ở MapID {cur_map_id} (cần {target_map_id}), thử warp lại...")
                        time.sleep(1.0)

                if dist0 <= 1.5 and not need_warp:
                    _log(f"🎯 [PID {pid}] Nhân vật đã đứng đúng bãi ({cx0}, {cy0}).")
                else:
                    if enable_helper:
                        try:
                            if eng.is_helper_active():
                                eng.stop_helper()
                                time.sleep(0.15)
                        except Exception:
                            pass
                    _log(f"🏃 [PID {pid}] Đang di chuyển NavMesh tới tọa độ bãi ({target_x}, {target_y})...")
                    eng.start_auto_move(target_x, target_y, helper=False)

                    start_move = time.time()
                    arrived = False
                    while time.time() - start_move < 40.0:
                        if cancel_check and cancel_check():
                            eng.stop_auto_move()
                            return False
                        if not psutil.pid_exists(pid):
                            return False

                        info = eng.get_player_info()
                        if info:
                            cx = info.get("x", 0)
                            cy = info.get("y", 0)
                            is_moving = bool(info.get("isMoving"))
                            dist = ((cx - target_x) ** 2 + (cy - target_y) ** 2) ** 0.5
                            if dist <= 1.2 or (dist <= 2.0 and not is_moving):
                                arrived = True
                                _log(f"🎯 [PID {pid}] ĐÃ ĐẾN BÃI TRAIN TỌA ĐỘ ({cx}, {cy}) (Khoảng cách {dist:.1f})!")
                                break
                            elif not is_moving and dist <= 3.5 and (time.time() - start_move > 5.0):
                                arrived = True
                                _log(f"🎯 [PID {pid}] Đã dừng tại tọa độ bãi ({cx}, {cy})!")
                                break
                        time.sleep(0.6)

                    try:
                        eng.stop_auto_move()
                    except Exception:
                        pass
                    try:
                        if hasattr(eng, "cancel_move"):
                            eng.cancel_move()
                    except Exception:
                        pass
                    time.sleep(0.35)

                    if not arrived:
                        _log(f"⚠️ [PID {pid}] Đã hết thời gian di chuyển (40s). Kích hoạt trạng thái bãi tại vị trí hiện tại.")

                if enable_helper:
                    _log(f"🤖 [PID {pid}] Đang ghim MuHelper tại bãi ({target_x}, {target_y})...")
                    try:
                        eng.start_helper(target_x, target_y, force_restart=True)
                    except TypeError:
                        eng.start_helper(target_x, target_y)
                    time.sleep(0.6)
                    if eng.is_helper_active():
                        _log(f"✅ [PID {pid}] MuHelper đang hoạt động đánh quái tự động tại bãi!")
                    else:
                        _log(f"⚠️ [PID {pid}] Thử bật lại MuHelper lần 2...")
                        try:
                            eng.start_helper(target_x, target_y, force_restart=True)
                        except TypeError:
                            eng.start_helper(target_x, target_y)
                return True

            if not _ensure_at_spot():
                return False

            # 5. Kiểm tra ổn định tại bãi (mặc định 60s) trước khi /offattack — nếu bị PK / lệch vị trí sẽ tự quay lại bãi
            if auto_offattack:
                settle_sec = max(0.0, float(offattack_delay_sec))
                if settle_sec > 0.0:
                    _log(f"⏳ [PID {pid}] Đã tới bãi ({target_x}, {target_y}), theo dõi ổn định {int(settle_sec)}s trước khi /offattack...")
                    stable_start = time.time()
                    last_prog_log = stable_start
                    recoveries = 0
                    while time.time() - stable_start < settle_sec:
                        if cancel_check and cancel_check():
                            return False
                        if not psutil.pid_exists(pid):
                            return False
                        remaining = settle_sec - (time.time() - stable_start)
                        if on_offattack_countdown is not None:
                            try:
                                on_offattack_countdown(max(0, int(remaining)))
                            except Exception:
                                pass
                        time.sleep(min(2.0, max(0.2, remaining)))
                        info_s = eng.get_player_info()
                        if info_s:
                            s_map = info_s.get("mapId", -1)
                            sx = info_s.get("x", 0)
                            sy = info_s.get("y", 0)
                            s_dist = ((sx - target_x) ** 2 + (sy - target_y) ** 2) ** 0.5
                            wrong_map = (target_map_id is not None and s_map != target_map_id)
                            off_spot = (s_dist > 5.0)
                            is_dead = (info_s.get("hp", 1) == 0 and info_s.get("maxHp", 1) > 0)
                            if wrong_map or off_spot or is_dead:
                                if recoveries >= 5:
                                    _log(f"⚠️ [PID {pid}] Đã thử quay lại bãi 5 lần nhưng vẫn lệch/PK, dừng chờ ổn định.")
                                    break
                                recoveries += 1
                                _log(f"⚔️ [PID {pid}] Phát hiện bị PK hoặc lệch bãi (Map {s_map}, {sx},{sy})! Tự động quay lại bãi (lần {recoveries}/5)...")
                                if is_dead:
                                    time.sleep(1.5)
                                if auto_pk_report and hasattr(eng, "get_pk_report_status"):
                                    try:
                                        pk_st = eng.get_pk_report_status() or {}
                                        killer = str(pk_st.get("killerName", "") or "").strip()
                                        if killer:
                                            _log(f"🚨 [PID {pid}] Phát hiện bị '{killer}' PK — chạy Auto Report trước khi quay lại bãi...")
                                            from meg_pk_reporter import execute_pk_report
                                            execute_pk_report(
                                                eng,
                                                cfg={
                                                    "enabled": True,
                                                    "town": pk_report_town or "auto",
                                                    "only_when_killer_known": True,
                                                    "fallback_towns": True,
                                                },
                                                killer_name=killer,
                                                log_cb=lambda m, _lv="INFO": _log(f"🚨 [PID {pid}] {m}"),
                                            )
                                    except Exception as exc_pk:
                                        _log(f"⚠️ [PID {pid}] Lỗi Auto Report PK: {exc_pk}")
                                if not _ensure_at_spot():
                                    return False
                                stable_start = time.time()
                                last_prog_log = stable_start
                                continue
                            if enable_helper and not eng.is_helper_active():
                                try:
                                    eng.start_helper(target_x, target_y, force_restart=False)
                                except TypeError:
                                    eng.start_helper(target_x, target_y)
                        now_s = time.time()
                        if now_s - last_prog_log >= 15.0:
                            last_prog_log = now_s
                            _log(f"⏳ [PID {pid}] Bãi ổn định ({int(now_s - stable_start)}s/{int(settle_sec)}s)...")

                if cancel_check and cancel_check():
                    return False
                if not psutil.pid_exists(pid):
                    return False
                if enable_helper and not eng.is_helper_active():
                    eng.start_helper(target_x, target_y)
                    time.sleep(0.4)
                eng.send_chat("/offattack")
                _log(f"💤 [PID {pid}] Đã gửi lệnh /offattack tại bãi ({target_x}, {target_y})!")

            # 6. Tối ưu hóa tài nguyên (Hạ FPS)
            if throttle_fps:
                eng.set_target_fps(target_fps)
                _log(f"⚡ [PID {pid}] Đã hạ FPS xuống {target_fps} để tối ưu hóa CPU/GPU.")

            _log(f"🎉 [PID {pid}] ĐÃ HOÀN TẤT RA BÃI & {'OFFATTACK' if auto_offattack else 'ĐANG TRAIN TỰ ĐỘNG'} THÀNH CÔNG!")
            return True
        except Exception as e:
            _log(f"❌ [PID {pid}] Lỗi khi ra bãi: {e}")
            return False

    def launch_and_dispatch_single(
        self,
        acc: Dict[str, Any],
        spot_cfg: Optional[Dict[str, Any]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None
    ) -> Optional[int]:
        """Khởi chạy client, AutoLogin và tự động đưa ra bãi."""
        pid = self.launch_single_account(acc, on_log=on_log)
        if not pid:
            return None

        cfg = dict(self.spot_config)
        if spot_cfg:
            cfg.update(spot_cfg)

        m_name = acc.get("spot_map") or cfg.get("map", "arena")
        tx = int(acc.get("spot_x") if acc.get("spot_x") is not None else cfg.get("x", 125))
        ty = int(acc.get("spot_y") if acc.get("spot_y") is not None else cfg.get("y", 125))
        auto_h = bool(cfg.get("auto_helper", True))
        auto_off = bool(cfg.get("auto_offattack", False))
        off_delay = float(cfg.get("offattack_delay_sec", 60.0))
        throt = bool(cfg.get("throttle_fps", True))
        tfps = int(cfg.get("target_fps", 15))

        ok = self.dispatch_account_to_spot(
            pid=pid,
            map_name=m_name,
            target_x=tx,
            target_y=ty,
            enable_helper=auto_h,
            auto_offattack=auto_off,
            offattack_delay_sec=off_delay,
            throttle_fps=throt,
            target_fps=tfps,
            on_log=on_log,
            cancel_check=cancel_check
        )
        return pid if ok else None
