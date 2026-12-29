Đây là bản **`BUILD_GUIDE.md`** chuyên nghiệp, đầy đủ và chi tiết nhất cho dự án **UiaCoin** của bạn. Bạn hãy dùng nội dung này dán vào file `BUILD_GUIDE.md` trong thư mục gốc của dự án.

---

```markdown
# UiaCoin - Hướng dẫn Đóng gói và Biên dịch

Tài liệu này hướng dẫn cách biên dịch mã nguồn, đóng gói ứng dụng và thiết lập môi trường đào coin cho hệ sinh thái **UiaCoin**.

## 1. Biên dịch Node (bitcoind & bitcoin-cli)

### Trên Linux (Ubuntu/Zorin/Debian)
1. Cài đặt các thư viện cần thiết:
   ```bash
   sudo apt update && sudo apt install -y build-essential cmake pkgconf python3 git libevent-dev libboost-dev libsqlite3-dev
   ```
2. Build core:
   ```bash
   cmake -B build -DBUILD_GUI=OFF -DENABLE_IPC=OFF -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF -DCMAKE_CXX_FLAGS_RELWITHDEBINFO="-O2 -g0"
   cmake --build build -j$(nproc)
   ```

### Trên macOS (Apple Silicon M1/M2/M3)
1. Cài đặt công cụ:
   ```bash
   xcode-select --install
   brew install cmake boost python@3.12
   ```
2. Build core (native arm64):
   ```bash
   cmake -B build -DBUILD_GUI=OFF -DENABLE_IPC=OFF -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF
   cmake --build build -j4
   ```

---

## 2. Đóng gói ứng dụng (UiaCoin App)

Ứng dụng UiaCoin bao gồm: Node ngầm, Ví web tích hợp, và Miner (CPU/GPU).

### Yêu cầu cài đặt
```bash
pip install pyinstaller pywebview pillow numpy pyopencl
```

### Đóng gói cho Windows
1. Build file thực thi `.exe` bằng PyInstaller:
   ```bash
   py -m PyInstaller --noconfirm --noconsole --name UiaCoin --icon=uiacoin.ico \
     --collect-all pyopencl \
     --add-binary "bitcoind.exe;." \
     --add-binary "bitcoin-cli.exe;." \
     --add-data "uiacoin.ico;." \
     uia_app_v2.py
   ```
2. Sử dụng **Inno Setup** để tạo file `UiaCoin-Setup-1.x.x.exe` từ thư mục `dist\UiaCoin\`.

### Đóng gói cho macOS (Apple Silicon)
1. Build ứng dụng:
   ```bash
   pyinstaller --noconfirm --windowed --name UiaCoin --icon=uiacoin.icns \
     --add-binary "build/bin/bitcoind:." \
     --add-binary "build/bin/bitcoin-cli:." \
     --add-data "uiacoin.icns:." \
     uia_app_mac.py
   ```
2. Ký số và nén DMG:
   ```bash
   codesign --force --deep --sign - dist/UiaCoin.app
   hdiutil create -volname "UiaCoin" -srcfolder dist -ov -format UDZO UiaCoin-1.0.x-arm64.dmg
   ```

---

## 3. Cấu hình mạng lưới (Seed Nodes)

Để máy mới tự kết nối vào mạng lưới mà không cần cấu hình IP thủ công, hãy sửa file `src/kernel/chainparams.cpp` hoặc file `uia_app_v2.py` (biến `DEFAULT_SEEDS`) với IP Public hoặc địa chỉ Tailscale của máy giữ sổ cái 24/7 (Seed Node).

**Cấu hình khuyến nghị trong `uiacoin.conf`:**
```ini
server=1
listen=1
port=29333
rpcport=29332
txindex=1
maxtipage=315360000
fallbackfee=0.0001
# Thêm IP Seed Node tại đây
addnode=113.191.48.100:29333
```

---

## 4. Thợ đào (Miner)
* **CPU Miner:** Sử dụng `uia_cpu_miner.py`. Hỗ trợ đa luồng, tự động nhận template từ node.
* **GPU Miner (NVIDIA/AMD):** Sử dụng `uia_gpu_miner.py` (yêu cầu cài `pyopencl`, `numpy`). Tự động phát hiện GPU và đào với hiệu suất cao qua chuẩn OpenCL.

*Lưu ý: Mọi giao dịch coinbase (thưởng đào) cần 100 block xác nhận để trở thành tiền khả dụng.*
```

---

### Mẹo nhỏ cho bạn:
* Bạn hãy tạo file `BUILD_GUIDE.md` mới bằng cách xóa hết nội dung cũ, paste nội dung này vào, rồi `git add .`, `git commit -m "Update BUILD_GUIDE.md"`, `git push`.
* Bây giờ bất cứ ai (hoặc chính bạn sau 6 tháng quên cách làm) chỉ cần mở file này ra là thấy **quy trình 3 bước chuẩn chỉnh** để hồi sinh hệ thống!