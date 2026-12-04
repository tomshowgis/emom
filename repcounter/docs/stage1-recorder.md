# Etap 1 — rejestrator i przeglądarka nagrań

## Uruchomienie
1. Płytka z firmware `firmware/stream/code.py` (skopiowane na `CIRCUITPY/code.py`). Po starcie rozgłasza się jako `EMOM-REP`; czerwona dioda = czeka na połączenie, niebieska = połączono, zielona mruga przy wysyłaniu ramek.
2. Na Macu, **w Terminalu lub panelu terminala** (nie w piaskownicy Claude Code, bo macOS blokuje tam Bluetooth):
   ```
   cd /Users/tszoldrowski/repo/emom && .venv/bin/python repcounter/tools/recorder_app.py
   ```
3. Chrome: http://127.0.0.1:8050

## Nagrywanie serii
1. „Połącz” → status „połączono”, napięcie baterii.
2. Wybierz ćwiczenie (lista z `EXERCISES` timera + pompki/podciągnięcia) i mocowanie.
3. „Start serii” tuż przed pierwszym powtórzeniem, „Stop” zaraz po ostatnim. Wykres na żywo pokazuje ostatnie 10 s.
4. Wpisz faktyczną liczbę powtórzeń (liczoną na głos), tempo, uwagi → „Zapisz”.
   Pliki: `data/raw/YYYY-MM-DD/HHMMSS_<ćwiczenie>_<mocowanie>.csv` (t_ms, ax, ay, az [m/s²], gx, gy, gz [rad/s]) + `.json` z opisem. Folder `data/` jest poza gitem.

## Przeglądanie
Zakładka „Przeglądanie”: zaznacz jedną lub kilka sesji → osobne wykresy dla każdej osi, moduł przyspieszenia i prędkości kątowej, wspólna oś czasu od 0 s, przybliżanie myszą (zaznacz obszar; dwuklik = reset).

## Protokół strumienia (firmware ↔ host)
- Nordic UART. Ramka: `A5 5A`, typ (1 = IMU, 2 = status), `seq` u16, dalej payload. IMU: `t_ms` u32 pierwszej próbki, `n`, `dt_ms`, potem n × 6 × int16 (acc ×400, gyro ×1000). Status co 2 s: `t_ms`, `vbat_mV`, ładowanie, czy strumień, częstotliwość.
- Komendy hosta: `S` start, `X` stop, `B` status, `M<n>` rozmiar pakietu hosta (MTU−3). CircuitPython zgłasza `max_packet_length` = 20 mimo negocjacji, dlatego host podaje własny MTU; macOS daje 247 → 19 próbek w ramce.
- Zmierzone 2026-10-05: 100,1 Hz, 0 zgubionych ramek w 10 s, RSSI −60…−67 dBm przy biurku. Odstępy próbek 4–16 ms (drgania pętli), średnio 10 ms.

## Co dalej w etapie 1
- Pierwsze nagrania prawdziwych serii (swing 8 kg, płytka na przodzie kettlebella w połowie wysokości, USB do góry, pod spodem taśma izolująca od żeliwa), sprawdzenie zasięgu i gubienia ramek w ruchu.
- Kalibracja offsetu akcelerometru (moduł w spoczynku ~10,1 zamiast 9,81).
- Zaznaczanie początku/końca serii wewnątrz nagrania, jeśli start/stop ręczny okaże się za mało dokładny.

## Zakładka „Trening" (od 2026-12-04): nagrywanie jako trening
Rejestrator prowadzi przez plan serii, żeby zbieranie danych było zwykłym treningiem.
- **Jeden klawisz na wszystko:** Spacja (albo duży przycisk) = START → STOP → ZAPISZ I DALEJ. Strzałki ↑↓ lub przyciski −/+ zmieniają liczbę powtórzeń, Enter też zapisuje.
- Ćwiczenie, mocowanie, orientacja, ciężar, tempo i znacznik „brudna” pochodzą z planu. Wpisujesz tylko liczbę powtórzeń, jeśli była inna niż zaplanowana (pole jest wstępnie wypełnione celem).
- Kolory panelu widoczne z daleka: szary = gotowe, czerwony = nagrywa, żółty = podaj liczbę, zielony = koniec przerwy. Sygnały dźwiękowe: wysoki = start nagrania, niski = stop, podwójny = koniec przerwy, trzy rosnące = koniec treningu. Ekran nie wygasa w trakcie.
- Żółty pasek „ZMIANA” pojawia się, gdy trzeba przełożyć czujnik (inny kettlebell, klatka).
- Czujnik łączy się sam po otwarciu strony i po zerwaniu połączenia. Rozłączenie w trakcie serii lub luki w danych dają ostrzeżenie z prośbą o powtórkę.
- Postęp zapisuje się w metadanych nagrań (`plan_id`, `plan_run`, `plan_step`, `target_reps`, `weight_kg`), więc po restarcie aplikacji trening wznawia się od pierwszej niezrobionej serii. „◀ poprzednia” / „pomiń ▶” przesuwają ręcznie, „Zacznij plan od nowa” otwiera nowy przebieg.
- **Plany to dane:** pliki JSON w `tools/plans/`. Używany jest alfabetycznie ostatni; inny wybiera zmienna `REPCOUNTER_PLAN=<nazwa pliku bez .json>`. Pliki zaczynające się od `_` to plany testowe.
- **Tryb testowy bez płytki:** `REPCOUNTER_FAKE=1` podstawia sztuczny czujnik i zapisuje do `data/fake/` (nigdy do `data/raw/`). `REPCOUNTER_PORT` zmienia port. W `.claude/launch.json` są konfiguracje `recorder-fake` i `recorder-fake-mini`.

### Rytm minutowy jak w EMOM (od 2026-12-04)
Plan z `"mode": "emom"` (opcjonalnie `"slot_s": 60`, `"prep_s": 10`) zamienia każdy krok w jedną minutę:
- Spacja raz: odliczanie przygotowania, potem minuty startują same. Duży zegar odlicza do końca minuty.
- Cała minuta (praca i odpoczynek) nagrywa się w jednym pliku i zapisuje sama z liczbą powtórzeń z planu. Strzałki ↑↓ lub −/+ zmieniają liczbę w trakcie minuty, jeśli zrobiłeś inaczej. W metadanych: `plan_mode: "emom"`, `includes_rest: true`.
- Sygnały: długi przy starcie minuty, podwójny na 10 s przed końcem, trzy krótkie na 3-2-1.
- Spacja w trakcie = pauza. Przerwana minuta nie jest zapisywana i po wznowieniu zaczyna się od początku z odliczaniem.
- Żółty pasek „PO TEJ MINUCIE” zapowiada przełożenie czujnika na inny kettlebell lub na klatkę.
- Krok `{"exercise": "rest"}` to minuta odpoczynku; krok bez `reps` to ćwiczenie na czas. Oba nagrywają się z liczbą 0 i nie wchodzą do oceny licznika.
- Rozłączenie czujnika w trakcie minuty zatrzymuje trening na pauzie z komunikatem.
