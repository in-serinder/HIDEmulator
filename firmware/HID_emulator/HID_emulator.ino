/*
 * HID Emulator firmware - ESP-01 (ESP8266) + CH9329
 *
 * Hardware (ESP-01, 3.3V):
 *   ESP GPIO1 (TX)  -> CH9329 RXD      (crossed UART, 9600 8N1 default)
 *   ESP GPIO3 (RX)  <- CH9329 TXD
 *   ESP GPIO2       -> CH9329 MODE0
 *   ESP GPIO0       -> CH9329 MODE1
 *   CH9329 CFG0 = HIGH, CFG1 = HIGH    (protocol transport mode 0)
 *
 * Work modes (CH9329 MODE1, MODE0):
 *   0 FULL     1 1  keyboard + mouse + custom HID
 *   1 KEYBOARD 1 0  standard keyboard only
 *   2 COMBO    0 1  keyboard + mouse
 *   3 CUSTOM   0 0  custom HID only
 *
 * NOTE: UART0 is wired to the CH9329, therefore this sketch never prints
 *       debug text to Serial. Diagnostics are exposed through the UDP
 *       protocol (counters in DeviceInfo).
 *
 * Serial configuration (no reflash needed), line based at CH9329_BAUD:
 *     HID?                                  -> HID! HIDEMU/1 fw=.. uid=.. host=.. mode=..
 *     HID! GET                              -> CFG uid=.. host=".." ssid=".." pass=".." mode=.. fw=..
 *     HID! SET ssid=".." pass=".." uid=.. host=".." [ip=dhcp | ip=<addr> mask=.. gw=.. dns=..]
 *                                           -> OK SET ...   (stored in EEPROM, uid: 8 hex | random | auto)
 *   PersistCfg v3 keeps mode, WiFi credentials, UID, hostname and IP settings
 *   (DHCP or static address/mask/gateway/DNS); v1/v2 records are migrated.
 *     HID! REBOOT                           -> OK REBOOT    (restarts after 150 ms)
 *   Only printable lines starting with 'H' are treated as configuration input,
 *   binary CH9329 acknowledgement frames on the same wire are ignored.
 *
 * NOTE: GPIO0 is a boot strap pin of the ESP8266. When the persisted mode
 *       drives MODE1 low (mode 2 or 3) the pin stays low while running; a
 *       watchdog/brown-out reset in that state would enter flash download
 *       mode. MODE1 should be isolated (jumper / weak pull-up / open
 *       collector) if modes 2/3 are used in the field.
 */

#include <ESP8266WiFi.h>
#include <WiFiUdp.h>
#include <EEPROM.h>
#include <string.h>
#include <stddef.h>

/* ------------------------------ user macros ------------------------------ */

#define WIFI_SSID       "ssid"
#define WIFI_PASSWORD   "password"

/* 0 = derive from ESP chip id, otherwise fixed 32-bit id (e.g. 0x48310001UL) */
#define DEVICE_UID      0UL

#define HID_UDP_PORT    42010
#define CH9329_BAUD     9600
#define OWNER_LEASE_MS  5000

#define MODE0_PIN       2       /* GPIO2 -> CH9329 MODE0 */
#define MODE1_PIN       0       /* GPIO0 -> CH9329 MODE1 */

#define FW_MAJOR        1
#define FW_MINOR        3
#define PROTO_VER       0x01
#define CFG_MAGIC       0x48494445UL   /* "HIDE" */
#define CFG_VERSION     3

#define HOST_MAX        16
#define MAX_PACKET      160
#define MAX_DATA        1400

/* --------------------------- protocol constants -------------------------- */

enum {
  T_PING        = 0x01,
  T_CLAIM       = 0x02,
  T_RELEASE     = 0x03,
  T_HEARTBEAT   = 0x04,
  T_SET_MODE    = 0x05,
  T_SET_CONFIG  = 0x06,
  T_REBOOT      = 0x07,
  T_FACTORY     = 0x08,
  T_RELEASE_ALL = 0x09,
  T_INFO        = 0x0A,
  T_KB_REPORT   = 0x10,
  T_MS_REL      = 0x20,
  T_MS_ABS      = 0x21,
  T_CUSTOM_HID  = 0x30,
  T_ACK         = 0x80
};

enum {
  C_OK = 0,
  C_BUSY = 1,
  C_NOT_OWNER = 2,
  C_BAD_CRC = 3,
  C_BAD_LEN = 4,
  C_BAD_MODE = 5,
  C_BAD_PARAM = 6,
  C_UNSUPPORTED = 7,
  C_NOT_READY = 8
};

/* CH9329 command codes */
#define CH_GET_INFO   0x01
#define CH_KB         0x02
#define CH_MS_ABS     0x04
#define CH_MS_REL     0x05
#define CH_CUSTOM     0x06
#define CH_RESET      0x0F

/* --------------------------------- state --------------------------------- */

struct PersistCfg {
  uint32_t magic;
  uint16_t ver;
  uint8_t  mode;
  uint8_t  ssidLen;
  char     ssid[33];
  uint8_t  passLen;
  char     pass[65];
  uint32_t uid;                /* 0 = derive from ESP chip id */
  char     host[HOST_MAX + 1]; /* empty = "hid-<uid>" */
  uint8_t  ipMode;             /* 0 = DHCP, 1 = static */
  uint8_t  pad[3];
  uint8_t  ip[4];              /* static address  */
  uint8_t  mask[4];            /* subnet mask     */
  uint8_t  gw[4];              /* default gateway */
  uint8_t  dns[4];             /* DNS, 0.0.0.0 = gateway */
  uint16_t crc;
};

/* legacy EEPROM layouts, only read for migration */
struct PersistCfgV2 {
  uint32_t magic;
  uint16_t ver;
  uint8_t  mode;
  uint8_t  ssidLen;
  char     ssid[33];
  uint8_t  passLen;
  char     pass[65];
  uint32_t uid;
  char     host[HOST_MAX + 1];
  uint16_t crc;
};

struct PersistCfgV1 {
  uint32_t magic;
  uint16_t ver;
  uint8_t  mode;
  uint8_t  ssidLen;
  char     ssid[33];
  uint8_t  passLen;
  char     pass[65];
  uint16_t crc;
};

