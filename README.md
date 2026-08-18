# Clicker Bridge
## August 17, 2026 – SDM
### A wireless range extender for the Sanctuary presentation remote.

# The problem
A Logitech Wireless Presenter R400 is used to advance slides and start videos during the sermon. Its receiver plugs into the ProPresenter machine in the tech booth.

The R400 is rated for about 50 feet. The distance from the platform to the booth is roughly 40 feet — comfortably inside that number on paper, and not in practice. Fifty feet is measured in open air with nothing in the way. In this building, the signal crosses drywall, framing, and a floor, and it shares the 2.4 GHz band with the church WiFi. The result is a remote that works most of the time and drops presses without warning, in the middle of a sermon, with no indication of what went wrong.

Running a USB extender over Cat5 was considered. The cable path from the booth to the platform goes down to the basement, sixty feet to the choir room, back up to the first floor, and out to the side of the stage. That's a lot of cable and a lot of ceiling to open up for one USB port.

# The solution
Put the receiver where the signal is strong — on the platform, a few feet from the person holding the remote — and carry the keypresses the rest of the way over the network the building already has.
A Raspberry Pi sits on the platform with the R400 receiver plugged into it. It treats the remote as an ordinary USB keyboard and, for each button press, sends a small message over WiFi to the ProPresenter machine. Software on that machine replays the keystroke locally.
Nothing downstream can tell the difference. ProPresenter sees Page Down; it does not know or care where it came from. There is no new configuration in ProPresenter, nothing new for the pastor to learn, and no change to how the booth operates.

# How it works

```
  Platform                                    Tech booth
  ────────────────────────────────────        ──────────────────────────

  R400 remote                                 ProPresenter machine (Mac)
      │                                            │
      │ 2.4 GHz RF, ~6 feet                        │
      ▼                                            │
  Logitech receiver                                │
      │                                            │
      │ USB                                        │
      ▼                                            │
  Raspberry Pi ──────── WiFi / LAN ──────────► VICREO Listener
  clicker-bridge.service    TCP 10001              │
                            JSON                   │ synthesized keystroke
                                                   ▼
                                              ProPresenter

```

### **On the Pi.** 
`clicker-listener-bridge.py` runs as a `systemd` service. It finds the receiver among the input devices, takes exclusive control of it, and watches for key-down events. When one arrives it looks the key up in a map and sends a small JSON object over a TCP connection to the booth.

Exclusive control matters. Without it, every button press would *also* be typed into whatever console session the Pi has open, all morning long.

### **On the Mac.** 
VICREO Listener holds a TCP socket open on port 10001, accepts the JSON, and synthesizes the keystroke through macOS. It needs Accessibility permission to do that.

### **What travels over the wire** 
One short line per press:

```json
{"key":"page_down","type":"pressSpecial","password":"d41d8cd98f00b204e9800998ecf8427e"}
```

A few dozen bytes, a few times a minute. This adds nothing meaningful to network load.

## Why it was built this way
Recorded here because the reasoning isn't obvious from the code, and because the next person may be tempted to redo the parts that look redundant.

### **Why not USB-over-Ethernet?** 
The cable path is impractical, as above.

### **Why not a longer-range commercial clicker?** 
Reasonable option, still is. A DSAN PerfectCue is the professional answer and costs a few hundred dollars. This was built because the parts were on hand.

### **Why not Bitfocus Companion in the middle?** 
It was in the design for a while, and the Companion-based version of the script is kept in the repo as clicker-companion-bridge.py. It was dropped because Companion's only job in this chain would have been to hear "Page Down" and say "Page Down" — a translator between two parties who already speak the same language. If Companion gets installed at Knox for other reasons, switching back is a small job.

### **Why keystrokes instead of ProPresenter's API?** 
The API is genuinely better in isolation: API commands don't care which window has focus, and keystrokes do. It was rejected because behaving *identically to the existing setup* was worth more than being technically cleaner. The booth machine is sometimes used for other playback, and the operators' existing habits and expectations all assume a keyboard. This changes the remote's range and nothing else.

The tradeoff is real, though, and worth stating plainly: if a browser or media player has focus, the keypress goes there. That is exactly as true today as it was with the receiver plugged in directly.

