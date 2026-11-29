# HIKMICRO Mini2 V2: transmisja danych i uwagi implementacyjne

Rozpoznanie i implementacja: 31 października 2026 r. Weryfikacja na prawdziwym sprzęcie jeszcze nie została przeprowadzona.

## Materiał dowodowy

Karta katalogowa produktu HIKMICRO podaje detektor termiczny 256×192 pracujący z częstotliwością 25 Hz oraz złącze
USB-C. Wymienia aplikacje Viewer na telefony i Analyzer na Windows. Nie publikuje układu klatki USB
ani uniwersalnego wzoru przeliczania surowej wartości piksela na temperaturę.

* Strona produktu producenta: https://www.hikmicrotech.com/en/industrial-products/mini2-v2-thermal-camera-phone-attachment/
* Karta katalogowa producenta: https://webassets.hikmicrotech.com/global/asset/fb8ac3d4621f4944a322e07cdd8b0a80.pdf
* Implementacja przechwytywania w Windows przeznaczona dla Mini2 V2: https://github.com/ji5zi5/auto_titration/blob/main/tools/windows_live_collect.py
* Badania surowego układu danych i bloku addline w każdej klatce: https://github.com/ji5zi5/auto_titration/blob/main/auto_titrator/mini2_live.py
* Badania przeliczania za pomocą biblioteki producenta: https://github.com/ji5zi5/auto_titration/blob/main/auto_titrator/official_hikmicro.py

Opisany niżej surowy układ danych opiera się na opublikowanej implementacji dla Mini2 V2, a nie na
specyfikacji protokołu wydanej przez producenta. Inne produkty o nazwie „Mini2” ani ogólne
kamery termowizyjne 256×192 nie są wystarczającym dowodem zgodności.

## Transmisja

Kamera korzysta ze strumienia wideo USB UVC; nie jest przyrządem na porcie COM. Przechwytywanie w Windows
żąda nośnika YUY2 z wyłączoną konwersją do RGB. Potraktowanie tego nośnika jak zwykłego
kolorowego wideo zniszczyłoby oryginalne słowa czujnika. Ta integracja nie wysyła żadnych własnych poleceń USB, nie zapisuje pamięci flash,
nie zmienia firmware'u ani nie podmienia sterownika.

Negocjowany format: 256 pikseli szerokości × 344 wiersze, 2 bajty na piksel, 25 fps. Każda kompletna surowa
klatka ma więc **176128 bajtów**. Sterownik sprawdza faktycznie zwrócone dane, zamiast ufać temu,
czy kamera przyjęła właściwość szerokości/wysokości. Najpierw próbowany jest MSMF, potem DirectShow.
Do diagnostyki można jawnie wybrać backend. Klatka BGR/RGB, zły rozmiar lub
inny układ danych powodują błąd zamiast zmyślonych odczytów termicznych.

Bajty należy interpretować jako słowa uint16 little-endian:

| Wiersze (numerowane od zera) | Interpretacja |
|---|---|
| 0–191 | Surowy obraz z czujnika 256×192, 98304 bajty |
| 192–193 | 1024-bajtowy blok addline w każdej klatce, zidentyfikowany w opublikowanych badaniach |
| 194–343 | Pozostałe surowe metadane/dane; zachowane bez przypisywania znaczeń |

Nie stosuj kadrowania do połowy klatki ani wzoru temperatury z TOPDON/P2Pro. Obraz Mini2 to
192 z 344 wierszy, a nie połowa nośnika.

## Zaimplementowane działanie

W ustawieniach Thermal camera (kamera termowizyjna) wybierz **HIKMICRO Mini2 V2 — raw data** w polu **Camera type**, wybierz kamerę i kliknij Connect.
Automatyczny wybór profilu rozpoznaje jawne nazwy Mini2; urządzenie o ogólnej nazwie wymaga
ręcznego wyboru trybu. Przechwytywanie działa w wątku roboczym kamery, na tym samym zegarze komputera co
odczyty z portów szeregowych. Status zawiera zmierzoną liczbę klatek na sekundę. Przerwa między klatkami dłuższa niż 3 sekundy oznacza dane jako nieaktualne.
Inne aplikacje korzystające z kamery muszą ją najpierw zwolnić.

Podgląd obrazu odwzorowuje 1. i 99. percentyl wartości czujnika na 8-bitową jasność w każdej klatce,
a następnie nakłada wybraną paletę. To tylko wizualizacja; jasność może się zmieniać, gdy
zmienia się kontrast sceny. Żadna wartość piksela, pozorny gorący punkt ani kolor palety nie są opisywane jako °C.
Surowe archiwum nigdy nie jest normalizowane percentylami, kadrowane ani obracane.

Kanały liczbowe `cam_b IR raw min`, `max` i `mean` używają jednostki `counts` i grupy `thermal_raw`.
Nie trafiają na wykresy termopar ani do automatycznych decyzji o zgaśnięciu płomienia.