struct Owner {
  bool     valid;
  uint32_t ip;      /* packed little-endian: [0] | [1]<<8 ... */
  uint16_t port;
  uint32_t nonce;
  uint32_t lastSeen;
};

static PersistCfg cfg;
static WiFiUDP udp;
static Owner owner;

static uint32_t devUid = 0;
static char     hostStr[HOST_MAX + 1];
static bool     udpStarted = false;
static uint32_t lastWifiTry = 0;
static uint32_t rebootAt = 0;
static bool     rebootPending = false;

/* stats */
static uint16_t statDropped = 0;
static uint16_t statCrcErr = 0;
static uint16_t statValErr = 0;
static uint16_t statChipErr = 0;
static uint32_t statTxKb = 0;
static uint32_t statTxMs = 0;

/* HID state coalescing */
static uint8_t  kbPending[8];
static uint8_t  kbLastSent[8];
static bool     kbDirty = false;
static uint16_t lastKbSeq = 0;
static bool     kbSeqInit = false;

static uint8_t  relButtons = 0;
static int32_t  relDx = 0, relDy = 0, relWheel = 0;
static bool     relDirty = false;

static bool     absPending = false;
static uint8_t  absButtons = 0;
static uint16_t absX = 0, absY = 0;
static int8_t   absWheel = 0;

/* CH9329 UART response parser */
static uint8_t  rxBuf[80];
static uint8_t  rxLen = 0;
static char     lineBuf[448];
static uint8_t  lineLen = 0;
static uint8_t  chLastStatus = 0;
static uint8_t  chLastCmd = 0;
static uint32_t lastInfoReq = 0;

static uint8_t  pkt[MAX_PACKET];

/* ------------------------------ small helpers ---------------------------- */

static uint16_t rd16(const uint8_t *p) {
  return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t rd32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
         ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void wr16(uint8_t *p, uint16_t v) {
  p[0] = (uint8_t)(v & 0xFF);
  p[1] = (uint8_t)((v >> 8) & 0xFF);
}

static void wr32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)(v & 0xFF);
  p[1] = (uint8_t)((v >> 8) & 0xFF);
  p[2] = (uint8_t)((v >> 16) & 0xFF);
  p[3] = (uint8_t)((v >> 24) & 0xFF);
}

/* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, xorout 0 */
static uint16_t crc16(const uint8_t *data, uint16_t len) {
  uint16_t crc = 0xFFFF;
  for (uint16_t i = 0; i < len; i++) {
    crc ^= (uint16_t)data[i] << 8;
    for (uint8_t b = 0; b < 8; b++) {
      if (crc & 0x8000) crc = (uint16_t)((crc << 1) ^ 0x1021);
      else              crc = (uint16_t)(crc << 1);
    }
  }
  return crc;
}

static int8_t clamp8(int32_t v) {
  if (v > 127)  return 127;
  if (v < -127) return -127;
  return (int8_t)v;
}

/* ------------------------------ configuration ---------------------------- */

static bool parseIpv4(const char *s, uint8_t out[4]) {
  const char *p = s;
  for (uint8_t part = 0; part < 4; part++) {
    if (*p < '0' || *p > '9') return false;
    uint16_t v = 0;
    uint8_t digits = 0;
    while (*p >= '0' && *p <= '9') {
      v = (uint16_t)(v * 10 + (uint16_t)(*p - '0'));
      if (v > 255) return false;
      p++;
      digits++;
      if (digits > 3) return false;
    }
    out[part] = (uint8_t)v;
    if (part < 3) {
      if (*p != '.') return false;
      p++;
    }
  }
  return *p == 0;
}

static void formatIpv4(const uint8_t a[4], char *out, size_t cap) {
  snprintf(out, cap, "%u.%u.%u.%u", (unsigned)a[0], (unsigned)a[1],
           (unsigned)a[2], (unsigned)a[3]);
}

static uint32_t ipv4ToU32(const uint8_t a[4]) {
  return ((uint32_t)a[0] << 24) | ((uint32_t)a[1] << 16) |
         ((uint32_t)a[2] << 8) | (uint32_t)a[3];
}

/* usable unicast host address (rejects 0/8, loopback, multicast, limited bcast) */
static bool ipv4ValidHost(const uint8_t a[4]) {
  if (a[0] == 0 || a[0] == 127 || a[0] >= 224) return false;
  return true;
}

/* contiguous netmask, prefix 1..32 (e.g. 255.255.255.0, 255.255.240.0) */
static bool ipv4MaskValid(const uint8_t m[4]) {
  uint32_t v = ipv4ToU32(m);
  if (v == 0UL) return false;
  uint32_t inv = ~v;
  return (inv & (inv + 1UL)) == 0UL;
}

static bool ipv4HostInNet(const uint8_t a[4], const uint8_t m[4]) {
  if (!ipv4ValidHost(a)) return false;
  uint32_t av = ipv4ToU32(a);
  uint32_t mv = ipv4ToU32(m);
  uint32_t host = av & ~mv;
  uint32_t bcast = ~mv;
  if (mv != 0xFFFFFFFFUL && (host == 0UL || host == bcast)) return false;
  return true;
}

static bool ipv4Zero(const uint8_t a[4]) {
  return (a[0] | a[1] | a[2] | a[3]) == 0;
}

static bool staticNetValid(const uint8_t ip[4], const uint8_t mask[4],
                           const uint8_t gw[4], const uint8_t dns[4]) {
  if (!ipv4MaskValid(mask)) return false;
  if (!ipv4HostInNet(ip, mask)) return false;
  if (!ipv4HostInNet(gw, mask)) return false;
  if (memcmp(ip, gw, 4) == 0) return false;
  uint32_t mv = ipv4ToU32(mask);
  if ((ipv4ToU32(ip) & mv) != (ipv4ToU32(gw) & mv)) return false;
  if (!ipv4Zero(dns) && !ipv4ValidHost(dns)) return false;
  return true;
}

