// SonicFire thermocouple logger - reference firmware
//
// Board: any Arduino (Uno / Nano / ESP32...) + MAX6675 thermocouple boards.
// Library: "MAX6675 library" by Adafruit (Library Manager).
//
// Protocol (115200 baud, lines end with \n):
//   PC -> MCU  "startmeasurement"   flash the sync LED, reply "sync"
//   PC -> MCU  "stopmeasurement"    reply "stopped"
//   MCU -> PC  "t1: 231.25, t2: 240.00, t3: 198.50"   streamed continuously (~4 Hz)
//
// The app records any "name: value" pairs; names t1, t2... are treated as °C.
// Put the sync LED where both cameras can see it.

#include <max6675.h>

const int PIN_SCK = 13;
const int PIN_SO  = 12;
const int CS_PINS[] = {10, 9, 8};               // one chip-select per thermocouple
const int N_TC = sizeof(CS_PINS) / sizeof(CS_PINS[0]);
const int PIN_LED = 7;                          // sync LED (with ~220 ohm resistor)
const unsigned long FLASH_MS = 300;
const unsigned long PERIOD_MS = 250;            // MAX6675 needs ~220 ms per conversion

MAX6675* tc[N_TC];
String rx;
unsigned long ledOffAt = 0, nextSample = 0;

void setup() {
  Serial.begin(115200);
  pinMode(PIN_LED, OUTPUT);
  for (int i = 0; i < N_TC; i++) tc[i] = new MAX6675(PIN_SCK, CS_PINS[i], PIN_SO);
  delay(500);
  Serial.println("ready");
}

void handleCommand(String cmd) {
  cmd.trim();
  if (cmd == "startmeasurement") {
    digitalWrite(PIN_LED, HIGH);
    ledOffAt = millis() + FLASH_MS;
    Serial.println("sync");
  } else if (cmd == "stopmeasurement") {
    Serial.println("stopped");
  }
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (rx.length()) handleCommand(rx);
      rx = "";
    } else if (rx.length() < 64) {
      rx += c;
    }
  }
  if (ledOffAt && millis() >= ledOffAt) {
    digitalWrite(PIN_LED, LOW);
    ledOffAt = 0;
  }
  if (millis() >= nextSample) {
    nextSample = millis() + PERIOD_MS;
    for (int i = 0; i < N_TC; i++) {
      float c = tc[i]->readCelsius();           // NAN if the thermocouple is open
      Serial.print('t'); Serial.print(i + 1); Serial.print(": ");
      if (isnan(c)) Serial.print("nan"); else Serial.print(c, 2);
      Serial.print(i < N_TC - 1 ? ", " : "\n");
    }
  }
}
