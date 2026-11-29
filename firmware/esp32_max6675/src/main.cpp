// SonicFire - ESP32 + 5x MAX6675 thermocouple logger (CSV over serial)
//
// Wiring
//   SCK  (shared)  GPIO18
//   SO   (shared)  GPIO19   (MISO)
//   CS 1..5        GPIO4, GPIO16, GPIO17, GPIO21, GPIO22
//   VCC  (all)     3V3
//   GND  (all)     GND
//   Sync LED       built-in LED (GPIO2 on ESP32 DevKit, see platformio.ini)
//
// Serial protocol, 115200 baud, lines end with "\n" (CR is ignored)
//   PC -> ESP32
//     start  | startmeasurement   flash LED 100 ms, print CSV header, start streaming
//     stop   | stopmeasurement    stop streaming
//     status | ping               reply with a "#" comment line
//   ESP32 -> PC
//     # ...                                   comment / status lines
//     ms,t1,t2,t3,t4,t5                       CSV header (sent on every start)
//     0,231.25,240.00,nan,198.50,25.75        one row every 250 ms
//
//   "ms" is milliseconds since the LED turned on (0 = LED flash = camera sync).
//   Temperatures in degC with 0.25 degC resolution; "nan" = thermocouple open
//   or MAX6675 not responding.

#include <Arduino.h>
#include <SPI.h>

#ifndef LED_PIN
#define LED_PIN 2
#endif

static const int PIN_SCK = 18;
static const int PIN_MISO = 19;
static const int CS_PINS[] = {4, 16, 17, 21, 22};
static const int N_TC = sizeof(CS_PINS) / sizeof(CS_PINS[0]);

static const uint32_t FLASH_MS = 100;    // sync flash length
static const uint32_t PERIOD_MS = 250;   // MAX6675 needs up to 220 ms per conversion

static SPIClass spi(VSPI);
static const SPISettings MAX_SPI(1000000, MSBFIRST, SPI_MODE0);  // chip max 4.3 MHz

static bool streaming = false;
static uint32_t t0 = 0;          // millis() at LED on
static uint32_t nextSample = 0;
static bool ledOn = false;
static char rx[64];
static size_t rxLen = 0;

// Returns temperature in degC, or NAN if open thermocouple / no chip.
static float readMax6675(int cs) {
  spi.beginTransaction(MAX_SPI);
  digitalWrite(cs, LOW);
  delayMicroseconds(1);
  uint16_t v = spi.transfer16(0);
  digitalWrite(cs, HIGH);
  spi.endTransaction();

  // No chip: MISO floats/pulled -> all ones or all zeros. Bit 15 is always 0,
  // bit 1 (device ID) is always 0 on a real MAX6675.
  if (v == 0xFFFF || v == 0x0000 || (v & 0x8002)) return NAN;
  if (v & 0x0004) return NAN;           // thermocouple input open
  return (v >> 3) * 0.25f;
}

static void printRow(uint32_t ms) {
  char line[96];
  int n = snprintf(line, sizeof line, "%lu", (unsigned long)ms);
  for (int i = 0; i < N_TC; i++) {
    float c = readMax6675(CS_PINS[i]);
    if (isnan(c)) n += snprintf(line + n, sizeof line - n, ",nan");
    else n += snprintf(line + n, sizeof line - n, ",%.2f", c);
  }
  Serial.println(line);
}

static void startMeasurement() {
  digitalWrite(LED_PIN, HIGH);
  t0 = millis();
  ledOn = true;
  streaming = true;
  Serial.print("ms");
  for (int i = 0; i < N_TC; i++) Serial.printf(",t%d", i + 1);
  Serial.println();
  nextSample = t0;   // first row immediately (ms = 0)
}

static void handleCommand(char *cmd) {
  // trim + lowercase
  while (*cmd == ' ' || *cmd == '\t') cmd++;
  for (int i = strlen(cmd) - 1; i >= 0 && (cmd[i] == ' ' || cmd[i] == '\t'); i--) cmd[i] = 0;
  for (char *p = cmd; *p; p++) *p = tolower(*p);

  if (!strcmp(cmd, "start") || !strcmp(cmd, "startmeasurement")) {
    startMeasurement();
  } else if (!strcmp(cmd, "stop") || !strcmp(cmd, "stopmeasurement")) {
    streaming = false;
    Serial.println("# stopped");
  } else if (!strcmp(cmd, "status") || !strcmp(cmd, "ping")) {
    Serial.printf("# ok MAX6675x%d %s\n", N_TC, streaming ? "streaming" : "idle");
  } else if (*cmd) {
    Serial.printf("# unknown command: %s\n", cmd);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  for (int i = 0; i < N_TC; i++) {
    pinMode(CS_PINS[i], OUTPUT);
    digitalWrite(CS_PINS[i], HIGH);     // CS high = MAX6675 converting
  }
  spi.begin(PIN_SCK, PIN_MISO, -1, -1);
  delay(500);                           // let the first conversion finish
  Serial.printf("# ready MAX6675x%d - send 'start'\n", N_TC);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (rxLen) {
        rx[rxLen] = 0;
        handleCommand(rx);
        rxLen = 0;
      }
    } else if (rxLen < sizeof rx - 1) {
      rx[rxLen++] = c;
    }
  }

  uint32_t now = millis();
  if (ledOn && now - t0 >= FLASH_MS) {
    digitalWrite(LED_PIN, LOW);
    ledOn = false;
  }

  if (streaming && (int32_t)(now - nextSample) >= 0) {
    printRow(nextSample - t0);           // scheduled time -> no drift in the ms column
    nextSample += PERIOD_MS;
    if ((int32_t)(now - nextSample) >= 0) nextSample = now + PERIOD_MS;  // fell behind
  }
}