static void cfgDefaults(PersistCfg *c) {
  memset(c, 0, sizeof(*c));
  c->magic = CFG_MAGIC;
  c->ver = CFG_VERSION;
  c->mode = 0;
  c->ssidLen = (uint8_t)strlen(WIFI_SSID);
  if (c->ssidLen > 32) c->ssidLen = 32;
  memcpy(c->ssid, WIFI_SSID, c->ssidLen);
  c->passLen = (uint8_t)strlen(WIFI_PASSWORD);
  if (c->passLen > 64) c->passLen = 64;
  memcpy(c->pass, WIFI_PASSWORD, c->passLen);
  c->uid = 0;
  c->ipMode = 0;                 /* DHCP by default, static fields empty */
  c->crc = crc16((const uint8_t *)c, (uint16_t)offsetof(PersistCfg, crc));
}

static bool cfgValid(const PersistCfg *c) {
  if (c->magic != CFG_MAGIC || c->ver != CFG_VERSION) return false;
  if (c->mode > 3 || c->ssidLen > 32 || c->passLen > 64) return false;
  if (memchr(c->host, 0, sizeof(c->host)) == NULL) return false;
  if (strlen(c->host) > HOST_MAX) return false;
  if (c->ipMode > 1) return false;
  if (c->ipMode == 1 && !staticNetValid(c->ip, c->mask, c->gw, c->dns)) return false;
  uint16_t crc = crc16((const uint8_t *)c, (uint16_t)offsetof(PersistCfg, crc));
  return crc == c->crc;
}

static void cfgSave() {
  cfg.crc = crc16((const uint8_t *)&cfg, (uint16_t)offsetof(PersistCfg, crc));
  EEPROM.put(0, cfg);
  EEPROM.commit();
}

static void cfgLoad() {
  EEPROM.begin(512);
  PersistCfg tmp;
  EEPROM.get(0, tmp);
  if (cfgValid(&tmp)) {
    cfg = tmp;
    return;
  }

  /* migrate v2 record (fw 1.1): keep WiFi, UID, hostname and mode; IP -> DHCP */
  PersistCfgV2 v2;
  EEPROM.get(0, v2);
  if (v2.magic == CFG_MAGIC && v2.ver == 2 && v2.mode <= 3 &&
      v2.ssidLen <= 32 && v2.passLen <= 64 &&
      memchr(v2.host, 0, sizeof(v2.host)) != NULL &&
      strlen(v2.host) <= HOST_MAX &&
      crc16((const uint8_t *)&v2, (uint16_t)offsetof(PersistCfgV2, crc)) == v2.crc) {
    cfgDefaults(&cfg);
    cfg.mode = v2.mode;
    cfg.ssidLen = v2.ssidLen;
    memcpy(cfg.ssid, v2.ssid, sizeof(cfg.ssid));
    cfg.passLen = v2.passLen;
    memcpy(cfg.pass, v2.pass, sizeof(cfg.pass));
    cfg.uid = v2.uid;
    memcpy(cfg.host, v2.host, sizeof(cfg.host));
    cfgSave();
    return;
  }

  /* migrate v1 record (fw 1.0): WiFi + mode only */
  PersistCfgV1 v1;
  EEPROM.get(0, v1);
  if (v1.magic == CFG_MAGIC && v1.ver == 1 && v1.mode <= 3 &&
      v1.ssidLen <= 32 && v1.passLen <= 64 &&
      crc16((const uint8_t *)&v1, (uint16_t)offsetof(PersistCfgV1, crc)) == v1.crc) {
    cfgDefaults(&cfg);
    cfg.mode = v1.mode;
    cfg.ssidLen = v1.ssidLen;
    memcpy(cfg.ssid, v1.ssid, sizeof(cfg.ssid));
    cfg.passLen = v1.passLen;
    memcpy(cfg.pass, v1.pass, sizeof(cfg.pass));
    cfgSave();
    return;
  }

  cfgDefaults(&cfg);
  cfgSave();
}

/* ------------------------------ CH9329 driver ---------------------------- */

static uint8_t buildChFrame(uint8_t cmd, const uint8_t *data, uint8_t dlen, uint8_t *out) {
  uint8_t n = 0;
  uint16_t sum = 0x57 + 0xAB + 0x00 + cmd + dlen;
  out[n++] = 0x57;
  out[n++] = 0xAB;
  out[n++] = 0x00;
  out[n++] = cmd;
  out[n++] = dlen;
  for (uint8_t i = 0; i < dlen; i++) {
    out[n++] = data[i];
    sum += data[i];
  }
  out[n++] = (uint8_t)(sum & 0xFF);
  return n;
}

static void chSend(uint8_t cmd, const uint8_t *data, uint8_t dlen) {
  uint8_t frame[80];
  uint8_t n = buildChFrame(cmd, data, dlen, frame);
  Serial.write(frame, n);
}

static void chSendKb(const uint8_t r[8]) {
  uint8_t frame[16];
  uint8_t n = buildChFrame(CH_KB, r, 8, frame);
  Serial.write(frame, n);
}

static void chSendRel(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
  uint8_t d[5] = { 0x01, buttons, (uint8_t)dx, (uint8_t)dy, (uint8_t)wheel };
  chSend(CH_MS_REL, d, 5);
}

static void chSendAbs(uint8_t buttons, uint16_t x, uint16_t y, int8_t wheel) {
  uint8_t d[7];
  d[0] = 0x02;
  d[1] = buttons & 0x07;
  d[2] = (uint8_t)(x & 0xFF);
  d[3] = (uint8_t)((x >> 8) & 0x0F);
  d[4] = (uint8_t)(y & 0xFF);
  d[5] = (uint8_t)((y >> 8) & 0x0F);
  d[6] = (uint8_t)wheel;
  chSend(CH_MS_ABS, d, 7);
}

static void chReset() {
  chSend(CH_RESET, NULL, 0);
}

/* ------------------------ serial line configuration ---------------------- */

static size_t appendStr(char *out, size_t cap, size_t pos, const char *str) {
  while (*str && pos + 1 < cap) out[pos++] = *str++;
  if (pos < cap) out[pos] = 0;
  return pos;
}

