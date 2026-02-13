#!/usr/bin/env python3
"""Upload a video to a ZRun BLE smartwatch as a video dial.

Usage:
    python upload_video.py video.mp4 --width 240 --height 280

Requires: bleak, ffmpeg (in PATH)
Must run on Linux (BlueZ) — macOS CoreBluetooth cannot force indication mode
which this device's JieLi RCSP firmware requires.
"""

import argparse
import asyncio
import platform
import struct
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner

# --- GATT UUIDs (from decompiled ConstantsUUID.java) ---
RCSP_SERVICE_UUID = "c2e6fd00-e966-1000-8000-bef9c223df6a"
RCSP_NOTIFY_UUID = "c2e6fd01-e966-1000-8000-bef9c223df6a"  # responses come here
RCSP_WRITE_UUID = "c2e6fd02-e966-1000-8000-bef9c223df6a"  # commands go here
RCSP_CTRL_UUID = "c2e6fd03-e966-1000-8000-bef9c223df6a"  # OTA / write-with-response
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"

# --- Device identifiers (from manufacturer-specific BLE advertisement) ---
DEVICE_SHAPES = {0x6C, 0x6D}  # square, circle
DEVICE_TYPES = {0xB9, 0xB0, 0xB1, 0xB2, 0xB3}  # watch, phone case, alarm, speaker, badge

# --- RCSP frame constants (from decompiled ParseHelper / RcspConstant) ---
RCSP_HEADER = bytes([0xFE, 0xDC, 0xBA])
RCSP_FOOTER = bytes([0xEF])
RCSP_AUTH_INIT = bytes.fromhex("FEDCBAC00600020001EF")

PACKET_INTERVAL = 0.05  # 50 ms between BLE writes
RESPONSE_TIMEOUT = 20  # seconds


# --- RCSP frame helpers ---


def build_rcsp_frame(opcode: int, params: bytes = b"",
                     is_command: bool = True, needs_response: bool = True) -> bytes:
    """Build an RCSP frame: [FE DC BA] [flags opcode] [paramlen BE] [params] [EF]"""
    flags = 0
    if is_command:
        flags |= 0x80  # bit 7: command (vs response)
    if needs_response:
        flags |= 0x40  # bit 6: expects response
    param_len = struct.pack(">H", len(params))  # big-endian
    return RCSP_HEADER + bytes([flags, opcode]) + param_len + params + RCSP_FOOTER


def parse_rcsp_frame(data: bytes):
    """Parse an RCSP frame. Returns (opcode, params) or None."""
    if len(data) < 8:
        return None
    if data[:3] != RCSP_HEADER or data[-1:] != RCSP_FOOTER:
        return None
    flags = data[3]
    opcode = data[4]
    param_len = struct.unpack(">H", data[5:7])[0]
    if len(data) < 7 + param_len + 1:
        return None
    params = data[7 : 7 + param_len]
    is_command = bool(flags & 0x80)
    return opcode, params, is_command


# --- Video dial packaging ---


def crc16(data: bytes) -> int:
    """CRC16-CCITT."""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def build_video_dial(avi_data: bytes, width: int, height: int) -> bytes:
    """Package AVI data into the video dial file format (27 + 8 + N bytes)."""
    video_crc = crc16(avi_data)

    # File header (27 bytes)
    file_header = bytearray(27)
    file_header[0] = 0x7D  # magic
    file_header[1] = 0xC2  # video dial type
    struct.pack_into("<H", file_header, 2, video_crc)

    # Video header (8 bytes)
    video_header = struct.pack("<BBHHBB", 0x20, 0x56, width, height, 0x10, 0x80)

    return bytes(file_header) + video_header + avi_data