# Hardware
| **Item**                  | **Notes**                                                    |
|---------------------------|--------------------------------------------------------------|
| Raspberry Pi 3B+          | 3B works, see the radio note below. Pi 2 has no WiFi at all. |
| MicroSD card, 8 GB+       | Quality matters more than size.                              |
| Official Pi power supply  | Undervoltage causes failures that look like software bugs.   |
| Short USB extension cable | For the receiver. Not optional — see below.                  |
| Logitech R400 + receiver  | Fresh AAA batteries.                                         |

### **The radio note.** 
The Pi 3B's built-in WiFi is 2.4 GHz only. The R400 receiver is also 2.4 GHz. Mounting the receiver directly on the Pi puts a transmitter three inches from a struggling receiver — solving an interference problem by creating one. Use a 3B+ and put it on the 5 GHz band if the church network offers it. Either way, run the receiver out on a short USB extension, away from the Pi's body and pointed toward the platform.

### **Placement.** 
The receiver should have line of sight to where the pastor stands, within a few feet if possible. The Pi itself can be tucked out of sight. Give it clean, permanent power — anything that reboots the Pi mid-service takes the remote with it.

# Setup
Work through these in order. **The read-only filesystem is last**, because once it's enabled, everything above it takes two reboots to change.

## 1\. Flash the OS
Use **Raspberry Pi Imager** with **Raspberry Pi OS Lite (64-bit)**, Trixie or later. Lite means no desktop — this machine has no monitor and doesn't need one. 64-bit needs a Pi 3 or newer.
In Imager, open the customisation settings before writing and set:
* **Hostname:** clicker-bridge
* **Enable SSH**, with your public key rather than a password
* **Username:** knoxtech (see the note on account names below)
* **WiFi:** your bench network for now; the church network comes later

Doing this at flash time saves you needing a keyboard and monitor at any point.

## 2\. Update and install packages

SSH in, then:

```bash
￼sudo apt update && sudo apt full-upgrade
￼sudo reboot
￼sudo apt install python3-evdev
```

Install `evdev` from `apt`, **not** from `pip`. Debian marks the system Python as externally managed, so `pip install` fails with an error that sends you down a `virtualenv` path you don't need here. The packaged version is fine.

## 3\. Create the service account

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin clicker
```

A system account with no login and no home directory. Nothing logs in as clicker — it exists only to own the running process.

### **A note on account names.** 
Neither the service account nor the login account should carry a person's name. Whoever inherits this shouldn't have to SSH in as somebody who left the church years ago and wonder whether they're supposed to. clicker runs the service; `knox` is how a human gets in.

nologin doesn't prevent you from testing as that user:

```bash
sudo -u clicker /usr/bin/python3 /opt/clicker-bridge/clicker-listener-bridge.py --send page_down`
```

## 4\. Install the script

