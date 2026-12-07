# HWID Launcher Project

Thư mục dự án hoàn chỉnh gồm mã nguồn C++, file thực thi đã biên dịch tĩnh, DLL tạo HWID theo Slot và giao diện Python quản lý đa tài khoản / đa màn hình.

## Cấu trúc thư mục
- `hwid_launcher.py`: Giao diện GUI & CLI Python (quản lý bảng Slot, kiểm tra HWID thực tế, chia lưới cửa sổ 2x2 / 3x2 / 3x3, đóng 1 hoặc nhiều tab).
- `run_gui.bat`: Nhấp đúp để mở nhanh giao diện GUI.
- `build.bat`: Biên dịch lại `src\hihi.cpp` thành `bin\HWIDTool.exe` bằng `g++ -static`.
- `src\hihi.cpp`: Mã nguồn C++ của công cụ Launcher & DLL Injector.
- `bin\HWIDTool.exe`: Injector x64 đã biên dịch tĩnh (không phụ thuộc DLL ngoài).
- `bin\HWIDTool_x64.dll`: DLL tạo HWID & bypass mutex cho game 64-bit.
- `bin\HWIDTool_x86.dll`: DLL tạo HWID & bypass mutex cho game 32-bit.

## Cách dùng nhanh
1. Chạy `run_gui.bat` (hoặc `python hwid_launcher.py`), nên chạy quyền **Administrator**.
2. Chọn **Target (Game EXE)** (nếu game 32-bit thì đổi `HWID DLL` sang `bin\HWIDTool_x86.dll`).
3. Chọn các Slot trong bảng (`Slot_01`, `Slot_02`, ...) rồi bấm **Mở Slot đã chọn** hoặc **Mở tất cả Slot**.
4. Dùng **Kiểm tra HWID** để xem `MachineGuid`, `HwProfileGuid`, `VolumeSerial` của từng Slot.
5. Dùng **2x2 / 3x2 / 3x3** hoặc **Xếp lưới (Cột x Hàng)** để sắp xếp các cửa sổ game vừa màn hình.
6. Dùng **Đóng Slot chọn** / **Đóng tất cả** để tắt các tab game đang chạy.