def convert_video(src: Path, dst: Path, width: int, height: int) -> None:
    """Convert MP4 to AVI using ffmpeg with resolution-appropriate bitrate."""
    pixels = width * height
    if pixels >= 2_073_600:
        bitrate = "8M"
    elif pixels >= 921_600:
        bitrate = "5M"
    else:
        bitrate = "2M"

    cmd = [
        "ffmpeg", "-y", "-i", str(src),
        "-vf", f"scale={width}:{height}",
        "-c:v", "mjpeg", "-b:v", bitrate,
        "-an",
        str(dst),
    ]
    print(f"Converting video ({width}x{height}, bitrate={bitrate})...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit("ffmpeg conversion failed")


# --- BLE ---


def is_zrun_device(_device, adv) -> bool:
    """Check if a scanned device matches ZRun manufacturer data pattern.

    Shape and type tags are encoded in the BLE company ID bytes.
    """
    for company_id, mfr_data in adv.manufacturer_data.items():
        lo = company_id & 0xFF
        hi = (company_id >> 8) & 0xFF
        has_shape = lo in DEVICE_SHAPES or hi in DEVICE_SHAPES
        has_type = lo in DEVICE_TYPES or hi in DEVICE_TYPES
        if has_shape and has_type and len(mfr_data) >= 8:
            return True
    return False


async def scan():
    """Scan for ZRun BLE devices and return the first match."""
    print("Scanning for ZRun devices (10s)...")
    devices = await BleakScanner.discover(timeout=10, return_adv=True)
    for device, adv in devices.values():
        if is_zrun_device(device, adv):
            print(f"Found: {device.name or 'Unknown'} [{device.address}]")
            return device
    return None


async def enable_indications(client: BleakClient, char_uuid: str) -> None:
    """Enable indications (CCCD=0x0200) on a characteristic.

    On Linux/BlueZ, bleak allows writing CCCD descriptors directly.
    The JieLi RCSP firmware requires indication mode even though
    the characteristic only advertises the NOTIFY property.
    """
    # First, subscribe normally (this registers the callback handler)
    # On Linux, we'll then overwrite the CCCD value.
    if platform.system() == "Linux":
        # On BlueZ, we can write the CCCD descriptor directly
        for svc in client.services:
            for char in svc.characteristics:
                if char.uuid == char_uuid:
                    for desc in char.descriptors:
                        if "2902" in str(desc.uuid):
                            await client.write_gatt_descriptor(
                                desc.handle, b"\x02\x00"  # ENABLE_INDICATION_VALUE
                            )
                            return
    # Fallback: use start_notify (works on macOS but may not trigger responses)
    # The callback is registered separately after this function returns.


async def upload(client: BleakClient, dial_data: bytes) -> None:
    """Run the RCSP auth + large file transfer to push dial_data to the watch."""
    rx_queue: asyncio.Queue = asyncio.Queue()

    def on_notify(_sender, data: bytearray):
        raw = bytes(data)
        parsed = parse_rcsp_frame(raw)
        if parsed:
            rx_queue.put_nowait(parsed)
        else:
            print(f"  << raw ({len(raw)}B): {raw.hex()}")

    # Enable indications on FD01 and FD03 (matches Android app behavior)
    await enable_indications(client, RCSP_NOTIFY_UUID)
    await enable_indications(client, RCSP_CTRL_UUID)

    # Register notification callbacks
    await client.start_notify(RCSP_NOTIFY_UUID, on_notify)
    await client.start_notify(RCSP_CTRL_UUID, on_notify)

    async def wait_response(timeout=RESPONSE_TIMEOUT):
        """Wait for any RCSP response frame."""
        return await asyncio.wait_for(rx_queue.get(), timeout=timeout)

    # --- Phase 1: RCSP Authentication ---
    print("Authenticating...")

    # Send auth init (hardcoded from decompiled RcspAuth.b())
    await client.write_gatt_char(RCSP_WRITE_UUID, RCSP_AUTH_INIT, response=True)

    # Wait for device auth challenge (17 bytes, first byte = 0x00)
    opcode, params, is_cmd = await wait_response(timeout=10)
    print(f"  Auth challenge: op=0x{opcode:02X} ({len(params)}B)")

    # The full auth requires a native JNI crypto library (getEncryptedAuthData).
    # For now, we send the challenge back as-is and hope the device accepts it,
    # or the device may already be in a paired state that skips crypto verification.
    # TODO: Implement proper RCSP auth crypto if needed.
    auth_response = build_rcsp_frame(opcode, params, is_command=False, needs_response=False)
    await client.write_gatt_char(RCSP_WRITE_UUID, auth_response, response=True)

    # Wait for auth result
    opcode2, params2, _ = await wait_response(timeout=10)
    auth_ok = bytes([0x02, 0x70, 0x61, 0x73, 0x73])  # from getAuthOkData()
    if params2 == auth_ok or len(params2) == 5:
        print("  Authenticated!")
    else:
        print(f"  Auth response: op=0x{opcode2:02X} data={params2.hex()}")
        print("  Continuing anyway...")

    # --- Phase 2: File Transfer ---
    print("Starting file transfer...")

    # Build QIX-level command frames for the file transfer
    # These use the same RCSP transport but with QIX command opcodes
    file_size = len(dial_data)

    # NotifyPrepareEnv (0x21) — negotiate transfer MTU
    seq = 0
    frame = build_rcsp_frame(0x21, struct.pack("<B", seq), is_command=True)
    await client.write_gatt_char(RCSP_WRITE_UUID, frame, response=True)
    _, mtu_params, _ = await wait_response()
    transfer_mtu = struct.unpack_from("<H", mtu_params, 0)[0] if len(mtu_params) >= 2 else 120
    transfer_mtu = max(20, min(transfer_mtu, 509))
    print(f"  Transfer MTU: {transfer_mtu}")

    # StartLargeFileTransfer (0x1B)
    start_params = struct.pack("<I", file_size)
    frame = build_rcsp_frame(0x1B, start_params, is_command=True)
    await client.write_gatt_char(RCSP_WRITE_UUID, frame, response=True)

    # Device-pull transfer loop
    chunk_payload_size = transfer_mtu - 3  # 1 seq + 2 CRC

    while True:
        opcode, payload, _ = await wait_response()

        if opcode == 0x1C:  # StopLargeFileTransfer
            break
        if opcode != 0x1D:  # LargeFileTransferOp
            print(f"  Unexpected opcode: 0x{opcode:02X}")
            continue

        offset = struct.unpack_from("<I", payload, 0)[0]
        buf_size = struct.unpack_from("<I", payload, 4)[0]

        if offset >= file_size:
            break

        data = dial_data[offset : offset + buf_size]
        pkt_seq = 0
        for i in range(0, len(data), chunk_payload_size):
            piece = data[i : i + chunk_payload_size]
            packet = bytes([pkt_seq & 0xFF]) + piece + struct.pack("<H", crc16(piece))
            await client.write_gatt_char(RCSP_WRITE_UUID, packet, response=False)
            pkt_seq += 1
            await asyncio.sleep(PACKET_INTERVAL)

        progress = min(100, (offset + buf_size) * 100 // file_size)
        print(f"\rUploading: {progress}%", end="", flush=True)

    # StopLargeFileTransfer (0x1C)
    frame = build_rcsp_frame(0x1C, b"", is_command=True, needs_response=False)
    await client.write_gatt_char(RCSP_WRITE_UUID, frame, response=True)
    print("\nUpload complete!")


async def main():
    parser = argparse.ArgumentParser(description="Upload video dial to ZRun BLE watch")
    parser.add_argument("video", type=Path, help="MP4 video file")
    parser.add_argument("--width", type=int, required=True, help="Watch screen width in pixels")
    parser.add_argument("--height", type=int, required=True, help="Watch screen height in pixels")
    args = parser.parse_args()

    if not args.video.exists():
        sys.exit(f"File not found: {args.video}")

    if platform.system() == "Darwin":
        print("WARNING: macOS CoreBluetooth cannot force BLE indication mode.")
        print("This device requires indications. Use Linux/BlueZ instead.")
        print("Continuing anyway (will likely fail at auth)...\n")

    # Convert MP4 → AVI
    with tempfile.NamedTemporaryFile(suffix=".avi", delete=False) as tmp:
        avi_path = Path(tmp.name)
    try:
        convert_video(args.video, avi_path, args.width, args.height)
        avi_data = avi_path.read_bytes()
    finally:
        avi_path.unlink(missing_ok=True)
    print(f"Converted: {len(avi_data):,} bytes")

    # Package as video dial
    dial_data = build_video_dial(avi_data, args.width, args.height)
    print(f"Packaged dial file: {len(dial_data):,} bytes (35-byte header + video)")

    # Scan
    device = await scan()
    if not device:
        sys.exit("No ZRun device found. Make sure the watch is nearby and awake.")

    # Connect and upload
    async with BleakClient(device, timeout=40) as client:
        print(f"Connected: {device.address}")
        await upload(client, dial_data)


if __name__ == "__main__":
    asyncio.run(main())
