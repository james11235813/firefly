# Modele 3D (Fusion → STL)

Wyeksportowane z projektu Fusion. Jednostki: milimetry. GitHub wyświetla pliki `.stl` w przeglądarce 3D — wystarczy kliknąć plik.

## Złożenia użyte w testach (`zlozenia/`)

Każde złożenie zawiera model głośnika Lanzar MAXP64 (przetwornik i uszczelki, bez płyty montażowej), adapter P05 i badaną nakładkę.

| Plik | Nakładka | Przebiegi |
| --- | --- | --- |
| `zlozenie_P11_P20.stl` | rura 100 mm + dysza 16 mm | T21, T24 |
| `zlozenie_P11_P21.stl` | rura 100 mm + dysza 24 mm | T22, T23, T31, T47 |
| `zlozenie_P11_P22.stl` | rura 100 mm + dysza 40 mm | T27, T33, T48 |
| `zlozenie_P11_P31.stl` | rura 100 mm + kryza 24 mm | T36 |
| `zlozenie_P60_P62.stl` | komora P60 + pokrywa P62 | T11, T12 |
| `zlozenie_P60_P64.stl` … `zlozenie_P60_P70.stl` | komora P60 + pokrywy P64–P67, P69, P70 | T37–T39, T42–T44, T52, T53 |
| `zlozenie_P60_P71_P21.stl`, `zlozenie_P60_P71_P22.stl` | komora P60 + pokrywa P71 z dyszą | T40, T41, T49–T51 |

Pokrywy komory leżą bezpośrednio na P60 (bez pierścieni P61). Położenie dyszy na pokrywie P71 jest poglądowe.

## Części (`czesci/`)

Pojedyncze części w ich własnym układzie współrzędnych. `zlozenia.json` podaje dla każdego złożenia listę części i macierz położenia 4×4 (wierszami, przesunięcie w mm).
