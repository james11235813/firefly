# TOPDON TC001: transmisja danych i uwagi implementacyjne

Rozpoznanie i implementacja: 5 listopada 2026 r. **Sprawdzone na sprzęcie tego samego dnia** (Windows 11,
urządzenie widoczne jako `USB Camera`, USB `0BDA:5830`): MSMF otworzył surowy obraz 256×384 za pierwszym razem, stabilne
25 fps, 191/191 kompletnych klatek zapisanych bezstratnie w 10 s, scena w pokoju odczytana jako 22,2–28,9 °C, szum między
klatkami ≈0,014 °C, a zdekodowana połowa termiczna pokrywa się z połową obrazu z samej kamery.
Dokładności bezwzględnej nie porównano z termometrem wzorcowym.

## Źródła

TOPDON nie publikuje protokołu USB. Poniższy układ danych pochodzi z dwóch popularnych programów open source
odczytujących kamery z rodziny TC001 / InfiRay P2 Pro (ten sam moduł czujnika, USB VID:PID `0BDA:5830`):

* PyThermalCamera (dla TC001): https://github.com/leswright1977/PyThermalCamera/blob/main/src/tc001v4.2.py
* P2Pro-Viewer (uwagi o przechwytywaniu w Windows): https://github.com/LeoDJ/P2Pro-Viewer/blob/main/P2Pro/video.py

## Transmisja

Standardowa kamera USB UVC, a nie port COM. Windows zwykle nazywa ją **„USB Camera”**, więc profil trzeba
wybrać ręcznie. Do odczytu strumienia wideo nie trzeba podmieniać sterownika (Zadig/libusb);
jest to potrzebne tylko do poleceń sterujących producenta, których ta aplikacja nie wysyła.

Aplikacja żąda formatu **256×384 YUY2 przy 25 fps z wyłączoną konwersją do RGB**, próbuje MSMF, a potem
DirectShow, i akceptuje backend dopiero wtedy, gdy zwrócona klatka ma dokładnie **196608 bajtów**.
Klatka przekonwertowana do RGB lub o innym układzie jest odrzucana, zamiast dawać fałszywe temperatury.

| Wiersze | Zawartość |
|---|---|
| 0–191 | Własny 8-bitowy obraz kamery (bajty YUYV, AGC kamery). Zachowany w pliku surowym, niewyświetlany. |
| 192–383 | Słowa termiczne 256×192, little-endian uint16, jednostka 1/64 kelwina |

**°C = słowo / 64 − 273,15** (wzór z PyThermalCamera). Dotyczy to domyślnego zakresu kamery
(wysokie wzmocnienie, ok. −20…150 °C). Aplikacja nie przełącza trybu niskiego wzmocnienia / wysokiej temperatury, a
wzoru nie zweryfikowano dla tego trybu. Emisyjność nie jest korygowana (kamera zakłada ≈0,95), więc
błyszczący metal pokazuje zaniżoną temperaturę; płomienie, będące cienką warstwą gazu, również wskazują mniej niż umieszczona w nich termopara.

## Zaimplementowane działanie

**Thermal camera → ustawienia → Camera type → TOPDON TC001 — temperature data**, potem Connect.
Najpierw zamknij TOPDON TC View. Tryb automatyczny rozpoznaje nazwy zawierające TC001/TOPDON/P2Pro/InfiRay.

* Podgląd: połowa termiczna z rozciągnięciem kontrastu od 1. do 99. percentyla w każdej klatce i wybraną paletą.
  Obrót działa; ustawienia kadrowania, fałszywych kolorów, szerokości, wysokości i fps są w tym trybie ignorowane.
* Kanały na żywo dla każdej klatki (°C): `cam_b IR max temp`, `min temp`, `mean temp`, `center temp`.
* **IR max jest traktowane jak termopara:** jest rysowane na wykresie temperatury na żywo, wlicza się
  do kafelka Tmax, pojawia się w panelach temperatury raportu PDF/wideo i w tabeli dla kroków oraz
  bierze udział w **automatycznym wykrywaniu zgaśnięcia**. Zgaśnięcie jest zgłaszane tylko wtedy, gdy *każda* temperatura (termopary i
  IR max) jest poniżej progu, więc gorące przedmioty inne niż płomień (palnik, obudowa
  głośnika) trzymaj poza polem widzenia kamery, inaczej kamera może blokować wykrycie zgaśnięcia.
* Min/mean/center są eksportowane tylko do CSV/Excel (grupa `thermal_camera`).

## Nagrywanie

10-minutowy test musi zmieścić się z dużym zapasem poniżej 1 GB, więc wszystko jest kompresowane **w czasie rzeczywistym podczas
nagrywania** (wątki zapisujące + potoki ffmpeg; wątek pobierający klatki nigdy nie czeka na dysk ani koder):

