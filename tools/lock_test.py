#!/usr/bin/env python3
"""Focused lock/unlock test with state awareness."""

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
pkt_event = threading.Event()

def elapsed():
    return round(time.time() - t0, 3)

def set_send(pkt):
    global current_send
    with send_lock:
        current_send = pkt

def decode(pkt):
    if len(pkt) < 7: return pkt.hex(), {}
    s, m = pkt[2], pkt[3]
    info = {}
    info['standby'] = (s == 0x00)
    info['lock'] = bool(m & 0x01)
    info['sleep'] = bool(m & 0x80)
    fan = {0x48:"Fan1",0x42:"Fan2",0x40:"Fan3",0x50:"Fan4"}.get(s & 0x58, "?")
    tmr = {0x02:"off",0x0A:"1h",0x12:"2h",0x22:"4h",0x42:"8h"}.get(m & 0x7E, "?")
    info['fan'] = fan
    info['timer'] = tmr
    info['ion'] = bool(s & 0x20)
    state = "STANDBY" if info['standby'] else "ON"
    parts = [state]
    if not info['standby']:
        parts.append(fan)
    if info['lock']: parts.append("LOCKED")
    if info['ion']: parts.append("ION")
    if info['sleep']: parts.append("SLEEP")
    if not info['standby']: parts.append(f"T-{tmr}")
    label = ', '.join(parts)
    return f"{pkt.hex()} [{label}]", info

last_state_key = None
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
                pkt_event.set()
                key = (pkt[2], pkt[3] & 0xFE)
                if key != last_state_key:
                    last_state_key = key
                    label, _ = decode(pkt)
                    print(f"    [{elapsed():>7.1f}s]  << {label}", flush=True)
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

def get_state():
    """Wait for a packet and return decoded info."""
    pkt_event.clear()
    pkt_event.wait(timeout=3)
    if latest_pkt and len(latest_pkt) >= 7:
        _, info = decode(latest_pkt)
        return info
    return None

def press(name, byte_val, hold=0.3):
    print(f"\n  [{elapsed():>7.1f}s]  >> {name}", flush=True)
    set_send(make_packet(byte_val))
    time.sleep(hold)
    set_send(make_packet(0x80 | byte_val))
    time.sleep(0.1)
    set_send(IDLE_PKT)
    time.sleep(1.5)

def wait(s, label=""):
    if label: print(f"  [{elapsed():>7.1f}s]  ... {label}", flush=True)
    time.sleep(s)

def hold_lock(duration):
    print(f"\n  [{elapsed():>7.1f}s]  >> HOLD lock {duration}s", flush=True)
    set_send(make_packet(0x20))
    for r in range(duration, 0, -1):
        sys.stdout.write(f"\r    {r}s...  ")
        sys.stdout.flush()
        time.sleep(1)
    set_send(make_packet(0xA0))
    time.sleep(0.2)
    set_send(IDLE_PKT)
    print()

def main():
    ser = serial.Serial(DEVICE, baudrate=BAUD, timeout=0.2,
                        bytesize=serial.EIGHTBITS,
                        parity=serial.PARITY_NONE,
                        stopbits=serial.STOPBITS_ONE)
    ser.reset_input_buffer()
    threading.Thread(target=reader_thread, args=(ser,), daemon=True).start()
    threading.Thread(target=writer_thread, args=(ser,), daemon=True).start()

    print("=== Lock/Unlock Test (state-aware) ===\n")
    wait(8, "boot settle")

    # Check state and ensure powered on
    state = get_state()
    if state and state['standby']:
        print("  Unit is in standby, powering on...")
        press("power", 0x04)
        wait(2)
    else:
        print("  Unit is already ON.")
        wait(1)

    # Confirm ON state, record baseline fan
    state = get_state()
    base_fan = state['fan'] if state else '?'
    print(f"  Baseline: fan={base_fan}, lock={state['lock'] if state else '?'}")

    # Verify fan works (unlocked)
    print("\n  --- Verify buttons work before lock ---")
    press("fan", 0x01)
    wait(1)
    state = get_state()
    fan_after = state['fan'] if state else '?'
    print(f"  Fan changed: {base_fan} -> {fan_after}  {'OK' if fan_after != base_fan else 'FAIL'}")

    # LOCK: cooldown then 4s hold
    print("\n  --- Locking (5s cooldown + 4s hold) ---")
    wait(5, "cooldown")
    hold_lock(4)
    wait(3, "settle")
    state = get_state()
    print(f"  Lock state: {state['lock'] if state else '?'}")

    # Verify fan blocked
    print("\n  --- Verify buttons blocked while locked ---")
    fan_before = state['fan'] if state else '?'
    press("fan", 0x01)
    wait(2)
    state = get_state()
    fan_after = state['fan'] if state else '?'
    blocked = (fan_after == fan_before)
    print(f"  Fan: {fan_before} -> {fan_after}  {'BLOCKED (good)' if blocked else 'NOT BLOCKED (unexpected)'}")

    # UNLOCK: cooldown then 35s hold
    print("\n  --- Unlocking (5s cooldown + 35s hold) ---")
    wait(5, "cooldown")
    hold_lock(35)
    wait(3, "settle")
    state = get_state()
    print(f"  Lock state: {state['lock'] if state else '?'}")

    # Verify fan works again
    print("\n  --- Verify buttons work after unlock ---")
    fan_before = state['fan'] if state else '?'
    press("fan", 0x01)
    wait(2)
    state = get_state()
    fan_after = state['fan'] if state else '?'
    unblocked = (fan_after != fan_before)
    print(f"  Fan: {fan_before} -> {fan_after}  {'WORKS (good)' if unblocked else 'STILL BLOCKED (fail)'}")

    # Power off
    press("power", 0x04)
    wait(2)

    ser.close()
    print("\n=== Done ===")

if __name__ == "__main__":
    main()
