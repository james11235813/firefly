# Firefly — dokumentacja techniczna

Repozytorium techniczne projektu Firefly (konkurs Naukolatek 2026): gaszenie płomienia świecy dźwiękiem o niskiej częstotliwości (40–65 Hz) z głośnika z wymiennymi nakładkami drukowanymi w 3D. Są tu aplikacja pomiarowa SonicFire, firmware ESP32, opis protokołu miernika mocy, schematy połączeń i modele CAD.

**Firefly** to nazwa całego projektu, a **SonicFire** (SonicFire Test Bench) to nazwa naszej aplikacji pomiarowej.

Wyniki badań opisuje oficjalne sprawozdanie konkursowe, a krótki przegląd projektu pokazuje [strona projektu](website/index.html). Surowe dane i nagrania wszystkich testów (T8–T53) są na [Google Drive](https://drive.google.com/drive/folders/1UIrU0VhuDsWqI1Uy_44aF03QFuN_-Pwo).

| Część | Gdzie |
| --- | --- |
| Aplikacja pomiarowa SonicFire (Python, PySide6) | [sonicfire/](sonicfire/), opis niżej |
| Firmware ESP32: 5 termopar MAX6675 | [firmware/esp32_max6675](firmware/esp32_max6675) |
| Firmware ESP32: zapalarka łukowa | [firmware/esp32_igniter](firmware/esp32_igniter) |
| Inżynieria wsteczna miernika VAX-1030 | [docs/VAX1030-protocol-guide.md](docs/VAX1030-protocol-guide.md) |
| Kamery termowizyjne | [docs/TOPDON-TC001.md](docs/TOPDON-TC001.md), [docs/HIKMICRO-Mini2-V2.md](docs/HIKMICRO-Mini2-V2.md) |
| Schematy | [połączenia stanowiska](docs/schematics/polaczenia_systemu.svg) · [ESP32 + termopary](docs/schematics/esp32_termopary.svg) · [ESP32 + zapalarka](docs/schematics/esp32_zapalarka.svg) |
| Modele 3D nakładek i złożeń (STL) | [cad/](cad/) |
| Testy automatyczne | [tests/](tests/) |

Nagrania wideo nie są przechowywane w repozytorium ze względu na rozmiar.

**Prawa autorskie i licencja.** Repozytorium nie jest udostępnione na licencji open source. Zgodnie z § 1 ust. 7 umowy konkursowej autorskie prawa majątkowe do kodu, modeli 3D i dokumentacji przechodzą na Politechnikę Białostocką. Repozytorium służy do wglądu i sprawdzenia wyników. Pełna treść: [LICENSE](LICENSE).

## Architektura

![Architektura systemu pomiarowego](docs/images/architektura_systemu.png)

Wszystkie przyrządy są podłączone przez hub USB do jednego laptopa, a aplikacja zapisuje je według wspólnego zegara. Kamera termowizyjna TC001 daje surowe temperatury (zapis bezstratny FFV1, `cam_b_thermal.mkv`), z których detektor wykrywa zgaśnięcie: spadek temperatury o 80 °C utrzymany przez 0,5 s. Na nagraniach T20–T53 detektor wykrył 74 z 74 zgaśnięć, z medianą opóźnienia 2,0 s.

![Weryfikacja detektora zgaśnięcia](docs/images/detektor_weryfikacja.png)

![Aplikacja SonicFire w trybie szukania progu gaszenia](docs/images/app_szukanie_progu.png)

---
# Aplikacja SonicFire Test Bench

Program na komputer do testów, który mierzy, jak **częstotliwość** głośnika i **nakładka / konfiguracja fizyczna**
wpływają na zdolność dźwięku do gaszenia płomienia. Odtwarza program częstotliwości przez
wyjście AUX, nagrywa dwie kamery i wszystkie czujniki według jednego wspólnego zegara, a następnie tworzy
pliki **CSV + Excel**, **raport PDF** i **wideo raportu z obrazami obok siebie** z przewijanymi wykresami.

## Uruchomienie

Kliknij dwukrotnie `run.bat` (przy pierwszym uruchomieniu wszystko instaluje się do `.venv`) albo:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m sonicfire
```

Każde urządzenie można ustawić na **Simulated** (symulowane) na jego liście portów, więc cały proces można wypróbować
bez żadnego sprzętu.

## Obsługa kontrolek

Krótkie opisy pojawiają się obok programu sygnału i opcji wyjścia. Najedź kursorem na pola,
wskaźniki połączenia lub komunikaty statusu, aby zobaczyć więcej szczegółów.

Zamknięte listy rozwijane ignorują kółko myszy, także gdy mają fokus. Kliknij, aby otworzyć listę,
albo zmień wybór strzałkami; otwartą listę nadal można normalnie przewijać.

Podgląd na żywo jest buforowany, niezmienione dane wykresów nie są ponownie wysyłane do renderera, a wykresy
odświeżają się z częstotliwością ok. 10 Hz, podczas gdy podglądy kamer zachowują dotychczasową częstotliwość odświeżania. Nagrywanie,
zbieranie danych z czujników i taktowanie dźwięku nie zależą od częstotliwości odświeżania ekranu. Wykresy używają
próbkowania w dół zachowującego szczyty wyłącznie do wyświetlania; eksportowane pomiary zawierają wszystkie próbki.

## Przeprowadzanie testu

1. Podłącz przyrządy w prawym panelu (zielona dioda = dane napływają).
2. Wypełnij **Test identification** (identyfikacja testu): nazwa testu, nakładka / konfiguracja, numer próby, odległość.
3. Ustaw **Signal program** (program sygnału):
   * `20-30` z *Step* (krok) 1 Hz → 20, 21 … 30 Hz (11 kroków). Czas trwania dźwięku 22 s → 2 s na krok.
   * **Duration** (czas trwania): *Total for all frequencies* (łącznie dla wszystkich częstotliwości) dzieli czas trwania dźwięku po równo między
     częstotliwości (22 s → po 2 s). *Per frequency* (na częstotliwość) ustawia zamiast tego czas dla każdej częstotliwości
     (2 s × 11 częstotliwości = 22 s; po dodaniu częstotliwości test się wydłuża). W trybach przemiatania
     *Per frequency* oznacza sekundy na każdy przemiatany herc (20–30 Hz przy 2 s/Hz = 20 s). Każda opcja pamięta
     własną wartość, a podgląd pokazuje wynikowy dźwięk i łączny czas.
   * `20-30:2` → co 2 Hz. `40, 60, 120` → lista. Mieszane: `20-30, 50, 100-200:50`.
   * **Frequency mode** (tryb częstotliwości): Stepped (skokowy) zatrzymuje się na każdej częstotliwości; Continuous sweep (ciągłe przemiatanie) zmienia ją płynnie,
     liniowo (stała liczba Hz na sekundę) albo logarytmicznie (stały stosunek częstotliwości na sekundę).
   * **Volume mode** (tryb głośności): Constant (stała) utrzymuje poziom z suwaka; `0 → peak → 0 (whole program)` (cały program) to jedna rampa
     przez cały czas trwania dźwięku; `0 → peak → 0 (each frequency)` (każda częstotliwość) powtarza rampę na każdej
     częstotliwości skokowej; `0 → peak, then cut (each frequency)` (do maksimum, potem odcięcie) narasta od 0 do maksimum na każdej
     częstotliwości skokowej, następnie spada do 0 (wyciszenie w 10 ms, bez trzasku), a następna częstotliwość znów zaczyna
     od 0. Dwie opcje „each frequency” wymagają trybu częstotliwości Stepped.
   * **Volume / peak** (głośność / maksimum): ustawia stały poziom lub maksimum rampy, od 0 do 100 % amplitudy
     cyfrowej. 20-sekundowe liniowe przemiatanie 20–30 Hz z maksimum 100 % przebiega tak: 20 Hz/0 % →
     25 Hz/100 % po 10 s → 30 Hz/0 % na końcu. Niższe maksima działają tak samo.
   * Mały podgląd przed startem pokazuje razem częstotliwość i głośność. Nagłówek
     pokazuje bieżącą głośność wyjścia podczas przebiegu. Odcinki Baseline i Post-roll pozostają ciche.
   * *Baseline* (linia bazowa) najpierw nagrywa bez dźwięku; *Post-roll* (dogrywka) nagrywa jeszcze po zakończeniu dźwięku.
   * Podgląd pod polami pokazuje dokładnie to, co zostanie odtworzone.
   * Przyciskiem **Test tone** (ton testowy) najpierw sprawdź głośnik i głośność.
4. Naciśnij **START** (F5). W trakcie testu naciśnij **F** (FLAME OUT, zgaśnięcie) w chwili, gdy płomień zgaśnie, albo
   **M**, aby wstawić zwykły znacznik. **STOP** (Esc) natychmiast wycisza głośnik i mimo to zapisuje dane.
   Opcjonalnie zaznacz *Mark flame-outs during normal tests* (oznaczaj zgaśnięcia w zwykłych testach) w grupie **Flame-out detection**, aby
   znacznik „Auto flame-out” był wstawiany automatycznie (patrz niżej).
5. Gdy raporty są gotowe, *Open results* (otwórz wyniki) otwiera folder przebiegu. Numer próby zwiększa się automatycznie.

Stare przebiegi można wygenerować ponownie przez *File → Regenerate reports for a run…* albo
`python -m sonicfire.reports "<run folder>"`.

## Wykrywanie zgaśnięcia płomienia (Flame-out detection)

Aplikacja rozpoznaje zgaśnięcie płomienia na podstawie **temperatury**: co 0,1 s bierze najnowszy
odczyt z każdego wybranego czujnika, pomija zbyt stare odczyty i porównuje **najwyższy** z nich.
Ten sam detektor jest używany przez *Test flame-out*, przez *Find extinguish volume* i (opcjonalnie) do oznaczania
zgaśnięć w zwykłych testach. Ustawienia są w grupie **Flame-out detection** (po najechaniu na pole pojawia się pomoc):

| Ustawienie | Znaczenie |
|---|---|
| **Sensors** (czujniki) | Termopary + kamera termowizyjna, tylko termopary albo tylko *IR max* z TC001. |
| **Method** (metoda) | *Drop from recent peak* (spadek od niedawnego maksimum; domyślnie): zgaśnięcie, gdy odczyt spadnie o **Drop** °C poniżej najwyższej wartości z ostatnich **Peak window** sekund — działa niezależnie od bezwzględnej temperatury płomienia. *Below % of recent peak* (poniżej % niedawnego maksimum): zgaśnięcie poniżej podanej części maksimum (60 % z 400 °C = 240 °C). *Below a fixed temperature* (poniżej stałej temperatury): zgaśnięcie poniżej **Out below** °C — proste, ale zależy od położenia czujnika. |
| **Peak window** (okno maksimum) | Jak daleko wstecz sięga „niedawne maksimum”. Powolny dryf dłuższy niż ten czas jest ignorowany; prawdziwe zgaśnięcie jest dużo szybsze. |
| **Hold time** (czas utrzymania) | Warunek musi być spełniony przez tyle czasu (odfiltrowuje migotanie i pojedyncze błędne odczyty). Używany też przed uznaniem ponownie zapalonego płomienia. |
| **Flicker restarts hold** (migotanie zeruje czas utrzymania) | W czasie utrzymania odczyt musi stale spadać: jeśli wzrośnie z powrotem o tyle °C (domyślnie 1), odliczanie zaczyna się od nowa. Dźwięk może odgiąć palący się płomień od najgorętszego punktu widzianego przez kamerę — duży spadek — ale płomień nadal migocze; zgaszony knot tylko łagodnie stygnie. 0 = wyłączone. |
| **Ignore older than** (ignoruj starsze niż) | Odczyty starsze niż ta wartość są pomijane. Brak jakiegokolwiek świeżego odczytu → stan **NO DATA** (brak danych), nic nie jest wyzwalane. |
| **Flame at least** (płomień co najmniej) | Płomień uznaje się za palący się (detektor *uzbrojony*) dopiero powyżej tej temperatury — zimna świeca nigdy nie może „zgasnąć”. |
| **Relit after rise** (ponowne zapalenie po wzroście) | Po zgaśnięciu odczyt musi wzrosnąć o tyle °C ponad swój najniższy punkt (i być powyżej *Flame at least*), zanim płomień zostanie uznany za ponownie zapalony. Detektor uzbraja się wtedy automatycznie. |
| **Mark flame-outs during normal tests** (oznaczaj zgaśnięcia w zwykłych testach) | Testy ze stałym programem wstawiają znacznik „Auto flame-out” przy każdym zgaśnięciu. |

Stany: **FLAME** (uzbrojony, płomień się pali), **OUT** (zgaszony albo „NO FLAME”, zanim płomień w ogóle zostanie zauważony) i
**NO DATA**. Zgaśnięcie jest zgłaszane raz przy każdej zmianie FLAME → OUT. Zdanie pod ustawieniami
opisuje zwykłymi słowami aktywną regułę i jest zapisywane z każdym przebiegiem wyszukiwania.

Starsze pliki ustawień z pojedynczym progiem *Auto flame-out* wczytują się jako *Below a fixed temperature*
z tym progiem i włączonym automatycznym oznaczaniem.

### Test flame-out (test wykrywania zgaśnięcia)

**Test flame-out** (pod ustawieniami) uruchamia detektor na żywo — **bez dźwięku i bez nagrywania**. Zapal
świecę: stan zmienia się na zielony **FLAME**. Zgaś ją (zdmuchnij lub przydław): po czasie utrzymania stan
zmienia się na czerwony **OUT**, komputer wydaje sygnał dźwiękowy, a w dzienniku pojawia się linia FLAME-OUT. Zapal ją ponownie, a detektor sam się
uzbroi. Linia pod przyciskiem pokazuje porównywaną wartość względem progu (np.
`424 °C - flame-out below 366 °C`). Ustawienia można zmieniać w trakcie działania testu. Nie można go uruchomić w czasie
testu (sam się zatrzymuje po naciśnięciu START). Można go łączyć z **Test tone**.

## Find extinguish volume (wyszukiwanie progu głośności gaszącej)

Wybierz **Test type → Find extinguish volume** w *Signal program*. Ustaw *Frequencies* (częstotliwości), *Volume / peak*
(najwyższą głośność do wypróbowania) i **Ramp time** (czas rampy 0 → maksimum). Dla każdej częstotliwości:

1. Głośność rośnie od 0 % do maksimum.
2. Gdy detektor zgłosi zgaśnięcie (albo naciśniesz **F** / FLAME OUT), dźwięk jest natychmiast przerywany
   (wyciszenie w 20 ms, bez trzasku), a częstotliwość, głośność zadana w tym momencie i czas zostają zapisane.
3. Małe okno pyta *"Flame out at 39 Hz, 58 % — did it go out?"* (czy płomień zgasł?)
   * **Yes** zapisuje „39 Hz needed 58 %” (39 Hz wymagało 58 %). Jeśli są kolejne częstotliwości, pojawia się prośba, aby **ponownie zapalić
     płomień, a potem kliknąć Continue**; następna częstotliwość znów zaczyna od 0 %. Przy opcji *Continue automatically
     when the flame is back* (kontynuuj automatycznie, gdy płomień wróci) startuje sama, gdy detektor widzi palący się płomień przez
     *Flame settle time* (czas stabilizacji płomienia).
   * **No – false alarm** (nie – fałszywy alarm) kontynuuje rampę od tej samej głośności. Detektor jest od razu ponownie uzbrajany
     (stwierdziłeś, że płomień się pali); może zadziałać ponownie, gdy tylko zobaczy oznakę żywego płomienia — odczyt
     znów powyżej progu albo migotanie — więc stały niski odczyt nie wywołuje od razu kolejnego pytania.
   * Ok. 2 s po automatycznym przerwaniu (albo gdy odpowiesz wcześniej) aplikacja jeszcze raz szuka początku
     spadku temperatury, korzystając ze stygnięcia, które trwało po przerwaniu. Jeśli wykrycie nastąpiło za wcześnie,
     a spadek był za mały, by mu ufać, zgaśnięcie zostaje przesunięte wstecz do miejsca, w którym spadek się zaczął; okno pytania
     pokazuje nową głośność.
   * **Stop test** kończy przebieg i zapisuje wszystko, co do tej pory nagrano.
4. Jeśli rampa dojdzie do maksimum, a płomień nadal się pali, częstotliwość jest zapisywana jako
   *not extinguished (≤ peak %)* (nie zgaszono) i następuje kolejna częstotliwość (bez ponownego zapalania).
5. Przed każdą następną częstotliwością jest cicha **Pause before next frequency** (przerwa przed następną częstotliwością; domyślnie 10 s, 0 = brak),
   aby płomień mógł się ustabilizować — także wtedy, gdy nie zgasł. Po zgaśnięciu przerwa zaczyna się po
   naciśnięciu **Continue**. Okno odlicza czas; **Start now** pomija resztę. Przy *Continue
   automatically* po zgaśnięciu zamiast tej przerwy używany jest czas stabilizacji płomienia.

### Test w pełni automatyczny (zapalarka)

Z podłączoną zapalarką ([firmware/esp32_igniter](firmware/esp32_igniter), karta **Igniter**) zaznacz w opcjach
wyszukiwania **Relight with igniter**. Aplikacja wtedy sama prowadzi cały cykl:

1. Po pomiarze bazowym sprawdza kamerą termowizyjną, czy świeca płonie. Jeśli nie, zapala ją przed pierwszą rampą
   (pierwsza iskra od razu).
2. Po każdym potwierdzonym zgaśnięciu odczekuje *Wait before first try* i włącza zapalarkę na *Spark time*.
3. Po każdej iskrze sprawdza, czy płomień się utrzymał (2 s), i czeka *Flame settle time*, zanim zacznie następną
   rampę od 0 %. Nieudana iskra liczy się jako kolejna próba; po *Tries* nieudanych próbach test się zatrzymuje.
4. Zgaśnięcia są potwierdzane automatycznie (auto-confirm), a zapalarka jest zawsze wyłączona, zanim zacznie się dźwięk.

Działa to na stanowisku: w teście **T57** (29.11.2026, komora P60 + pokrywa P66) aplikacja zapaliła świecę,
przeprowadziła rampy przy 40, 45 i 50 Hz, wykryła trzy zgaśnięcia i dwa razy ponownie zapaliła świecę, każde
zapalenie za pierwszym razem. Cały test trwał 71 s bez udziału człowieka. Był to szybki test zapalarki: zmierzone w nim
moce i głośności nie są miarodajne i nie wliczamy ich do żadnych porównań.
[Dane, nagrania i raport z T57](https://drive.google.com/drive/folders/16ncf_RcFVyG5ffjZ5s34WI5Q95wj71sE).

Czujniki i kamery nagrywają dalej w czasie pytań i ponownego zapalania, więc długość
przebiegu nie jest znana z góry (podgląd pokazuje maksymalny czas dźwięku). Potem rzeczywisty przebieg czasowy jest
zapisywany jako program przebiegu (każdy odcinek dźwięku z czasem i głośnością początkową/końcową;
cisza pomiędzy), więc CSV/Excel/PDF/wideo można wygenerować ponownie jak dla każdego innego przebiegu.

Wskazówka: termopary potrzebują chwili na ostygnięcie, a głośność rośnie aż do wykrycia, więc wolniejsze
rampy (np. 30 s) i krótki czas utrzymania dają dokładniejsze progi.

**Wyniki** w folderze przebiegu:

* `thresholds.csv` — częstotliwość, potrzebna głośność (puste, jeśli nie zgaszono), wynik, czas, potwierdzenie,
  projekt (= Nozzle / config), próba, fałszywe alarmy, sposób wykrycia (auto / ręcznie), ważność, uwaga.
* **Uwagi do wyników:** wynik w `session.json` (`meta.thresholds[i]`) może mieć `"note"` (dowolny tekst) i
  `"valid": false` (np. płomień zgasł z powodu wosku albo miał inną wielkość). Nieważne
  wyniki zostają w każdej tabeli razem z uwagą (szary wiersz, × na wykresie), ale nie są brane pod uwagę przy wyborze najlepszej
  częstotliwości ani w *Compare designs*. Uwagi do przebiegu w `meta.analysis_notes` (lista) są drukowane pod
  wykresem w PDF i w arkuszu Excel. Po edycji wygeneruj raporty ponownie.
* `report.xlsx` — arkusz **Thresholds** (progi; najlepszy wiersz wyróżniony) z wykresem głośności w funkcji częstotliwości.
* `report.pdf` — strona **Volume needed to extinguish** (głośność potrzebna do zgaszenia): wykres z najlepszą (o najniższej głośności) częstotliwością
  na zielono, niezgaszonymi częstotliwościami jako szare ▲ na poziomie maksimum oraz tabela.

**Gdzie zapisywane jest zgaśnięcie.** Detektor potrzebuje dużego spadku temperatury, zanim zadziała, więc
reaguje ok. 1–2 s po zgaśnięciu płomienia. Gdy zadziała, aplikacja przegląda odczyty z ostatnich kilku
sekund i zapisuje zgaśnięcie w miejscu, w którym końcowy spadek się **zaczął** (te same reguły co w
`tools/refine_flameouts.py`, wspólne w `sonicfire/core/flameout_onset.py`), z głośnością odtwarzaną
w tym momencie. Dźwięk nadal zatrzymuje się w chwili wykrycia; czas i głośność wykrycia są zachowane w
`detected_t_s` / `detected_volume_pct`. Spadek, który zaczyna się poniżej 10 % głośności, zachowuje wartości
z wykrycia; zgaśnięcia oznaczone klawiszem F są zapisywane w chwili naciśnięcia. Starsze przebiegi można poprawić poleceniem
`tools/refine_flameouts.py "<run folder>" --apply`.

## Zmiana ustawień przez asystenta AI (MCP)

`tools/sonicfire_mcp.py` to mały serwer MCP (tylko biblioteka standardowa, rejestrowany lokalnie w `.mcp.json`, którego nie ma w repozytorium),
który odczytuje i zmienia ustawienia aplikacji:

* `get_settings` — wszystkie ustawienia, grupa (`prefix: "setup.fo_"`) albo jeden klucz; `details: true` dodaje
  wartość domyślną, dozwolone wartości, zakres i krótką uwagę.
* `set_settings` — np. `{"setup.fo_drop_c": 60, "setup.search_ramp_s": 40}`; sprawdzane pod kątem
  typu, dozwolonych wartości i zakresu, na zasadzie wszystko albo nic.

Zmiany są odrzucane, gdy trwa test lub generowanie raportu. Otwarta aplikacja pokazuje je w ciągu ok. sekundy
i zapisuje w dzienniku zdarzeń; zmienione porty lub kamery wymagają ponownego połączenia.

## Porównanie projektów (Compare designs)

*File → Compare designs…* zbiera pliki `thresholds.csv` ze wszystkich przebiegów w folderze wyników (lub w dowolnym
dodanym folderze) i grupuje je według **Nozzle / config** (nakładka / konfiguracja). Wykres pokazuje potrzebną głośność w funkcji
częstotliwości z **jedną linią na projekt** (średnia z prób; zacieniowany pas = min–max z prób),
★ oznacza najlepszą częstotliwość każdego projektu, a △ częstotliwości, przy których nigdy nie udało się zgasić płomienia. Im niżej, tym lepiej.
Odznacz przebiegi, aby je pominąć; używane są tylko potwierdzone zgaśnięcia, chyba że zaznaczysz *Include unconfirmed* (uwzględnij niepotwierdzone).
Tabela podaje najlepszą częstotliwość i głośność każdego projektu. **Export PNG** zapisuje wykres,
**Export CSV** zapisuje statystyki dla każdego projektu i każdej częstotliwości. Z wiersza poleceń:
`python -m sonicfire.reports.compare "<runs folder>" -o <output folder>`.

## Przykłady przemiatania częstotliwości i głośności

Dla wybranej powtarzanej rampy głośności:

1. Frequencies: `20-30`, Step: **1 Hz**.
2. Frequency mode: **Stepped (dwell per frequency)** (skokowy, postój na każdej częstotliwości).
3. Volume mode: **0 → peak → 0 (each frequency)**.
4. Czas trwania dźwięku: **22 s**; Volume / peak: **100%**.

Aplikacja utrzymuje 20 Hz, zmieniając głośność 0 % → 100 % → 0 % w ciągu 2 sekund, przechodzi na 21 Hz
i powtarza. Kontynuuje aż do 30 Hz. Czas trwania dźwięku jest sumą dla wszystkich 11 ramp;
głośność osiąga maksimum w połowie każdego postoju. Częstotliwość zmienia się, gdy zadana
głośność wynosi zero. Przy wyborze tego trybu dotychczasowy czas trwania zostaje zachowany.

Aby uzyskać rosnącą rampę odcinaną na każdej częstotliwości (piłokształtną), wybierz Volume mode
**0 → peak, then cut (each frequency)** z tymi samymi ustawieniami co wyżej. Przy 20–30 Hz, kroku 1 Hz
i 22 s każda częstotliwość dostaje 2 s: głośność rośnie liniowo od 0 % do 100 %, spada do 0 % w
ostatnich 10 ms, po czym następna częstotliwość znów zaczyna od 0 %.

Dla ciągłego przemiatania częstotliwości z jedną rampą głośności na całe przemiatanie:

1. Frequencies: `20-30`.
2. Frequency mode: **Continuous sweep (linear)** (ciągłe przemiatanie, liniowe).
3. Volume mode: **0 → peak → 0 (whole program)**.
4. Czas trwania dźwięku: **20 s**; Volume / peak: **100%**.

| Czas od początku dźwięku | Częstotliwość | Zadana głośność |
|---|---|---|
| 0 s | 20 Hz | 0 % |
| 5 s | 22,5 Hz | 50 % |
| 10 s | 25 Hz | 100 % |
| 15 s | 27,5 Hz | 50 % |
| 20 s | 30 Hz na końcu, potem wyłączenie | 0 % |

Te 20 sekund nie obejmuje cichych odcinków Baseline i Post-roll. Odwróć zakres częstotliwości, aby uzyskać
rampę głośności w górę i w dół przy malejącej częstotliwości. Przemiatanie logarytmiczne używa geometrycznego
środka częstotliwości (np. 20–80 Hz osiąga 40 Hz w połowie).

Dla jednej stałej częstotliwości i rampy głośności wybierz Stepped z pojedynczą wartością, np. `40`.
Dla powtarzanych ramp głośności wybierz Stepped, listę/zakres i `0 → peak → 0 (each frequency)`;
czas trwania dźwięku jest dzielony po równo między częstotliwości, z jedną rampą na każdym postoju.
Aby uzyskać pierwotne przemiatanie o stałym poziomie, użyj stałej głośności (Constant).

Amplituda wyjściowa jest liniowa: 50 % oznacza połowę amplitudy sygnału cyfrowego, a nie połowę
zmierzonego odczytu w dB ani połowę mocy elektrycznej. Ustawienia głośności wzmacniacza i systemu Windows
nadal wpływają na rzeczywisty sygnał wyjściowy. Odczyty z SL-451/VAX pozostają niezależnymi pomiarami.
Przycisk **Test tone** odtwarza stały ton o pierwszej częstotliwości na wybranym poziomie/maksimum;
nie uruchamia przemiatania.

Częstotliwość i wzmocnienie są wyliczane dla każdej próbki dźwięku według zegara nagrania; krótkie
wyciszenie zbocza (20 ms) zapobiega trzaskom. Faza pozostaje ciągła przy zmianach. Ten sam przebieg
i obwiednia są generowane ponownie dla dźwięku w raporcie. CSV/Excel zawierają kanał `Volume [%]` ze znacznikami czasu,
z zadaną głośnością; `session.json` zapisuje oba wzorce i poziom maksimum. Stare zapisane
sesje/ustawienia domyślnie mają stałą głośność i zachowują pierwotną amplitudę.

## Pliki wynikowe (jeden folder na przebieg)

| Plik | Zawartość |
|---|---|
| `data.csv` | Wszystkie czujniki przepróbkowane do 10 wierszy/s, z kolumnami fazy, kroku i częstotliwości (do otwarcia w Excelu) |
| `data_raw.csv` | Każdy pojedynczy odczyt z dokładnym znacznikiem czasu |
| `summary_by_frequency.csv` | Dla każdego kroku: średnia / zmiana każdej termopary, SPL, moc, energia, znaczniki zgaśnięć |
| `report.xlsx` | Podsumowanie + tabela dla częstotliwości, arkusze Data, Raw i Events, z wykresami |
| `report.pdf` | Arkusz konfiguracji, tabela wyników, przebiegi czasowe, porównanie według częstotliwości, dziennik zdarzeń |
| `report_video.mp4` | Obie kamery obok siebie, pod nimi przewijane wykresy, nakładka z częstotliwością i czasem |
| `cam_a.mp4`, `cam_b.mp4` + `*_frames.csv` | Nagrania z kamer, kompresowane na żywo do H.264 (koderem GPU, jeśli jest dostępny), ze znacznikami czasu każdej klatki. Awaryjnie `.avi` (MJPG), gdy brakuje ffmpeg; starsze przebiegi mają `.avi` |
| `cam_b_thermal.mkv`, `cam_b_raw_frames.csv`, `cam_b_raw.json` | Bezstratne archiwum termiczne TC001 (FFV1, każde słowo 1/64 K; obraz AGC nie jest zapisywany), indeks klatek i metadane formatu. Odczyt przez `sonicfire.devices.thermal_archive.load_celsius` |
| `cam_b_raw.bin`, `cam_b_raw_frames.csv`, `cam_b_raw.json` | Mini2 (oraz przebiegi TC001 sprzed aktualizacji): kompletne nieskompresowane surowe klatki, indeks i metadane |
| `session.json` | Wszystko powyżej jest generowane z tego pliku |

10-minutowy test zajmuje ok. 0,75 GB: wideo jest kompresowane w trakcie nagrywania (karta kamery: H.264 przez ffmpeg, Intel Quick Sync, jeśli jest dostępny, w przeciwnym razie libx264; *Recording quality* (jakość nagrania) ustawiana osobno dla każdej kamery w jej ustawieniach). Jeśli zapis kiedykolwiek nie nadąża, porzucone klatki są zliczane, pokazywane jako ostrzeżenia i zapisywane w `session.json`. `python tools/bench_recording.py <run>` odtwarza zakończony przebieg przez ścieżkę nagrywania, aby sprawdzić to na danym komputerze.

Wszystkie znaczniki czasu to sekundy od początku nagrania (t = 0). Kamery i czujniki korzystają z tego samego zegara komputera.

## Sprzęt

### Termopary (mikrokontroler przez port szeregowy)

* Domyślnie 115200 bodów, zakończenie linii `\n` (do zmiany w ustawieniach ⚙).
* Na początku testu aplikacja wysyła `startmeasurement`. Mikrokontroler powinien błysnąć diodą synchronizacji (umieść ją
  w polu widzenia obu kamer). Na końcu aplikacja wysyła `stopmeasurement`.
* Mikrokontroler wypisuje linie z parami `name: value`, np. `t1: 230.5, t2: 241.0`.
  Nazwy `t1`, `t2`… są rysowane jako °C; inne nazwy są zapisywane jako dodatkowe kanały.
  Linie bez liczb (`sync`, `ready`) pojawiają się w dzienniku zdarzeń.
* Najlepiej wysyłać dane bez przerwy (także przed startem), aby wartości na żywo były widoczne w spoczynku.
  Akceptowany jest też CSV z nagłówkiem (`ms,t1,t2,…`, potem `0,231.25,240.00,…`); kolumna
  czasu (`ms`) jest pomijana, a wartości `nan` są ignorowane.
* **ESP32 + 5× MAX6675** (PlatformIO, `firmware/esp32_max6675/`): SCK GPIO18, SO GPIO19,
  CS GPIO4/16/17/21/22, wszystko zasilane z 3V3. Milczy do `start`/`startmeasurement`; potem błyska
  wbudowaną diodą (GPIO2) przez 100 ms i wysyła CSV z częstotliwością 4 Hz, `ms` = 0 w chwili błysku.
  Kompilacja/wgranie: `pio run -t upload` w tym folderze. Aplikacja otwiera port bez
  przełączania DTR/RTS, więc ESP32 nie resetuje się przy połączeniu. Karta pozostaje bursztynowa
  („waiting for data”, czekanie na dane), dopóki test się nie zacznie albo nie naciśniesz **Send start**.
* Wzorcowy szkic Arduino dla płytek MAX6675 znajduje się w `firmware/thermocouple_logger/`.
* **Send start** na karcie ręcznie wysyła polecenie startu, aby przetestować diodę.

### Miernik poziomu dźwięku Voltcraft SL-451

* To przemianowany **CEM DT-8852** (taki sam jak Trotec SL400). W środku jest układ USB-serial Silicon Labs CP2102,
  więc urządzenie jest widoczne jako *Silicon Labs CP210x … (COMx)*. Zainstaluj sterownik CP210x, jeśli Windows nie zrobi tego sam.
* 9600 bodów 8N1, na stałe. **Po podłączeniu naciśnij raz klawisz SETUP na mierniku.** Dopiero wtedy
  zaczyna wysyłać odczyty (ok. 20 na sekundę); wyłącza to też automatyczne wyłączanie.
* Pakiety mają postać `0xA5 <token> <data>`; token `0x0D` przenosi odczyt ×10 w kodzie BCD. Charakterystyka A/C
  i Fast/Slow są ustawiane na mierniku i zapisywane automatycznie.
  Opis protokołu: <https://sigrok.org/wiki/CEM_DT-8852>.
* Charakterystyka A silnie tłumi niskie częstotliwości. Do testów 20–200 Hz ustaw miernik na **dB(C)**.

### Miernik napięcia / prądu / mocy Joy-IT VAX-1030

Czytnik działa teraz zgodnie z [przewodnikiem po zmierzonym protokole](docs/VAX1030-protocol-guide.md),
wersja 1.0, 31 października 2026 r. **Oryginalny wyświetlacz musi pozostać podłączony i wysyłać zapytania.**

* Wybierz port COM działającego adaptera na karcie VAX i naciśnij **Connect**. Najpierw zamknij wszystkie
  inne programy czytające port szeregowy.
* Stałe **57600 bodów, 8N1**, bez sterowania przepływem; tylko odbiór. DTR/RTS są nieaktywne przed otwarciem portu.
  Dawne ustawienia odpytywania/adresu/skali prądu usunięto; stare zapisane wartości są ignorowane.
* Dla sprawdzonego wewnętrznego podsłuchu UART: **RX adaptera do fizycznego pinu 42 mikrokontrolera / pinu 4 (DI) układu SOIC-8**,
  **GND do masy logiki / pinu 5 układu SOIC**. TX, VCC, RTS i DTR pozostaw niepodłączone. Dopuszczalne napięcie RX adaptera
  dobierz do zmierzonego sygnału; zasilanie 5 V układu nadawczo-odbiorczego o nim nie przesądza.
* Zewnętrzne gniazdo w kształcie USB przenosi **RS-485**, a nie logiczny UART ani USB komputera. Dla tej drogi
  użyj adaptera USB-RS-485 ze sprawdzoną parą różnicową/układem pinów z przewodnika.
* Ramkowanie: **29-bajtowe odpowiedzi z pomiarem**, **5-bajtowe zapytania wyświetlacza**, długość całkowita = bajt 1 + 1.
  Oba typy mają addytywną sumę kontrolną obejmującą nagłówek i długość. Zapytania są zliczane i pomijane.
  Niepełne pakiety są buforowane; przy błędnej długości/sumie kontrolnej synchronizacja jest odzyskiwana bajt po bajcie.
  Niekompletny kandydujący pakiet wygasa po sekundzie bez nowych bajtów; odczyty stają się nieaktualne po 3 s.
* Napięcie = u16 / 100; prąd = u16 **bez znaku** / 100. Kodowanie prądu wstecznego nie jest zweryfikowane.
  Główny kanał **Power** (moc) to **obliczone V × I**. Raporty wyraźnie opisują to jako wartość obliczoną.
  Moc z pakietu /1000 jest eksportowana osobno jako **wywnioskowana** i nie musi być równa mocy obliczonej.
* Pojemność, energia, licznik czasu, status, surowa temperatura, surowe napięcie/prąd i moc z pakietu pozostają
  liczbowymi kanałami **surowymi** (raw), bez wymyślonych jednostek Ah/Wh/czasu. Temperatura w pełnych stopniach jest
  **kandydatem**, sprawdzonym tylko przy 23/24 °C; wartości powyżej 120 pozostają surowe i nie są pokazywane jako °C.
  Temperatura miernika jest oddzielna od termopar płomienia i nie może wyzwolić wykrycia zgaśnięcia.
* W czasie testów `session.json` i `serial_packets.jsonl` przechowują pełne pakiety w hex, względny
  czas odbioru, znacznik czasu odbioru w UTC, pola zdekodowane/surowe i liczniki walidacji. Liczbowe kanały
  surowe pojawiają się też w CSV/Excel. Historia pakietów w spoczynku jest ograniczona do ostatnich 180 sekund.
* Karta pokazuje bajty, sprawdzone pomiary, zapytania i błędne sumy kontrolne. Zapytania bez odpowiedzi
  sugerują, że nasłuchujesz RX modułu zamiast TX. Karta z nieaktualnymi danymi zachowuje ostatni odczyt z jego wiekiem;
  górne kafelki elektryczne są czyszczone, dopóki nie wrócą poprawne pomiary. Żadne polecenia nie są wysyłane.

### Kamery, TOPDON TC001 i HIKMICRO Mini2 V2

* Zwykłe kamery Windows korzystają z ogólnej ścieżki DirectShow/MSMF.
* **TOPDON TC001:** podłącz ją, zamknij TOPDON TC View, ponownie przeskanuj kartę Thermal camera i wybierz
  urządzenie (Windows zwykle nazywa je **USB Camera**). Otwórz jego ustawienia, ustaw **Camera type →
  TOPDON TC001 — temperature data**, **Video driver → Automatic**, potem Connect. Aplikacja odczytuje
  klatkę 256×384, dekoduje dolną (termiczną) połowę do **°C** (`raw / 64 − 273.15`) i zapisuje
  `IR max / min / mean / center temp` dla każdej klatki. **IR max** trafia na wykres Temperature, do kafelka Tmax,
  raportów i automatycznego wykrywania zgaśnięcia (trzymaj inne gorące przedmioty poza kadrem, inaczej mogą blokować wykrycie zgaśnięcia).
  Dane termiczne są archiwizowane bezstratnie jako `cam_b_thermal.mkv` (ok. 410 MB na 10 min zamiast
  3,2 GB). Szczegóły, odczyt i samodzielna kontrola
  (`tools\check_tc001.py`): [uwagi o TC001](docs/TOPDON-TC001.md).
* **Mini2 V2:** podłącz do komputera, zamknij HIKMICRO Analyzer/Viewer, ponownie przeskanuj kartę Thermal camera
  i wybierz urządzenie. Otwórz jego ustawienia i ustaw **Camera type → HIKMICRO Mini2 V2 — raw data**,
  **Video driver → Automatic (recommended)**, potem Connect. Tryb automatyczny rozpoznaje jawne nazwy Mini2;
  jeśli Windows nazywa kamerę ogólnie kamerą USB, wybierz model ręcznie. Symulację trzeba wybrać jawnie.
* Dedykowana ścieżka żąda **256×344 YUY2, 25 fps**, wyłącza konwersję do RGB i próbuje MSMF,
  a potem DirectShow. Sprawdza zwrócony surowy układ danych i wydziela dokładnie **192 wiersze obrazu**.
  Nie stosuje ogólnej opcji kadrowania górnej połowy; usunęłaby ona prawidłowe wiersze obrazu Mini2.
* Obraz na żywo jest normalizowany percentylami w każdej klatce, z paletami Inferno, skali szarości lub Turbo.
  Jasność palety odpowiada **surowym wartościom czujnika (counts)**, a nie skalibrowanym °C. Metadane kamery
  i pozostałe surowe wiersze są zachowywane. Szerokość, wysokość, fps, kadrowanie i fałszywe kolory w
  ustawieniach ogólnych nie zmieniają formatu Mini2; obrót podglądu nadal działa.
* Test zapisuje wideo podglądu H.264 ze znacznikami czasu oraz `cam_b_raw.bin`, `cam_b_raw_frames.csv` i
  `cam_b_raw.json` (albo `cam_a_*`, gdy kamera jest przypisana do pierwszej karty). Surowe min/max/średnia czujnika są
  eksportowane w jednostce `counts`, oddzielnie od termopar. Surowe wartości Mini2 nie mogą wyzwolić wykrycia zgaśnięcia.
* **Przeliczanie na stopnie Celsjusza nie jest zaimplementowane.** Opublikowane prace dotyczące Mini2 używają biblioteki
  MTlib firmy HIKMICRO oraz kalibracji urządzenia i metadanych każdej klatki. Nie stosuje się tu żadnego ogólnego wzoru `/64 - 273.15`,
  dopasowania temperatury do skali szarości ani przeliczenia z innego modelu kamery.
* Źródła, ograniczenia i samodzielną kontrolę połączenia opisano w [uwagach o protokole i nagrywaniu Mini2](docs/HIKMICRO-Mini2-V2.md).
  Weryfikacja na sprzęcie czeka na podłączenie tej kamery.

### Głośnik / AUX

* Wybierz wyjście w *Audio output* (wyjście audio). Przebieg sinusoidalny, prostokątny lub trójkątny; amplituda jest podawana w procentach
  pełnej skali, więc między próbami nie zmieniaj głośności wzmacniacza. Ton ma ciągłą fazę
  i wyciszenia 20 ms, więc między krokami nie ma trzasków.

## Rozwiązywanie problemów

* **Karta jest żółta, „waiting for data”:** port się otwiera, ale nic nie jest rozpoznawane. SL-451: naciśnij SETUP.
  VAX: zła linia lub prędkość. Mikrokontroler: sprawdź prędkość i format linii w monitorze portu szeregowego Arduino.
* **Port zajęty / odmowa dostępu:** inny program (Voltsoft, monitor portu szeregowego Arduino) ma otwarty port.
* **Brak wideo raportu:** zobacz `report_errors.txt` w folderze przebiegu.

## Sprawdzanie podłączonych mierników

Kliknij dwukrotnie `check_devices.bat`, aby zapisać (tylko odczyt) plik `device_report.json` z portami szeregowymi,
identyfikatorami USB i błędami urządzeń Windows. Program nie wysyła poleceń do przyrządów.
Przed opcjonalną 10-sekundową kontrolą w trybie tylko nasłuchu zamknij aplikację:

```powershell
.venv\Scripts\python.exe tools/check_devices.py --device sl451 --port COM3 --seconds 10
.venv\Scripts\python.exe tools/check_devices.py --device vax1030 --port COM4 --seconds 10
```

Zastąp COM3/COM4 portami z raportu. W przypadku SL-451 włącz miernik i naciśnij SETUP.
W przypadku VAX kontrola w trybie nasłuchu wymaga, aby wyświetlacz odpytywał moduł przez podsłuchiwane połączenie.
Listy wyboru portów zaczynają od jawnego wyboru; symulację trzeba wybrać celowo.
Aplikacja nie pozwala, by dwa przyrządy zajęły ten sam port, i przy ponownym połączeniu czyści stary stan
połączenia. Nieaktualne kafelki elektryczne są czyszczone; karta VAX pokazuje ostatni odczyt z jego wiekiem.

Czytnik VAX korzysta z przewodnika przechwytywania dla tego konkretnego egzemplarza w `docs/`. Nieznane pola zachowują surowe
wartości; moc obliczona i wywnioskowana są rozdzielone. Nie stosuje się dawnego automatycznego skalowania prądu.
SL-451 odrzuca błędne wartości BCD i zapisuje zmiany stanu baterii i trybu wstrzymania (hold).

### Przykładowa kontrola połączenia SL-451 (27 października 2026 r.)

Po podłączeniu SL-451 Windows rozpoznał **CP2102, VID 10C4 / PID EA60**
z kodem błędu 28 (brak sterownika). Po zainstalowaniu podpisanego sterownika Silicon Labs CP210x
**11.3.0.176** urządzenie zostało wykryte jako **COM12**.
Po włączeniu miernika i naciśnięciu **SETUP** 10-sekundowa kontrola w trybie nasłuchu odebrała
**4001 bajtów i 20 odczytów wyświetlacza**, z ostatnią wartością **35,8 dB(A)**.
Miernik zgłosił **UNDER range** (poniżej zakresu) przy wybranym zakresie 50–100 dB; dla tego poziomu dźwięku wybierz zakres 30–80 dB
lub zakres automatyczny. Aplikacja pokazuje flagi zakresu obok odczytów na żywo.

SL-451 zwykle używa [sterownika Silicon Labs CP210x VCP](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers).
Strona producenta odrzucała bezpośrednie pobieranie (HTTP 403), więc podpisany pakiet
pobrano z [mirrora Espressif](https://dl.espressif.com/dl/idf-installer/CP210x_Universal_Windows_Driver.zip).
Sterownika nie ma w repozytorium; szczegóły są w [drivers/README.md](drivers/README.md). Instalacja wymagała uprawnień administratora Windows.
Opis czytnika VAX znajduje się wyżej.
Zobacz [dokumentację produktu Joy-IT](https://joy-it.net/en/products/COM-VAX1030)
i [implementację portu szeregowego od społeczności](https://github.com/opless/juntek-vat-python).

## Struktura projektu

```
sonicfire/core      harmonogram, magazyn danych, uruchamianie testów, plik sesji
sonicfire/devices   mikrokontroler z termoparami, SL-451, VAX-1030, kamery, generator tonu
sonicfire/reports   CSV / Excel, PDF, wideo
sonicfire/ui        interfejs Qt
firmware/           firmware ESP32 (termopary, zapalarka) i szkic Arduino
cad/                modele 3D (STL) nakładek i złożeń
docs/               opisy przyrządów, schematy, rysunki
website/            strona projektu z przeglądarką 3D złożeń
tools/              simulate_run.py (test całego przebiegu bez sprzętu), bench_recording.py (test wydajności nagrywania), ui_screenshot.py
tests/              testy parserów protokołów i harmonogramu
```
