# HID Emulator - LAN Control Protocol (HDL v1)

Custom UDP protocol between control clients (desktop / Android) and the
ESP-01 + CH9329 device. Default device port: **42010/UDP**.

All multi-byte integers are little-endian. Strings are UTF-8, length-prefixed.

## 1. Frame layout

```
+--------+--------+-----+------+-----+-----------+-------+
| 'H'    | 'D'    | VER | TYPE | SEQ | LEN       | DATA  | CRC16 |
| 0x48   | 0x44   | 1 B | 1 B  | u16 | u16 (LE)  | LEN B | u16   |
+--------+--------+-----+------+-----+-----------+-------+
```

* `VER`  = `0x01`
* `SEQ`  = request sequence number, echoed inside `ACK` payload
* `LEN`  = payload length (0..1400)
* `CRC16`= CRC-16/CCITT-FALSE (poly `0x1021`, init `0xFFFF`, no reflection,
  xorout 0) computed over `VER .. DATA` (i.e. header bytes 2..7+LEN, magic excluded)

Request types are listed below. The device answers commands with
`ACK (0x80)`. HID report frames (`0x10`, `0x20`, `0x21`, `0x30`) are never
acknowledged; the device counts errors and reports them in `ACK(INFO)`.

## 2. Message types

| Type | Name        | Direction | Payload |
|------|-------------|-----------|---------|
| 0x01 | PING        | C -> D    | nonce u32 |
| 0x02 | CLAIM       | C -> D    | nonce u32, flags u8 (bit0 = force takeover) |
| 0x03 | RELEASE     | C -> D    | - |
| 0x04 | HEARTBEAT   | C -> D    | nonce u32 |
| 0x05 | SET_MODE    | C -> D    | mode u8 (0..3) |
| 0x06 | SET_CONFIG  | C -> D    | ssidLen u8, ssid, passLen u8, pass, flags u8 (bit0 reboot) |
| 0x07 | REBOOT      | C -> D    | - |
| 0x08 | FACTORY_RESET | C -> D  | - |
| 0x09 | RELEASE_ALL | C -> D    | - (releases all keys/buttons, keeps control) |
| 0x0A | INFO        | C -> D    | - |
| 0x10 | KB_REPORT   | C -> D    | 8 bytes USB HID boot keyboard report: mod, 0x00, key1..key6 |
| 0x20 | MS_REL      | C -> D    | buttons u8, dx i8, dy i8, wheel i8 |
| 0x21 | MS_ABS      | C -> D    | buttons u8, x u16, y u16, wheel i8 (x/y in 0..4095) |
| 0x30 | CUSTOM_HID  | C -> D    | 0..64 raw bytes (only work mode 3) |
| 0x80 | ACK         | D -> C    | ackedType u8, code u8, seq u16 (echo), data... |

### ACK codes

| Code | Name        | Meaning |
|------|-------------|---------|
| 0 | OK           | success |
| 1 | BUSY         | controlled by another client (CLAIM without force) |
| 2 | NOT_OWNER    | sender is not the current controller |
| 3 | BAD_CRC      | checksum mismatch |
| 4 | BAD_LEN      | payload length invalid |
| 5 | BAD_MODE     | command not available in current work mode |
| 6 | BAD_PARAM    | parameter out of range |
| 7 | UNSUPPORTED  | unknown command |
| 8 | NOT_READY    | WiFi not connected |

`ACK` for `PING` and `INFO` carries the DeviceInfo block as `data`.

### DeviceInfo block (38 bytes, 58 bytes with the v1.1 hostname extension)

| Offset | Size | Field |
|--------|------|-------|
| 0  | 4 | uid (u32, device unique id; chip id or `DEVICE_UID`) |
| 4  | 2 | device UDP port |
| 6  | 1 | work mode (0..3) |
| 7  | 1 | controlled flag (0 free, 1 owned) |
| 8  | 2 | firmware version: major u8, minor u8 |
| 10 | 4 | uptime seconds |
| 14 | 1 | wifi RSSI (i8, dBm) |
| 15 | 4 | keyboard reports forwarded (u32) |
| 19 | 4 | mouse reports forwarded (u32) |
| 23 | 2 | dropped frames (mode/ownership rejected) |
| 25 | 2 | CRC errors |
| 27 | 2 | sequence/validation errors (keyboard) |
| 29 | 2 | CH9329 NAK/ack errors |
| 31 | 1 | pending keyboard report (0/1) |
| 32 | 4 | owner IP (0 when free) |
| 36 | 2 | lease remaining milliseconds |
| 38 | 20 | hostname note, UTF-8, zero padded (optional extension, present when block length >= 58) |

Total 38 bytes for firmware <= 1.0, 58 bytes for firmware >= 1.1. Parsers that
only know the first 38 bytes stay compatible; new parsers read `host` when the
block is at least 58 bytes long.

## 8. Serial configuration protocol (UART0, same baud as `CH9329_BAUD`, 8N1)