static size_t appendQuoted(char *out, size_t cap, size_t pos, const char *val) {
  if (pos + 1 < cap) out[pos++] = '"';
  for (const char *p = val; *p; p++) {
    char c = *p;
    if (c == '"' || c == '\\') {
      if (pos + 2 >= cap) break;
      out[pos++] = '\\';
      out[pos++] = c;
    } else if (c == '\n' || c == '\r') {
      if (pos + 2 >= cap) break;
      out[pos++] = '\\';
      out[pos++] = (c == '\n') ? 'n' : 'r';
    } else {
      if (pos + 1 >= cap) break;
      out[pos++] = c;
    }
  }
  if (pos + 1 < cap) out[pos++] = '"';
  if (pos < cap) out[pos] = 0;
  return pos;
}

static void cfgReply(const char *str) {
  /* write() yields while the UART drains; refusing long replies when the TX
   * buffer is momentarily short would silently drop CFG/SET responses */
  size_t n = strlen(str);
  Serial.write((const uint8_t *)str, n);
  Serial.write((const uint8_t *)"\r\n", 2);
}

static void updateIdentity() {
  devUid = (cfg.uid != 0UL) ? cfg.uid : (uint32_t)ESP.getChipId();
  if (cfg.host[0] != 0) {
    strncpy(hostStr, cfg.host, HOST_MAX);
    hostStr[HOST_MAX] = 0;
  } else {
    snprintf(hostStr, sizeof(hostStr), "hid-%08x", (unsigned int)devUid);
  }
}

static void replyHello() {
  char out[200];
  char ipb[16];
  if (cfg.ipMode == 1) {
    formatIpv4(cfg.ip, ipb, sizeof(ipb));
  } else {
    strcpy(ipb, "dhcp");
  }
  snprintf(out, sizeof(out), "HID! HIDEMU/1 fw=%d.%d uid=%08X host=%s mode=%u ip=%s",
           FW_MAJOR, FW_MINOR, (unsigned int)devUid, hostStr, (unsigned int)cfg.mode, ipb);
  cfgReply(out);
}

static void replyConfig(const char *prefix) {
  char out[360];
  char tmp[48];
  size_t pos = appendStr(out, sizeof(out), 0, prefix);
  snprintf(tmp, sizeof(tmp), " uid=%08X host=", (unsigned int)devUid);
  pos = appendStr(out, sizeof(out), pos, tmp);
  pos = appendQuoted(out, sizeof(out), pos, hostStr);
  pos = appendStr(out, sizeof(out), pos, " ssid=");
  pos = appendQuoted(out, sizeof(out), pos, cfg.ssid);
  pos = appendStr(out, sizeof(out), pos, " pass=");
  pos = appendQuoted(out, sizeof(out), pos, cfg.pass);
  if (cfg.ipMode == 1) {
    char ipb[16], mb[16], gb[16], db[16];
    formatIpv4(cfg.ip, ipb, sizeof(ipb));
    formatIpv4(cfg.mask, mb, sizeof(mb));
    formatIpv4(cfg.gw, gb, sizeof(gb));
    formatIpv4(cfg.dns, db, sizeof(db));
    pos = appendStr(out, sizeof(out), pos, " ip=");
    pos = appendStr(out, sizeof(out), pos, ipb);
    pos = appendStr(out, sizeof(out), pos, " mask=");
    pos = appendStr(out, sizeof(out), pos, mb);
    pos = appendStr(out, sizeof(out), pos, " gw=");
    pos = appendStr(out, sizeof(out), pos, gb);
    pos = appendStr(out, sizeof(out), pos, " dns=");
    pos = appendStr(out, sizeof(out), pos, db);
  } else {
    pos = appendStr(out, sizeof(out), pos, " ip=dhcp");
  }
  snprintf(tmp, sizeof(tmp), " mode=%u fw=%d.%d", (unsigned int)cfg.mode, FW_MAJOR, FW_MINOR);
  appendStr(out, sizeof(out), pos, tmp);
  cfgReply(out);
}

static int hexNibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

/* value after '=' : quoted (with escapes) or bare until space */
static bool parseCfgValue(const char **pp, char *out, size_t cap) {
  const char *p = *pp;
  size_t n = 0;
  if (*p == '"') {
    p++;
    while (*p && *p != '"') {
      char c = *p++;
      if (c == '\\' && *p) {
        char e = *p++;
        if (e == 'n') c = '\n';
        else if (e == 'r') c = '\r';
        else c = e;
      }
      if (n + 1 >= cap) return false;
      out[n++] = c;
    }
    if (*p != '"') return false;
    p++;
  } else {
    while (*p && *p != ' ') {
      if (n + 1 >= cap) return false;
      out[n++] = *p++;
    }
  }
  out[n] = 0;
  *pp = p;
  return true;
}

