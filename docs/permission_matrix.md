# Macierz uprawnień i wyniki testów bezpieczeństwa

Role: **anonim** (brak tokenu), **klient** (`Profile.role = client`), **pracownik** (`Profile.role = staff`).
Wszystkie przypadki są pokryte testami w `bookings/tests.py` (`python manage.py test bookings`).

## Macierz uprawnień

| Endpoint | Metoda | Anonim | Klient | Pracownik |
|---|---|---|---|---|
| `/api/token/` | POST | 200 / 401 (złe hasło) | 200 | 200 |
| `/api/me/` | GET, PATCH | 401 | 200 | 200 |
| `/api/rooms/` | GET | 401 | 200 (tylko aktywne) | 200 (wszystkie) |
| `/api/rooms/` | POST | 401 | 403 | 201 |
| `/api/rooms/{id}/` | GET nieaktywny pokój | 401 | 404 | 200 |
| `/api/slots/{id}/book/` | POST | 401 | 201 / 409 (zajęty) | 201 |
| `/api/bookings/` | GET | 401 | 200 (tylko własne) | 200 (wszystkie) |
| `/api/bookings/{id}/` | GET cudzej | 401 | 404 | 200 |
| `/api/bookings/{id}/` | PATCH własnej | 401 | 200 (> 24 h) / 403 (< 24 h) | 200 |
| `/api/bookings/{id}/` | DELETE | 401 | 403 | 204 |
| `/api/bookings/{id}/cancel/` | POST cudzej | 401 | 404 | 200 |
| `/api/bookings/{id}/cancel/` | POST < 24 h przed startem | 401 | 403 | 200 |
| `/api/bookings/{id}/confirm/` | POST | 401 | 403 | 200 |
| `/api/reviews/{id}/` | GET cudzej widocznej | 401 | 200 | 200 |
| `/api/reviews/{id}/` | PATCH cudzej | 401 | 403 | 200 |
| `/api/stats/` | GET | 401 | 403 | 200 |

## Wyniki testów bezpieczeństwa

| Test | Scenariusz | Oczekiwany | Wynik |
|---|---|---|---|
| `test_unauthenticated_request_returns_401` | zapytanie bez tokenu | 401 | ✅ |
| `test_wrong_password_returns_401` | logowanie złym hasłem | 401 | ✅ |
| `test_invalid_jwt_returns_401` | zepsuty token Bearer | 401 | ✅ |
| `test_anonymous_cannot_book_401` | rezerwacja bez logowania | 401 | ✅ |
| `test_client_cannot_create_room_403` | klient dodaje pokój | 403 | ✅ |
| `test_other_client_cannot_edit_review_403` | klient czyta cudzą opinię / edytuje ją | 200 / 403 | ✅ |
| `test_cancel_too_late_403` | anulowanie < 24 h przed grą | 403 | ✅ |
| `test_client_cannot_delete_booking_staff_can` | usuwanie rezerwacji klient / pracownik | 403 / 204 | ✅ |
| `test_other_client_cannot_cancel_booking` | anulowanie cudzej rezerwacji | 404 | ✅ |
| `test_client_sees_only_own_bookings` | lista rezerwacji klienta | 200, tylko własne | ✅ |
| `test_staff_sees_all_bookings` | lista rezerwacji pracownika | 200, wszystkie | ✅ |
| `test_owner_updates_booking_price_recalculated_200` | właściciel edytuje rezerwację | 200 | ✅ |

**Dlaczego 404, a nie 403 dla cudzych zasobów?** `get_queryset()` z `Q(user=user)` w ogóle nie zwraca cudzych rekordów, więc API nie zdradza, że taki obiekt istnieje.