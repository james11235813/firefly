# Protokół szeregowy VAX1030 – przewodnik implementacji

Pasywny czytnik USB-UART | Wersja 1.0 – 31 października 2026 r.

**Cel.** Odczyt miernika we własnej aplikacji przez połączenie USB-serial, którego działanie zostało potwierdzone. Nie jest potrzebny RP2040 ani specjalny firmware analizatora. Przewodnik opisuje obserwacje z naszego egzemplarza, a nie specyfikację protokołu wydaną przez producenta.

### 1. Podłączenie od strony UART

Oryginalny wyświetlacz pozostaje podłączony do modułu pomiarowego. Wyświetlacz wysyła zapytania (polling); aplikacja nasłuchuje odpowiedzi z pomiarami. Zwykły adapter USB-UART podłącza się do wewnętrznego sygnału logicznego, a nie do pinów różnicowych zewnętrznego gniazda w kształcie USB.

| Adapter USB-UART | Połączenie na płytce pomiarowej |
| --- | --- |
| Wejście RX | Fizyczny pin 42 mikrokontrolera / pin 4 układu SOIC-8 (DI): dane nadawane |
| GND | Masa logiki płytki / pin 5 układu SOIC-8 |
| TX, VCC, RTS, DTR | Przy pasywnym nasłuchu pozostaw niepodłączone |

Użyj adaptera UART o poziomach logicznych, którego dopuszczalne napięcie na RX pasuje do zmierzonego sygnału. Nie używaj adaptera o poziomach napięć RS-232. Nieznany układ nadawczo-odbiorczy jest zasilany z 5 V, więc nie zakładaj, że każdy węzeł logiki pracuje przy 3,3 V. Zasilanie 5 V nie przesądza o napięciu na TX mikrokontrolera.

Do połączenia z zewnątrz przez gniazdo w kształcie USB użyj **adaptera USB-RS-485**. Prześledzone piny 6 i 7 układu SOIC tworzą parę różnicową i są połączone z pozycjami gniazda oznaczonymi D- i D+. Nazewnictwo A/B różni się u różnych producentów; sprawdź dokumentację adaptera. Gniazdo nie jest standardowym interfejsem USB komputera. [2]

### 2. Konfiguracja portu szeregowego

| Ustawienie | Wartość |
| --- | --- |
| Prędkość / format słowa | 57 600 bodów; 8 bitów danych; bez parzystości; 1 bit stopu (8N1) |
| Sterowanie przepływem | Brak: wyłącz XON/XOFF, RTS/CTS i DSR/DTR |
| Limit czasu odczytu | 0,2 sekundy w przykładzie; to ustawienie aplikacji |
| Port | Port COM używanego adaptera |

Odbiór w formacie 8N1 poprawnie dekoduje przechwycone dane. Zapis przebiegu pokazał dodatkowy czas bezczynności między bajtami; nie ustalono, czy nadajnik używa dwóch bitów stopu, czy jednego bitu stopu i przerwy. Nie przeszkadza to w odbiorze 8N1.

Dostarczony czytnik tylko odbiera dane: nigdy nie wywołuje serial.write(). Przed jego uruchomieniem zamknij inny program korzystający z tego samego portu COM.

## Ramkowanie pakietów i obsługa strumienia

Dane z UART traktuj jako ciągły strumień binarny, a nie linie tekstu.

### 3. Rozpoznawanie dwóch zaobserwowanych typów komunikatów

```
Zapytanie wyświetlacza: AA 04 01 01 B0             (5 bajtów)
Odpowiedź z pomiarem:   AA 1C 01 01 ... suma kontrolna  (29 bajtów)
```

