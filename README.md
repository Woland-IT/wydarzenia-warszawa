# Wydarzenia w Warszawie (według dzielnic)

Prosta strona z nadchodzącymi wydarzeniami w Warszawie, podzielonymi na 18 dzielnic: koncerty, teatr, wystawy, festiwale, targi, sport i imprezy plenerowe, spotkania i warsztaty, a także pokazy specjalne i festiwale filmowe.

**Strona:** https://woland-it.github.io/wydarzenia-warszawa/

## Jak to działa

- `index.html` – jednostronicowa strona (zakładki dzielnic albo lista na telefonie, filtr rodzaju, opcje „Bezpłatne” i „Dla dzieci”), czyta dane z `data/events.json`.
- `data/events.json` i `data/events.csv` – lista wydarzeń (data, godzina, tytuł, kategoria, miejsce, adres, dzielnica, link, źródło).
- `data/venues.json` – słownik miejsc, adresów i kodów pocztowych z przypisaną dzielnicą.
- `data/geocode.json` – pamięć podręczna zapytań do Nominatim (używana tylko gdy dzielnicy nie da się ustalić inaczej, najwyżej 1 zapytanie na sekundę).
- `scripts/update.py` – pobiera dane (tylko biblioteka standardowa Pythona), obejmuje około 8 tygodni, usuwa minione wydarzenia. Gdy któreś źródło nie odpowie, zostają jego poprzednie dane.
- `.github/workflows/update.yml` – GitHub Actions uruchamia skrypt co 3 dni (06:00 UTC, czyli 07:00 czasu polskiego) i zapisuje zmiany, jeśli dane się zmieniły. Można też uruchomić ręcznie: zakładka **Actions → Aktualizacja wydarzeń → Run workflow**.

## Źródła

- [bywa.my](https://bywa.my/) – repertuar teatrów, domów kultury, muzeów, klubów i bibliotek, z dzielnicą i adresem,
- [Songkick](https://www.songkick.com/metro-areas/31787-poland-warsaw) – koncerty w aglomeracji warszawskiej (JSON-LD),
- [KupBilecik](https://www.kupbilecik.pl/pl/concerts?qc=3) – koncerty w Warszawie (JSON-LD),
- [Baza Imprez Masowych m.st. Warszawy](https://xyz.um.warszawa.pl/B/Bezpieczna/Widget/widget.php) – duże imprezy sportowe i rozrywkowe, z adresem.

Zwykłe seanse kinowe są pomijane, żeby lista nie rozrosła się o repertuar kin. Zostają pokazy specjalne i festiwale filmowe. Dzielnica pochodzi ze źródła, z adresu albo ze słownika miejsc; jeśli się nie da jej ustalić, wydarzenie trafia do zakładki „Nieustalona”. Oficjalny kalendarz um.warszawa.pl jest za bramką AWS WAF, więc nie jest używany bezpośrednio.

## Lokalnie

```
python3 scripts/update.py
python3 -m http.server   # i otwórz http://localhost:8000
```
