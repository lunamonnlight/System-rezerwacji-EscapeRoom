"""E-maile o rezerwacjach: do klienta (przyjęta / potwierdzona / anulowana) i kopia do obsługi."""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string

from .roles import is_staff_member

logger = logging.getLogger(__name__)

SUBJECTS = {
    "created": "Przyjęliśmy Twoją rezerwację",
    "confirmed": "Rezerwacja potwierdzona",
    "cancelled": "Rezerwacja anulowana",
}


def customer_email(booking):
    """Adres klienta. Rezerwacja telefoniczna bez e-maila jest zapisana na konto pracownika – wtedy brak adresu."""
    user = booking.user
    if not user.email or is_staff_member(user):
        return ""
    return user.email


def _send(booking, event):
    context = {
        "booking": booking, "room": booking.slot.room, "event": event,
        "cancel_hours": settings.BOOKING_CANCEL_DEADLINE_HOURS,
    }
    subject = f"{SUBJECTS[event]} – {booking.slot.room.name}"
    body = render_to_string("bookings/email/booking.txt", context)
    to = customer_email(booking)
    try:
        if to:
            send_mail(subject, body, None, [to])
        if event == "created" and settings.BOOKING_NOTIFY_EMAIL:
            staff_body = render_to_string("bookings/email/staff_new_booking.txt", context)
            send_mail(f"Nowa rezerwacja #{booking.pk} – {booking.slot.room.name}", staff_body, None,
                      [settings.BOOKING_NOTIFY_EMAIL])
    except Exception:  # błąd poczty nie może zepsuć rezerwacji
        logger.exception("Nie udało się wysłać e-maila o rezerwacji #%s", booking.pk)


def notify(booking, event):
    """Wysyła e-mail dopiero po zatwierdzeniu transakcji (gdy rezerwacja na pewno jest zapisana)."""
    transaction.on_commit(lambda: _send(booking, event))
