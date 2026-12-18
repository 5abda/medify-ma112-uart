#!/usr/bin/env python3
"""Cycle through baud rates on /dev/ttyUSB0, saving captured data for analysis."""

import serial
import json
import sys
import time
import os

DEVICE = "/dev/ttyUSB0"
WAIT_SECONDS = 6
OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "baud_results.json")

BAUD_RATES = [
    9600, 115200, 57600, 38400, 19200, 4800, 2400, 1200,
    230400, 460800, 921600, 1000000, 1500000, 2000000, 3000000,
    300, 600, 1800, 14400, 28800, 76800, 128000, 153600, 256000,
    500000, 576000,
]

results = []

print(f"Device: {DEVICE}")
print(f"Listening {WAIT_SECONDS}s at each baud rate.")
print(f"Results saved to: {OUTPUT_FILE}")
print(f"\nSend data from your UART device at each baud rate.")
print(f"Press Ctrl+C to stop early (results so far will be saved).\n")
print("=" * 60)

try:
    for i, baud in enumerate(BAUD_RATES, 1):
        print(f"\n[{i}/{len(BAUD_RATES)}]  Baud: {baud}  —  send data now...", flush=True)
        try:
            ser = serial.Serial(
                DEVICE, baudrate=baud, timeout=1,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
            )
            ser.reset_input_buffer()

            all_data = b""
            end_time = time.time() + WAIT_SECONDS
            while time.time() < end_time:
                chunk = ser.read(256)
                if chunk:
                    all_data += chunk
            ser.close()

            if all_data:
                printable = sum(1 for b in all_data if 0x20 <= b <= 0x7E or b in (0x0A, 0x0D, 0x09))
                ratio = printable / len(all_data)
                marker = "  <<<< LOOKS GOOD" if ratio > 0.8 else ""
                text = all_data.decode('ascii', errors='replace')
                preview = text[:120].replace('\r', '\\r').replace('\n', '\\n')
                print(f"  {len(all_data)} bytes, {ratio:.0%} printable{marker}")
                print(f"  Text: {preview}")
                results.append({
                    "baud": baud,
                    "bytes": len(all_data),
                    "printable_ratio": round(ratio, 4),
                    "hex": all_data.hex(),
                    "text": all_data.decode('ascii', errors='replace'),
                })
            else:
                print(f"  (no data)")
                results.append({"baud": baud, "bytes": 0, "printable_ratio": 0, "hex": "", "text": ""})

        except serial.SerialException as e:
            print(f"  Error: {e}")
            results.append({"baud": baud, "bytes": 0, "error": str(e), "hex": "", "text": ""})

except KeyboardInterrupt:
    print("\n\nStopped early.")

with open(OUTPUT_FILE, "w") as f:
    json.dump(results, f, indent=2)

print(f"\n{'=' * 60}")
print(f"Done. Results saved to:\n  {OUTPUT_FILE}")
