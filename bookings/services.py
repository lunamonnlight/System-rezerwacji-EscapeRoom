"""Logika biznesowa wykonywana transakcyjnie (używana przez widoki)."""

from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .exceptions import Conflict
from .notifications import notify
from .models import Booking, BranchSettings, RoomScheduleTime, TimeSlot
from .roles import is_staff_member


def book_slot(*, user, slot_id, players_count, notes="", enforce_margin=True, **extra):
    """
    Rezerwuje termin w jednej transakcji.

    * blokuje wiersz terminu (select_for_update), więc dwie równoległe próby
      rezerwacji tego samego terminu nie przejdą obie,
    * waliduje stan (termin zablokowany / zajęty → 409) i czas (przeszłość → 400),
    * wylicza cenę na podstawie liczby graczy.
    """
    with transaction.atomic():
        try:
            slot = TimeSlot.objects.select_for_update().select_related("room").get(pk=slot_id)
        except TimeSlot.DoesNotExist:
            raise ValidationError({"slot": "Taki termin nie istnieje."})

        if slot.start <= timezone.now():
            raise ValidationError({"slot": "Nie można rezerwować terminów z przeszłości."})
        # margines godzinowy: klient nie zarezerwuje online terminu startującego zbyt szybko
        # (pracownik – rola staff albo rezerwacja z panelu z enforce_margin=False – może)
        if enforce_margin and not is_staff_member(user):
            branch = BranchSettings.load()
            if slot.start < branch.online_booking_cutoff():
                hours = f"{branch.booking_margin_hours.normalize():f}".replace(".", ",")
                raise ValidationError({"slot": (
                    f"Rezerwacja online jest możliwa najpóźniej {hours} h przed grą. "
                    "Zadzwoń do nas – może jeszcze znajdziemy miejsce."
                )})
        if slot.is_blocked or not slot.room.is_active:
            raise Conflict("Ten termin jest niedostępny.")

        room = slot.room
        if not room.min_players <= players_count <= room.max_players:
            raise ValidationError(
                {"players_count": f"Pokój przyjmuje od {room.min_players} do {room.max_players} graczy."}
            )

        if slot.bookings.filter(status__in=Booking.ACTIVE_STATUSES).exists():
            raise Conflict("Ten termin jest już zarezerwowany.")

        try:
            with transaction.atomic():  # savepoint – złapany IntegrityError nie psuje transakcji
                booking = Booking.objects.create(
                    user=user,
                    slot=slot,
                    players_count=players_count,
                    notes=notes,
                    total_price=room.price_for(players_count),
                    **extra,  # np. customer_name, customer_phone, source
                )
            if extra.get("source") != "panel":  # rezerwacja z panelu jest od razu potwierdzana – mail „confirmed”
                notify(booking, "created")
            return booking
        except IntegrityError:
            # Zabezpieczenie na poziomie bazy (UniqueConstraint z warunkiem).
            raise Conflict("Ten termin jest już zarezerwowany.")


def cancel_booking(*, booking_id, by_staff):
    """Anuluje rezerwację: blokada wiersza + walidacja stanu i terminu."""
    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related("slot__room", "user").get(pk=booking_id)

        if not booking.is_active:
            raise Conflict(f"Nie można anulować rezerwacji o statusie „{booking.get_status_display()}”.")

        deadline = booking.slot.start - timedelta(hours=settings.BOOKING_CANCEL_DEADLINE_HOURS)
        if not by_staff and timezone.now() >= deadline:
            raise ValidationError(
                {"detail": f"Anulować można najpóźniej {settings.BOOKING_CANCEL_DEADLINE_HOURS} h przed startem."}
            )

        booking.status = Booking.Status.CANCELLED
        booking.save(update_fields=["status", "updated_at"])
        notify(booking, "cancelled")
        return booking


def confirm_booking(*, booking_id):
    """Pracownik potwierdza rezerwację oczekującą (pending → confirmed)."""
    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related("slot__room", "user").get(pk=booking_id)
        if booking.status != Booking.Status.PENDING:
            raise Conflict("Potwierdzić można tylko rezerwację oczekującą.")
        booking.status = Booking.Status.CONFIRMED
        booking.save(update_fields=["status", "updated_at"])
        notify(booking, "confirmed")
        return booking


def generate_slots(*, rooms, date_from, date_to, only_future=True):
    """
    Tworzy terminy (TimeSlot) z harmonogramu pokoi dla dni date_from..date_to.
    Istniejące terminy zostają (UniqueConstraint room+start → ignore_conflicts).
    Zwraca liczbę nowych terminów.
    """
    tz = timezone.get_current_timezone()
    now = timezone.now()
    schedule = RoomScheduleTime.objects.filter(room__in=rooms).select_related("room")
    to_create = []
    day = date_from
    while day <= date_to:
        for entry in schedule:
            if not entry.applies_to(day):
                continue
            start = timezone.make_aware(datetime.combine(day, entry.start_time), tz)
            if only_future and start <= now:
                continue
            to_create.append(TimeSlot(
                room=entry.room, start=start, end=start + timedelta(minutes=entry.room.duration_minutes),
            ))
        day += timedelta(days=1)
    with transaction.atomic():
        before = TimeSlot.objects.filter(room__in=rooms).count()
        TimeSlot.objects.bulk_create(to_create, ignore_conflicts=True)
        return TimeSlot.objects.filter(room__in=rooms).count() - before


def get_guest_user(*, email, full_name=""):
    """
    Konto klienta dla rezerwacji bez logowania (widżet, telefon): szuka po e-mailu, a gdy go nie ma,
    zakłada konto bez hasła (klient może je później ustawić). Profil z rolą 'client' tworzy sygnał.
    """
    User = get_user_model()
    email = email.strip().lower()
    user = User.objects.filter(email__iexact=email).order_by("pk").first()
    if user:
        return user
    first, _, last = full_name.strip().partition(" ")
    user = User(username=email[:150], email=email, first_name=first[:150], last_name=last[:150])
    user.set_unusable_password()
    user.save()
    return user
