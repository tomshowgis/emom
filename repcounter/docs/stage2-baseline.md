# Etap 2 — algorytm bazowy (stan 2026-10-12)

Kod: `analysis/baseline.py` (algorytm), `analysis/evaluate.py` (raport), `analysis/debug_plot.py` (wykres diagnostyczny jednej serii), `analysis/dataset.py` (wczytanie i przepróbkowanie do 100 Hz). Raporty w `analysis/reports/`.

Uruchomienie (z `repcounter/`): `../.venv/bin/python -m analysis.evaluate`

## Metoda
Jedna wspólna procedura, profil ćwiczenia to tylko progi.
1. **Sygnał do liczenia:** pierwsza składowa główna (PCA) wektora przyspieszenia po filtracji do pasma powtórzeń, czyli rzut na kierunek największego ruchu. Pomysł użytkownika (wykorzystać wzorzec wielu osi, nie jedną oś); poprzednia wersja brała jedną oś o największej energii i dawała 28/34. Czyste liczenie obrotów fazy w płaszczyźnie PCA nie działa (ruch jest liniowy, nie kołowy: 0/34 bez żyroskopu), ale PCA jako sygnał dla reszty procedury tak.
2. **Tempo serii:** okres T z autokorelacji tego sygnału w granicach tempa z profilu; wśród kandydatów w 5 % od maksimum wygrywa najkrótszy. Normalizacja obciążona (porównano z nieobciążoną i ograniczoną: obciążona daje najmniej błędów; nieobciążona przy długich opóźnieniach łapie strukturę całej serii).
3. **Filtr pasmowy** wokół 1/T (0,5–1,6 × f0): tłumi drugą harmoniczną, czyli podwójne szczyty swingu i dwa podruchy curl + press.
4. **Ekstrema z bramkami:** szczyty i doliny w odstępie ≥ 0,6 T, wysokość ≥ 45 % mediany górnej połowy (odrzuca odstawienie/podniesienie), maks. |gyro| w oknie ±0,35 T w przedziale 0,35–2,2 × mediany (odrzuca obrót kettlebella dnem do góry i podniesienie bez obrotu w halo), bez izolowanych cykli dalej niż 2,5 T od sąsiadów.
5. **Liczba powtórzeń = min(szczyty, doliny):** pełny cykl potrzebuje obu; samotne ekstremum z wejścia w serię lub odstawienia nie liczy się.

Profile (granice tempa jednego powtórzenia, fizjologiczne): curl 0,8–8 s, swing 0,8–4, sumo 0,8–6, row 0,6–6, press 0,8–4,5, squat 1,3–8, curl+press 2,4–8 (podłoga powyżej podruchu), halo 1,5–5.

## Wynik na 34 czystych seriach (328 powtórzeń), kryterium |błąd| ≤ ceil(prawda/20)
| ćwiczenie | serie | w tolerancji | błędne powt. |
|---|---|---|---|
| Biceps Curl | 5 | 5 | 0 |
| Russian Swing | 4 | 4 | 0 |
| Sumo High Pull | 4 | 4 | 0 |
| Goblet Bent Row | 4 | 4 | 0 |
| Halo | 3 | 3 | 2 |
| Goblet Squat | 4 | 4 | 1 |
| Goblet Shoulder Press | 6 | 5 | 10 |
| Curl + Press | 4 | 2 | 9 |
| **razem** | **34** | **31 (91 %)** | **22 (6,7 %)** |

Przebieg iteracji: naiwne szczyty na jednej osi → 14 % błędu; + bramka obrotu i min(szczyty, doliny) → 11 %; + granice tempa w profilach → 9,1 %; + PCA zamiast jednej osi → 6,7 %. Wszystkie czyste serie w tempie normalnym, wolnym i szybkim liczą się w tolerancji; zostają brudne i mieszane.

## Znane błędy (stan po PCA)
- **Zmiana tempa w serii** (curl + press 200049: szybko, potem wolno): jeden globalny okres nie pasuje do obu połówek. Potrzebne tempo lokalne (okno przesuwne). Sprawdzono też fazę chwilową (Hilbert) zamiast ekstremów: 31/34 i 19 błędnych, ale psuje jedną czystą serię wyciskania, więc na razie zostają ekstrema.
- **Brudne wyciskanie** (160834) i **brudny curl + press** (200211): zakłócenia (odstawienie, poprawka chwytu) podobne do powtórzeń; tu pomoże dopiero klasyfikator cykli (etap 2b).
- Wcześniejsze błędy na wejściu w serię (squat) i wolnym wyciskaniu zniknęły po przejściu na PCA.

## Następne kroki
1. Tempo lokalne: okres szacowany w oknie ~4 powtórzeń, przesuwanym po serii.
2. Więcej danych tam, gdzie błędy: wyciskanie i curl + press (wolne, mieszane, brudne), halo z wideo, 12 kg.
3. Etap 2b: cechy per cykl (amplituda, czas, obrót) i klasyfikator cykl/nie-cykl zamiast ręcznych progów, uczony na tych samych nagraniach.

---

# Licznik v2 (stan 2026-12-04)

Kod: `analysis/counter_v2.py`, ocena `python -m analysis.evaluate_v2` (z `repcounter/`), podział danych `analysis/splits.py`, raporty `analysis/reports/v2_*.md`.

