# Medify Air MA-112 UART Protocol

Reverse-engineered UART protocol for the Medify Air MA-112 air purifier. This project documents the serial communication between the touch panel board and the main control board, and provides a GTK3 GUI app to control the purifier directly over UART — bypassing the touch panel entirely.

![Medify Air MA-112](pictures/)

## Hardware

### Overview

The MA-112 has a two-board architecture connected via UART:

1. **Main Control Board** — SinOne SC92F8363BM microcontroller. Owns all purifier logic (fan motor control, timer countdown, ionizer, child lock state). Sends LED state packets back to the touch panel.
2. **Touch Panel Board** — BYD BF7612CM20 capacitive touch controller. A dumb input device: sends raw button press/release events, receives LED commands to display. Has no state of its own.

### Main Board Connectors

| Connector | Type | Pins / Notes |
|-----------|------|-------------|
| Magnetic control (x3) | Populated | 3 connectors for magnetic control — purpose unknown for an air purifier, possibly hall sensors or relay coils |
| Touch panel UART | Populated | Communication with the touch board (UART TX/RX) |
| Smoke | Populated | 3-pin connector labeled "SMOKE" — likely a particle/smoke sensor input |
| Power board | Populated | 10-pin: `12V`, `GND`, `5V`, `GND`, `BUZ`, `VSP`, `ION`, `FG`, `PC`, `BUZCTR` |
| WiFi (unpopulated) | 4-pin header | `VCC`, `GND`, `TXD`, `RXD` — untested, likely for an ESP module WiFi variant |
| CN10 (unpopulated) | 6-pin header | Unknown purpose |

### Power Board Connector Pinout

| Pin | Function |
|-----|----------|
| 12V | Motor / high-power supply |
| GND | Ground (x2) |
| 5V | Logic supply |
| BUZ | Buzzer drive |
| VSP | Variable speed (fan motor PWM) |
| ION | Ionizer control |
| FG | Fan tachometer (frequency generator) |
| PC | Unknown (power control?) |
| BUZCTR | Buzzer control |

### Touch Panel

6 capacitive touch buttons controlling: Power, Fan Speed, Sleep, Ionizer, Timer, Child Lock.

LED indicators on the panel:
- Power LED (dim when standby, bright when on)
- Fan speed LEDs (4 LEDs: speeds 1-4)
- Timer LEDs (4 LEDs: 1h, 2h, 4h, 8h)
- Sleep LED
- Ionizer LED
- Child lock LED (blinks when locked)

## UART Protocol

**9600 baud, 8N1** — determined by scanning standard baud rates and analyzing byte patterns.

### Touch Panel → Main Board (Button Commands)

4-byte packets:

```
AA 55 [CMD] [CHECKSUM]
```

Checksum = `(0xAA + 0x55 + CMD) & 0xFF`

#### Button Press Codes

| Button | Press CMD | Release CMD | Notes |
|--------|-----------|-------------|-------|
| Fan Speed | `0x01` | `0x81` | Cycles through speeds 1→2→3→4→1 |
| Sleep | `0x02` | `0x82` | Toggle sleep mode |
| Power | `0x04` | `0x84` | Toggle on/off |
| Ionizer | `0x08` | `0x88` | Toggle ionizer |
| Timer | `0x10` | `0x90` | Cycles off→1h→2h→4h→8h→off |
| Child Lock | `0x20` | `0xA0` | Hold to activate (see below) |
| Idle | `0x00` | — | Heartbeat, sent every ~50ms |

Release codes are `0x80 | press_code`. The idle heartbeat `AA 55 00 FF` is sent continuously between button events.

#### Packet Examples

```
AA 55 04 03  — Power button press (0xAA+0x55+0x04 = 0x103, &0xFF = 0x03)
AA 55 84 83  — Power button release
AA 55 00 FF  — Idle heartbeat (0xAA+0x55+0x00 = 0xFF)
```

### Main Board → Touch Panel (LED State)

7-byte packets:

```
AA 55 [STATUS] [MODE] 00 00 [CHECKSUM]
```

Checksum = `(sum of bytes 0-5) & 0xFF`

#### Status Byte

| Bits | Value | Meaning |
|------|-------|---------|
| Full byte | `0x00` | Standby (unit off) |
| Full byte | `0x7F` | Boot LED test (all LEDs on, transient) |
| Bit 5 | `0x20` | Ionizer on |
| Remaining bits | See fan map | Fan speed indicator |

**Fan speed** (status byte with bit 5 masked off):

| Status & 0xDF | Fan Speed |
|---------------|-----------|
| `0x50` | 1 |
| `0x48` | 2 |
| `0x42` | 3 |
| `0x40` | 4 |

With ionizer on, add `0x20` (e.g., fan 1 + ionizer = `0x70`).

#### Mode Byte

| Bits | Mask | Values |
|------|------|--------|
| Bit 0 | `0x01` | Child lock (1 = locked) |
| Bits 3-6 | `0x78` | Timer setting |
| Bit 7 | `0x80` | Sleep mode |