| Przesunięcie (dziesiętnie) | Znaczenie | Zaobserwowana reguła |
| --- | --- | --- |
| 0 | Nagłówek | 0xAA |
| 1 | Pole długości | Całkowita długość pakietu = ten bajt + 1 |
| 2, 3 | Pola o nieznanym znaczeniu | W zaobserwowanych wymianach oba 0x01; role nieudowodnione |
| od 4 do N-2 | Dane (payload) | Obecne w 29-bajtowej odpowiedzi z pomiarem |
| N-1 | Suma kontrolna | Suma wszystkich wcześniejszych bajtów modulo 256 |

```
valid = (packet[0] == 0xAA
         and len(packet) == packet[1] + 1
         and (sum(packet[:-1]) & 0xFF) == packet[-1])
```

To własne binarne ramkowanie, a nie zaobserwowana wymiana Modbus RTU. Nie ma tu liczb zapisanych w ASCII, znaków końca linii ani udokumentowanych sekwencji ucieczki. Pary szesnastkowe, takie jak AA i 1C, oznaczają pojedyncze bajty.

### 4. Najpierw buforowanie, potem parsowanie

Odczyt z USB/portu szeregowego może zwrócić część pakietu, dokładnie jeden pakiet albo kilka pakietów. To normalne, że read() zwraca mniej bajtów, niż zażądano, gdy upłynie limit czasu. Niekompletną końcówkę trzeba zachować między wywołaniami. Nie używaj readline() i nie dziel strumienia przy każdym wystąpieniu 0xAA: bajty danych też mogą mieć wartość 0xAA. [1]

**Kolejność działania parsera:** dopisz odebrane bajty; znajdź 0xAA; poczekaj na bajt długości; akceptuj tylko zaobserwowane długości całkowite 5 i 29; poczekaj na cały kandydujący pakiet; sprawdź sumę kontrolną. Przy niepowodzeniu odrzuć jeden bajt i szukaj dalej. Przy powodzeniu pobierz cały pakiet.

Poprawne pięciobajtowe zapytania pomijaj przy aktualizacji pomiarów. Podsłuch na TX mikrokontrolera zwykle widzi tylko odpowiedzi. Odbiornik na pełnej magistrali RS-485 może widzieć oba kierunki. Nie wymagaj, by bajty 2 i 3 były parą adres/funkcja: takiej interpretacji nie ustalono.

### Czas i odzyskiwanie synchronizacji

Przy 57 600 bodów przesłanie 29 bajtów trwa ok. 5,0 ms przy 10 bitach na bajt, plus czas bezczynności. Zmierzony odstęp między bajtami wynosił ok. 11 czasów bitu, czyli ok. 5,5 ms na odpowiedź. Dostarczanie przez USB może być opóźnione lub grupowane; granice wywołań odczytu nie są granicami pakietów.

Przykład odrzuca niekompletny kandydujący pakiet po jednej sekundzie bez nowych bajtów. To reguła odzyskiwania, a nie separator protokołu. Trzysekundowy próg nieaktualnych danych to również wybór aplikacji, a nie okres próbkowania urządzenia.

## Mapa danych pomiarowych

Wszystkie przesunięcia są dziesiętne, liczone od zera w całej 29-bajtowej ramce.

Wartości wielobajtowe są w kolejności **big-endian**: pierwszy bajt jest najbardziej znaczący. Dla dwóch bajtów wartość = 256 x pierwszy_bajt + drugi_bajt. Przy rozbudowie dekodera przechowuj surowe wartości obok przeskalowanych.

