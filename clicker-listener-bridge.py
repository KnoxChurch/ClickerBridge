#!/usr/bin/env python3
"""
clicker-listener-bridge.py -- Logitech R400 -> VICREO Listener

Reads a USB presentation remote on a Raspberry Pi and replays the keypresses
on the ProPresenter machine via VICREO Listener. The goal is that nothing
downstream can tell the difference between this and the dongle being plugged
straight into the Mac.

Install:
    sudo apt install python3-evdev
    sudo usermod -aG input $USER      # log out and back in

Confirm key names from the remote:
    ./clicker-listener-bridge.py --learn

Fire one key by hand, without touching the remote:
    ./clicker-listener-bridge.py --send page_down

Run:
    ./clicker-listener-bridge.py

systemd unit -- /etc/systemd/system/clicker-bridge.service

----- BEGIN clicker-bridge.service ----------
[Unit]
Description=Presentation clicker bridge to VICREO Listener
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=knox
ExecStart=/usr/bin/python3 /home/knox/clicker-listener-bridge.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
----- BEGIN clicker-bridge.service ----------

Set service up to run
    sudo systemctl enable --now clicker-bridge
    journalctl -u clicker-bridge -f
"""

import argparse
import hashlib
import json
import logging
import signal
import socket
import sys
import time

import evdev
from evdev import InputDevice, ecodes

# ---------------------------------------------------------------- config

LISTENER_HOST = "ProPresenterSystem.local"
LISTENER_PORT = 10001

# Listener 3.0.0 and later expect a password field on every command, sent as
# an MD5 hex digest. Leave this empty to match a Listener configured with no
# password -- the empty string hashes to d41d8cd98f00b204e9800998ecf8427e,
# which is what the documentation shows in its examples.
#
# This is a wire format, not security. MD5 is not protecting anything here.
# Keep this Pi on a network you trust.
LISTENER_PASSWORD = ""

NET_TIMEOUT = 1.0

# Substring match against the input device name. The Logitech receiver
# usually reports as "Logitech USB Receiver".
DEVICE_NAME_MATCH = "logitech"

# Seconds between scans when the dongle isn't present.
RESCAN_INTERVAL = 2.0

# Ignore a repeat of the same key inside this window (seconds).
DEBOUNCE = 0.15

# evdev key name -> (Listener command type, Listener key name)
#
# Listener distinguishes ordinary characters from named special keys:
#   "press"         -- a plain character, e.g. "c" or "."
#   "pressSpecial"  -- a name from Listener's table: esc, f5, page_up,
#                      page_down, enter, tab, space, home, end, and so on
#
# Verify these against --learn output and against your Listener version
# before trusting them. If a special key does nothing, try "press" instead,
# and vice versa -- that split is the most likely thing to be wrong here.
KEY_MAP = {
    "KEY_PAGEDOWN": ("pressSpecial", "page_down"),  # forward
    "KEY_PAGEUP":   ("pressSpecial", "page_up"),    # back
    "KEY_F5":       ("pressSpecial", "f5"),         # start presentation
    "KEY_ESC":      ("pressSpecial", "escape"),     # stop presentation
    "KEY_DOT":      ("press", "."),                 # blank screen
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


# ---------------------------------------------------------------- output

_password_hash = hashlib.md5(LISTENER_PASSWORD.encode()).hexdigest()
_sock = None


def _connect():
    global _sock
    try:
        _sock = socket.create_connection(
            (LISTENER_HOST, LISTENER_PORT), timeout=NET_TIMEOUT
        )
        log.info("connected to listener at %s:%s", LISTENER_HOST, LISTENER_PORT)
        return True
    except OSError as exc:
        log.error("cannot reach listener: %s", exc)
        _sock = None
        return False


def send_key(command_type, key):
    """Send one key command to Listener.

    Listener takes a JSON object per command. It reads `type` first to decide
    what the rest of the object means.
    """
    global _sock

    payload = json.dumps(
        {"key": key, "type": command_type, "password": _password_hash}
    ) + "\n"
    data = payload.encode()

    # Two attempts: the socket may have gone stale while sitting idle between
    # slides, and we won't find out until the write fails.
    for _ in range(2):
        if _sock is None and not _connect():
            return
        try:
            _sock.sendall(data)
            log.info("sent %s %s", command_type, key)
            return
        except OSError as exc:
            log.warning("send failed (%s), reconnecting", exc)
            try:
                _sock.close()
            except OSError:
                pass
            _sock = None

    log.error("gave up sending %s %s", command_type, key)


# ---------------------------------------------------------------- device

def find_device():
    """Return the receiver's keyboard endpoint, or None.

    The receiver enumerates several event nodes under the same name -- one
    keyboard, usually a mouse and a consumer-control node alongside it. Match
    on capability rather than event number, because event numbers shuffle on
    reboot and after a replug.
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


# ---------------------------------------------------------------- loops

def handle_events(dev, learn=False):
    last_key = None
    last_time = 0.0

    for event in dev.read_loop():
        if not _running:
            return
        if event.type != ecodes.EV_KEY:
            continue
        # 1 = keydown, 2 = autorepeat, 0 = keyup. Only the initial press.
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
        send_key(*target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--learn",
        action="store_true",
        help="print key names as buttons are pressed instead of sending them",
    )
    parser.add_argument(
        "--send",
        metavar="KEY",
        help="send one key to Listener and exit, for testing without the remote",
    )
    parser.add_argument(
        "--type",
        default="pressSpecial",
        help="command type to use with --send (default: pressSpecial)",
    )
    parser.add_argument(
        "--no-grab",
        action="store_true",
        help="don't take the device exclusively (useful while debugging)",
    )
    args = parser.parse_args()

    if args.send:
        send_key(args.type, args.send)
        return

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

