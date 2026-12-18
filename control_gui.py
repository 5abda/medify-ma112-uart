#!/usr/bin/env python3
"""Air purifier control GUI (GTK3) with LED panel and logging."""

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, GLib
import serial
import threading
import time
import json
import os

DEVICE = "/dev/ttyUSB0"
BAUD = 9600
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_log.json")

IDLE_PKT = bytes([0xAA, 0x55, 0x00, 0xFF])
BUTTONS = {"power": 0x04, "fan": 0x01, "sleep": 0x02, "ionizer": 0x08, "timer": 0x10, "lock": 0x20}

def make_packet(b):
    return bytes([0xAA, 0x55, b, (0xAA + 0x55 + b) & 0xFF])

current_send = IDLE_PKT
send_lock = threading.Lock()
event_log = []
log_lock = threading.Lock()
t0 = time.time()

def elapsed():
    return round(time.time() - t0, 3)

def log_event(d, label, raw_hex=""):
    with log_lock:
        event_log.append({"t": elapsed(), "dir": d, "label": label, "hex": raw_hex})

def set_send(pkt):
    global current_send
    with send_lock:
        current_send = pkt

state = {"standby": True, "fan": 0, "timer": 0, "ion": False, "sleep": False, "lock": False}

def parse_status(pkt):
    if len(pkt) < 7:
        return None
    cksum = sum(pkt[:6]) & 0xFF
    if cksum != pkt[6]:
        return None
    s, m = pkt[2], pkt[3]
    if s == 0x7F:
        return None
    state["standby"] = (s == 0x00)
    if state["standby"]:
        state["fan"] = 0
        state["timer"] = 0
        state["ion"] = False
        state["sleep"] = False
        state["lock"] = False
    else:
        state["lock"] = bool(m & 0x01)
        state["sleep"] = bool(m & 0x80)
        state["ion"] = bool(s & 0x20)
        fan_map = {0x50: 1, 0x48: 2, 0x42: 3, 0x40: 4}
        state["fan"] = fan_map.get(s & 0xDF, 0)
        timer_map = {0x00: 0, 0x08: 1, 0x10: 2, 0x20: 4, 0x40: 8}
        state["timer"] = timer_map.get(m & 0x78, 0)
    hex_str = pkt.hex()
    log_event("rx", f"{state}", hex_str)
    return hex_str