| Bajty | Interpretacja | Dowody / pewność |
| --- | --- | --- |
| 0 | Nagłówek AA | Obserwowany wielokrotnie |
| 1 | Długość 1C; razem 29 bajtów | Obserwowana wielokrotnie |
| 2-3 | 01 01; identyfikatory o nieznanym znaczeniu | Znaczenie adresu/polecenia nieustalone |
| 4-5 | u16 / 100 woltów | Sprawdzone z wyświetlaczem; np. 04 90 -> 11,68 V |
| 6-7 | u16 / 100 amperów | Sprawdzone dla nieujemnych odczytów 0,00, 0,01 i 0,02 A; kodowanie wartości ujemnych nieznane |
| 8-11 | u32 / 1000 watów | Wywnioskowane z napięcia x prądu; nie potwierdzone niezależnie na wyświetlaczu |
| 12-15 | Surowe u32; kandydat na pojemność | Interpretacja jako Ah i skala niezweryfikowane |
| 16-19 | Surowe u32; kandydat na energię | Zaobserwowano przyrost; interpretacja jako Wh i skala niezweryfikowane |
| 20-23 | Surowe u32; kandydat na licznik czasu | Rośnie mniej więcej co sekundę; zaobserwowano zerowanie; dokładne znaczenie nieznane |
| 24-25 | Kandydat na temperaturę w pełnych stopniach | 00 18 odpowiadało 24 C; 00 17 odpowiadało 23 C. Kodowanie wartości ujemnych/błędów nieznane |
| 26-27 | Surowy status/nieznane | Zaobserwowano 00 1A; nie przypisuj znaczeń bitom |
| 28 | Suma kontrolna (addytywna) | sum(packet[0:28]) & 0xFF |

### Co aplikacja może wyświetlać z pewnością

Pokazuj napięcie i dodatni prąd z ustaloną skalą. Temperaturę pokazuj z zastrzeżeniem, że sprawdzono tylko dodatnie odczyty 23 C i 24 C. **Moc obliczoną** licz jako napięcie x prąd; pole mocy z pakietu, jeśli je udostępniasz, oznacz jako wywnioskowane.

Nie wnioskuj o kodowaniu prądu ze znakiem na podstawie rozmiaru słowa. Prąd ujemny może być zapisany w kodzie uzupełnień do dwóch, flagą statusu albo w inny sposób. Czytnik nazywa tę wartość current_a_unsigned, aby to ograniczenie było jawne.

### Nie wyświetlaj surowego 235 jako 23,5 C

Wcześniejsza wartość 00 EB to 235. Interpretowanie jej jako 23,5 C było błędne. W trakcie badań zmieniało się podłączenie czujnika; wartość może oznaczać nieprawidłowy lub odłączony czujnik, ale żadnego kodu błędu nie udowodniono. Zachowaj ją jako dane surowe. Dekoder wzorcowy ukrywa temperatury powyżej 120 C jako zasadę wyświetlania, a nie odkrytą regułę protokołu.

## Pełny przykład z obliczeniami

Przechwycona odpowiedź ze sprawdzonym prądem i zgodnym odczytem 23 C na wyświetlaczu.

```
AA 1C 01 01 04 8A 00 01 00 00 00 74 00 00 00 00
00 00 00 09 00 00 00 F1 00 17 00 1A F6
```

| Pole | Surowe bajty | Obliczenie / wynik |
| --- | --- | --- |
| Napięcie | 04 8A | 0x048A = 1162; 1162 / 100 = 11,62 V |
| Prąd dodatni | 00 01 | 0x0001 = 1; 1 / 100 = 0,01 A |
| Moc z pakietu (wywnioskowana) | 00 00 00 74 | 0x74 = 116; 116 / 1000 = 0,116 W |
| Moc obliczona | Z V i I | 11,62 x 0,01 = 0,1162 W |
| Kandydat na pojemność | 00 00 00 00 | Surowe 0; jednostki i skala nieustalone |
| Kandydat na energię | 00 00 00 09 | Surowe 9; nie nazywaj tego automatycznie 0,009 Wh |
| Kandydat na licznik czasu | 00 00 00 F1 | Surowe 241; tożsamość licznika nieznana |
| Temperatura | 00 17 | 0x0017 = 23; zgodne z 23 C |
| Status | 00 1A | Zachowaj bajty; znaczenie nieznane |
| Suma kontrolna | F6 | Suma pierwszych 28 bajtów = 758; 758 mod 256 = 246 = 0xF6 |

