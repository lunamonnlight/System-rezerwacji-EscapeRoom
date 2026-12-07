# Escape Room – API rezerwacji (Django + DRF)



## Uruchomienie

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo          # dane demo, hasło do kont: Haslo123!
python manage.py runserver
python manage.py test bookings      # 24 testy APITestCase
```

- Swagger: http://127.0.0.1:8000/api/docs/ (Redoc: `/api/redoc/`, schemat: `/api/schema/`)
- W Swaggerze: `POST /api/token/` → skopiuj `access` → przycisk **Authorize** → wklej token.
- Konta demo: `pracownik` (rola staff), `anna`, `marek` (rola client).

## Szybki start dla prowadzącego

1. Uruchom serwer: `python manage.py runserver`
2. Wejdź na http://127.0.0.1:8000/panel/
3. Zaloguj się danymi:
   - **login:** `admin`
   - **hasło:** `Haslo123!`

**Najważniejsza część systemu to zakładka „Panel” (`/panel/`).** Na niej skupiłam się najbardziej. Znajdziesz tam tygodniowy kalendarz rezerwacji, szczegóły terminu z rezerwacją telefoniczną, harmonogram godzin pokoi, ustawienia oddziału (margines godzinowy) i generator kodu widżetu.

Pozostałe adresy:
- `/widget/` – widżet rezerwacji dla klientów (płatność na miejscu)
- `/api/docs/` – dokumentacja API (Swagger)
- `/admin/` – panel administracyjny Django


## Endpointy

| Metoda | URL | Opis |
|---|---|---|
| POST | `/api/token/`, `/api/token/refresh/` | JWT (simplejwt) |
| GET/PATCH | `/api/me/` | profil zalogowanego użytkownika |
| POST | `/api/register/` | rejestracja klienta |
| CRUD | `/api/rooms/`, `/api/slots/`, `/api/bookings/`, `/api/reviews/`, `/api/tags/` | ModelViewSet + DefaultRouter |
| POST | `/api/slots/{id}/book/` | **transakcyjna** rezerwacja terminu (409 przy zajętym) |
| POST | `/api/bookings/{id}/cancel/` | **transakcyjne** anulowanie (walidacja stanu i czasu) |
| POST | `/api/bookings/{id}/confirm/` | potwierdzenie rezerwacji (pracownik) |
| GET | `/api/stats/?date_from=&date_to=` | statystyki Count/Sum/Avg (pracownik) |

Przykładowe filtry: `/api/rooms/?price_min=30&price_max=50&difficulty_min=3&players=4&tag=horror&search=szpital&ordering=-base_price&page=2`,
`/api/slots/?room=1&start_from=2026-12-05T00:00:00Z&available=true`, `/api/bookings/?status=pending&date_from=2026-12-01`.

## Gdzie jest spełnione każde kryterium

| Kryterium | Gdzie |
|---|---|
| 4–5+ modeli | `bookings/models.py`: Profile, Tag, Room, TimeSlot, Booking, Review (6) |
| FK / M2M / OneToOne | FK: TimeSlot→Room, Booking→User/TimeSlot, Review→User/Room; M2M: Room↔Tag; O2O: Profile↔User |
| Opcje pól | walidatory Min/Max/Regex/MinLength, `default`, `related_name`, różne `on_delete` (CASCADE, PROTECT) |
| Więzy | `UniqueConstraint` (room+start, user+room, **warunkowy**: 1 aktywna rezerwacja na termin), `CheckConstraint` |
| `__str__` + `Meta` | w każdym modelu (verbose_name, ordering, constraints) |
| ModelSerializer, SerializerMethodField | `serializers.py`: `average_rating`, `upcoming_free_slots`, `can_cancel`, `is_available`, `active_bookings` |
| Zagnieżdżone relacje | `RoomDetailSerializer` (tagi, terminy, opinie), `BookingDetailSerializer` (termin + pokój) |
| `validate_<pole>` i `validate()` | np. `validate_name`, `validate_players_count`, `validate_rating` + `validate()` w Room/TimeSlot/Booking/Review |
| `get_serializer_class()` lista/szczegóły | `RoomViewSet`, `TimeSlotViewSet`, `BookingViewSet` |
| select_related / prefetch_related | `get_queryset()` w każdym ViewSecie (+ `Prefetch` i adnotacje w podzapytaniach) |
| JWT + `/api/me/` | `config/urls.py`, `MeView` |
| 2 role + `Q` w `get_queryset()` | `Profile.Role` (client/staff); klient widzi tylko aktywne pokoje, przyszłe terminy, własne rezerwacje, widoczne + własne opinie |
| Własne BasePermission | `permissions.py`: `IsStaffOrReadOnly`, `IsStaffMember`, `IsOwnerOrStaff` (własność), `CanModifyBooking` (reguła 24 h) |
| Transakcyjne endpointy | `services.py`: `book_slot`, `cancel_booking`, `confirm_booking` – `transaction.atomic()` + `select_for_update()`; `StatsView` – Count/Sum/Avg |
| drf-spectacular `/api/docs/` | `@extend_schema` / `@extend_schema_view` w `views.py` |
| FilterSet gte/lte, search, paginacja | `filters.py`; `SearchFilter`, `OrderingFilter`, `PageNumberPagination` (10/stronę) |
| Testy APITestCase | `bookings/tests.py` – 24 testy: 200, 201, 400, 401, 403, 404, 409, filtrowanie, logika biznesowa |

## Założenia (do zmiany, jeśli prowadzący oczekuje inaczej)

- Rola jest w `Profile.role` (domyślnie *client*; superuser traktowany jak pracownik). Pracownika ustawia się w panelu admina lub `seed_demo`.
- Termin (`TimeSlot`) może mieć tylko jedną aktywną rezerwację – grupa rezerwuje cały pokój; cena = cena za osobę × liczba graczy.
- Klient może anulować/edytować rezerwację najpóźniej 24 h przed startem (`BOOKING_CANCEL_DEADLINE_HOURS` w settings); za późno → 403, ponowne anulowanie → 409.
- Opinię można dodać tylko po rozegranej (przeszłej, nieanulowanej) grze; jedna opinia na pokój na użytkownika. Pracownik może ukryć opinię (`is_visible`).
- Baza SQLite (na niej `select_for_update()` jest ignorowane – blokada działa na PostgreSQL/MySQL; pod SQLite ochronę daje warunkowy `UniqueConstraint`).
