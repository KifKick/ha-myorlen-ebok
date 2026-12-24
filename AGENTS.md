# Instrukcje dla agentów AI

Kod pisany z pomocą AI jest mile widziany. Zanim zaczniesz, przeczytaj [`CONTRIBUTING.md`](CONTRIBUTING.md): układ kodu, testy, zasady i wydawanie wersji. Potem otwórz najbliższy istniejący przykład i trzymaj się jego struktury.

## Zakres
- Jedna zmiana na pull request, możliwie mały diff. Nie dodawaj równoległej struktury obok istniejącej.
- Nie zmieniaj wersji w `manifest.json`, chyba że przygotowujesz wydanie.
- Opisy pull requestów i zgłoszeń mogą być po polsku. Kod, komentarze i docstringi są po angielsku.

## eBOK
- Zapytania idą przez `MyOrlenClient._request()`, a logowanie przez klasy w `auth.py`. Nie dodawaj własnych sesji ani ponawiania.
- Błędne dane logowania to `MyOrlenAuthError`, wszystko inne to `MyOrlenConnectionError`. eBOK na nieznany adres odpowiada stroną główną ze statusem 200, więc odpowiedź inna niż JSON oznacza zmianę API, a nie złe hasło.
- Dane dodatkowe pobieraj przez `_optional()` w `coordinator.py`: ich brak nie może wyłączyć encji.
- Nigdy nie podawaj odczytu licznika do prawdziwego eBOK w ramach testów. Odczyt trafia na fakturę.

## Dane prywatne
- Żadnych prawdziwych danych w kodzie, testach, opisach i zrzutach. Testy używają `user@example.com` i numerów z `tests/fixtures`.
- Nowe pole z danymi eBOK sprawdź w `diagnostics.py` i `tests/test_diagnostics.py`.

## Przed pull requestem
- Uruchom `ruff check .`, `ruff format --check .`, `pytest`, a po zmianie karty `npm run verify` w `frontend/`.
- Wypełnij szablon. Napisz wprost, co sprawdzono na prawdziwym koncie, a co tylko w testach.