### Suma kontrolna zapytania działa tak samo

```
0xAA + 0x04 + 0x01 + 0x01 = 176 = 0xB0
```

Suma kontrolna obejmuje nagłówek i długość. Nie obejmuje samego bajtu sumy kontrolnej. To 8-bitowa suma, a nie CRC ani suma XOR.

### Dlaczego moc może się nieco różnić

Skalę mocy potwierdzają przykłady takie jak 11,65 V x 0,02 A = 0,233 W, co odpowiada surowej wartości 233. W innych próbkach prąd 2 występował razem z mocą 116. Pola mogą być aktualizowane w różnych momentach; addytywna suma kontrolna może też nie wykryć niektórych przekłamań. Nie odrzucaj poza tym poprawnej ramki tylko dlatego, że moc z pakietu różni się od V x I.

### Zakres walidacji

Długość i suma kontrolna sprawdzają strukturę, a nie dokładność fizyczną. Addytywna suma kontrolna może przeoczyć kompensujące się zmiany bajtów i zamienioną kolejność bajtów danych. Zachowuj surowe pakiety i porównuj odczyty w czasie. Te obserwacje wystarczają do monitorowania; niezweryfikowane pola nie powinny sterować zabezpieczeniami ani decyzjami sterującymi.

## Wzorcowy czytnik w Pythonie

Implementacja, która tylko odbiera dane, jest w `sonicfire/devices/vax1030.py` (`VAX1030Parser`, `decode_measurement`); poniższy opis dotyczy tej samej logiki.

### 5. Instalacja i uruchomienie

```
# Windows: Python 3.
py -3 -m pip install pyserial
py -3 -m serial.tools.list_ports -v   # lista portów

# testy parsera:
py -3 -m pytest tests/test_vax1030.py
```

Numer portu (np. COM5) odczytuje się z listy portów. W Linuksie/macOS używa się python3 zamiast py -3 i ścieżki w rodzaju /dev/ttyUSB0. Wymagany jest Python 3.10 lub nowszy. Testy parsera nie potrzebują sprzętu. Wyszukiwanie i konfiguracja portów korzystają z udokumentowanych API pySerial. [1, 3]

### Podstawowe wzory dekodowania

```
def decode_fields(packet):
    if len(packet) != 29 or packet[:2] != b"\xAA\x1C":
        raise ValueError("To nie jest pakiet pomiarowy")
    if (sum(packet[:-1]) & 0xFF) != packet[-1]:
        raise ValueError("Błędna suma kontrolna")

    u16 = lambda n: int.from_bytes(packet[n:n+2], "big")
    u32 = lambda n: int.from_bytes(packet[n:n+4], "big")
    return {
        "voltage_v": u16(4) / 100,
        "current_a_unsigned": u16(6) / 100,
        "packet_power_w_inferred": u32(8) / 1000,
        "capacity_raw": u32(12),
        "energy_raw": u32(16),
        "timer_raw": u32(20),
        "temperature_raw": u16(24),
        "status_raw": packet[26:28].hex(" "),
    }
```

### Działanie czytnika i wyniki

Implementacja dodaje trwałe buforowanie strumienia, ponowną synchronizację, pętlę odczytu z portu szeregowego, znaczniki czasu odbioru w UTC, powiadomienie o nieaktualnych danych i czyste zamknięcie przez Ctrl+C. Dla każdego przyjętego pomiaru wypisuje jeden obiekt JSON. Znacznik czasu oznacza chwilę zdekodowania odpowiedzi przez komputer, a nie znacznik czasu pomiaru w urządzeniu.

Zainstaluj **pyserial**; w Pythonie importuje się go jako **serial**. Jest on importowany tylko do odczytu na żywo. Wyłącza sterowanie przepływem i ustawia DTR/RTS jako nieaktywne przed otwarciem portu; w konfiguracji pasywnej te przewody adaptera pozostaw niepodłączone.

