# Współpraca

Zgłoszenia, pull requesty i komentarze mogą być po polsku albo po angielsku. *Issues and pull requests in English are welcome too.*

## Zgłoszenia

Użyj [formularza](https://github.com/KifKick/ha-myorlen-ebok/issues/new/choose): jeden problem na zgłoszenie. Większą zmianę najpierw opisz w zgłoszeniu, zanim napiszesz kod.

## Układ kodu

```
custom_components/myorlen_ebok/
  auth.py          logowanie: hasło eBOK i ORLEN ID (z kodem SMS)
  api.py           zapytania do eBOK
  models.py        dane eBOK jako dataclassy i ich parsowanie
  coordinator.py   pobieranie wszystkich danych
  forecast.py      prognoza zużycia do szacowanego rachunku
  statistics.py    miesięczne zużycie w statystykach długoterminowych
  pdf_archive.py   zapisywanie faktur PDF do folderu
  config_flow.py   dodawanie integracji, ponowne logowanie, opcje
  sensor.py, …     encje
  services.py      akcje: podanie odczytu, odświeżenie
  diagnostics.py   diagnostyka bez danych osobowych
  frontend/        zbudowana karta (nie edytuj ręcznie)
frontend/          źródła karty (TypeScript + Lit)
tests/             testy; fixtures/ to zanonimizowane odpowiedzi eBOK
```

## Testy

Python 3.14:

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
ruff check . && ruff format --check .
pytest
```

Jeśli wszystkie testy padają na pakietach Bluetooth, wyrównaj wersje do wymaganych przez Home Assistanta, tak jak w `.github/workflows/ci.yml`.

Nowe zachowanie i poprawka błędu potrzebują testu. Testy nigdy nie łączą się z eBOK.

## Karta

```bash
cd frontend && npm ci && npm run verify
```

Zbudowany plik `custom_components/myorlen_ebok/frontend/myorlen-ebok-card.js` jest w repozytorium i zawiera numer wersji z `manifest.json`. Zbuduj go po każdej zmianie w `frontend/`, inaczej CI nie przejdzie. Pilnuje tego też hook, włączany raz po sklonowaniu:

```bash
git config core.hooksPath .githooks
```

## Zasady

- **Dane osobowe:** żadnych prawdziwych loginów, tokenów, ciasteczek ani numerów klienta, umowy, licznika, faktury i konta w kodzie, testach, zrzutach i opisach. Pliki HAR z przeglądarki zawierają to wszystko: nie dodawaj ich do repozytorium ani do zgłoszeń.
- **Diagnostyka i logi:** nowe pole z numerem lub treścią od eBOK dopisz do ukrywanych w `diagnostics.py`. Mapowania z numerem jako kluczem też (`KEYED`). Logi nie mogą zawierać danych logowania, kodów ani pełnych adresów URL.
- **Zapis do eBOK:** jedyną operacją, która coś zmienia, jest podanie odczytu. Trafia on na fakturę, więc może go wywołać tylko użytkownik.
- **Identyfikatory:** nie zmieniaj `unique_id` ani kluczy wydanych encji, bo zależy od nich historia użytkowników.
- **Teksty:** po polsku i angielsku. Integracja: `strings.json` oraz `translations/pl.json` i `en.json`. Karta: `frontend/src/i18n.ts`.
- **Kod:** nazwy, komentarze i docstringi po angielsku. Komentarz mówi dlaczego, a nie co.
- **Wersja:** nie zmieniaj `manifest.json` w pull requeście, wersję ustawia się przy wydaniu.

## CI

`.github/workflows/ci.yml` działa dla każdego pull requesta i pusha do `main`: ruff i pytest, karta (testy, budowanie i czy plik w repozytorium jest aktualny), hassfest i walidacja HACS.

Dependabot co tydzień sprawdza wersje GitHub Actions.

## Wydawanie wersji

1. Ustaw wersję w `custom_components/myorlen_ebok/manifest.json`, zbuduj kartę (`npm run build` w `frontend/`) i zrób commit.
2. Wypchnij commit i tag: `git tag v0.1.6 && git push origin main v0.1.6`.

`.github/workflows/release.yml` uruchamia CI, sprawdza, czy tag zgadza się z `manifest.json`, buduje `myorlen_ebok.zip` i tworzy wydanie na GitHubie. Nie twórz wydania ręcznie: nie będzie miało pliku zip, z którego instaluje Marketplace (`zip_release` w `hacs.json`).

Opis wydania powstaje z listy pull requestów. Użytkownicy widzą go w Home Assistancie, więc popraw go potem na GitHubie: po polsku, najpierw to, co użytkownik zauważy lub musi zrobić.

Tag z przyrostkiem (`v0.2.0-beta.1`) tworzy wersję testową.
