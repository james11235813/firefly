// SonicFire igniter: switches one GPIO (relay -> electric arc lighter) on serial command.
#include <Arduino.h>

#define RELAY_PIN 26
#define ACTIVE_HIGH 1   // 1 = relay on when pin HIGH, 0 = relay on when pin LOW

#define MAX_ON_MS 10000UL
#define DEFAULT_ON_MS 3000UL
#define LINE_MAX 64

#ifdef LED_BUILTIN
#define STATUS_LED LED_BUILTIN
#else
#define STATUS_LED 2
#endif

static const uint8_t LEVEL_ON = ACTIVE_HIGH ? HIGH : LOW;
static const uint8_t LEVEL_OFF = ACTIVE_HIGH ? LOW : HIGH;

static bool outputOn = false;
static uint32_t onStart = 0;
static uint32_t onDuration = 0;

static char lineBuf[LINE_MAX];
static size_t lineLen = 0;
static bool lineOverflow = false;

static void setOutput(bool on) {
  outputOn = on;
  digitalWrite(RELAY_PIN, on ? LEVEL_ON : LEVEL_OFF);
  digitalWrite(STATUS_LED, on ? HIGH : LOW);
}

static void handleLine(char *s) {
  // trim
  while (*s == ' ' || *s == '\t') s++;
  size_t n = strlen(s);
  while (n > 0 && (s[n - 1] == ' ' || s[n - 1] == '\t' || s[n - 1] == '\r')) s[--n] = 0;
  if (n == 0) return;
  for (size_t i = 0; i < n; i++) s[i] = toupper((unsigned char)s[i]);

  if (strcmp(s, "PING") == 0) {
    Serial.println("PONG");
  } else if (strcmp(s, "OFF") == 0) {
    setOutput(false);
    Serial.println("OK OFF");
  } else if (strncmp(s, "ON", 2) == 0 && (s[2] == 0 || s[2] == ' ' || s[2] == '\t')) {
    char *arg = s + 2;
    while (*arg == ' ' || *arg == '\t') arg++;
    uint32_t ms = DEFAULT_ON_MS;
    if (*arg) {
      char *end = arg;
      if (*arg == '-' || *arg == '+') {
        Serial.println("ERR bad ms");
        return;
      }
      unsigned long long v = 0;
      bool ok = true;
      for (end = arg; *end; end++) {
        if (*end < '0' || *end > '9') { ok = false; break; }
        v = v * 10 + (*end - '0');
        if (v > 1000000000ULL) v = 1000000000ULL;  // cap, still clamped below
      }
      if (!ok) {
        Serial.println("ERR bad ms");
        return;
      }
      ms = (uint32_t)v;
    }
    if (ms < 1) ms = 1;
    if (ms > MAX_ON_MS) ms = MAX_ON_MS;
    onStart = millis();
    onDuration = ms;
    setOutput(true);
    Serial.print("OK ON ");
    Serial.println(ms);
  } else {
    Serial.println("ERR unknown command");
  }
}

void setup() {
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, LEVEL_OFF);
  pinMode(STATUS_LED, OUTPUT);
  digitalWrite(STATUS_LED, LOW);
  Serial.begin(115200);
  Serial.println();
  Serial.print("# igniter ready pin=");
  Serial.print(RELAY_PIN);
  Serial.print(" active_high=");
  Serial.print(ACTIVE_HIGH ? 1 : 0);
  Serial.print(" max_on_ms=");
  Serial.println((unsigned long)MAX_ON_MS);
}

void loop() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n') {
      if (!lineOverflow) {
        lineBuf[lineLen] = 0;
        handleLine(lineBuf);
      } else {
        Serial.println("ERR unknown command");
      }
      lineLen = 0;
      lineOverflow = false;
    } else if (lineLen < LINE_MAX - 1) {
      lineBuf[lineLen++] = c;
    } else {
      lineOverflow = true;  // discard rest of the line
    }
  }

  if (outputOn && (uint32_t)(millis() - onStart) >= onDuration) {
    setOutput(false);
    Serial.println("OFF timeout");
  }
}