We własnej aplikacji parser i dekoder (w repozytorium `VAX1030Parser` i `decode_measurement`) należy używać jako niezależnych komponentów. Do dekodera pomiarów przekazuj tylko kompletne, sprawdzone ramki 29-bajtowe. Pięciobajtowych zapytań nie wolno dekodować jako pomiarów.

## Struktura aplikacji i diagnostyka

Oddziel pozyskiwanie bajtów, walidację, interpretację i wyświetlanie.

### 6. Integracja z interfejsem na żywo

| Komponent | Odpowiedzialność |
| --- | --- |
| Wątek portu szeregowego | Zarządza portem COM; czyta bajty w wątku w tle lub w zadaniu asynchronicznym. Nie blokuje pętli interfejsu. |
| Trwały parser | Zachowuje niepełne dane, rozpoznaje znane długości, sprawdza sumy kontrolne, odzyskuje synchronizację po zakłóceniach. |
| Dekoder | Przelicza zatwierdzone pola; zachowuje surowe wartości pól wywnioskowanych lub nieznanych. |
| Interfejs / historia | Odbiera zdekodowane rekordy przez kolejkę. Odświeża widok na podstawie najnowszego poprawnego rekordu. |
| Stan połączenia | Rozróżnia: połączono/brak poprawnych danych, dane na żywo, dane nieaktualne, rozłączono i błąd. |
| Logowanie | Zapisuje znacznik czasu odbioru, pełny pakiet w hex, zdekodowane wartości i liczniki walidacji. |

Błędna suma kontrolna nie może zastąpić poprzedniego odczytu zerem. Zachowaj ostatnią poprawną wartość, pokazuj jej wiek i oznacz ją jako nieaktualną po wybranym limicie czasu. Do mierzenia upływu czasu używaj zegara monotonicznego, a do eksportowanych logów znaczników czasu UTC.

Przy ponownym połączeniu zamknij stary port, wyczyść bufor parsera i wyzeruj liczniki czasu związane z połączeniem. Traktuj ponowne połączenie jako nową sesję, aby poprzedni odczyt nie był pokazywany jako świeży. Przy zamykaniu aplikacji zatrzymaj czytnik w czysty sposób.

### Rozwiązywanie problemów

| Objaw | Co sprawdzić najpierw |
| --- | --- |
| Brak bajtów na porcie | Właściwy port adaptera, wspólna masa, RX na TX mikrokontrolera (pin 42), zgodne napięcie sygnału, podłączony oryginalny wyświetlacz. |
| Tylko AA 04 01 01 B0 | Możliwe, że nasłuchujesz ścieżki RX modułu (zapytań). Przy podsłuchu UART nasłuchuj TX modułu na pinie 42 / pinie 4 SOIC. |
| Przeważnie błędne pakiety | Potwierdź 57600 8N1, odczyt binarny, brak sterowania przepływem, normalną polaryzację i trwałe buforowanie. |
| Nie można otworzyć portu | Zamknij inne programy, które go zajmują; odłączenie i ponowne podłączenie może zmienić numer COM. |
| Temperatura wygląda na błędną | Sprawdź podłączenie czujnika; zachowaj surową wartość i nie zakładaj kodowania błędu ani wartości ujemnych. |
| Wartości zamarzają | Sprawdzaj wiek ostatniego poprawnego pomiaru, a nie tylko to, czy port jest otwarty. |

### Bez przekształceń analizatora dla danych z UART

Przechwytywanie przez RP2040/uLA wymagało poprawiania kolejności próbek i dekodowania UART z próbek GPIO. Adapter USB-UART sam dekoduje bity UART. Jego bajty przekazuj bezpośrednio do parsera: nie odwracaj kolejności bajtów, nie zamieniaj sąsiednich bajtów i nie stosuj normalizacji z Pico.

## Granice i dalsza weryfikacja