The ESP-01 UART0 doubles as a line based configuration port, so WiFi
credentials, UID and hostname can be changed without reflashing. Connect a
3.3 V USB-TTL adapter to ESP GPIO1 (TX) and GPIO3 (RX) and use the desktop
"Configure device" page. Lines are ASCII, terminated by `\r` or `\n`.
Binary CH9329 acknowledgement frames on the same wire are ignored: a
configuration line only starts when the first byte is `H` and must stay
printable.

| Request | Response |
|---------|----------|
| `HID?` | `HID! HIDEMU/1 fw=1.2 uid=48494401 host=hid-48494401 mode=0 ip=dhcp` |
| `HID! GET` | `CFG uid=.. host=".." ssid=".." pass=".." ip=dhcp\|ip=.. mask=.. gw=.. dns=.. mode=0 fw=1.2` |
| `HID! SET ssid=".." pass=".." uid=<8hex\|random\|auto> host=".."` | `OK SET ...` |
| `HID! SET ip=dhcp` | `OK SET ... ip=dhcp` (keeps stored static values in EEPROM) |
| `HID! SET ip=10.22.183.50 mask=255.255.255.0 gw=10.22.183.1 [dns=8.8.8.8]` | `OK SET ... ip=10.22.183.50 mask=.. gw=.. dns=..` |
| `HID! REBOOT` | `OK REBOOT` (restart after 150 ms) |
| any malformed / unsupported request | `ERR <reason>` (`SYNTAX`, `key`, `ssid`, `pass`, `uid`, `host`, `ip`, `mask`, `gw`, `dns`, `net`, `UNKNOWN`) |

* Keys in `SET` are optional and can be combined (`ssid`, `pass`, `uid`, `host`).
  Unchanged fields keep their current value; a successful `SET` commits the
  whole record to EEPROM (CRC protected) and takes effect for the identity
  immediately; WiFi credentials and the mDNS/DHCP hostname apply on reboot.
* Quoted values are UTF-8 bytes; inside quotes `\"`, `\\`, `\n`, `\r` escapes
  are supported (SSID/passwords may contain spaces, quotes and backslashes).
* `ssid`: 1..32 bytes. `pass`: 0..64 bytes (empty = open network).
* `host`: 1..16 chars of `a-z 0-9 -` (upper case is folded to lower case),
  also used as `WiFi.hostname(...)`.
* `uid`: 8 hex digits (optionally `0x` prefixed, non-zero), `random` (firmware
  generates a new non-zero 32-bit id) or `auto` (revert to the ESP chip id).
* Clients probe the port at 9600, 115200, 57600, 38400, 19200 and 4800 bps
  and lock only when the characteristic `HID! HIDEMU/1 ...` reply is seen.
* **IP mode (firmware >= 1.2)**: `ip=dhcp` (default) uses DHCP; `ip=<addr>`
  switches to a static address and `ip=static` re-enables static mode with
  the stored values. `mask`, `gw`, `dns` can be sent in any order and combined
  with the other keys; `dns=0.0.0.0` (or omitted) uses the gateway. Static
  mode validation (`ERR net`): netmask must be contiguous, IP must be a usable
  host address (not network/broadcast), gateway must be a host inside the same
  subnet and differ from the IP. Switching to `ip=dhcp` keeps the stored
  static values so static mode can be re-enabled without retyping.
* Switching IP mode applies after `HID! REBOOT` (the firmware calls
  `WiFi.config(ip, gw, mask, dns)` before every `WiFi.begin()` while static).
  Old firmware (<= 1.1) rejects the net keys with `ERR key`; the desktop client
  detects the missing `ip=` field in `CFG` and disables the address form.
* EEPROM record v3 adds `ipMode` + static `ip/mask/gw/dns` after the v2 fields
  (CRC protected, same magic). A v2 (fw 1.1) record is migrated automatically
  on first boot keeping WiFi, UID, hostname and mode, with IP mode = DHCP; v1
  records keep WiFi + mode. Only erased/corrupt records fall back to the
  macros `WIFI_SSID`, `WIFI_PASSWORD`, `DEVICE_UID` and `hid-<uid hex>`.

## 3. Work modes (CH9329 MODE1/MODE0)

| Mode | Name | MODE1 | MODE0 | Allowed HID traffic |
|------|------|-------|-------|---------------------|
| 0 | FULL     (KB + mouse + custom HID) | 1 | 1 | KB, MS_REL, MS_ABS, CUSTOM |
| 1 | KEYBOARD (standard keyboard only)  | 1 | 0 | KB only |
| 2 | COMBO    (KB + mouse)              | 0 | 1 | KB, MS_REL, MS_ABS |
| 3 | CUSTOM   (custom HID only)         | 0 | 0 | CUSTOM only |

The firmware drives `MODE1 = GPIO0`, `MODE0 = GPIO2`, persists the last
selected mode in EEPROM (survives power loss) and issues a CH9329 software
reset (`57 AB 00 0F 00 11`) after changing the pins.

