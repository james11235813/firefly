# Zapalarka ESP32

Przełącza jedno wyjście GPIO (przekaźnik w elektrycznej zapalarce łukowej) na polecenie przez port szeregowy.

## Stan

Zapalarka działa na stanowisku i jest sterowana z aplikacji SonicFire (karta **Igniter**, opcja *Relight with igniter*
w teście *Find extinguish volume*). W teście T57 (29.11.2026) zapaliła świecę przed testem i dwukrotnie po
zgaśnięciu, za każdym razem przy pierwszej próbie, a cały test przeszedł bez udziału człowieka.
T57 był szybkim testem zapalarki; zmierzone w nim moce nie są miarodajne i nie trafiają do porównań.
[Dane i nagrania z T57](https://drive.google.com/drive/folders/16ncf_RcFVyG5ffjZ5s34WI5Q95wj71sE).

## Połączenia

- `RELAY_PIN` = GPIO 26 -> wejście IN modułu przekaźnika (zmiana przez `RELAY_PIN` na początku `src/main.cpp`).
- VCC/GND modułu przekaźnika -> 5V/GND ESP32 (albo 3V3, jeśli moduł to obsługuje).
- Dla modułów przekaźnika aktywnych stanem niskim ustaw `ACTIVE_HIGH` na 0.
- Wbudowana dioda LED (GPIO 2) pokazuje stan wyjścia.
- Zasilanie zapalarki łukowej idzie wyłącznie przez styki przekaźnika (COM/NO), nigdy z GPIO.

## Polecenia (115200, ASCII, jedno na linię, wielkość liter bez znaczenia)

| Polecenie | Odpowiedź |
|---|---|
| `ON` | `OK ON 3000` (domyślnie 3 s) |
| `ON <ms>` | `OK ON <ms>` (ograniczone do zakresu 1..10000) |
| `OFF` | `OK OFF` |
| `PING` | `PONG` |
| inne | `ERR unknown command` |
| błędna liczba | `ERR bad ms` |

Gdy upłynie czas, firmware wypisuje `OFF timeout`.
Komunikat po uruchomieniu: `# igniter ready pin=26 active_high=1 max_on_ms=10000`.

## Bezpieczeństwo

- Pin jest ustawiany w stan OFF jako pierwsza czynność w `setup()`.
- Wyjście nigdy nie pozostaje włączone dłużej niż `MAX_ON_MS` (10 s); każde `ON` uruchamia licznik od nowa.
- Uwaga: podczas resetu/uruchamiania ESP32 pin GPIO 26 przez chwilę jest w stanie wysokiej impedancji; użyj modułu przekaźnika z rezystorem podciągającym (pull-up/pull-down) zgodnym z jego poziomem aktywnym albo dodaj taki rezystor.
- Komputer nie wysyła sygnału podtrzymania (heartbeat/watchdog): jeśli program na komputerze zawiesi się w trakcie impulsu, licznik i tak wyłączy wyjście.
- Podczas testów trzymaj zapalarkę z dala od materiałów łatwopalnych; po stronie sieci/akumulatora stosuj bezpiecznik i porządną izolację.
