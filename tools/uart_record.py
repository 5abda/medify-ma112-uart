#!/usr/bin/env python3
"""Record UART packets with labels for button presses."""

import serial
import json
import time
import threading
import sys
import os

DEVICE = "/dev/ttyUSB0"
BAUD = 9600
OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uart_capture.json")

sessions = []
current_label = None
current_packets = []
recording = False
lock = threading.Lock()

def parse_packets(raw):
    """Split raw bytes on AA 55 sync headers into packets."""
    packets = []
    data = raw.hex()
    parts = data.split("aa55")
    for p in parts:
        if p:
            packets.append("aa55" + p)
    return packets

def reader_thread(ser):
    global recording, current_packets
    buf = b""
    while True:
        try:
            chunk = ser.read(256)
            if chunk and recording:
                with lock:
                    current_packets.append({
                        "time": round(time.time(), 4),
                        "hex": chunk.hex()
                    })
                    # live preview
                    pkts = parse_packets(chunk)
                    for p in pkts:
                        sys.stdout.write(f"  >> {p}\n")
                    sys.stdout.flush()
        except Exception:
            break

def main():
    global current_label, current_packets, recording, sessions

    ser = serial.Serial(DEVICE, baudrate=BAUD, timeout=0.5,
                        bytesize=serial.EIGHTBITS,
                        parity=serial.PARITY_NONE,
                        stopbits=serial.STOPBITS_ONE)
    ser.reset_input_buffer()

    t = threading.Thread(target=reader_thread, args=(ser,), daemon=True)
    t.start()

    print(f"UART Recorder — {DEVICE} @ {BAUD}")
    print(f"Results will be saved to: {OUTPUT}")
    print()
    print("Commands:")
    print("  Type a label and press Enter to start recording (e.g. 'power')")
    print("  Press Enter with no label to stop current recording")
    print("  Type 'q' to quit and save")
    print("=" * 50)

    try:
        while True:
            if recording:
                prompt = f"[recording: {current_label}] Enter to stop > "
            else:
                prompt = "Label (or 'q' to quit) > "

            line = input(prompt).strip()

            if line.lower() == 'q':
                if recording:
                    with lock:
                        sessions.append({
                            "label": current_label,
                            "packets": list(current_packets)
                        })
                        recording = False
                break

            if recording and line == "":
                # stop recording
                with lock:
                    sessions.append({
                        "label": current_label,
                        "packets": list(current_packets)
                    })
                    recording = False
                    current_packets = []
                print(f"  Stopped. {len(sessions[-1]['packets'])} chunks captured for '{current_label}'")
                print()

            elif not recording and line:
                # start recording with this label
                with lock:
                    current_label = line
                    current_packets = []
                    ser.reset_input_buffer()
                    recording = True
                print(f"  Recording '{line}'... press the button now, then Enter to stop")

            elif recording and line:
                # new label while recording — save current, start new
                with lock:
                    sessions.append({
                        "label": current_label,
                        "packets": list(current_packets)
                    })
                    print(f"  Saved '{current_label}' ({len(current_packets)} chunks)")
                    current_label = line
                    current_packets = []
                    ser.reset_input_buffer()
                print(f"  Now recording '{line}'... press the button, then Enter to stop")

    except (KeyboardInterrupt, EOFError):
        if recording:
            with lock:
                sessions.append({
                    "label": current_label,
                    "packets": list(current_packets)
                })

    ser.close()

    with open(OUTPUT, "w") as f:
        json.dump(sessions, f, indent=2)

    print(f"\nSaved {len(sessions)} recordings to:\n  {OUTPUT}")

if __name__ == "__main__":
    main()
