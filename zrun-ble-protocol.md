# ZRun BLE Protocol Documentation

**App:** com.zijun.zrun v2.2.2
**Chipset:** JieLi (杰理科技) RCSP Protocol
**Transport:** Bluetooth Low Energy (BLE)

---

## 1. GATT Service Layout

| UUID | Role | Direction |
|------|------|-----------|
| `0000ae00-0000-1000-8000-00805f9b34fb` | Primary service | — |
| `0000ae01-0000-1000-8000-00805f9b34fb` | Write characteristic | App → Watch |
| `0000ae02-0000-1000-8000-00805f9b34fb` | Notify characteristic | Watch → App |
| `00002902-0000-1000-8000-00805f9b34fb` | CCCD (enable notifications) | App → Watch |

Classic Bluetooth profiles also supported:

| UUID | Profile |
|------|---------|
| `0000111e-0000-1000-8000-00805f9b34fb` | HFP (Hands-Free) |
| `0000110b-0000-1000-8000-00805f9b34fb` | A2DP (Audio) |
| `00001101-0000-1000-8000-00805f9b34fb` | SPP (Serial Port) |

---

## 2. BLE Advertisement Data

Devices are identified by the `0xFF` (manufacturer-specific) field in BLE advertisements. The custom data must be at least 10 bytes:

```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       1       Device shape tag
1       1       Device type tag
2       6       MAC address (6 bytes)
8       2       Project number (little-endian uint16)
```

### Device Shape Tags

| Byte | Hex | Shape |
|------|-----|-------|
| 108 | 0x6C | Square (方形) |
| 109 | 0x6D | Circle (圆形) |

### Device Type Tags

| Byte | Hex | Type |
|------|-----|------|
| 185 | 0xB9 | Watch (手表) |
| 176 | 0xB0 | Phone Case (手机壳) |
| 177 | 0xB1 | Alarm Clock (闹钟) |
| 178 | 0xB2 | Speaker (音响) |
| 179 | 0xB3 | Cyber Badge (吧唧) |

The **project number** (bytes 8-9) distinguishes specific models (e.g., E87) within each device type.

---

## 3. Command Frame Format

All communication over BLE uses a framed protocol. Every command sent or received follows this structure:

```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       1       Frame marker: 0xA2
1       1       Checksum (sum of payload bytes)
2       1       Flags (see below)
3       1       Command code
4       2       Payload length (little-endian uint16)
6       N       Payload data
6+N     1       Trailing checksum
```

### Flag Byte (offset 2)

```
Bit 7:      Direction        1 = request, 0 = response
Bits 6-4:   Sequence number  0-7, increments per transaction
Bit 3:      Reserved
Bit 2:      Chunked          1 = payload spans multiple packets
Bit 1:      ACK required     1 = receiver must acknowledge
Bit 0:      Reserved
```

### MTU and Fragmentation

| Parameter | Value |
|-----------|-------|
| BLE MTU minimum | 20 bytes |
| BLE MTU maximum | 509 bytes |

If a frame exceeds the current MTU, the chunked flag (bit 2) is set and the payload is split across multiple BLE writes. The receiver reassembles based on the sequence number.

---

## 4. Connection Flow

### 4.1 Scanning

- Scan duration: **8 seconds** (default timeout)
- Filters on `0xFF` manufacturer data to identify compatible devices
- Parses advertisement data to extract device type, shape, MAC, and project number

### 4.2 GATT Connection

```
1. Initiate GATT connection (timeout: 40 seconds)
2. Discover services → find service 0xAE00
3. Discover characteristics → find 0xAE01 (write) and 0xAE02 (notify)
4. Enable notifications on 0xAE02 via CCCD descriptor (0x2902)
5. Proceed to binding
```

### 4.3 Binding (Pairing)

The app sends a bind request to establish a session:

**Bind Request** — Command `0x60`:
```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       1       Flags (24-hour format, language)
1       6       Current timestamp (little-endian)
7       6       Current timestamp (duplicate)
```

**Bind Response** — Command `0x61`:
- Device acknowledges the bind with confirmation data

### 4.4 Retry Logic

| Level | Max Retries | Trigger |
|-------|-------------|---------|
| BLE connection (JieLi) | 5 | GATT connection failure |
| Classic BT pairing | 3 | Bond state failure |
| Auto-reconnect | Continuous | Unexpected disconnect |

### 4.5 Polling

After connection, the app polls the device every **2 seconds** via a foreground service coroutine to:
- Monitor connection state
- Trigger data synchronization
- Update UI with current status

### 4.6 Connection States

| Code | State |
|------|-------|
| 0 | Disconnected |
| 1 | Connecting |
| 2 | Connected |

---

## 5. Command Codes

### 5.1 Configuration Commands

