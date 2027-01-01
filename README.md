# HID Emulator

Wireless USB keyboard / mouse emulator built from an **ESP-01 (ESP8266)** and a **CH9329**
serial-to-USB-HID chip, with a flat dark control console for **Windows / Linux (PySide6)**
and **Android (native Java)**. Everything runs over a small custom UDP protocol (**HDL v1**)
on port **42010**.

```
 firmware/HID_emulator/HID_emulator.ino     ESP-01 firmware (Arduino / ESP8266 core)
 docs/PROTOCOL.md                           HDL v1 wire protocol + UART serial config protocol
 docs/screenshots/                          UI screenshots (desktop + Android)
 desktop/                                   PySide6 control client, UDP + serial simulators
 android/                                   Android native client (Java, Material 3 dark)
```

## Hardware

| ESP-01 (3.3 V) | CH9329 | Note |
|----------------|--------|------|
| GPIO1 (TX)     | RXD    | crossed UART, 9600 8N1 by default (`CH9329_BAUD`) |
| GPIO3 (RX)     | TXD    | |
| GPIO2          | MODE0  | firmware output, sampled by CH9329 at power-up / reset |
| GPIO0          | MODE1  | firmware output, sampled by CH9329 at power-up / reset |
| GND / VCC      | GND / 3V3 | CH9329 V33 tied to 3.3 V, CFG0 = CFG1 = HIGH (protocol mode) |

`CFG0 = CFG1 = HIGH` selects protocol transport mode; the firmware only uses the protocol
frames (`0x02` keyboard, `0x04` absolute mouse, `0x05` relative mouse, `0x06` custom HID,
`0x0F` reset).

Work modes (`MODE1 = GPIO0`, `MODE0 = GPIO2`):

| Mode | Name | MODE1 | MODE0 | Allowed traffic |
|------|------|-------|-------|-----------------|
| 0 | FULL     | 1 | 1 | keyboard + relative/absolute mouse + custom HID |
| 1 | KEYBOARD | 1 | 0 | standard keyboard only |
| 2 | COMBO    | 0 | 1 | keyboard + mouse (recommended for Linux / Android / macOS) |
| 3 | CUSTOM   | 0 | 0 | custom HID only (ESP <-> PC raw HID pipe) |

The firmware drives the two mode pins, sends a CH9329 software reset (`57 AB 00 0F 00 11`)
when the mode changes, persists the last mode in EEPROM and also enforces the mode for
every incoming HID frame.

> Note: GPIO0 is an ESP8266 boot strap pin. After a chip reset the pin returns to input
> (pulled high by the ESP-01 module) so normal boot is preserved; avoid holding GPIO0 low
> externally while flashing. If mode 2 / 3 are used on a custom PCB, keep MODE1 isolated
> with a series resistor or jumper so flashing is always possible.

#### Serial configuration (no reflashing)

The same UART0 also accepts an ASCII line protocol (at `CH9329_BAUD`, default 9600 8N1),
so WiFi credentials, UID and hostname note can be changed anytime from the desktop
"Configure device" page with a 3.3 V USB-TTL adapter on ESP GPIO1/GPIO3:

| Request | Response |
|---------|----------|
| `HID?` | `HID! HIDEMU/1 fw=1.2 uid=48494401 host=hid-48494401 mode=0 ip=dhcp` |
| `HID! GET` | `CFG uid=.. host=".." ssid=".." pass=".." ip=dhcp\|ip=.. mask=.. gw=.. dns=.. mode=0 fw=1.2` |
| `HID! SET ssid=".." pass=".." uid=<8hex\|random\|auto> host=".."` | `OK SET ...` (committed to EEPROM) |
| `HID! SET ip=dhcp` | DHCP addressing (static values stay stored) |
| `HID! SET ip=10.22.183.50 mask=255.255.255.0 gw=10.22.183.1 dns=8.8.8.8` | static IP (validated: contiguous mask, gateway inside subnet, `ERR net` otherwise) |
| `HID! REBOOT` | `OK REBOOT` |