static void handleCfgSet(const char *args) {
  char ssidTmp[33];
  char passTmp[65];
  char hostTmp[HOST_MAX + 1];
  memcpy(ssidTmp, cfg.ssid, sizeof(ssidTmp));
  memcpy(passTmp, cfg.pass, sizeof(passTmp));
  memcpy(hostTmp, cfg.host, sizeof(hostTmp));
  uint32_t uidTmp = cfg.uid;
  uint8_t ipModeTmp = cfg.ipMode;
  uint8_t ipTmp[4], maskTmp[4], gwTmp[4], dnsTmp[4];
  memcpy(ipTmp, cfg.ip, 4);
  memcpy(maskTmp, cfg.mask, 4);
  memcpy(gwTmp, cfg.gw, 4);
  memcpy(dnsTmp, cfg.dns, 4);

  const char *p = args;
  for (;;) {
    while (*p == ' ') p++;
    if (*p == 0) break;
    char key[12];
    size_t kn = 0;
    while (*p && *p != '=' && *p != ' ' && kn + 1 < sizeof(key)) key[kn++] = *p++;
    key[kn] = 0;
    if (*p != '=') { cfgReply("ERR SYNTAX"); return; }
    p++;
    char val[84];
    if (!parseCfgValue(&p, val, sizeof(val))) { cfgReply("ERR SYNTAX"); return; }

    if (strcmp(key, "ssid") == 0) {
      size_t l = strlen(val);
      if (l == 0 || l > 32) { cfgReply("ERR ssid"); return; }
      memset(ssidTmp, 0, sizeof(ssidTmp));
      memcpy(ssidTmp, val, l);
    } else if (strcmp(key, "pass") == 0) {
      size_t l = strlen(val);
      if (l > 64) { cfgReply("ERR pass"); return; }
      memset(passTmp, 0, sizeof(passTmp));
      memcpy(passTmp, val, l);
    } else if (strcmp(key, "uid") == 0) {
      if (strcmp(val, "random") == 0) {
        uint32_t r = 0;
        while (r == 0UL) r = ESP.random();
        uidTmp = r;
      } else if (strcmp(val, "auto") == 0) {
        uidTmp = 0;
      } else {
        const char *h = val;
        if (h[0] == '0' && (h[1] == 'x' || h[1] == 'X')) h += 2;
        size_t l = strlen(h);
        if (l == 0 || l > 8) { cfgReply("ERR uid"); return; }
        uint32_t v = 0;
        for (size_t i = 0; i < l; i++) {
          int d = hexNibble(h[i]);
          if (d < 0) { cfgReply("ERR uid"); return; }
          v = (v << 4) | (uint32_t)d;
        }
        if (v == 0UL) { cfgReply("ERR uid"); return; }
        uidTmp = v;
      }
    } else if (strcmp(key, "host") == 0) {
      size_t l = strlen(val);
      if (l == 0 || l > HOST_MAX) { cfgReply("ERR host"); return; }
      for (size_t i = 0; i < l; i++) {
        char c = val[i];
        if (c >= 'A' && c <= 'Z') c = (char)(c - 'A' + 'a');
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) {
          cfgReply("ERR host");
          return;
        }
        val[i] = c;
      }
      memset(hostTmp, 0, sizeof(hostTmp));
      memcpy(hostTmp, val, l);
    } else if (strcmp(key, "ip") == 0) {
      if (strcmp(val, "dhcp") == 0) {
        ipModeTmp = 0;
      } else if (strcmp(val, "static") == 0) {
        ipModeTmp = 1;
      } else {
        uint8_t a[4];
        if (!parseIpv4(val, a) || !ipv4ValidHost(a)) { cfgReply("ERR ip"); return; }
        memcpy(ipTmp, a, 4);
        ipModeTmp = 1;
      }
    } else if (strcmp(key, "mask") == 0) {
      uint8_t a[4];
      if (!parseIpv4(val, a) || !ipv4MaskValid(a)) { cfgReply("ERR mask"); return; }
      memcpy(maskTmp, a, 4);
    } else if (strcmp(key, "gw") == 0) {
      uint8_t a[4];
      if (!parseIpv4(val, a) || !ipv4ValidHost(a)) { cfgReply("ERR gw"); return; }
      memcpy(gwTmp, a, 4);
    } else if (strcmp(key, "dns") == 0) {
      uint8_t a[4];
      if (!parseIpv4(val, a) || (!ipv4Zero(a) && !ipv4ValidHost(a))) { cfgReply("ERR dns"); return; }
      memcpy(dnsTmp, a, 4);
    } else {
      cfgReply("ERR key");
      return;
    }
  }

  if (ipModeTmp == 1 && !staticNetValid(ipTmp, maskTmp, gwTmp, dnsTmp)) {
    cfgReply("ERR net");
    return;
  }

  memcpy(cfg.ssid, ssidTmp, sizeof(cfg.ssid));
  cfg.ssidLen = (uint8_t)strlen(cfg.ssid);
  memcpy(cfg.pass, passTmp, sizeof(cfg.pass));
  cfg.passLen = (uint8_t)strlen(cfg.pass);
  memcpy(cfg.host, hostTmp, sizeof(cfg.host));
  cfg.uid = uidTmp;
  cfg.ipMode = ipModeTmp;
  memcpy(cfg.ip, ipTmp, 4);
  memcpy(cfg.mask, maskTmp, 4);
  memcpy(cfg.gw, gwTmp, 4);
  memcpy(cfg.dns, dnsTmp, 4);
  cfgSave();
  updateIdentity();
  replyConfig("OK SET");
}

static void handleCfgLine(char *line) {
  char *t = line;
  while (*t == ' ' || *t == '\t') t++;
  size_t n = strlen(t);
  while (n > 0 && (t[n - 1] == ' ' || t[n - 1] == '\t')) t[--n] = 0;
  if (n == 0) return;

  if (strcmp(t, "HID?") == 0) {
    replyHello();
    return;
  }
  if (strncmp(t, "HID!", 4) != 0) return;
  char *cmd = t + 4;
  while (*cmd == ' ') cmd++;
  if (strncmp(cmd, "GET", 3) == 0 && (cmd[3] == 0 || cmd[3] == ' ')) {
    replyConfig("CFG");
    return;
  }
  if (strncmp(cmd, "SET", 3) == 0 && cmd[3] == ' ') {
    handleCfgSet(cmd + 4);
    return;
  }
  if (strcmp(cmd, "REBOOT") == 0) {
    cfgReply("OK REBOOT");
    rebootPending = true;
    rebootAt = millis() + 150;
    return;
  }
  cfgReply("ERR UNKNOWN");
}

/* Single UART reader: feeds the CH9329 acknowledgement parser and the ASCII
 * configuration line assembler. Keeps the RX buffer empty and counts NAKs. */
static void serialPoll() {
  while (Serial.available() > 0) {
    uint8_t b = (uint8_t)Serial.read();

    /* ---- CH9329 response frames (binary) ---- */
    if (rxLen == 0) {
      if (b == 0x57) rxBuf[rxLen++] = b;
    } else if (rxLen == 1) {
      if (b == 0xAB) rxBuf[rxLen++] = b;
      else rxLen = 0;
    } else {
      if (rxLen < sizeof(rxBuf)) rxBuf[rxLen++] = b;
      else rxLen = 0;
      if (rxLen >= 5) {
        uint8_t dlen = rxBuf[4];
        uint8_t total = (uint8_t)(5 + dlen + 1);
        if (total > sizeof(rxBuf)) {
          rxLen = 0;
        } else if (rxLen == total) {
          uint16_t sum = 0;
          for (uint8_t i = 0; i < (uint8_t)(total - 1); i++) sum += rxBuf[i];
          if ((uint8_t)(sum & 0xFF) == rxBuf[total - 1]) {
            uint8_t cmd = rxBuf[3];
            if (cmd & 0x80) {
              chLastCmd = (uint8_t)(cmd & 0x7F);
              chLastStatus = (dlen >= 1) ? rxBuf[5] : 0;
              if (chLastStatus != 0) statChipErr++;
            }
          }
          rxLen = 0;
        }
      }
    }

    /* ---- ASCII configuration lines ---- */
    if (b == '\n' || b == '\r') {
      if (lineLen > 0) {
        lineBuf[lineLen] = 0;
        lineLen = 0;
        handleCfgLine(lineBuf);
      }
    } else if (lineLen == 0) {
      if (b == 'H') lineBuf[lineLen++] = 'H';   /* every config line starts with 'H' */
    } else if ((b >= 0x20 && b < 0x7F) || b == '\t') {
      if (lineLen < sizeof(lineBuf) - 1) lineBuf[lineLen++] = (char)b;
      else lineLen = 0;
    } else {
      lineLen = 0;                              /* binary noise resets the line */
    }
  }
}