**Timer** (mode byte & 0x78):

| Mode & 0x78 | Timer |
|-------------|-------|
| `0x00` | Off |
| `0x08` | 1 hour |
| `0x10` | 2 hours |
| `0x20` | 4 hours |
| `0x40` | 8 hours |

#### Boot Sequence

When the unit is first powered (plugged in):

1. Idle heartbeats `AA 55 00 FF` while main board initializes
2. `AA 55 7F 7F 00 00 FD` — All LEDs on (self-test, ~1.5s)
3. `AA 55 00 82 00 00 81` — Standby state (power LED dim)

#### State Packet Examples

```
AA 55 50 02 00 00 51  — On, Fan 1, no timer, no extras
AA 55 48 0A 00 00 55  — On, Fan 2, Timer 1h
AA 55 70 02 00 00 71  — On, Fan 1, Ionizer on (0x50|0x20=0x70)
AA 55 42 42 00 00 83  — On, Fan 3, Timer 8h
AA 55 50 83 00 00 D2  — On, Fan 1, Sleep, Lock
AA 55 00 82 00 00 81  — Standby
```

### Child Lock

The child lock has special hold-duration requirements — it is not a simple toggle.

| Action | Method | Duration |
|--------|--------|----------|
| **Lock** | Hold lock button | 4 seconds |
| **Unlock** | Idle cooldown, then hold | 5s idle + 35s hold |

**Lock state indication**: The main board alternates the mode byte's bit 0 (e.g., `0x02`/`0x03`) to create a blinking lock LED effect.

**Important behaviors**:
- There is a **mandatory cooldown** of ~5 seconds of idle before the board accepts another lock press
- Lock does **not persist** across power cycles — unplugging resets it
- Pressing lock too soon after a previous lock/unlock attempt is silently ignored

### Timing

- Idle heartbeat interval: ~50ms
- Minimum effective button press: ~10ms (even very short presses register)
- Main board response latency: ~300-500ms after button press
- Button command spacing for sequential commands: 400ms works reliably

## Control GUI

`control_gui.py` — A GTK3 application that replaces the touch panel, sending commands to and receiving state from the main board over a USB-UART adapter.

### Features

- Visual LED panel mirroring the physical touch panel
- Direct fan speed selection (click any speed 1-4, auto-cycles to target)
- One-click lock (4s auto-hold) and unlock (5s cooldown + 35s auto-hold)
- Live packet logging with TX/RX color coding
- Checksum validation on received packets
- Progress bar for lock/unlock operations

### Requirements

```
Python 3
PyGObject (GTK3 bindings)
pyserial
```

### Usage

Connect a USB-UART adapter to the touch panel UART header on the main board (disconnect the touch panel first), then:

```bash
python3 control_gui.py
```

The serial device defaults to `/dev/ttyUSB0` at 9600 baud. Edit `DEVICE` at the top of the script to change.

## Tools

Utility scripts used during reverse engineering:

| Script | Purpose |
|--------|---------|
| `tools/baud_scan.py` | Scan standard baud rates, capture data at each, save to JSON |
| `tools/uart_record.py` | Interactive button recorder with labels |
| `tools/sniff_unlock.py` | Sniff the touch panel's lock/unlock button sequences |
| `tools/timing_test.py` | Measure minimum button press duration and response latency |
| `tools/lock_test.py` | Automated lock/unlock test with cooldown handling |

## Captures

Raw capture data from reverse engineering sessions in `captures/`.

## Methodology

1. **Baud rate identification** — Scanned standard rates (300–115200) while pressing buttons on the touch panel. 9600 baud produced consistent, parseable byte patterns.

2. **Packet structure** — Identified `AA 55` sync header by frequency analysis. Determined two packet lengths: 4-byte (button→main) and 7-byte (main→button) by observing which board's TX line produced which format via MITM.

3. **Button mapping** — Recorded each button press individually with the UART recorder, correlating physical button presses to command bytes. Release codes discovered as `0x80 | press_code`.

4. **State decoding** — Sent known button sequences and observed the 7-byte response packets to build the status/mode byte field maps. Verified by cross-referencing physical LED states on the touch panel.

5. **Checksum** — Initially assumed XOR-based (which happened to work for the idle packet `0x00→0xFF`). Corrected to additive checksum `(sum of preceding bytes) & 0xFF` after button commands failed — the XOR formula only coincidentally matched the idle packet.

6. **Child lock** — Discovered through trial and error that lock requires a sustained 4-second hold, unlock requires 35 seconds, and there is a mandatory 5-second idle cooldown between attempts. The alternating mode byte bit 0 pattern (`0x02`/`0x03`) is the locked-state LED blink, not a toggle.

## Pictures

Hardware photos are in the `pictures/` directory. Add your own photos of the main board, touch panel, connectors, and chip markings.

## License

MIT