| Code | Hex | Command |
|------|-----|---------|
| 96 | 0x60 | Bind request |
| 97 | 0x61 | Bind response |
| 98 | 0x62 | Unbind device |
| 3 | 0x03 | Set alarm clock |
| 4 | 0x04 | Set sedentary reminder |
| 5 | 0x05 | Set do-not-disturb |
| 7 | 0x07 | Set blood oxygen detection |
| 10 | 0x0A | Set heart rate alert |
| 11 | 0x0B | Set heart rate detection |

### 5.2 Data Sync Responses

| Code | Hex | Data Type |
|------|-----|-----------|
| 33 | 0x21 | Sync state |
| 34 | 0x22 | Step data |
| 35 | 0x23 | Sleep data |
| 36 | 0x24 | Heart rate data |
| 37 | 0x25 | Blood pressure data |
| 38 | 0x26 | Blood oxygen data |
| 39 | 0x27 | Battery level |

### 5.3 Notification Commands

| Code | Hex | Command |
|------|-----|---------|
| 65 | 0x41 | Send notification to device |
| 66 | 0x42 | Get notification types |
| 67 | 0x43 | Get notification state |

### 5.4 WeChat Integration

| Code | Hex | Command |
|------|-----|---------|
| 112 | 0x70 | Device requests info |
| 113 | 0x71 | App responds with info |
| 114 | 0x72 | App sends message |
| 115 | 0x73 | Device sends message |

### 5.5 Device Control

| Code | Hex | Command |
|------|-----|---------|
| 128 | 0x80 | Find device (beep) |
| 129 | 0x81 | Camera shutter control |
| 130 | 0x82 | Music control |
| 131 | 0x83 | Call control |

### 5.6 AI Features

| Code | Hex | Command |
|------|-----|---------|
| 232 | 0xE8 | AI dial commands |
| 225 | 0xE1 | AI voice stream |

---

## 6. Large File Transfer Protocol

Used for video dials, watch faces, and firmware updates. The device controls the transfer by requesting specific byte ranges (device-pull model).

### 6.1 Transfer Opcodes

| Opcode | Hex | Command | Direction |
|--------|-----|---------|-----------|
| 33 | 0x21 | NotifyPrepareEnv — negotiate MTU | App → Watch |
| 27 | 0x1B | StartLargeFileTransfer — begin session | App → Watch |
| 29 | 0x1D | LargeFileTransferOp — request data chunk | Watch → App |
| 28 | 0x1C | StopLargeFileTransfer — transfer complete | App → Watch |
| 30 | 0x1E | CancelLargeFileTransfer — abort | Either |
| 32 | 0x20 | LargeFileTransferGetName — query filename | Watch → App |

### 6.2 Transfer Flow

```
App                                    Watch
 │                                      │
 ├── NotifyPrepareEnv (0x21) ─────────► │
 │◄──────────────── MTU size response ──┤
 │                                      │
 ├── StartLargeFileTransfer (0x1B) ───► │
 │                                      │
 │◄── LargeFileTransferOp (0x1D) ──────┤  (offset=0, buffer_size=N)
 ├── Data chunks ─────────────────────► │
 │                                      │
 │◄── LargeFileTransferOp (0x1D) ──────┤  (offset=N, buffer_size=M)
 ├── Data chunks ─────────────────────► │
 │                                      │
 │         ... repeats until EOF ...    │
 │                                      │
 ├── StopLargeFileTransfer (0x1C) ────► │
 │                                      │
```

### 6.3 Data Chunk Format

Each BLE packet within a transfer:

```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       1       Sequence number (0-255)
1       N       Data payload (limited by negotiated MTU)
1+N     2       CRC16 (optional, device-dependent)
```

### 6.4 Device Request (LargeFileTransferOp)

When the watch requests data, it sends:

```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       4       File offset (little-endian uint32)
4       4       Buffer size requested (little-endian uint32)
```

The app reads the file from the given offset, splits into MTU-sized chunks, and sends them sequentially.

### 6.5 Transfer Parameters

| Parameter | Value |
|-----------|-------|
| Read chunk size | 2048 bytes (from file) |
| Min packet interval | 50 ms |
| Response timeout | 20 seconds |
| CRC | CRC16 per file + optional per packet |

---

## 7. Video Dial Upload

### 7.1 Video Conversion Pipeline

```
User selects MP4
       │
       ▼
Dual format conversion (RxFFmpeg)
  ├── MP4 (re-encoded)
  └── AVI
       │
       ▼
Watch face packaging (DialTool)
       │
       ▼
BLE large file transfer
       │
       ▼
Watch renders video dial
```

### 7.2 Video Encoding Parameters

| Resolution | Bitrate |
|------------|---------|
| ≥ 2K (2073600 px) | 8 Mbps |
| ≥ 720p (921600 px) | 5 Mbps |
| Below 720p | 2 Mbps |

Supported codecs: H.264, HEVC, VP8, VP9
Audio codec: AAC-LATM (bitrate adapts to source)

### 7.3 Video Dial File Format

The final file sent to the watch has three sections:

```
┌──────────────────────────────────────────────┐
│ FILE HEADER (27 bytes)                       │
│  Byte 0:     0x7D (magic marker)             │
│  Byte 1:     0xC2 (dial type = video = 12)   │
│  Bytes 2-3:  CRC16 of entire video data      │
│  Bytes 4-26: Reserved / metadata             │
├──────────────────────────────────────────────┤
│ VIDEO HEADER (8 bytes)                       │
│  Byte 0:     0x20 or 0x30 (compression flag) │
│  Byte 1:     0x56 ('V' = video marker)       │
│  Bytes 2-3:  Width (little-endian uint16)    │
│  Bytes 4-5:  Height (little-endian uint16)   │
│  Byte 6:     0x10                            │
│  Byte 7:     0x80                            │
├──────────────────────────────────────────────┤
│ VIDEO DATA                                   │
│  Raw encoded video stream (4KB read chunks)  │
└──────────────────────────────────────────────┘
```

### 7.4 Upload State Machine

```
IDLE ──► CONVERTING ──► PUSHING ──► SUCCESS
              │              │
              ▼              ▼
           FAILED         FAILED
```

**ConvertState:** IDLE → CONVERTING → SUCCESS/FAILED
**PushState:** IDLE → PUSHING → SUCCESS/FAILED

---

## 8. OTA Firmware Update

Uses a similar chunked transfer but with a different packet structure:

### 8.1 OTA Packet Format

```
Offset  Length  Description
──────  ──────  ─────────────────────────────────────
0       4       Chunk length (little-endian uint32)
4       4       File offset (little-endian uint32)
8       N       Firmware data (chunk)
```

### 8.2 OTA Flow

1. Device sends update request with maximum allowed chunk length
2. App sends next chunk (4K–20K range)
3. Device ACKs with offset for next chunk
4. Progress = offset / total_size * 100%
5. Final chunk triggers completion response

---

## 9. Bluetooth State Management

### 9.1 Broadcast Events

| Action | Meaning |
|--------|---------|
| `STATE_CHANGED` (state=10) | Bluetooth adapter OFF |
| `STATE_CHANGED` (state=12) | Bluetooth adapter ON |
| `BOND_STATE_CHANGED` (state=10) | Pairing failed → retry |
| `BOND_STATE_CHANGED` (state=11) | Pairing in progress |
| `BOND_STATE_CHANGED` (state=12) | Pairing successful |
| `ACL_CONNECTED` | Low-level BLE link established |
| `ACL_DISCONNECTED` | Low-level BLE link dropped |

### 9.2 Foreground Service

The app runs `AppService` as a foreground service with type `connectedDevice` to maintain the BLE connection in the background. The service:
- Initializes `AppBleManager` on creation
- Starts a 2-second polling coroutine
- Registers `BluetoothStateReceiver` for adapter state changes
- Handles reconnection automatically

---

## 10. Third-Party Integrations

| SDK | Purpose | Identifier |
|-----|---------|------------|
| JieLi RCSP | BLE protocol stack | Vendor ID: 1494 |
| Baidu Maps | Navigation to watch | API key: `aLvHQhX0MoZ4Zry1SrNtPyAkhxu9OgOy` |
| Google AdMob | Ads | App ID: `ca-app-pub-4366565240346802~1052708666` |
| WeChat SDK | Social integration | via `com.artillery.wechat` |
| RxFFmpeg | Video conversion | MP4/AVI encoding |
| ZXing | QR code scanning | Barcode library |

---

## 11. Key Source Files Reference

| Component | Package Path |
|-----------|-------------|
| BLE Manager | `com.zijun.zrun.core.manager.AppBleManager` |
| BLE Constants | `com.jieli.bluetooth_connect.constant.BluetoothConstant` |
| Command Codes | `com.qix.library.command.CommandCode` |
| Command Manager | `com.qix.library.sdk.BTCommandManager` |
| Device Types | `com.zijun.blelib.model.DeviceType` |
| Device Shapes | `com.zijun.blelib.model.DeviceShape` |
| Advertisement Parser | `j00` (obfuscated, default package) |
| Large File Transfer | `com.jieli.jl_rcsp.task.TransferTask` |
| Transfer Commands | `com.jieli.jl_rcsp.model.cmdHandler.LargeFileTransferCmdHandler` |
| Dial Packaging | `com.qix.library.sdk.DialTool` |
| Video Dial UI | `com.zijun.zrun.ui.device.dial.VideoDialActivity` |
| Video Dial Logic | `com.zijun.zrun.ui.device.dial.VideoDialViewModel` |
| Video Converter | `com.zijun.zrun.ui.video.VideoConverterActivity` |
| OTA Updates | `com.qix.library.sdk.UpdateManager` |
| App Service | `com.zijun.zrun.core.services.AppService` |
| BT State Receiver | `com.zijun.zrun.core.services.BluetoothStateReceiver` |
| Connect UI | `com.zijun.zrun.ui.device.connect.ConnectActivity` |