/* --------------------------- HID output queue ---------------------------- */

static void releaseAllOutputs() {
  memset(kbPending, 0, sizeof(kbPending));
  kbDirty = true;

  if (relButtons != 0 || relDirty) {
    relButtons = 0;
    relDirty = true;
  }
  if (absButtons != 0 || absPending) {
    absButtons = 0;
    absPending = true;
  }
}

static void hidDrain() {
  if (Serial.availableForWrite() < 16) return;

  if (kbDirty) {
    kbDirty = false;
    if (memcmp(kbPending, kbLastSent, 8) != 0) {
      chSendKb(kbPending);
      memcpy(kbLastSent, kbPending, 8);
      statTxKb++;
    }
    return;
  }

  if (absPending) {
    absPending = false;
    chSendAbs(absButtons, absX, absY, absWheel);
    absWheel = 0;
    statTxMs++;
    return;
  }

  if (relDirty) {
    int8_t sx = clamp8(relDx);
    int8_t sy = clamp8(relDy);
    int8_t sw = clamp8(relWheel);
    relDx -= sx;
    relDy -= sy;
    relWheel -= sw;
    relDirty = (relDx != 0 || relDy != 0 || relWheel != 0);
    chSendRel(relButtons, sx, sy, sw);
    statTxMs++;
  }
}

/* ------------------------------- work mode ------------------------------- */

static void applyModePins(uint8_t mode) {
  uint8_t m0 = (mode == 0 || mode == 2) ? HIGH : LOW;
  uint8_t m1 = (mode == 0 || mode == 1) ? HIGH : LOW;
  digitalWrite(MODE0_PIN, m0);
  digitalWrite(MODE1_PIN, m1);
}

static bool modeAllowsKb(uint8_t mode)  { return mode != 3; }
static bool modeAllowsMs(uint8_t mode)  { return mode == 0 || mode == 2; }
static bool modeAllowsCus(uint8_t mode) { return mode == 3; }

/* --------------------------- packet transmission ------------------------- */

static void sendAck(uint8_t ackedType, uint16_t seq, uint8_t code,
                    const uint8_t *data, uint8_t dlen) {
  if (dlen > 64) dlen = 64;
  uint8_t out[10 + 4 + 64];
  uint8_t payload[4 + 64];
  payload[0] = ackedType;
  payload[1] = code;
  wr16(payload + 2, seq);
  if (dlen > 0) memcpy(payload + 4, data, dlen);
  uint8_t plen = (uint8_t)(4 + dlen);

  out[0] = 0x48;
  out[1] = 0x44;
  out[2] = PROTO_VER;
  out[3] = T_ACK;
  wr16(out + 4, seq);
  wr16(out + 6, plen);
  memcpy(out + 8, payload, plen);
  wr16(out + 8 + plen, crc16(out + 2, (uint16_t)(6 + plen)));

  udp.beginPacket(udp.remoteIP(), udp.remotePort());
  udp.write(out, (size_t)(10 + plen));
  udp.endPacket();
}

static uint8_t buildInfo(uint8_t *d) {
  uint32_t now = millis();
  wr32(d + 0, devUid);
  wr16(d + 4, HID_UDP_PORT);
  d[6] = cfg.mode;
  d[7] = owner.valid ? 1 : 0;
  d[8] = FW_MAJOR;
  d[9] = FW_MINOR;
  wr32(d + 10, now / 1000UL);
  d[14] = (uint8_t)(int8_t)WiFi.RSSI();
  wr32(d + 15, statTxKb);
  wr32(d + 19, statTxMs);
  wr16(d + 23, statDropped);
  wr16(d + 25, statCrcErr);
  wr16(d + 27, statValErr);
  wr16(d + 29, statChipErr);
  d[31] = kbDirty ? 1 : 0;
  wr32(d + 32, owner.valid ? owner.ip : 0);
  if (owner.valid) {
    uint32_t age = now - owner.lastSeen;
    wr16(d + 36, age >= OWNER_LEASE_MS ? 0 : (uint16_t)(OWNER_LEASE_MS - age));
  } else {
    wr16(d + 36, 0);
  }
  /* optional hostname note, 20 bytes zero padded (DeviceInfo v1.1 extension) */
  memset(d + 38, 0, 20);
  size_t hl = strlen(hostStr);
  if (hl > 19) hl = 19;
  memcpy(d + 38, hostStr, hl);
  return 58;
}

/* ------------------------------ packet handler --------------------------- */

static bool isOwner(uint32_t ip, uint16_t port) {
  return owner.valid && owner.ip == ip && owner.port == port;
}

static bool leaseAlive(uint32_t now) {
  return owner.valid && (uint32_t)(now - owner.lastSeen) <= OWNER_LEASE_MS;
}

static bool kbReportValid(const uint8_t r[8]) {
  if (r[1] != 0x00) return false;
  uint8_t keys[6];
  uint8_t n = 0;
  for (uint8_t i = 0; i < 6; i++) {
    uint8_t k = r[2 + i];
    if (k == 0x00) continue;
    if (k < 0x04 || k > 0x73) return false;      /* reserved / error / modifier */
    for (uint8_t j = 0; j < n; j++) {
      if (keys[j] == k) return false;            /* duplicate usage */
    }
    keys[n++] = k;
  }
  return true;
}