Only printable lines starting with `H` are considered, so binary CH9329 ACK frames on
the same wire are ignored. Full details and escaping rules: `docs/PROTOCOL.md` section 8.
EEPROM record v3 stores `mode`, `ssid`, `pass`, `uid` (0 = chip id), `host`
(1..16 chars `a-z 0-9 -`) and the address mode (`ipMode` + static `ip/mask/gw/dns`),
CRC protected. Upgrading from v2 (fw 1.1) keeps WiFi/UID/hostname/mode and defaults to
DHCP; v1 only keeps WiFi + mode. Static/DHCP changes take effect after reboot. Old
firmware rejects the net keys; the desktop page detects that from the missing `ip=`
field and disables the address form. `DeviceInfo` has an optional trailing 20-byte
hostname field (58 bytes total), shown as the device title in both clients.

## Firmware macros (`firmware/HID_emulator/HID_emulator.ino`)

```c
#define WIFI_SSID       "ssid"
#define WIFI_PASSWORD   "password"
#define DEVICE_UID      0UL          // 0 = ESP chip id, or fixed 32-bit id e.g. 0x48310001UL
#define HID_UDP_PORT    42010
#define CH9329_BAUD     9600         // must match the CH9329 UART setting
#define OWNER_LEASE_MS  5000
```

Build with Arduino IDE (board *Generic ESP8266 Module*, ESP-01) or:

```bash
arduino-cli config add board_manager.additional_urls https://arduino.esp8266.com/stable/package_esp8266com_index.json
arduino-cli core install esp8266:esp8266
arduino-cli compile -b esp8266:esp8266:generic firmware/HID_emulator
```

UART0 is wired to the CH9329, so the firmware never prints debug text to `Serial`.
Diagnostics (forwarded frames, dropped frames, CRC / validation / CH9329 errors, RSSI,
lease, uptime) are reported in the `DeviceInfo` block that every client reads.

## Protocol (summary)

Frame: `'H' 'D' | VER | TYPE | SEQ(u16 LE) | LEN(u16 LE) | DATA | CRC16-LE`
CRC-16/CCITT-FALSE over `VER..DATA`. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

* `PING` -> device answers unicast with `DeviceInfo` (uid, ip, mode, lease, rssi,
  counters) = LAN discovery / precise UID -> address mapping. Discovery combines
  directed broadcast per real interface, a multithreaded unicast sweep of the local
  /24 (or any scope typed in the sidebar, e.g. `10.22.0.0/16`, `10.22.183.1-254`)
  and manual targets; see `docs/PROTOCOL.md` section 4.
* `CLAIM(nonce, force)` / `RELEASE` / `HEARTBEAT(nonce)` = ownership with a 5 s lease;
  lease expiry releases all keys. `force` steals control from another client.
  Firmware >= 1.3 refreshes the owner lease on every valid owner keyboard/mouse frame
  (not only on HEARTBEAT) and fixes a stale-timestamp check that could invalidate the
  owner at random; the desktop client sends heartbeats every 0.5 s and, if a lease is
  still lost (WiFi hiccup, device reboot), seamlessly re-claims (CLAIM without force)
  for up to 3 s keeping capture alive; a BUSY reply still drops control immediately.
* `SET_MODE`, `RELEASE_ALL`, `SET_CONFIG` (WiFi SSID/password + reboot), `REBOOT`,
  `FACTORY_RESET` = owner only (SET_MODE also allowed while free).
* `KB_REPORT` (8-byte boot report) = strict: CRC, length, ownership, mode, strictly newer
  sequence number, reserved byte zero, key usages `0x04..0x73`, no duplicates.
* `MS_REL` / `MS_ABS` = lenient: CRC, length, ownership, mode only (sequence not checked).
* `CUSTOM_HID` = raw 0..64 byte payload in mode 3.
* Every command is acknowledged with `ACK(type, code, seq)`; HID frames are unacknowledged.

## Desktop client (PySide6, Windows / Linux)

```bash
cd desktop
pip install -r requirements.txt        # PySide6, pynput, pyserial
python main.py
```

* **Configure device** page (sidebar button): pick the USB-TTL COM port (or type one),
  press Identify. The client probes 9600 / 115200 / 57600 / 38400 / 19200 / 4800 bps and
  locks only after the characteristic `HID! HIDEMU/1 ...` reply; the port selector and
  Identify are then disabled and the parameter form is unlocked. Read / edit UID (with a
  Random generator), Hostname note, WiFi SSID and password, and the address mode
  (DHCP or Static IP with IP / netmask / gateway / optional DNS), then Save or Save and
  reboot. All serial traffic is shown in the page's serial log.

