#!/usr/bin/env python3
"""
clicker-companion-bridge.py -- Logitech R400 -> Bitfocus Companion bridge

Reads a USB presentation remote on a Raspberry Pi and fires Companion
button presses over HTTP.

Install:
    sudo apt install python3-evdev python3-requests
    sudo usermod -aG input $USER      # log out and back in

Find your key names before mapping anything:
    ./clicker-bridge.py --learn

Run:
    ./clicker-bridge.py

systemd unit -- /etc/systemd/system/clicker-bridge.service

    [Unit]
    Description=Presentation clicker bridge to Companion
    After=network-online.target
    Wants=network-online.target

    [Service]
    Type=simple
    User=steve
    ExecStart=/usr/bin/python3 /home/steve/clicker-bridge.py
    Restart=always
    RestartSec=3

    [Install]
    WantedBy=multi-user.target

    sudo systemctl enable --now clicker-bridge
    journalctl -u clicker-bridge -f
"""

import argparse
import logging
import signal
import socket
import sys
import time

import evdev
import requests
from evdev import InputDevice, ecodes

# ---------------------------------------------------------------- config

COMPANION_HOST = "ProPresenterSystem.local"

# "tcp"  -> Companion's Protocols tab, TCP Listener. Default port 16759.
# "http" -> Companion's HTTP API. Served on the WEB UI port, normally 8000,
#           and it must be switched on in Settings first.
COMPANION_PROTOCOL = "tcp"
COMPANION_PORT = 16759

NET_TIMEOUT = 1.0

# Substring match against the input device name. The Logitech unifying-style
# receiver usually reports as "Logitech USB Receiver".
DEVICE_NAME_MATCH = "logitech"

# Seconds to wait between scans when the dongle isn't present.
RESCAN_INTERVAL = 2.0

# Ignore a repeat of the same key inside this window (seconds). The R400 is
# mechanically bouncy and Companion doesn't need to hear it twice.
DEBOUNCE = 0.15

# Map evdev key names to Companion button locations: (page, row, column).
# Rows and columns are zero-indexed; pages start at 1.
# Verify these against --learn output before trusting them.
KEY_MAP = {
    "KEY_PAGEUP":   (1, 0, 0),   # back
    "KEY_PAGEDOWN": (1, 0, 1),   # forward
    "KEY_F5":       (1, 0, 2),   # start presentation
    "KEY_ESC":      (1, 0, 3),   # stop presentation
    "KEY_DOT":      (1, 0, 4),   # blank screen
}

# ---------------------------------------------------------------- logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("clicker")

_running = True


def _shutdown(signum, frame):
    global _running
    _running = False
    log.info("signal %s received, shutting down", signum)


signal.signal(signal.SIGTERM, _shutdown)
signal.signal(signal.SIGINT, _shutdown)


# ---------------------------------------------------------------- device

def find_device():
    """Return the receiver's keyboard endpoint, or None.

    The receiver enumerates several event nodes under the same name -- one
    keyboard, usually a mouse and a consumer-control node alongside it. Match
    on capability rather than on event number, because event numbers shuffle
    on reboot and after a replug.
    """
    for path in evdev.list_devices():
        try:
            dev = InputDevice(path)
        except OSError:
            continue

        if DEVICE_NAME_MATCH not in dev.name.lower():
            dev.close()
            continue

        keys = dev.capabilities().get(ecodes.EV_KEY, [])
        if ecodes.KEY_PAGEDOWN in keys:
            return dev

        dev.close()
    return None


def key_name(code):
    """evdev sometimes maps one code to several names. Take the first."""
    name = ecodes.KEY.get(code, f"UNKNOWN_{code}")
    if isinstance(name, (list, tuple)):
        name = name[0]
    return name


# ---------------------------------------------------------------- output

_session = requests.Session()
_sock = None


def _press_http(page, row, column):
    url = (
        f"http://{COMPANION_HOST}:{COMPANION_PORT}"
        f"/api/location/{page}/{row}/{column}/press"
    )
    try:
        resp = _session.post(url, timeout=NET_TIMEOUT)
        if resp.ok:
            log.info("pressed %s/%s/%s", page, row, column)
        else:
            log.warning("companion returned %s for %s", resp.status_code, url)
    except requests.RequestException as exc:
        log.error("companion unreachable: %s", exc)


def _press_tcp(page, row, column):
    """Companion's TCP listener speaks newline-terminated plain text.

    Kept as a persistent socket -- opening one per press works, but adds a
    handshake to every slide change and leaves sockets in TIME_WAIT.
    """
    global _sock
    command = f"LOCATION {page}/{row}/{column} PRESS\n".encode()

    for attempt in (1, 2):
        if _sock is None:
            try:
                _sock = socket.create_connection(
                    (COMPANION_HOST, COMPANION_PORT), timeout=NET_TIMEOUT
                )
                log.info("connected to companion at %s:%s",
                         COMPANION_HOST, COMPANION_PORT)
            except OSError as exc:
                log.error("cannot reach companion: %s", exc)
                _sock = None
                return
        try:
            _sock.sendall(command)
            log.info("pressed %s/%s/%s", page, row, column)
            return
        except OSError as exc:
            # Companion restarted or the network blinked. Drop it and retry
            # once on a fresh socket.
            log.warning("send failed (%s), reconnecting", exc)
            try:
                _sock.close()
            except OSError:
                pass
            _sock = None


def press(page, row, column):
    if COMPANION_PROTOCOL == "tcp":
        _press_tcp(page, row, column)
    else:
        _press_http(page, row, column)


# ---------------------------------------------------------------- loops

def handle_events(dev, learn=False):
    last_key = None
    last_time = 0.0

    for event in dev.read_loop():
        if not _running:
            return
        if event.type != ecodes.EV_KEY:
            continue
        # 1 = keydown, 2 = autorepeat, 0 = keyup. We only want the initial press.
        if event.value != 1:
            continue

        name = key_name(event.code)
        now = time.monotonic()

        if name == last_key and (now - last_time) < DEBOUNCE:
            continue
        last_key, last_time = name, now

        if learn:
            log.info("key: %-14s (code %s)", name, event.code)
            continue

        target = KEY_MAP.get(name)
        if target is None:
            log.debug("unmapped key %s", name)
            continue
        press(*target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--learn",
        action="store_true",
        help="print key names as buttons are pressed instead of sending them",
    )
    parser.add_argument(
        "--no-grab",
        action="store_true",
        help="don't take the device exclusively (useful while debugging)",
    )
    args = parser.parse_args()

    if args.learn:
        log.info("learn mode -- press each button on the remote, Ctrl-C to quit")

    while _running:
        dev = find_device()
        if dev is None:
            log.warning("no matching receiver found, rescanning")
            time.sleep(RESCAN_INTERVAL)
            continue

        log.info("using %s (%s)", dev.name, dev.path)
        grabbed = False
        try:
            if not args.no_grab:
                # Exclusive access, so keystrokes don't also land on the
                # console. Without this, every click of Josh's remote types
                # into whatever tty is sitting at a login prompt.
                dev.grab()
                grabbed = True
            handle_events(dev, learn=args.learn)
        except OSError as exc:
            log.warning("device went away (%s), rescanning", exc)
        finally:
            if grabbed:
                try:
                    dev.ungrab()
                except OSError:
                    pass
            dev.close()

        if _running:
            time.sleep(RESCAN_INTERVAL)

    log.info("stopped")


if __name__ == "__main__":
    main()