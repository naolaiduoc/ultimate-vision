# Ultimate Vision 2.0 — Điều khiển máy tính từ xa qua Internet & LAN

**Ultimate Vision** là ứng dụng điều khiển máy tính từ xa tối ưu độ trễ thấp, hiển thị sắc nét vượt rào cản chênh lệch GPU (chuyên trị **3ds Max, Blender, AutoCAD, Maya**), giao diện màu sáng tinh tế, chép file 2 chiều và kết nối xuyên Internet không cần chung mạng LAN.

## Bộ cài đặt gọn gàng cho máy tính khác

Thư mục `release\` chứa sẵn 2 phiên bản đóng gói độc lập (không cần cài Python):

1. **`release\UltimateVision_Setup.exe`** *(Khuyên dùng)*:
   - File cài đặt duy nhất — gửi sang máy khác, nháy đúp, bấm **Cài đặt ngay**.
   - Tự cài vào `%LOCALAPPDATA%\Programs\UltimateVision` (không cần quyền Admin), tạo sẵn biểu tượng **Ultimate Vision** trên Desktop & Start Menu, có mục gỡ cài đặt trong Windows Settings.
2. **`release\UltimateVision_Portable\UltimateVision.exe`**:
   - Bản chạy trực tiếp không cần cài đặt — chép thư mục sang máy khác và nháy đúp `UltimateVision.exe`.

## Tính năng nổi bật

- **Kết nối qua Internet (không cần chung mạng LAN)**: Tự động mở đường hầm mã hóa TLS (`wss://`) tích hợp sẵn ngay khi mở ứng dụng — chỉ cần gửi **Mã kết nối Internet** + **Mật khẩu** là kết nối được từ bất kỳ đâu. Vẫn hỗ trợ thêm **IP LAN trực tiếp** (<2ms) và **ID Relay 9 số**.
- **Chép / chuyển file 2 chiều giữa 2 máy**: Mở bảng **Chép File** ngay trong phiên điều khiển để duyệt ổ đĩa máy đối tác, tải file từ máy đối tác về máy mình, hoặc gửi/kéo-thả file lên bất kỳ thư mục nào trên máy đối tác.
- **Lưu danh bạ IP & máy đã kết nối**: Tự động lưu lịch sử IP/Mã Internet kèm tên gợi nhớ, hỗ trợ ghim lên đầu và xóa dễ dàng.
- **Tự tạo mật khẩu riêng cố định**: Đặt mật khẩu cá nhân ngay trên màn hình chính (dùng song song với mật khẩu phiên ngẫu nhiên).
- **Vượt rào cản chênh lệch GPU & 3ds Max**: DXGI-BGRA 60 FPS đa GPU, NVENC zero-latency (~6.8ms trên 1440p), tự động làm nét CAD 4:4:4 khi dừng chuột, chế độ khóa chuột 3D Relative (`Alt + Chuột giữa`) và tự động bảo vệ máy điều khiển GPU yếu.