* Device list: auto-discovery (2 s broadcast refresh + periodic multithreaded unicast
  sweep) plus manual `ip[:port]` targets; right-click a row to copy the address / forget
  a device / remove a manual target. The sidebar field under the manual input sets the
  sweep scope (default `auto` = local /24 per interface; also accepts CIDR, `a-b` ranges,
  single hosts or a comma separated list) and is remembered between runs.
* Take control / Force / Release control / Release all keys; lease countdown and
  READY / LIVE / BUSY / OFFLINE state are shown as pills. The last used device is selected
  automatically when it reappears.
* Work mode selector (Full / Keyboard / Combo / Custom), persisted on the device.
* Input capture: global keyboard + mouse hooks (pynput). Take control starts capture,
  releasing or losing control stops it. `Ctrl+Alt+F12` is the panic hotkey (stops capture
  and releases control). Pointer speed slider, invert scroll, text typing pad.
  On Windows, while the mouse cursor is inside the control window, every keyboard event
  is swallowed locally (Win key, Alt+Tab, Alt+F4, global hotkeys cannot fire or steal
  foreground) but is still forwarded to the remote device; moving the cursor out of the
  window (or releasing control) restores normal local keyboard behaviour. Ctrl+Alt+Del
  and UAC secure-desktop shortcuts cannot be intercepted by Windows design.
  Keyboard state is coalesced into 8-byte HID reports (6KRO + modifiers, one-shot
  Shift/Ctrl/Alt from the OS modifier state, duplicate presses ignored, 6-key overflow
  blocked). Mouse motion/buttons/wheel are coalesced and flushed every ~10 ms.
* Logs: **Input log** (keys, mouse buttons, wheel, typed text) and **Debug log**
  (protocol TX/RX, discovery, claims, errors, ACK codes); auto-scroll, verbose HID mode,
  clear.
* Language: English / Simplified Chinese toggle (persisted).
* On Linux, pynput requires an X11 session (XWayland); under pure Wayland global hooks are
  not available and the capture switch is disabled with a hint.

### Device simulator (no hardware needed)

```bash
cd desktop
python tools/sim_device.py --frames --mode 0     # emulates ESP-01 + CH9329, prints serial frames
QT_QPA_PLATFORM=offscreen python tools/selftest.py   # end-to-end test, writes docs/screenshots
```

`selftest.py` starts the simulator, exercises discovery, claim, mode switch, keyboard,
mouse and typing, and asserts the flow completes.

## Android client (native Java)

* Package `com.serinder.hidemulator`, minSdk 24, targetSdk 34, Material 3 forced dark.
* Full-screen layout with hidden system bars:
  * top bar: verified device UID / address, state pill, log button;
  * `KEYBOARD` page: forced landscape (`SENSOR_LANDSCAPE`) for wide, precise keys. A slim
    status strip shows UID / hostname / mode / state with the one-shot CTRL / SHIFT / ALT
    chips on the right; rows are weight based so they fill any landscape height (Esc,
    F1-F12, full US layout, arrows, sticky one-shot modifiers, auto-repeat on
    Backspace / Del / arrows, multi-touch via per-key touch streams, optional hardware
    keyboard pass-through);
  * `MOUSE` page: follows the sensor orientation (rotates back to portrait when selected
    from the landscape keyboard). Relative touchpad with whiteboard trail (drag = move,
    tap = left click, two-finger tap = right click, two-finger drag = scroll, long-press +
    drag = hold left button) and a button row (LMB / RMB / MMB / wheel up / wheel down);
  * left settings drawer: target card (UID, address, mode, state, lease), control buttons
    (take / release / force, release keys, reboot, factory reset), work mode rows, device
    list + manual add/remove + scan, pointer speed / scroll step sliders, haptic and
    keep-screen-on switches, device WiFi (SSID / password + apply & reboot);
  * log overlay with `INPUT` and `DEBUG` tabs, clear and auto-scroll.
* All socket I/O happens on a dedicated network thread; discovery, ownership lease,
  heartbeats, strict keyboard validation (server side) and lenient mouse are identical to
  the desktop client. Settings and manual targets persist in `SharedPreferences`.