## 4. Ownership / lease

1. Client sends `PING` -> device replies unicast `ACK(PING, OK, DeviceInfo)`
   to the source address. This resolves UID -> current IP and keeps the
   device list fresh ("precise location").

### Discovery strategy (both clients)

Broadcast discovery alone is unreliable on enterprise / guest WiFi (APs drop
limited broadcasts, client isolation, multi-homed hosts choosing the wrong
default interface). Clients therefore combine three mechanisms:

* **Directed broadcast per interface**: enumerate real IPv4 interfaces with
  their prefix lengths and send PING to each subnet broadcast address
  (e.g. `10.22.183.255` for `/24`, `10.22.255.255` for `/16`). The limited
  broadcast `255.255.255.255` is only used when no interface can be
  enumerated (on a multi-homed host it leaves through the default route and
  replies come back with the wrong source address).
* **Multithreaded unicast sweep**: a worker pool (8 threads desktop, 4 threads
  Android, about 2000 pings/s) sends PING to every host address in the sweep
  scope and collects replies. Scope `auto` (default) covers the local `/24`
  of every interface (or the interface subnet itself for prefixes >= /24).
  The desktop sidebar field also accepts explicit scopes:
  `10.22.0.0/16` (prefix 16..32), `10.22.183.*`, `10.22.183.1-254`,
  `10.22.183.1-10.22.183.254`, `10.22.183.104` or a comma separated list;
  the scope is persisted. This finds a device on a `/16` LAN even when
  broadcasts are filtered (sweep PINGs use sequence 0 and do not affect RTT).
* **Manual targets / remembered devices**: `ip[:port]` entries and every
  already discovered device are pinged every 2 s.
2. Client sends `CLAIM(nonce, flags)`. Granted when the device is free, or
   the same `(ip, port, nonce)` already owns it, or `force` is set (steals).
   Otherwise `ACK(CLAIM, BUSY)`.
3. While owning, the client sends `HEARTBEAT(nonce)` (desktop: every 0.5 s,
   Android: every 1 s). Lease is 5 s. When the lease expires the device
   releases all keys/buttons and becomes free. Since firmware 1.3 any valid
   HID report from the owner (`KB_REPORT`, `MS_REL`, `MS_ABS`, `CUSTOM_HID`,
   `RELEASE_ALL`, `SET_MODE`) also refreshes the lease. If the desktop client
   gets `NOT_OWNER` on a heartbeat it keeps capture alive and retries
   `CLAIM` (non force) for up to 3 s; `BUSY` drops control immediately.
4. Only the owner's `(ip, port)` may send HID reports, `SET_MODE`,
   `SET_CONFIG`, `REBOOT`, `FACTORY_RESET`, `RELEASE_ALL`.
5. `PING` / `INFO` are always answered (read-only, no ownership).
6. `SET_MODE` is accepted from the owner, or from anybody while the device
   is free.

## 5. Validation rules

Keyboard (`0x10`) - strict, any failure drops the report and bumps a counter:

* frame CRC valid, payload length exactly 8
* sender is the active owner with a live lease
* type allowed in current work mode
* `SEQ` strictly newer than the previous accepted keyboard SEQ (mod 65536);
  duplicates and replays are rejected
* `report[1] == 0x00` (reserved byte)
* every key slot is `0x00` or in `0x04..0x73` (no error codes / modifiers /
  reserved usages inside the key array)
* no duplicate non-zero key codes

Mouse (`0x20`, `0x21`) - lenient:

* frame CRC valid, payload length as specified, owner check, mode check
* `SEQ` is not checked (packets may be dropped/reordered on a busy link)

## 6. HID usage notes

* Keyboard modifiers: bit0 LCtrl, bit1 LShift, bit2 LAlt, bit3 LGUI,
  bit4 RCtrl, bit5 RShift, bit6 RAlt, bit7 RGUI.
* Mouse buttons: bit0 left, bit1 right, bit2 middle.
* Wheel: +1 scroll up, -1 scroll down.

## 7. CH9329 serial mapping (firmware internal)

Frame: `57 AB 00 CMD LEN DATA... SUM` (SUM = low byte of sum of all prior bytes).

| HID frame | CH9329 CMD | DATA |
|-----------|-----------|------|
| KB_REPORT | 0x02 | 8-byte boot report |
| MS_REL    | 0x05 | `01 buttons dx dy wheel` |
| MS_ABS    | 0x04 | `02 buttons xL xH yL yH wheel` |
| CUSTOM    | 0x06 | raw payload (0..64) |
| GET_INFO  | 0x01 | none |
| RESET     | 0x0F | none |

The firmware keeps a state-coalescing output queue: only the newest keyboard
report and accumulated mouse delta/buttons are held, and frames are written
to the UART only when `availableForWrite()` can take a whole frame (UART is
9600 bps by default, 14-byte keyboard frame = ~14.6 ms).
