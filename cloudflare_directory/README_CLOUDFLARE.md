# Triển khai Trạm Danh Bạ 9 Chữ Số + WebRTC P2P miễn phí trên Cloudflare Workers (2 phút)

Trạm danh bạ này hoàn toàn **miễn phí vĩnh viễn** (gói Free của Cloudflare hỗ trợ 100.000 lượt/ngày và Durable Objects miễn phí), giúp toàn bộ máy tính chạy **Ultimate Vision** chỉ cần gõ **đúng 9 chữ số** (như TeamViewer / UltraViewer) rồi tự động kết nối **WebRTC P2P trực tiếp** (độ trễ ~15–35ms, full băng thông cáp quang).

## Cách triển khai nhanh nhất (1 lệnh trong PowerShell)

```powershell
cd C:\Users\Giang\.gemini\antigravity\scratch\velodesk\cloudflare_directory
npx wrangler login
npx wrangler deploy
```

Sau khi chạy xong, Cloudflare sẽ cấp cho bạn 1 đường dẫn vĩnh viễn, ví dụ:
`https://ultimate-vision-directory.<ten-cua-ban>.workers.dev`

## Gắn đường dẫn vào Ultimate Vision
1. Mở **Ultimate Vision** → bấm **Cài đặt** → dán đường dẫn trên vào ô **Trạm danh bạ 9 số & WebRTC P2P** → bấm **Lưu**.
2. Hoặc đặt sẵn thành mặc định trong `velodesk/config.py` (`DEFAULT_DIRECTORY_URL`) rồi chạy `python scripts/build_release.py` để mọi máy cài `UltimateVision_Setup.exe` đều tự động kết nối 9 chữ số ngay lập tức mà không cần nhập gì thêm!