static uint32_t remoteIpRaw() {
  IPAddress rip = udp.remoteIP();
  return (uint32_t)rip[0] | ((uint32_t)rip[1] << 8) |
         ((uint32_t)rip[2] << 16) | ((uint32_t)rip[3] << 24);
}

static void handlePacket(uint8_t *p, int n) {
  if (n < 10) return;
  if (p[0] != 0x48 || p[1] != 0x44) return;
  if (p[2] != PROTO_VER) return;

  uint8_t  type = p[3];
  uint16_t seq  = rd16(p + 4);
  uint16_t len  = rd16(p + 6);

  if (n != (int)(10 + len) || len > MAX_DATA) {
    statValErr++;
    sendAck(type, seq, C_BAD_LEN, NULL, 0);
    return;
  }
  if (rd16(p + 8 + len) != crc16(p + 2, (uint16_t)(6 + len))) {
    statCrcErr++;
    return;                                     /* never ack corrupted frames */
  }

  uint8_t *pl = p + 8;
  uint32_t ip = remoteIpRaw();
  uint16_t port = udp.remotePort();
  uint32_t now = millis();
  bool own = isOwner(ip, port);
  bool alive = leaseAlive(now);

  if (type == T_PING) {
    if (len != 4) { sendAck(type, seq, C_BAD_LEN, NULL, 0); return; }
    uint8_t info[64];
    uint8_t il = buildInfo(info);
    sendAck(type, seq, C_OK, info, il);
    return;
  }

  if (type == T_INFO) {
    uint8_t info[64];
    uint8_t il = buildInfo(info);
    sendAck(type, seq, C_OK, info, il);
    return;
  }

  if (type == T_CLAIM) {
    if (len != 5) { sendAck(type, seq, C_BAD_LEN, NULL, 0); return; }
    uint32_t nonce = rd32(pl);
    uint8_t flags = pl[4];
    if (owner.valid && alive && !own && !(flags & 0x01)) {
      sendAck(type, seq, C_BUSY, NULL, 0);
      return;
    }
    releaseAllOutputs();                        /* clear any stuck state */
    owner.valid = true;
    owner.ip = ip;
    owner.port = port;
    owner.nonce = nonce;
    owner.lastSeen = now;
    kbSeqInit = false;
    sendAck(type, seq, C_OK, NULL, 0);
    return;
  }

  if (type == T_HEARTBEAT) {
    if (len != 4) { sendAck(type, seq, C_BAD_LEN, NULL, 0); return; }
    if (own && alive && rd32(pl) == owner.nonce) {
      owner.lastSeen = now;
      sendAck(type, seq, C_OK, NULL, 0);
    } else {
      sendAck(type, seq, C_NOT_OWNER, NULL, 0);
    }
    return;
  }

  if (type == T_RELEASE) {
    if (own) {
      releaseAllOutputs();
      owner.valid = false;
      sendAck(type, seq, C_OK, NULL, 0);
    } else {
      sendAck(type, seq, C_NOT_OWNER, NULL, 0);
    }
    return;
  }

  if (type == T_SET_MODE) {
    if (len != 1) { sendAck(type, seq, C_BAD_LEN, NULL, 0); return; }
    uint8_t mode = pl[0];
    if (mode > 3) { sendAck(type, seq, C_BAD_PARAM, NULL, 0); return; }
    if (owner.valid && alive && !own) { sendAck(type, seq, C_BUSY, NULL, 0); return; }
    if (own) owner.lastSeen = now;              /* owner activity keeps the lease */
    if (cfg.mode != mode) {
      cfg.mode = mode;
      cfgSave();
      applyModePins(mode);
      chReset();                                /* let CH9329 re-sample MODE pins */
      releaseAllOutputs();
      kbSeqInit = false;
    }
    sendAck(type, seq, C_OK, &mode, 1);
    return;
  }

  if (type == T_SET_CONFIG) {
    if (!own || !alive) { sendAck(type, seq, C_NOT_OWNER, NULL, 0); return; }
    /* payload: ssidLen, ssid, passLen, pass, flags */
    if (len < 3) { sendAck(type, seq, C_BAD_LEN, NULL, 0); return; }
    uint8_t sl = pl[0];
    if (sl > 32 || (uint16_t)(1 + sl + 1) > len) { sendAck(type, seq, C_BAD_PARAM, NULL, 0); return; }
    uint8_t plen = pl[1 + sl];
    if (plen > 64 || (uint16_t)(1 + sl + 1 + plen + 1) != len) {
      sendAck(type, seq, C_BAD_PARAM, NULL, 0);
      return;
    }
    uint8_t flags = pl[1 + sl + 1 + plen];
    memset(cfg.ssid, 0, sizeof(cfg.ssid));
    memset(cfg.pass, 0, sizeof(cfg.pass));
    cfg.ssidLen = sl;
    memcpy(cfg.ssid, pl + 1, sl);
    cfg.passLen = plen;
    memcpy(cfg.pass, pl + 1 + sl + 1, plen);
    cfgSave();
    sendAck(type, seq, C_OK, NULL, 0);
    if (flags & 0x01) {
      rebootPending = true;
      rebootAt = millis() + 150;
    }
    return;
  }

  if (type == T_REBOOT) {
    if (!own || !alive) { sendAck(type, seq, C_NOT_OWNER, NULL, 0); return; }
    sendAck(type, seq, C_OK, NULL, 0);
    rebootPending = true;
    rebootAt = millis() + 150;
    return;
  }

  if (type == T_FACTORY) {
    if (!own || !alive) { sendAck(type, seq, C_NOT_OWNER, NULL, 0); return; }
    cfgDefaults(&cfg);
    cfgSave();
    sendAck(type, seq, C_OK, NULL, 0);
    rebootPending = true;
    rebootAt = millis() + 150;
    return;
  }

  if (type == T_RELEASE_ALL) {
    if (!own || !alive) { sendAck(type, seq, C_NOT_OWNER, NULL, 0); return; }
    owner.lastSeen = now;
    releaseAllOutputs();
    sendAck(type, seq, C_OK, NULL, 0);
    return;
  }

  /* --------------------------- HID report frames ------------------------- */

  if (type == T_KB_REPORT) {
    /* strict validation: length, ownership, mode, sequence, report sanity */
    if (len != 8) { statValErr++; return; }
    if (!own || !alive) { statDropped++; return; }
    if (!modeAllowsKb(cfg.mode)) { statDropped++; return; }
    if (kbSeqInit) {
      int16_t diff = (int16_t)(seq - lastKbSeq);
      if (diff <= 0) { statValErr++; return; }  /* duplicate / replayed / stale */
    }
    if (!kbReportValid(pl)) { statValErr++; return; }
    owner.lastSeen = now;                       /* valid HID traffic proves the owner is alive */
    lastKbSeq = seq;
    kbSeqInit = true;
    memcpy(kbPending, pl, 8);
    kbDirty = true;
    return;
  }

  if (type == T_MS_REL) {
    /* lenient: only length, CRC, ownership and mode are checked */
    if (len != 4) { statDropped++; return; }
    if (!own || !alive) { statDropped++; return; }
    if (!modeAllowsMs(cfg.mode)) { statDropped++; return; }
    owner.lastSeen = now;
    relButtons = pl[0] & 0x07;
    relDx += (int8_t)pl[1];
    relDy += (int8_t)pl[2];
    relWheel += (int8_t)pl[3];
    if (relDx > 4096) relDx = 4096;
    if (relDx < -4096) relDx = -4096;
    if (relDy > 4096) relDy = 4096;
    if (relDy < -4096) relDy = -4096;
    if (relWheel > 4096) relWheel = 4096;
    if (relWheel < -4096) relWheel = -4096;
    relDirty = true;
    return;
  }

  if (type == T_MS_ABS) {
    if (len != 6) { statDropped++; return; }
    if (!own || !alive) { statDropped++; return; }
    if (!modeAllowsMs(cfg.mode)) { statDropped++; return; }
    owner.lastSeen = now;
    absButtons = pl[0] & 0x07;
    absX = rd16(pl + 1) & 0x0FFF;
    absY = rd16(pl + 3) & 0x0FFF;
    absWheel += (int8_t)pl[5];
    absPending = true;
    return;
  }

  if (type == T_CUSTOM_HID) {
    if (len > 64) { statDropped++; return; }
    if (!own || !alive) { statDropped++; return; }
    if (!modeAllowsCus(cfg.mode)) { statDropped++; return; }
    owner.lastSeen = now;
    if (Serial.availableForWrite() >= (int)(len + 8)) {
      chSend(CH_CUSTOM, pl, (uint8_t)len);
    } else {
      statDropped++;
    }
    return;
  }

  sendAck(type, seq, C_UNSUPPORTED, NULL, 0);
}