* Android discovery: the UDP socket (and app process) is bound to the WiFi/Ethernet
  `Network` from `ConnectivityManager`, so discovery still works on phones that keep
  mobile data as the default route when the WiFi has no internet (common on campus /
  lab APs). Interface enumeration skips `rmnet/ccmni/tun/p2p` and prefers
  `wlan/eth`; a 4-thread unicast sweep of the local /24 runs every 5 s and on SCAN.
  The debug log shows the chosen local address and sweep ranges.
* Android lease robustness mirrors the desktop: heartbeats every 0.5 s, seamless
  re-claim (CLAIM without force, 3 s grace) after a `NOT_OWNER` heartbeat, and the
  socket is automatically rebound to the LAN network if sends keep failing
  ("network unreachable" - usually a per-app network permission or a WiFi/cellular
  switch). `Network unreachable` hints with fix suggestions are written to the
  DEBUG log once.

Build (JDK 17):

```bash
cd android
JAVA_HOME=<jdk17> ./gradlew assembleDebug          # app/build/outputs/apk/debug/app-debug.apk
```

Dependencies are pinned to versions available in a standard Android Studio cache
(`material 1.13.0`, `activity 1.8.0`, `appcompat 1.7.1`, `constraintlayout 2.2.1`).

## Screenshots

| | |
|---|---|
| Desktop (zh) | `docs/screenshots/desktop_main.png` |
| Desktop (en) | `docs/screenshots/desktop_main_en.png` |
| Desktop debug log | `docs/screenshots/desktop_debug.png` |
| Desktop configure device | `docs/screenshots/desktop_config.png` |
| Desktop configure idle | `docs/screenshots/desktop_config_idle.png` |
| Android keyboard | `docs/screenshots/android_keyboard.png` |
| Android mouse pad | `docs/screenshots/android_mouse.png` |
| Android drawer | `docs/screenshots/android_drawer.png` |
| Android debug log | `docs/screenshots/android_log.png` |

## Prebuilt release (`release/`)

| File | Description |
|------|-------------|
| `release/HIDEmulatorSetup.exe` | Windows setup (PySide6). Choose install folder, optionally create Desktop / Start Menu shortcuts, optionally launch. Default per-user path `%LOCALAPPDATA%\Programs\HIDEmulator` (no admin needed). Silent mode: `HIDEmulatorSetup.exe --silent --dir "D:\Apps\HIDEmulator" [--no-desktop] [--no-startmenu] [--no-launch]`. |
| `release/HIDEmulator/` | Portable (unpacked) desktop build: run `HIDEmulator.exe` directly. |
| `release/HIDEmulator-android.apk` | Android client (debug-signed, minSdk 24). |
| `release/hidemu_icon.png` | Shared brand icon (256 px; full sources in `assets/brand/`). |

### Rebuild from source

```bash
# 1. icons (desktop ICO/PNG + Android mipmaps/adaptive icon)
python tools/make_icons.py

# 2. desktop executable (PyInstaller onedir)
cd desktop
ROOT=$(cd .. && pwd -W 2>/dev/null || pwd)
python -m PyInstaller --noconfirm --clean --windowed --name HIDEmulator   --icon "$ROOT/desktop/hidemu/assets/hidemu.ico"   --add-data "$ROOT/desktop/hidemu/assets;hidemu/assets"   --collect-submodules pynput --collect-submodules serial   --distpath "$ROOT/release" --workpath "$ROOT/build/desktop" --specpath "$ROOT/build/spec"   "$ROOT/desktop/main.py"

# 3. installer (single-file exe with release/HIDEmulator embedded)
cd "$ROOT"
python -m PyInstaller --noconfirm --clean --onefile --windowed --name HIDEmulatorSetup   --icon "$ROOT/desktop/hidemu/assets/hidemu.ico"   --add-data "$ROOT/release/HIDEmulator;HIDEmulator"   --add-data "$ROOT/installer/assets/icon.ico;assets"   --add-data "$ROOT/installer/assets/icon.png;assets"   --add-data "$ROOT/installer/assets/check.png;assets"   --distpath "$ROOT/release" --workpath "$ROOT/build/installer" --specpath "$ROOT/build/spec_inst"   "$ROOT/installer/installer.py"

# 4. Android
cd android && JAVA_HOME=<jdk17> ./gradlew assembleDebug
```