## Format nagrania

Każdy test zapisuje:

* `cam_b.mp4`: podgląd 256×192 (lub w wymiarach po obrocie), kompresowany na żywo do H.264, żądana szybkość odtwarzania
  25 fps (`cam_b.avi` MJPG, gdy ffmpeg jest niedostępny lub *Recording quality* ma wartość Legacy; przebiegi nagrane
  przed zmianą na H.264 zawierają `cam_b.avi`). Surowy strumień Mini2 zachowuje nieskompresowany format opisany niżej.
* `cam_b_frames.csv`: dotychczasowy indeks klatek podglądu i względny czas komputera, do wyrównania raportów.
* `cam_b_raw.bin`: połączone kolejno kompletne klatki po 176128 bajtów, wraz z każdym wierszem metadanych.
* `cam_b_raw_frames.csv`: indeks klatki podglądu, względny czas komputera, znacznik czasu UTC zapisu/odbioru,
  przesunięcie w bajtach i liczba bajtów. Każda poprawna surowa klatka jest powiązana z klatką podglądu.
* `cam_b_raw.json`: format, liczniki/jednostki, żądana częstotliwość, liczba nagranych klatek i obrót podglądu.
* `session.json`: informacje o podglądzie kamery i zagnieżdżony opis surowego nagrania.

Gdy używana jest pierwsza karta, prefiks roli to `cam_a`. Pliki surowe wymagają ok.
4,4 MB/s przy 25 fps (264 MB/minutę); zachowują informacje tracone w podglądzie MJPEG.
Synchronizację wyznaczają zmierzone znaczniki czasu, a nie pozycje odtwarzania wideo o stałej częstotliwości.
Podobnie jak w dotychczasowym rejestratorze wideo, zapis odbywa się w wątku przechwytywania, więc szybkość
nośnika może ograniczać liczbę klatek na sekundę. Nie twierdzimy, że synchronizacja jest wyzwalana sprzętowo.

Przykład odczytu z użyciem liczby klatek z `cam_b_raw.json`:

```python
frames = np.memmap('cam_b_raw.bin', dtype='<u2', mode='r', shape=(count, 344, 256))
raw_sensor_image = frames[index, :192, :]
metadata_rows = frames[index, 192:, :]
```

## Ograniczenie dotyczące stopni Celsjusza

**Skalibrowane przeliczanie na °C nie jest zaimplementowane.** Opublikowane prace nad przeliczaniem dla Mini2 V2 wywołują
`MTlib_OL.dll` z HIKMICRO Analyzer z kalibracją kamery wyciągniętą z metadanych radiometrycznego pliku JPEG,
parametrami otoczenia i bieżącym blokiem addline. To coś więcej niż przeskalowanie
surowej wartości uint16. To, że biblioteka zwraca wynik w jednostkach 1/64 °C, nie oznacza, że słowa czujnika
już są w 1/64 °C. Użycie obrazu wzorcowego lub kalibracji z innej kamery nie zapewniłoby
dokładności dla danego egzemplarza.

Aplikacja zachowuje kompletne surowe klatki na potrzeby późniejszego, zweryfikowanego sposobu przeliczania. Nie dołącza
kopii bibliotek DLL producenta, nie zgaduje współczynników ani nie opisuje nieskalibrowanych wartości jako °C.
Wybór zakresu temperatur, ustawianie emisyjności, polecenia migawki/NUC i SuperIR nie są
zaimplementowane. Używane jest domyślne zachowanie UVC kamery. Temperatury z czujnika, jeśli kiedyś zostaną
obsłużone, trzeba będzie porównać z oficjalną aplikacją dla tego egzemplarza w kontrolowanych warunkach.

## Kontrola połączenia

```powershell
.venv\Scripts\python.exe tools/check_mini2.py
.venv\Scripts\python.exe tools/check_mini2.py --index 1 --seconds 10 --record-dir sim_runs\mini2_check
```

Indeks 1 należy zastąpić numerem kamery z listy wyboru w aplikacji. Pierwsze polecenie wyświetla listę kamer;
drugie otwiera wybraną kamerę w surowym trybie Mini2 i podaje wymiary, dane i stan połączenia.
Przed połączeniem z kamerą w głównej aplikacji trzeba zamknąć to narzędzie testowe.

Implementację sprawdzono na syntetycznych binarnych danych testowych, ze ścisłą walidacją nośnika,
przełączaniem na zapasowy backend, bezstratnym zapisem i odczytem archiwum oraz zsynchronizowanym nagrywaniem podglądu i danych surowych.
Podczas tych prac w spisie urządzeń USB systemu Windows nie było widać żadnej kamery Mini2 V2; test na sprzęcie
zaplanowano po jej podłączeniu. Różnice wynikające ze sprzętu lub firmware'u są nadal możliwe i trzeba je wtedy sprawdzić.
