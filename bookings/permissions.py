from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import Booking
from .roles import is_staff_member


class IsStaffOrReadOnly(BasePermission):
    """Odczyt dla każdego zalogowanego, zapis tylko dla pracownika (rola 'staff')."""

    message = "Tę operację może wykonać tylko pracownik."

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return bool(request.user and request.user.is_authenticated)
        return is_staff_member(request.user)


class IsStaffMember(BasePermission):
    """Dostęp wyłącznie dla pracowników (np. statystyki)."""

    message = "Dostęp tylko dla pracowników."

    def has_permission(self, request, view):
        return is_staff_member(request.user)


class IsOwnerOrStaff(BasePermission):
    """Sprawdza własność obiektu: właściciel (pole `user`) albo pracownik."""

    message = "Nie jesteś właścicielem tego zasobu."

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or is_staff_member(request.user):
            return True  # odczyt ogranicza już get_queryset()
        return getattr(obj, "user_id", None) == request.user.id


class CanModifyBooking(BasePermission):
    """
    Reguła domenowa (czasowa): klient może zmieniać/anulować rezerwację tylko
    gdy do rozpoczęcia zostało więcej niż BOOKING_CANCEL_DEADLINE_HOURS godzin.
    Pracownik nie podlega temu ograniczeniu. Stan rezerwacji (np. już anulowana)
    sprawdza widok i zwraca wtedy 409.
    """

    @property
    def message(self):
        return (
            "Za późno na zmianę rezerwacji – termin zaczyna się za mniej niż "
            f"{settings.BOOKING_CANCEL_DEADLINE_HOURS} godzin."
        )

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or is_staff_member(request.user):
            return True
        if not isinstance(obj, Booking):
            return False
        deadline = obj.slot.start - timedelta(hours=settings.BOOKING_CANCEL_DEADLINE_HOURS)
        return timezone.now() < deadline