Zmierzona mapa protokołu, z jawnie pokazanymi niepewnościami.

### 7. Zachowaj wyświetlacz w obsługiwanej konfiguracji

Sprawdzona ścieżka jest pasywna: wyświetlacz wysyła zapytania, a komputer odczytuje odpowiedzi. Choć AA 04 01 01 B0 zaobserwowano jako zapytanie, nie ustalono, że samodzielne wysyłanie go w pełni zastępuje wyświetlacz.

Aktywna implementacja RS-485 musi zarządzać kierunkiem transmisji, dostępem do magistrali, adresowaniem, czasem i zasilaniem. Wysyłanie danych UART na wyjście mikrokontrolera, które już jest sterowane, może spowodować konflikt. Nie podłączaj TX adaptera do podsłuchu TX mikrokontrolera. Poleceń przekaźnika, zabezpieczeń, kalibracji i resetu nie zmapowano.

### 8. Rozszerzaj mapę po jednej zmiennej naraz

| Niewiadoma | Przydatna kontrolowana obserwacja |
| --- | --- |
| Skala mocy | Porównaj moc wyświetlaną przy kilku stałych kombinacjach napięcia i prądu. |
| Ah i Wh | Zapisz wskazania liczników na wyświetlaczu przed znanym obciążeniem i po nim, przy zmierzonym czasie trwania; porównaj surowe pola 12-15 i 16-19. |
| Znaczenie licznika czasu | Porównaj liczniki czasu na wyświetlaczu i bajty 20-23 przy włączaniu/wyłączaniu wyjścia i zerowaniu. |
| Kodowanie temperatury | Porównaj znane dodatnie odczyty i osobno stany braku lub awarii czujnika. Nie przypisuj znaczenia surowej wartości 235 bez testów. |
| Prąd ze znakiem | Przechwyć znany prąd wsteczny w granicach możliwości stanowiska; porównaj prąd i status. |
| Pola 2, 3 i status | Zmieniaj jedno udokumentowane ustawienie wyświetlacza naraz i przechwytuj powiązany ruch. |

### Dowody i ograniczenia wersji

Szczegóły dotyczące urządzenia pochodzą z przechwyceń na żywo z 27 października 2026 r. oraz z odczytów z wyświetlacza. 31 października potwierdzono, że zwykła aplikacja USB-serial działa. Oryginalny tymczasowy katalog z przechwyceniami już nie istniał, gdy pisano ten przewodnik; dane przykładu odtworzono z zachowanego zapisu hex.

Kod sprawdzono offline na danych przykładu, rozdzielonych odczytach, sklejonych pakietach, zakłóceniach, błędnych sumach kontrolnych, nagłówkach wewnątrz danych, wygasaniu niepełnych ramek i nieznanej wartości temperatury. Na potrzeby tego przewodnika nie wykonano nowego przechwycenia na sprzęcie. Inne wersje sprzętu lub firmware'u mogą się różnić.

### Źródła i pliki towarzyszące

**[1] API pySerial:** [pyserial.readthedocs.io/en/latest/pyserial_api.html](https://pyserial.readthedocs.io/en/latest/pyserial_api.html)
Ustawienia portu szeregowego, limity czasu i odczyt bajtów.

**[2] Karta katalogowa FTDI USB-RS485:** [DS_USB_RS485_CABLES.pdf](https://ftdichip.com/wp-content/uploads/2023/07/DS_USB_RS485_CABLES.pdf)
Różnicowy układ nadawczo-odbiorczy odróżnia RS-485 od zwykłego adaptera UART o poziomach logicznych.

**[3] Narzędzia do portów:** [pyserial.readthedocs.io/en/latest/tools.html](https://pyserial.readthedocs.io/en/latest/tools.html)
Znajdowanie portu adaptera.

Kod: `sonicfire/devices/vax1030.py`, testy: `tests/test_vax1030.py`.