/* --------------------------------- wifi ---------------------------------- */

static void wifiService() {
  uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    if (!udpStarted) {
      udp.begin(HID_UDP_PORT);
      udpStarted = true;
      chReset();
      chSend(CH_GET_INFO, NULL, 0);
      lastInfoReq = now;
    }
    return;
  }
  if (udpStarted) {
    udp.stop();
    udpStarted = false;
  }
  if (lastWifiTry == 0 || (uint32_t)(now - lastWifiTry) >= 5000UL) {
    lastWifiTry = now;
    WiFi.disconnect();
    if (cfg.ipMode == 1) {
      IPAddress ip(cfg.ip[0], cfg.ip[1], cfg.ip[2], cfg.ip[3]);
      IPAddress mask(cfg.mask[0], cfg.mask[1], cfg.mask[2], cfg.mask[3]);
      IPAddress gw(cfg.gw[0], cfg.gw[1], cfg.gw[2], cfg.gw[3]);
      IPAddress dns1 = ipv4Zero(cfg.dns)
                           ? gw
                           : IPAddress(cfg.dns[0], cfg.dns[1], cfg.dns[2], cfg.dns[3]);
      WiFi.config(ip, gw, mask, dns1, IPAddress(0, 0, 0, 0));
    }
    WiFi.begin(cfg.ssid, cfg.pass);
  }
}

/* --------------------------------- setup --------------------------------- */

void setup() {
  /* drive mode pins high first (safe strap levels), then apply persisted mode */
  pinMode(MODE0_PIN, OUTPUT);
  digitalWrite(MODE0_PIN, HIGH);
  pinMode(MODE1_PIN, OUTPUT);
  digitalWrite(MODE1_PIN, HIGH);

  Serial.begin(CH9329_BAUD);
  Serial.setDebugOutput(false);

  cfgLoad();

  if (cfg.uid == 0UL && DEVICE_UID != 0UL) cfg.uid = (uint32_t)DEVICE_UID;
  updateIdentity();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.hostname(hostStr);
  WiFi.setAutoReconnect(false);

  applyModePins(cfg.mode);
  chReset();
  releaseAllOutputs();

  lastWifiTry = 0;
  wifiService();
}

/* --------------------------------- loop ---------------------------------- */

void loop() {
  uint32_t now = millis();

  wifiService();

  if (udpStarted) {
    for (uint8_t i = 0; i < 16; i++) {
      int size = udp.parsePacket();
      if (size <= 0) break;
      int n = udp.read(pkt, MAX_PACKET);
      if (n > 0) handlePacket(pkt, n);
    }
  }

  serialPoll();

  /* IMPORTANT: take a fresh timestamp here.  handlePacket() / wifiService()
   * update owner.lastSeen and lastInfoReq with millis() sampled after the
   * `now` captured at the top of loop(); comparing them against that older
   * value made (now - lastSeen) underflow whenever the millisecond ticked
   * during packet handling, which instantly invalidated owner.valid and
   * produced random "NOT_OWNER" drops while using the device. */
  uint32_t checkNow = millis();

  /* lease expiry: drop stuck keys and free the device */
  if (owner.valid && !leaseAlive(checkNow)) {
    owner.valid = false;
    releaseAllOutputs();
    kbSeqInit = false;
  }

  /* probe CH9329 (also refreshes chip status counters) */
  if (udpStarted && (uint32_t)(checkNow - lastInfoReq) >= 5000UL) {
    lastInfoReq = checkNow;
    if (Serial.availableForWrite() >= 8) chSend(CH_GET_INFO, NULL, 0);
  }

  hidDrain();

  if (rebootPending && (int32_t)(checkNow - rebootAt) >= 0) {
    ESP.restart();
  }

  yield();
}