| Plik | Zawartość | Rozmiar / 10 min |
|---|---|---|
| `cam_b.mp4` | pokolorowany podgląd, H.264 (libx264, 256×192) | ~5 MB |
| `cam_b_frames.csv` | czas (s) każdej klatki podglądu | <1 MB |
| `cam_b_thermal.mkv` | **bezstratne** archiwum termiczne: FFV1 gray16le, jedna klatka 192×256 na każdą klatkę kamery | ~410 MB |
| `cam_b_raw_frames.csv` | dla każdej zarchiwizowanej klatki: `frame` (wiersz w `cam_b_frames.csv`), `t_s`, `received_utc`, `archive_index` | ~1 MB |
| `cam_b_raw.json` | format, wzór, liczniki, porzucone/utracone klatki, segmenty | <1 KB |

(Wcześniej: `cam_b.avi` MJPG 95 MB + `cam_b_raw.bin` 3,2 GB = 295 MB/minutę.)

**Co jest pomijane:** wyłącznie własny 8-bitowy obraz AGC kamery (górne 192 wiersze nośnika 256×384).
Nie zawiera on informacji o temperaturze i nie należy do danych termicznych; wideo podglądu pokazuje
same dane termiczne. Każde słowo termiczne (1/64 K) jest zapisywane bit w bit – archiwum jest bezstratne.
Sama połowa termiczna to 1,47 GB na 10 minut (15000 klatek); FFV1 zapisuje ją w ok. 410 MB
(mniej więcej 3,6:1, zmierzone na rzeczywistych klatkach z T7). Bezstratną kompresję ogranicza szum czujnika (ok. 3,3 bita/piksel szumu w czasie).

Jeśli klatek nie da się zapisać wystarczająco szybko (pełna kolejka), są one **zliczane, zapisywane jako zdarzenia ostrzegawcze i
przechowywane w `session.json`** (`cameras.cam_b.dropped` dla podglądu, `cameras.cam_b.raw.dropped` dla archiwum), nigdy po cichu; awaria ffmpeg
jest zgłaszana jako ostrzeżenie, a nagrywanie trwa dalej w segmencie zapasowym (`cam_b_thermal_2.u16`, surowe
uint16) wymienionym w `raw.segments`. Bez ffmpeg archiwum jest zapisywane jako surowe klatki uint16.
Stare przebiegi (`cam_b.avi`, `cam_b_raw.bin`) można odczytać tą samą funkcją.

Odczyt (działa dla starych i nowych przebiegów):

```python
from sonicfire.devices.thermal_archive import load_celsius, iter_words
times, frames = load_celsius(r"<folder z przebiegami>\<przebieg>", "cam_b")  # (N,), (N, 192, 256) float32 °C
times, part = load_celsius(run_dir, "cam_b", start=1000, stop=1500)         # fragment; cały przebieg to ok. 3 GB
for t, words in iter_words(run_dir):                                        # jedna klatka naraz, uint16 (1/64 K)
    ...
```

`times` to sekundy według zegara czujników (tak samo jak w `cam_b_frames.csv`, `data.csv`). Poza Pythonem:
`ffmpeg -i cam_b_thermal.mkv -f rawvideo -pix_fmt gray16le out.u16` daje słowa uint16 little-endian;
°C = słowo / 64 − 273,15. Stary plik `cam_b_raw.bin` (klatki po 196608 bajtów, słowa termiczne w drugiej
połowie) nadal można odczytać starszym fragmentem kodu:
`np.fromfile("cam_b_raw.bin", np.uint8).reshape(-1, 384, 256, 2)[:, 192:]`.

Kandydaci zmierzeni na rzeczywistych klatkach z T7 (1500 klatek termicznych z pięciu części przebiegu, 15000 klatek/10 min):

| Metoda | Stopień kompresji | MB / 10 min | Koszt kodowania |
|---|---|---|---|
| nieskompresowane uint16 (połowa termiczna) | 1,0 | 1475 | - |
| **FFV1 level 3, gray16le, slices 4 (wybrana)** | 3,4–3,7 | 400–430 | ~3 ms/klatkę (≈7 % jednego rdzenia przy 25 fps) |
| FFV1 na różnicach w czasie (niestandardowe) | 4,4 | 336 | 3–5 ms/klatkę, wymaga własnego dekodera |
| zlib-6 na płaszczyznach różnic w czasie i w poziomie | 4,5 | 330 | ~10 ms/klatkę w Pythonie |
| zlib-1, to samo przetwarzanie wstępne | 4,0 | 366 | ~2 ms/klatkę |
| lzma-0 na płaszczyznach różnic | 4,3 | 344 | ~10 ms/klatkę |
| JPEG-LS (bezstratny) | 2,4 | 624 | ~1 ms/klatkę |
| 16-bitowy PNG dla każdej klatki | 2,0–2,1 | 700–730 | 3–7 ms/klatkę |
| zlib-1 na surowych danych, bez różnic | 1,6 | 911 | 3 ms/klatkę |

Wybrano FFV1, bo jest to standardowy, odporny na awarie (Matroska) format bezstratny, który odczyta każde narzędzie,
kosztem ok. 80 MB na 10 min w porównaniu z najlepszym własnym schematem. Wszystkie opcje są bezstratne; tryb
prawie bezstratny nie był potrzebny, by zmieścić się w budżecie.

## Kontrola sprzętu

```
.venv\Scripts\python tools\check_tc001.py               # lista kamer
.venv\Scripts\python tools\check_tc001.py --index 1     # 10 s nagrania, wypisanie kanałów °C
```