```bash
sudo install -d /opt/clicker-bridge`
sudo install -o root -g root -m 755 clicker-listener-bridge.py /opt/clicker-bridge/
```

Root owns it; the service account only reads it. A daemon that can rewrite its own code has more authority than this one needs.

Edit the configuration block at the top of the script:
* `LISTENER_HOST` — the ProPresenter machine
* `LISTENER_PORT` — 10001
* `LISTENER_PASSWORD` — empty unless one is set in Listener

## 5. Set up the Mac

On the ProPresenter machine:
1. Install **VICREO Listener**. The free Basic tier covers keypresses and combinations, which is all this needs.
2. Grant it **Accessibility** permission in `System Settings → Privacy & Security → Accessibility`. Without this, everything connects and nothing happens.
3. Set it to **launch at login**. Otherwise it works beautifully until the first reboot.
4. Leave its password field empty, or set one and put the same string in `LISTENER_PASSWORD` on the Pi.

Keep a copy of the working installer somewhere safe. A version you already have on disk can't be taken away by a licensing change.

## 6\. Test one leg at a time
Don't plug in the receiver yet. Prove the network half first.

#### From the Pi, with no remote involved

```￼bash
/opt/clicker-bridge/clicker-listener-bridge.py --send page_down
￼/opt/clicker-bridge/clicker-listener-bridge.py --send . --type press
```

If ProPresenter advances, then the network, hostname, port, password, and key names are all confirmed. Watch Listener's log window on the Mac; it echoes each command as it arrives.
Now plug in the receiver and confirm the key names:

```bash
/opt/clicker-bridge/clicker-listener-bridge.py --learn
```

Press each button. It prints the evdev name for each — `KEY_PAGEDOWN`, `KEY_PAGEUP`, `KEY_F5`, `KEY_ESC`, `KEY_DOT`. Confirm these match `KEY_MAP` in the script.

Then run it for real, in the foreground, and press some buttons.

If something breaks after this point, it's in the input half. That's the whole reason for testing in this order.

## 7\. Install the service
#### `/etc/systemd/system/clicker-bridge.service`

```ini
[Unit]
Description=Presentation clicker bridge to VICREO Listener
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=clicker
Group=clicker
SupplementaryGroups=input
ExecStart=/usr/bin/python3 /opt/clicker-bridge/clicker-listener-bridge.py
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```


```bash
sudo systemctl daemon-reload
sudo systemctl enable --now clicker-bridge
journalctl -u clicker-bridge -f
```

Restart=always means it comes back on its own after a crash or a power blip. It will need to, eventually, and you won't be in the building.

### **Do not add** `PrivateDevices=true`**.** 
It looks like it belongs with the other hardening lines and it hides /`dev/input` from the service. The symptom is "no matching receiver found" forever, and it is a miserable thing to track down.  `SupplementaryGroups=input` is declared here rather than added to the account so the permission lives next to the thing that needs it, where the next person will find it.

## 8\. Configure WiFi
### **Confirm what kind of network you're joining first.** 
These steps assume WPA2-Personal. If the church runs WPA2-Enterprise, or the usable SSID sits behind a captive portal, stop — a portal effectively disqualifies that SSID for a device with no screen and nobody to click through it.

```bash
nmcli connection show

sudo nmcli connection add type wifi con-name Knox ifname wlan0 ssid "KNOX_SSID"
sudo nmcli connection modify Knox \
    wifi-sec.key-mgmt wpa-psk \
    wifi-sec.psk "the-passphrase" \
    connection.autoconnect yes \
    connection.autoconnect-priority 100
```

### # Bench network sits below it, so Knox always wins when both are in range

```bash
sudo nmcli connection modify "BenchSSID" connection.autoconnect-priority 10
```

Hidden SSID:

```bash
sudo nmcli connection modify Knox 802-11-wireless.hidden yes
```

Verify — and run this from where the Pi will actually live, not from the bench:

```bash
nmcli -f NAME,AUTOCONNECT-PRIORITY connection show
nmcli device wifi list
```

**Name resolution.** The script reaches the Mac by hostname. If .local resolution proves flaky across the church network — some networks block mDNS between segments — switch to a static IP with a DHCP reservation and put the address in the script instead. Whatever you choose, write it on the label.

## 9\. Rescue access point
One WiFi radio can't be a client and an access point at once. This is a fallback: if no known network can be joined, the Pi brings up its own so you can still reach it.

```bash
sudo nmcli connection add type wifi ifname wlan0 con-name RescueAP \
    ssid "clicker-rescue" autoconnect yes

sudo nmcli connection modify RescueAP \
    802-11-wireless.mode ap \
    802-11-wireless.band bg \
    ipv4.method shared \
    wifi-sec.key-mgmt wpa-psk \
    wifi-sec.psk "pick-something-memorable" \
    connection.autoconnect-priority -999