## Dyscyplina: część do strojenia (dev) i część odłożona (test)
Algorytm bazowy z października miał 31/34 na seriach, na których był strojony, a na treningu z 2026-12-04, którego nie widział, 15/21. Od tej pory:
- stroić wolno tylko na dev; test uruchamia się raz, po zamrożeniu i commicie wersji;
- każdy nowy przebieg planu treningowego jest w całości testem, dopóki nie zostanie świadomie przeniesiony do dev w `splits.py`;
- seria obejrzana po teście przestaje być testem (tak stało się z dwiema seriami ze zmianą tempa).

## Co zmienia v2 względem bazowego
1. **Tempo lokalne.** Okres powtórzenia jest śledzony w czasie metodą znaną ze śledzenia wysokości dźwięku (McLeod): dla każdej chwili i każdego kandydata L liczona jest znormalizowana korelacja par próbek odległych o L; wygrywa pierwsze wyraźne maksimum, które sięga 85 % najlepszego. Bez odejmowania średniej w oknie, żeby wolny trend nie udawał okresu.
2. **Normalizacja tempa.** Sygnał jest przepróbkowany tak, by każdy lokalny okres miał 40 próbek. Dalej działa sprawdzona logika: wąski filtr pasmowy, szczyty i doliny.
3. **Podobieństwo kształtu.** Dla każdego kandydata bierzemy jeden cykl na sześciu osiach (akcelerometr i żyroskop po filtracji, w znormalizowanym tempie) i liczymy podobieństwo do najbardziej podobnego innego cyklu w serii. Na nagraniach prawdziwe powtórzenia mają 0,8–1,0, a zejście do podporu, wstanie, obrót kettlebella dnem do góry i odstawienie 0,1–0,5. Próg 0,45. To zastąpiło ręczną regułę obrotu z wersji bazowej.
4. **Amplituda względem sąsiadów** (mediana 6 najbliższych cykli o podobnym tempie, próg 0,5), a nie względem całej serii.
5. **Liczenie w ciągach:** min(szczyty, doliny) osobno w każdym ciągu powtórzeń rozdzielonym pauzą.
6. **Jeden zakres tempa 0,7–8 s dla wszystkich ćwiczeń.** Granice dobierane ręcznie per ćwiczenie dały na dev 43/47, zakres ogólny 45/47; ręczne granice były zgadnięte z październikowych serii w normalnym tempie i okazały się za wąskie dla szybkiego curl + press.

Sprawdzone na dev i odrzucone: bramka średniej pozycji czujnika (psuje halo, nie odróżnia szybkiego zejścia do podporu), bramka stosunku obrotu, amplituda liczona także jako amp·T², drugie przejście z tempem przenoszonym z wnętrza serii na brzegi, próg podobieństwa 0,6 i wyżej.

## Wyniki (kryterium |błąd| ≤ ceil(prawda/20))
| | dev, serie | dev, błędne powt. | test, serie | test, błędne powt. |
|---|---|---|---|---|
| bazowy (2026-10-12, bez zmian) | 40/47 | 38 z 439 (8,7 %) | 6/8 | 5 z 64 (7,8 %) |
| v2.1 | 45/47 | 15 z 439 (3,4 %) | 7/8 | 6 z 64 (9,4 %) |
| v2.2 (+ odchylenie pozycji dla czujnika na ciele) | 45/47 | 14 z 439 (3,2 %) | 7/8 | 4 z 64 (6,2 %) |

Pierwsze, jednorazowe uruchomienie testu (10 serii, wersja v2 z granicami per ćwiczenie): bazowy 7/10, v2 7/10; v2 pomylił się mocno na dwóch seriach ze zmianą tempa. Po ich obejrzeniu i poprawkach test ma 8 serii.

**Wniosek uczciwy:** na danych do strojenia v2 jest wyraźnie lepszy, na ośmiu seriach odłożonych wynik jest praktycznie taki sam jak bazowego. Osiem serii to za mało, by rozstrzygnąć; rozstrzygnie następny trening, który w całości będzie testem.

## v2.2: odchylenie pozycji tułowia (czujnik na ciele)
Użytkownik: „przy pompkach wciskam start, dopiero klękam do pompki, robię pompki, wstaję i wciskam stop". W danych klękanie i wstawanie to cykle, w których wygładzony kierunek grawitacji odchyla się od pozycji serii o 40–70°, a w prawdziwych pompkach o 12–22°. Cecha `exc` = największe takie odchylenie w obrębie cyklu; cykl odpada, gdy `exc > 1,6 × mediana sąsiadów + 10°`.
- Włączona tylko dla mocowań na ciele (`MOUNT_PROFILES`: chest, wrist, belt). Na kettlebellu wyłączona: powtórzenia sąsiadujące z odwróceniem kettlebella nachodzą na ten obrót i były odrzucane (na dev cztery serie wyciskania spadły do −2).
- Na dev pompki 1 → 0 błędnych powtórzeń, podciągnięcia bez zmian. Na teście pompki w normalnym tempie 11 → 10 przy 10; brudne pompki nadal 12 przy 10.
- Zastrzeżenie: to trzecie uruchomienie tych samych ośmiu serii testowych, więc wynik testu jest coraz mniej niezależny.

## Znane słabości v2.2
- Brudne pompki (test: 12 przy 10) i wejście/wyjście z podporu, gdy wygląda jak powtórzenie.
- Podciągnięcia: sygnał na klatce słaby (±2 m/s²), błędy ±1 przy 4–5 powtórzeniach, wolna seria 2 przy 4.
- Ostatnie powtórzenie przed obrotem kettlebella bywa gubione, bo śledzenie tempa głupieje na samym brzegu serii (wyciskanie ze zmianą tempa: 8 przy 10).
- Algorytm nadal działa po fakcie, na całej serii. Wersja licząca na żywo to następny krok.
