#!/usr/bin/env python3
"""Test minimum button press duration the main board accepts."""

import serial
import threading
import time
import sys

DEVICE = "/dev/ttyUSB0"
BAUD = 9600
IDLE_PKT = bytes([0xAA, 0x55, 0x00, 0xFF])

def make_packet(b):
    return bytes([0xAA, 0x55, b, (0xAA + 0x55 + b) & 0xFF])

current_send = IDLE_PKT
send_lock = threading.Lock()
t0 = time.time()

latest_pkt = None
state_changed = threading.Event()
last_state_key = None

def elapsed():
    return round(time.time() - t0, 3)

def set_send(pkt):
    global current_send
    with send_lock:
        current_send = pkt

def reader_thread(ser):
    global last_state_key, latest_pkt
    buf = b""
    while True:
        try:
            chunk = ser.read(256)
            if not chunk: continue
            buf += chunk
            while b'\xaa\x55' in buf:
                idx = buf.index(b'\xaa\x55')
                buf = buf[idx:]
                if len(buf) < 7: break
                pkt = buf[:7]
                buf = buf[7:]
                latest_pkt = pkt
                key = (pkt[2], pkt[3] & 0xFE)
                if key != last_state_key:
                    last_state_key = key
                    print(f"    [{elapsed():>7.1f}s]  << {pkt.hex()}", flush=True)
                    state_changed.set()
        except Exception:
            break

def writer_thread(ser):
    while True:
        try:
            with send_lock:
                pkt = current_send
            ser.write(pkt)
            time.sleep(0.05)
        except Exception:
            break

def press_timed(name, byte_val, hold_ms):
    """Press a button for exact milliseconds, return whether state changed."""
    state_changed.clear()
    t_start = time.time()
    set_send(make_packet(byte_val))
    time.sleep(hold_ms / 1000.0)
    set_send(make_packet(0x80 | byte_val))
    time.sleep(0.05)
    set_send(IDLE_PKT)
    # wait up to 2s for a response
    changed = state_changed.wait(timeout=2.0)
    t_resp = time.time() - t_start if changed else None
    return changed, t_resp

def main():
    ser = serial.Serial(DEVICE, baudrate=BAUD, timeout=0.2,
                        bytesize=serial.EIGHTBITS,
                        parity=serial.PARITY_NONE,
                        stopbits=serial.STOPBITS_ONE)
    ser.reset_input_buffer()
    threading.Thread(target=reader_thread, args=(ser,), daemon=True).start()
    threading.Thread(target=writer_thread, args=(ser,), daemon=True).start()

    print("=== Button Timing Test ===\n")
    time.sleep(8)
    print("Boot complete.\n")

    # Ensure powered on
    state_changed.clear()
    print("Power on (300ms hold)...")
    ok, rt = press_timed("power", 0x04, 300)
    if ok:
        print(f"  Response in {rt*1000:.0f}ms")
    time.sleep(2)

    # Test fan press at decreasing hold durations
    hold_times = [300, 200, 150, 100, 75, 50, 30, 20, 10]

    print(f"\n{'Hold(ms)':>10}  {'Result':>10}  {'Response(ms)':>14}")
    print("-" * 40)

    for ms in hold_times:
        time.sleep(1.5)  # gap between presses
        ok, rt = press_timed("fan", 0x01, ms)
        resp_str = f"{rt*1000:.0f}ms" if rt else "-"
        status = "ACCEPTED" if ok else "IGNORED"
        print(f"{ms:>10}  {status:>10}  {resp_str:>14}")

    # Also test response latency: how fast does the board respond after accepting?
    print(f"\n--- Response latency test (200ms hold, 10 presses) ---")
    print(f"{'Press#':>8}  {'Latency(ms)':>14}")
    print("-" * 25)
    latencies = []
    for i in range(10):
        time.sleep(1.5)
        ok, rt = press_timed("fan", 0x01, 200)
        if ok and rt:
            lat = rt * 1000
            latencies.append(lat)
            print(f"{i+1:>8}  {lat:>14.0f}")

    if latencies:
        print(f"\n  Avg latency: {sum(latencies)/len(latencies):.0f}ms")
        print(f"  Min: {min(latencies):.0f}ms  Max: {max(latencies):.0f}ms")

    # Power off
    time.sleep(1)
    press_timed("power", 0x04, 200)
    time.sleep(1)

    ser.close()
    print("\n=== Done ===")

if __name__ == "__main__":
    main()
