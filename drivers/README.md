# Sterowniki mierników

Sterownik nie jest przechowywany w repozytorium; poniżej opisano, skąd go pobrać i jak go sprawdzić.

Oficjalna strona sterownika CP210x dla mostka USB miernika SL-451:
https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers

Bezpośrednie pobranie pliku ZIP zwróciło 27 października 2026 r. błąd HTTP 403. Zamiast tego
pakiet Silicon Labs pobrano z mirrora Espressif:
https://dl.espressif.com/dl/idf-installer/CP210x_Universal_Windows_Driver.zip

Wersja sterownika: 11.3.0.176 (13 kwietnia 2023 r.).
SHA-256 archiwum: 414345BDA1B0149F5DAA567ABDFA71E6D1A4405B7E0302BBC0DC46319FA154AB
Zweryfikowany podpis katalogu: Microsoft Windows Hardware Compatibility Publisher.
Sterownik zainstalowano poleceniem pnputil z uprawnieniami administratora; SL-451 jest wtedy widoczny jako COM12.
Miernik zaczyna wysyłać odczyty dopiero po włączeniu i naciśnięciu SETUP; wcześniej kontrola w trybie tylko nasłuchu nie odbiera żadnych bajtów.

Wyświetlacz VAX korzysta z micro-USB tylko do zasilania 5 V, gdy odbiera odczyty bezprzewodowo.
Joy-IT nie dokumentuje wyjścia danych przez USB do komputera. Nie instalowano żadnego sterownika wyświetlacza VAX.