class LED(Gtk.EventBox):
    """LED indicator using CSS background color."""
    _css_cache = {}

    def __init__(self, size=12):
        super().__init__()
        self.size = size
        self._color = "#2a2a30"
        self.set_size_request(size, size)
        self.inner = Gtk.Frame()
        self.inner.set_size_request(size, size)
        self.add(self.inner)
        self._provider = Gtk.CssProvider()
        self.inner.get_style_context().add_provider(self._provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._apply_css()

    def _apply_css(self):
        self._provider.load_from_data(f"""
            frame {{
                background: {self._color};
                border-radius: {self.size // 2}px;
                min-width: {self.size}px;
                min-height: {self.size}px;
                border: none;
                box-shadow: 0 0 6px {self._color};
            }}
        """.encode())

    def set_color(self, color):
        if color == self._color:
            return
        self._color = color
        self._apply_css()


# Color constants
C_OFF = "#2a2a30"
C_ON = "#4fc3f7"
C_DIM = "#1e3340"
C_LOCK = "#ff7043"
C_SLEEP = "#ab47bc"
C_ION = "#66bb6a"
C_CONN_OK = "#66bb6a"
C_CONN_ERR = "#ef5350"


class App(Gtk.Window):
    def __init__(self):
        super().__init__(title="Air Purifier Control")
        self.set_default_size(360, 600)
        self.set_resizable(False)

        self.ser = None
        self.lock_holding = False
        self.lock_hold_start = 0
        self.lock_blink_state = False

        # Global dark CSS
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window { background: #1a1a1e; }
            label { color: #b8b8c0; font-size: 11px; }
            label.dim { color: #5a5a64; font-size: 9px; }
            label.section { color: #5a5a64; font-size: 9px; letter-spacing: 2px; }
            label.mono { font-family: monospace; font-size: 10px; color: #5a5a64; }
            separator { background: #2e2e34; min-height: 1px; }
            textview, textview text { background: #1e1e22; color: #5a5a64; font-family: monospace; font-size: 9px; }
            button {
                background: #2a2a30;
                border: 1px solid #3a3a42;
                border-radius: 8px;
                color: #b8b8c0;
                font-size: 12px;
                padding: 8px 16px;
                min-height: 0;
            }
            button:hover { background: #38383f; }
            button:active { background: #45454d; }
            button.power { font-size: 16px; padding: 10px 20px; }
            progressbar trough { min-height: 4px; background: #2e2e34; border-radius: 2px; }
            progressbar progress { min-height: 4px; background: #ff7043; border-radius: 2px; }
            .panel { background: #232328; border-radius: 12px; padding: 16px; }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        vbox.set_margin_start(16)
        vbox.set_margin_end(16)
        vbox.set_margin_top(12)
        vbox.set_margin_bottom(12)
        self.add(vbox)

        # Status bar
        status = Gtk.Box(spacing=6)
        vbox.pack_start(status, False, False, 0)
        self.conn_led = LED(size=8)
        status.pack_start(self.conn_led, False, False, 0)
        self.conn_label = Gtk.Label(label="Connecting...")
        self.conn_label.get_style_context().add_class("mono")
        self.conn_label.set_xalign(0)
        status.pack_start(self.conn_label, False, False, 0)
        self.raw_label = Gtk.Label(label="—")
        self.raw_label.get_style_context().add_class("mono")
        self.raw_label.set_xalign(1)
        status.pack_end(self.raw_label, False, False, 0)

        # Panel
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.get_style_context().add_class("panel")
        vbox.pack_start(panel, False, False, 4)

        # Power
        pwr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        pwr.set_halign(Gtk.Align.CENTER)
        panel.pack_start(pwr, False, False, 4)
        self.power_led = LED(size=16)
        self.power_led.set_color(C_DIM)
        self.power_led.set_halign(Gtk.Align.CENTER)
        pwr.pack_start(self.power_led, False, False, 0)
        pwr_btn = Gtk.Button(label="⏻  Power")
        pwr_btn.get_style_context().add_class("power")
        pwr_btn.connect("clicked", lambda w: self.send_button("power"))
        pwr.pack_start(pwr_btn, False, False, 0)

        panel.pack_start(Gtk.Separator(), False, False, 2)

        # Fan
        self._add_label(panel, "FAN SPEED", "section")
        fan_row = Gtk.Box(spacing=12)
        fan_row.set_halign(Gtk.Align.CENTER)
        panel.pack_start(fan_row, False, False, 0)
        self.fan_leds = []
        for i in range(1, 5):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            col.set_halign(Gtk.Align.CENTER)
            led = LED(size=10)
            led.set_halign(Gtk.Align.CENTER)
            col.pack_start(led, False, False, 0)
            btn = Gtk.Button(label=str(i))
            btn.connect("clicked", lambda w, t=i: self.set_fan(t))
            col.pack_start(btn, False, False, 0)
            fan_row.pack_start(col, False, False, 0)
            self.fan_leds.append(led)

        panel.pack_start(Gtk.Separator(), False, False, 2)

        # Timer
        self._add_label(panel, "TIMER", "section")
        timer_row = Gtk.Box(spacing=20)
        timer_row.set_halign(Gtk.Align.CENTER)
        panel.pack_start(timer_row, False, False, 0)
        self.timer_leds = {}
        for val in [1, 2, 4, 8]:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            col.set_halign(Gtk.Align.CENTER)
            led = LED(size=10)
            led.set_halign(Gtk.Align.CENTER)
            col.pack_start(led, False, False, 0)
            lbl = Gtk.Label(label=f"{val}h")
            lbl.get_style_context().add_class("dim")
            col.pack_start(lbl, False, False, 0)
            timer_row.pack_start(col, False, False, 0)
            self.timer_leds[val] = led
        timer_btn = Gtk.Button(label="Timer")
        timer_btn.set_halign(Gtk.Align.CENTER)
        timer_btn.connect("clicked", lambda w: self.send_button("timer"))
        panel.pack_start(timer_btn, False, False, 2)

        panel.pack_start(Gtk.Separator(), False, False, 2)

        # Bottom: Sleep, Ionizer, Lock
        bottom = Gtk.Box(spacing=24)
        bottom.set_halign(Gtk.Align.CENTER)
        panel.pack_start(bottom, False, False, 6)

        for name, key in [("Sleep", "sleep"), ("Ionizer", "ionizer")]:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            col.set_halign(Gtk.Align.CENTER)
            led = LED(size=10)
            led.set_halign(Gtk.Align.CENTER)
            col.pack_start(led, False, False, 0)
            setattr(self, f"{key}_led", led)
            btn = Gtk.Button(label=name)
            btn.connect("clicked", lambda w, k=key: self.send_button(k))
            col.pack_start(btn, False, False, 0)
            bottom.pack_start(col, False, False, 0)

        # Lock column with separate lock/unlock buttons
        lock_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        lock_col.set_halign(Gtk.Align.CENTER)
        self.lock_led = LED(size=10)
        self.lock_led.set_halign(Gtk.Align.CENTER)
        lock_col.pack_start(self.lock_led, False, False, 0)
        lock_btns = Gtk.Box(spacing=6)
        lock_btns.set_halign(Gtk.Align.CENTER)
        self.lock_btn = Gtk.Button(label="Lock")
        self.lock_btn.connect("clicked", lambda w: self.do_lock())
        lock_btns.pack_start(self.lock_btn, False, False, 0)
        self.unlock_btn = Gtk.Button(label="Unlock")
        self.unlock_btn.connect("clicked", lambda w: self.do_unlock())
        lock_btns.pack_start(self.unlock_btn, False, False, 0)
        lock_col.pack_start(lock_btns, False, False, 0)
        bottom.pack_start(lock_col, False, False, 0)

        # Lock progress
        self.lock_progress = Gtk.ProgressBar()
        self.lock_progress.set_fraction(0)
        vbox.pack_start(self.lock_progress, False, False, 0)

        # Log
        sw = Gtk.ScrolledWindow()
        sw.set_min_content_height(90)
        vbox.pack_start(sw, True, True, 0)
        self.log_buf = Gtk.TextBuffer()
        self.log_buf.create_tag("rx", foreground="#4fc3f7")
        self.log_buf.create_tag("tx", foreground="#ff7043")
        self.log_buf.create_tag("info", foreground="#5a5a64")
        self.log_view = Gtk.TextView(buffer=self.log_buf)
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD)
        sw.add(self.log_view)

        self.connect("destroy", self.on_close)
        self.connect_serial()
        GLib.timeout_add(300, self.update_leds)
        GLib.timeout_add(400, self.blink_lock)

    def _add_label(self, parent, text, css_class):
        lbl = Gtk.Label(label=text)
        lbl.get_style_context().add_class(css_class)
        parent.pack_start(lbl, False, False, 0)

    def log_msg(self, tag, text):
        end = self.log_buf.get_end_iter()
        self.log_buf.insert_with_tags_by_name(end, text + "\n", tag)
        GLib.idle_add(lambda: self.log_view.scroll_to_iter(self.log_buf.get_end_iter(), 0, False, 0, 0))

    def connect_serial(self):
        try:
            self.ser = serial.Serial(DEVICE, baudrate=BAUD, timeout=0.2,
                                     bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                                     stopbits=serial.STOPBITS_ONE)
            self.ser.reset_input_buffer()
            self.conn_led.set_color(C_CONN_OK)
            self.conn_label.set_text("Connected")
            GLib.idle_add(self.log_msg, "info", f"Connected to {DEVICE} @ {BAUD}")
            threading.Thread(target=self._writer_loop, daemon=True).start()
            threading.Thread(target=self._reader_loop, daemon=True).start()
        except Exception as e:
            self.conn_led.set_color(C_CONN_ERR)
            self.conn_label.set_text("Error")
            GLib.idle_add(self.log_msg, "info", f"Error: {e}")

    def _writer_loop(self):
        while True:
            try:
                with send_lock:
                    pkt = current_send
                self.ser.write(pkt)
                time.sleep(0.05)
            except Exception:
                break

    def _reader_loop(self):
        buf = b""
        last_hex = None
        while True:
            try:
                chunk = self.ser.read(256)
                if not chunk:
                    continue
                buf += chunk
                while b'\xaa\x55' in buf:
                    idx = buf.index(b'\xaa\x55')
                    buf = buf[idx:]
                    if len(buf) < 7:
                        break
                    pkt = buf[:7]
                    buf = buf[7:]
                    hex_str = parse_status(pkt)
                    if hex_str and hex_str != last_hex:
                        last_hex = hex_str
                        GLib.idle_add(self._on_rx, hex_str)
            except Exception:
                break

    def _on_rx(self, hex_str):
        self.raw_label.set_text(hex_str)
        self.update_leds()
        s = state
        parts = []
        if s["standby"]:
            parts.append("STANDBY")
        else:
            parts.append("ON")
            if s["fan"]: parts.append(f"Fan{s['fan']}")
            if s["timer"]: parts.append(f"T-{s['timer']}h")
            if s["ion"]: parts.append("ION")
            if s["sleep"]: parts.append("SLEEP")
            if s["lock"]: parts.append("LOCKED")
        self.log_msg("rx", f"← {hex_str}  [{', '.join(parts)}]")
        return False

    def update_leds(self):
        s = state
        self.power_led.set_color(C_ON if not s["standby"] else C_DIM)
        for i, led in enumerate(self.fan_leds, 1):
            led.set_color(C_ON if (not s["standby"] and s["fan"] == i) else C_OFF)
        for val, led in self.timer_leds.items():
            led.set_color(C_ON if (not s["standby"] and s["timer"] == val) else C_OFF)
        self.sleep_led.set_color(C_SLEEP if s["sleep"] else C_OFF)
        self.ionizer_led.set_color(C_ION if s["ion"] else C_OFF)
        if not s["lock"]:
            self.lock_led.set_color(C_OFF)
        return True

    def blink_lock(self):
        if state["lock"]:
            self.lock_blink_state = not self.lock_blink_state
            self.lock_led.set_color(C_LOCK if self.lock_blink_state else C_OFF)
        return True

    def set_fan(self, target):
        if not self.ser or state["standby"]:
            return
        current = state["fan"]
        if current == target or current == 0:
            return
        presses = (target - current) % 4
        log_event("tx", f"fan→{target} ({presses} presses)")
        self.log_msg("tx", f"→ fan {current}→{target} ({presses} presses)")
        for i in range(presses):
            GLib.timeout_add(i * 400, self._send_fan_press)

    def _send_fan_press(self):
        btn = BUTTONS["fan"]
        set_send(make_packet(btn))
        GLib.timeout_add(100, lambda: set_send(make_packet(0x80 | btn)) or False)
        GLib.timeout_add(150, lambda: set_send(IDLE_PKT) or False)
        return False

    def send_button(self, name):
        if not self.ser:
            return
        btn = BUTTONS[name]
        pkt = make_packet(btn)
        log_event("tx", name, pkt.hex())
        self.log_msg("tx", f"→ {name}")
        set_send(pkt)
        GLib.timeout_add(100, lambda: set_send(make_packet(0x80 | btn)) or False)
        GLib.timeout_add(150, lambda: set_send(IDLE_PKT) or False)

    def do_lock(self):
        if not self.ser or self.lock_holding:
            return
        self.lock_holding = True
        self.lock_hold_start = time.time()
        self.lock_btn.set_sensitive(False)
        pkt = make_packet(BUTTONS["lock"])
        log_event("tx", "lock_start", pkt.hex())
        self.log_msg("tx", "→ lock (holding 4s...)")
        set_send(pkt)
        GLib.timeout_add(100, self._update_lock_progress)
        GLib.timeout_add(4000, self._finish_lock)

    def do_unlock(self):
        if not self.ser or self.lock_holding:
            return
        self.lock_holding = True
        self.lock_hold_start = time.time()
        self.unlock_btn.set_sensitive(False)
        self.log_msg("tx", "→ unlock: 5s cooldown...")
        log_event("tx", "unlock_cooldown_start")
        set_send(IDLE_PKT)
        GLib.timeout_add(100, self._update_lock_progress)
        GLib.timeout_add(5000, self._start_unlock_hold)

    def _start_unlock_hold(self):
        if not self.lock_holding:
            return False
        pkt = make_packet(BUTTONS["lock"])
        log_event("tx", "unlock_hold_start", pkt.hex())
        self.log_msg("tx", "→ unlock: holding 35s...")
        set_send(pkt)
        GLib.timeout_add(35000, self._finish_unlock)
        return False

    def _finish_lock(self):
        if not self.lock_holding:
            return False
        self.lock_holding = False
        set_send(make_packet(0x80 | BUTTONS["lock"]))
        GLib.timeout_add(100, lambda: set_send(IDLE_PKT) or False)
        log_event("tx", "lock_done")
        self.log_msg("tx", "→ lock done")
        self.lock_progress.set_fraction(0)
        self.lock_btn.set_sensitive(True)
        return False

    def _finish_unlock(self):
        if not self.lock_holding:
            return False
        self.lock_holding = False
        set_send(make_packet(0x80 | BUTTONS["lock"]))
        GLib.timeout_add(100, lambda: set_send(IDLE_PKT) or False)
        log_event("tx", "unlock_done")
        self.log_msg("tx", "→ unlock done")
        self.lock_progress.set_fraction(0)
        self.unlock_btn.set_sensitive(True)
        return False

    def _update_lock_progress(self):
        if not self.lock_holding:
            return False
        elapsed_s = time.time() - self.lock_hold_start
        target = 40 if state["lock"] else 4
        self.lock_progress.set_fraction(min(1.0, elapsed_s / target))
        return True

    def on_close(self, widget):
        if self.ser:
            self.ser.close()
        with open(LOG_FILE, "w") as f:
            json.dump(event_log, f, indent=2)
        Gtk.main_quit()


def main():
    app = App()
    app.show_all()
    Gtk.main()
    print(f"Log saved to {LOG_FILE}")

if __name__ == "__main__":
    main()
