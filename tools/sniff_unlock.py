#!/usr/bin/env python3
"""Sniff the button board TX during an unlock to capture the unlock sequence.
Connect UART RX to the button board TX line (tap only, don't disconnect it).
"""

import serial
import time
import json
import os

DEVICE = "/dev/ttyUSB0"
BAUD = 9600
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unlock_sniff.json")

ser = serial.Serial(DEVICE, baudrate=BAUD, timeout=0.5,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE)
ser.reset_input_buffer()

log = []
t0 = time.time()
last_hex = None

print(f"Sniffing {DEVICE} @ {BAUD}")
print(f"Connect to the BUTTON BOARD TX line.")
print(f"Hold the lock button to unlock, then Ctrl+C.\n")

try:
    while True:
        chunk = ser.read(256)
        if chunk:
            t = round(time.time() - t0, 3)
            h = chunk.hex()
            log.append({"t": t, "hex": h})
            if h != last_hex:
                last_hex = h
                # show all unique packet types in this chunk
                parts = h.split("aa55")
                pkts = set("aa55"+p for p in parts if p)
                print(f"  [{t:>7.1f}s]  {' | '.join(sorted(pkts))}", flush=True)
except KeyboardInterrupt:
    pass

ser.close()
with open(LOG_FILE, "w") as f:
    json.dump(log, f, indent=2)
print(f"\nSaved {len(log)} entries to {LOG_FILE}")
