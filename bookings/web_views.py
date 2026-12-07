"""Strona WWW dla klientów (szablony Django, logowanie sesyjne)."""

from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST
from rest_framework.exceptions import APIException, ValidationError

from .forms import BookingForm, RegisterForm
from .models import Booking, BranchSettings, Room, TimeSlot
from .services import book_slot, cancel_booking, generate_slots

# Wygląd karty pokoju zależny od pierwszego pasującego tagu (kolor + ikona).
THEMES = [
    ("horror", "theme-horror", "☠"),
    ("fantasy", "theme-fantasy", "✦"),
    ("kryminal", "theme-crime", "⌖"),
    ("akcja", "theme-action", "◆"),
]
DEFAULT_THEME = ("theme-action", "◆")
BOOKING_DAYS_AHEAD = 14


def decorate_room(room):
    """Dodaje do pokoju pola potrzebne tylko w szablonach (motyw, kropki trudności)."""
    slugs = {t.slug for t in room.tags.all()}
    room.theme, room.icon = next(((css, icon) for slug, css, icon in THEMES if slug in slugs), DEFAULT_THEME)
    room.difficulty_dots = [i <= room.difficulty for i in range(1, 6)]
    return room


def rooms_queryset():
    return (
        Room.objects.filter(is_active=True)
        .prefetch_related("tags")
        .annotate(
            avg_rating=Avg("reviews__rating", filter=Q(reviews__is_visible=True)),
            reviews_total=Count("reviews", filter=Q(reviews__is_visible=True), distinct=True),
        )
        .order_by("base_price", "name")
    )


def free_slots():
    """Terminy dostępne dla klienta online: wolne, niezablokowane i dalej niż margines godzinowy oddziału."""
    active = Booking.objects.filter(slot=OuterRef("pk"), status__in=Booking.ACTIVE_STATUSES)
    cutoff = BranchSettings.load().online_booking_cutoff()
    return TimeSlot.objects.filter(is_blocked=False, start__gte=cutoff).exclude(Exists(active))


def error_text(exc):
    """Zamienia błąd z services (DRF ValidationError / Conflict) na zwykły tekst komunikatu."""
    detail = exc.detail
    if isinstance(detail, dict):
        detail = next(iter(detail.values()))
    if isinstance(detail, list):
        detail = detail[0]
    return str(detail)


# --------------------------------------------------------------------------- #
# Strony publiczne
# --------------------------------------------------------------------------- #
def home(request):
    rooms = [decorate_room(r) for r in rooms_queryset()]
    return render(request, "bookings/home.html", {"rooms": rooms})


def room_detail(request, pk):
    room = decorate_room(get_object_or_404(rooms_queryset(), pk=pk))
    today = timezone.localdate()
    days = [today + timedelta(days=i) for i in range(BOOKING_DAYS_AHEAD)]
    selected = parse_date(request.GET.get("dzien") or "") or today
    if selected not in days:
        selected = today
    generate_slots(rooms=[room], date_from=selected, date_to=selected)  # terminy z harmonogramu pokoju
    slots = free_slots().filter(room=room, start__date=selected).order_by("start")
    prices = [(n, room.price_for(n)) for n in range(room.min_players, room.max_players + 1)]
    reviews = room.reviews.filter(is_visible=True).select_related("user")[:3]
    return render(request, "bookings/room_detail.html", {
        "room": room, "days": days, "selected": selected, "slots": slots, "prices": prices, "reviews": reviews,
    })


def pricing(request):
    rooms = [decorate_room(r) for r in rooms_queryset()]
    max_players = max((r.max_players for r in rooms), default=6)
    columns = list(range(2, max_players + 1))
    rows = [
        (room, [room.price_for(n) if room.min_players <= n <= room.max_players else None for n in columns])
        for room in rooms
    ]
    return render(request, "bookings/pricing.html", {
        "columns": columns, "rows": rows,
        "cancel_hours": settings.BOOKING_CANCEL_DEADLINE_HOURS,
        "open_hour": settings.BOOKING_OPEN_HOUR, "last_hour": settings.BOOKING_LAST_START_HOUR,
        "adult_age": settings.BOOKING_ADULT_REQUIRED_BELOW_AGE,
    })


# --------------------------------------------------------------------------- #
# Rezerwacje (wymagają logowania)
# --------------------------------------------------------------------------- #
@login_required
def booking_create(request, slot_id):
    slot = get_object_or_404(TimeSlot.objects.select_related("room"), pk=slot_id, room__is_active=True)
    room = decorate_room(slot.room)
    form = BookingForm(request.POST or None, room=room)
    if request.method == "POST" and form.is_valid():
        try:
            booking = book_slot(user=request.user, slot_id=slot.pk, source="www", **form.cleaned_data)
        except (ValidationError, APIException) as exc:  # 400 / 409 z warstwy usług
            form.add_error(None, error_text(exc))
        else:
            messages.success(
                request,
                f"Zarezerwowano „{room.name}” na {timezone.localtime(slot.start):%d.%m %H:%M}. "
                f"Do zapłaty {booking.total_price:.0f} zł. Przyjdź 15 minut wcześniej!",
            )
            return redirect("web:my-bookings")
    return render(request, "bookings/booking_form.html", {"slot": slot, "room": room, "form": form})


@login_required
def my_bookings(request):
    bookings = (
        Booking.objects.filter(user=request.user)
        .select_related("slot__room")
        .order_by("-slot__start")
    )
    deadline = timezone.now() + timedelta(hours=settings.BOOKING_CANCEL_DEADLINE_HOURS)
    for b in bookings:
        b.can_cancel = b.is_active and b.slot.start > deadline
    return render(request, "bookings/my_bookings.html", {
        "bookings": bookings, "cancel_hours": settings.BOOKING_CANCEL_DEADLINE_HOURS,
    })


@login_required
@require_POST
def booking_cancel(request, pk):
    booking = get_object_or_404(Booking, pk=pk, user=request.user)
    try:
        cancel_booking(booking_id=booking.pk, by_staff=False)
    except (ValidationError, APIException) as exc:
        messages.error(request, error_text(exc))
    else:
        messages.success(request, "Rezerwacja została anulowana.")
    return redirect("web:my-bookings")


# --------------------------------------------------------------------------- #
# Konto
# --------------------------------------------------------------------------- #
def register(request):
    if request.user.is_authenticated:
        return redirect("web:home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Konto założone – możesz rezerwować!")
        return redirect(request.GET.get("next") or "web:home")
    return render(request, "bookings/register.html", {"form": form})


def privacy_policy(request):
    return render(request, "bookings/privacy.html", {
        "cancel_hours": settings.BOOKING_CANCEL_DEADLINE_HOURS,
        "contact_email": settings.BOOKING_NOTIFY_EMAIL or "profesorescape@gmail.com",
    })