```

ipv4.method shared runs a DHCP server, so a laptop joining gets an address automatically. The Pi is at 10.42.0.1.

Test it by removing both known networks — power down the bench router, or carry the Pi somewhere neither SSID exists — and confirm clicker-rescue appears.

### **Two things to know.** 
NetworkManager is unreliable about *leaving* AP mode once it falls in; it may keep broadcasting after the real network returns. Treat a reboot as the way out. And once the filesystem is read-only, anything configured over the rescue AP evaporates at the next reboot — it's a hatch for diagnosis, not a channel for reconfiguration.

## 10\. Read-only filesystem
Last step. Everything above must be working first.

```bash
sudo raspi-config
```

`→ Performance Options → Overlay File System → enable the overlay`, and say yes to making the boot partition read-only as well. Reboot.
The root filesystem is now mounted read-only with a RAM overlay on top. Writes go to memory and vanish at reboot; the SD card is never written. This is what protects the card when someone kills power to the rack without shutting anything down — and someone will.

```ini
findmnt /          # should show overlay
```

### **What this costs:**
Logs don't survive reboot. journalctl shows only the current boot, so post-mortem debugging after an unexplained Sunday failure isn't possible. If that becomes a problem, point rsyslog at a machine with a real disk.

The Pi has no battery-backed clock, and fake-hwclock can't persist across a read-only boot. Timestamps are meaningless until NTP answers.

### **To change anything later:** 
```bash
raspi-config → Performance Options → Overlay File System → disable → reboot → change → re-enable → reboot
```

Two reboots each way, so batch your changes.

## 11\. Finish the job
### **Image the SD card.** 
Pull it and copy it to a file, kept somewhere that isn't the church building.

```bash
sudo dd if=/dev/rdiskN of=~/clicker-pi-YYYYMMDD.img bs=4m status=progress
```

A dead card then costs fifteen minutes and a blank card, instead of rebuilding this from memory years from now.

**Label the box.** Tape to the case: hostname, address, what it does, where this README lives, and who to call. The person standing in front of it at 8:50 on a Sunday may not be you.

**Tell the booth team it exists**, and show them the fallback below. A system nobody knows about is a system nobody can rescue.



# Key map
| **Remote button** | **evdev name** | **Listener type** | **Listener key** |
|:-:|:-:|:-:|:-:|
| Forward | KEY_PAGEDOWN | pressSpecial | page_down |
| Back | KEY_PAGEUP | pressSpecial | page_up |
| Start presentation | KEY_F5 | pressSpecial | f5 |
| Stop presentation | KEY_ESC | pressSpecial | escape |
| Blank screen | KEY_DOT | press | . |

`press` is for ordinary characters. `pressSpecial` is for named keys from Listener's table. Getting this split wrong is the most likely configuration mistake — see Troubleshooting.

# Known quirks
### **The start/stop button alternates.** 
The R400's lower-left button sends F5 one press and Escape the next. That toggle lives in the remote's own firmware, not in any software here. It can drift out of sync with what ProPresenter is actually doing — if someone starts the presentation from the keyboard, the remote may still be on its "start" half and the pastor's first press will exit instead. This behaves exactly as it did with the receiver plugged in directly. It is not fixable from the Pi.

### **Keystrokes follow window focus.** 
If something other than ProPresenter is frontmost on the booth machine, that's where the press lands. Also unchanged from the previous setup.

### **Accessibility permission drifts.** 
macOS has a habit of quietly detaching Accessibility grants after system updates. Symptom: everything connects, Listener logs the command, nothing moves. Put "re-check Listener's Accessibility permission" on whatever list you keep after updating that Mac.

### **Dying batteries look like range problems.** 
Before debugging anything here, put fresh AAAs in the remote.

# Troubleshooting
| **Symptom**                                   | **Likely cause**                                             |
|-----------------------------------------------|--------------------------------------------------------------|
| Dialog on the Mac: "Could not process: *key*" | Wrong key name for your Listener version, or wrong type. Listener echoes the JSON on arrival and fails later, so the log looks clean. Try the other of press / pressSpecial. Note: this version wants escape, not esc. |
| Listener logs the command, nothing happens    | Accessibility permission.                                    |
| "no matching receiver found"                  | Receiver unplugged; or PrivateDevices=true crept into the unit file; or the service account isn't in the input group. |
| --send works, remote does nothing             | Input half. Run --learn and confirm key names against KEY_MAP. |
| Remote works, --send fails                    | Network half. Check hostname resolution, then nc PROPRESENTER_HOST 10001. |
| --learn shows nothing while the service runs  | Expected. The service holds the device exclusively. Stop the service first. |
| Intermittent drops at the platform            | Receiver too close to the Pi's own 2.4 GHz radio, or no line of sight. Extend and reposition. |
| Everything worked, now nothing after a change | Overlay filesystem was on; the change didn't persist.        |
Log locations: journalctl -u clicker-bridge -f on the Pi (current boot only, once the overlay is enabled), and Listener's own window on the Mac.

# If it fails during a service

Two fallbacks, both immediate, neither requiring anyone to understand any of the above:
1. **Use the keyboard.** Whoever is at the ProPresenter machine can press Page Down. This has always worked and always will.
2. **Plug the spare receiver into the Mac.** A second R400 receiver is kept in the booth drawer. This restores the original setup, marginal range and all.

⠀Fix it Monday. Nobody in the congregation needs to know anything happened.

# MacOS disk image creation

The macOS process for creating a backup of the Raspberry Pi disk image. It's dd, same as sketched above, but the part that actually bites people on a Mac is picking the right disk identifier. Get that wrong and dd will happily overwrite whatever you name instead, which is why its old nickname is "disk destroyer." So we go slow on that one step.

**1\. Shut the Pi down and pull the card.** sudo shutdown -h now, wait for it to go dark, then move the microSD to your Mac in a reader.

**2\. Find the disk identifier — before and after.** Run this with the card *not* inserted:

```bash
diskutil list
```

Note what's there. Insert the card, run it again, and see which /dev/diskN appeared. That's your card, confirmed by elimination rather than by guessing. It'll be something like /dev/disk4, and the size will match the card, not your SSD. This is the step to be certain about.

**3\. Unmount it — but don't eject it.** You want the device gone from the filesystem but still present as a device:

```bash
diskutil unmountDisk /dev/disk4
```

Use *your* number, not mine.

**4\. Read the card to a file.** Note the r — rdisk4, not disk4. The "raw" device is dramatically faster, often ten times, because it skips the buffer cache:

```bash
sudo dd if=/dev/rdisk4 of=~/clicker-pi-$(date +%Y%m%d).img bs=4m status=progress
```

if is where it reads *from* (the card), of is the file it writes *to*. On a Mac that's lowercase `bs=4m`. It'll churn for several minutes with no feedback beyond the progress line. When it finishes, eject with diskutil eject /dev/disk4.

**Now — a caveat you should hear before you rely on this.** A plain dd copies the *entire* card, byte for byte, including all the empty space. A 32 GB card gives you a 32 GB file even if the Pi only uses four. And the image is only restorable to a card the same size or larger — and "32 GB" cards vary by a few megabytes between brands, so a backup from a SanDisk may not fit a Kingston that's nominally identical. That's a genuinely maddening thing to discover at the moment you need the restore.

Two ways to make that file smaller and less brittle, both fine to skip if you'd rather keep it simple:

Compress it as you read — a mostly-empty card shrinks enormously, and this costs you nothing but time:

```bash
sudo dd if=/dev/rdisk4 bs=4m | gzip > ~/clicker-pi-$(date +%Y%m%d).img.gz
```

Or, if you want to solve the size-brittleness properly, **PiShrink** is a small script built for exactly this. It trims the image down to the data actually on it and makes it auto-expand to fill whatever card you restore it onto later. It's a Linux tool, so on a Mac you'd run it inside one of your VMs or a container against the .img file — worth it only if you expect to restore onto a different card someday, which, given this thing is meant to outlive your involvement, you might.

**To restore later**, it's the same command with if and of swapped — read from the file, write to the card:

```
bash
diskutil unmountDisk /dev/disk4
sudo dd if=~/clicker-pi-20260817.img of=/dev/rdisk4 bs=4m status=progress
```

For a gzipped image: 

```bash
gunzip -c ~/clicker-pi-20260817.img.gz | sudo dd of=/dev/rdisk4 bs=4m.
```

One habit worth building, since this is a backup you're making *because* you won't remember the details later: after you create the image, actually restore it to a spare card once and boot it. An untested backup is a guess. You don't want to find out it was truncated or that you imaged the wrong disk on the morning you need it. Same reasoning as keeping the spare receiver in the drawer — the whole value is in knowing it works before the moment you're depending on it.
