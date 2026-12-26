# Ultimate Vision Mobile — iPhone (iOS) & Android

## Cách 1: Cài trực tiếp lên iPhone & Android NGAY LẬP TỨC (Không cần build APK/IPA)
Mỗi máy tính chạy **Ultimate Vision** đã tích hợp sẵn máy chủ ứng dụng di động (PWA):
1. Mở **Ultimate Vision** trên PC, copy **Mã kết nối Internet** (ví dụ `xxxx.free.pinggy.net`) hoặc địa chỉ LAN (`192.168.1.x:19777`).
2. Trên **iPhone (Safari)** hoặc **Android (Chrome)**, mở đường dẫn:
   - Qua Internet (khác mạng): `https://<Mã-Internet>/mobile/`
   - Trong mạng LAN: `http://<IP-LAN>:19777/mobile/`
3. Bấm **Chia sẻ → Thêm vào Màn hình chính** (iOS) hoặc **Cài đặt ứng dụng** (Android) → xuất hiện biểu tượng **Ultimate Vision** như app cài sẵn, chạy toàn màn hình, hỗ trợ đầy đủ Trackpad, xoay 3D 3ds Max (`Alt + Chuột giữa`), bàn phím ảo và chép file 2 chiều.

## Cách 2: Đóng gói file cài gốc `.apk` (Android) & `.ipa` (iOS)
Thư mục `mobile_app/` chứa dự án **Capacitor** hoàn chỉnh kèm icon độ phân giải cao:
- **Xuất cả `.apk` và `.ipa` tự động trên Cloud (không cần máy Mac hay Android Studio)**:
  Đẩy thư mục dự án lên GitHub → vào tab **Actions** → chạy workflow `Build Ultimate Vision Mobile (Android APK & iOS IPA)` → tải trực tiếp 2 file `UltimateVision-Android.apk` và `UltimateVision-iOS-Unsigned.ipa` (cài lên iPhone qua Sideloadly / AltStore / TrollStore).
- **Build `.apk` trực tiếp trên máy Windows** (khi đã cài JDK 17 + Android Studio):
  Chạy `mobile_app\build_apk_local.bat`.
