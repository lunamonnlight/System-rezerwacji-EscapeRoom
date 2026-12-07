"""Panel pracownika (HTML): tablica, kalendarz dnia, rezerwacje, opinie, pokoje, ustawienia."""

from datetime import timedelta
import re
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST
from rest_framework.exceptions import APIException, ValidationError

from .forms import BranchSettingsForm, PanelBookingForm, ScheduleTimesForm, WEEKDAY_CHOICES
from .models import Booking, BranchSettings, Review, Room, RoomScheduleTime, TimeSlot
from .roles import is_staff_member
from .services import book_slot, cancel_booking, confirm_booking, generate_slots, get_guest_user
from .web_views import decorate_room, error_text

WEEKDAYS = ["pon", "wt", "śr", "czw", "pt", "sob", "nd"]


def staff_required(view):
    """Wpuszcza tylko pracowników (rola 'staff' lub superuser). Niezalogowany → logowanie, klient → 403."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_staff_member(request.user):
            raise PermissionDenied("Panel jest dostępny tylko dla pracowników.")
        return view(request, *args, **kwargs)

    return wrapper


def panel_render(request, template, context, active):
    """Dokleja do kontekstu listę pokoi (menu boczne) i aktywną pozycję menu."""
    context.update({
        "nav_rooms": Room.objects.order_by("name").only("id", "name", "is_active"),
        "nav_pending": Booking.objects.filter(status=Booking.Status.PENDING, slot__start__gte=timezone.now()).count(),
        "active": active,
    })
    return render(request, f"bookings/panel/{template}", context)


def back(request, fallback="panel:dashboard"):
    return redirect(request.POST.get("next") or fallback)


# --------------------------------------------------------------------------- #
# Tablica
# --------------------------------------------------------------------------- #
def week_chart(today):
    """Dane wykresu z 7 ostatnich dni: gry (terminy z rezerwacją), nowe rezerwacje, opinie."""
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    start = days[0]
    not_cancelled = ~Q(status=Booking.Status.CANCELLED)

    def per_day(qs, field):
        rows = qs.filter(**{f"{field}__date__gte": start}).annotate(d=TruncDate(field)).values("d").annotate(n=Count("id"))
        counts = {r["d"]: r["n"] for r in rows}
        return [counts.get(d, 0) for d in days]

    series = [
        ("Gry", "#f5b301", per_day(Booking.objects.filter(not_cancelled), "slot__start")),
        ("Rezerwacje", "#4f6bed", per_day(Booking.objects.all(), "created_at")),
        ("Opinie", "#1fa971", per_day(Review.objects.all(), "created_at")),
    ]
    # współrzędne SVG (viewBox 0 0 600 200, margines na osie)
    left, right, top, bottom = 40, 580, 20, 160
    top_value = max(1, max(max(values) for _, _, values in series))
    step = (right - left) / (len(days) - 1)

    def y(v):
        return bottom - (bottom - top) * v / top_value

    def num(v):  # liczby jako tekst z kropką – szablon w języku polskim zamieniłby kropkę na przecinek
        return f"{v:.1f}"

    lines = []
    for name, color, values in series:
        points = [(num(left + i * step), num(y(v))) for i, v in enumerate(values)]
        lines.append({
            "name": name, "color": color, "values": values, "points": points,
            "polyline": " ".join(f"{px},{py}" for px, py in points),
        })
    grid = [{"y": num(y(v)), "label": v} for v in sorted({0, top_value // 2, top_value})]
    labels = [{"x": num(left + i * step), "text": WEEKDAYS[d.weekday()], "date": d} for i, d in enumerate(days)]
    return {"lines": lines, "grid": grid, "labels": labels}


@staff_required
def dashboard(request):
    today = timezone.localdate()
    rooms = []
    for room in Room.objects.filter(is_active=True).prefetch_related("tags").order_by("name"):
        decorate_room(room)
        room.today_bookings = (
            Booking.objects.filter(slot__room=room, slot__start__date=today, status__in=Booking.ACTIVE_STATUSES)
            .select_related("slot").order_by("slot__start")
        )
        rooms.append(room)
    stats = {
        "games_today": Booking.objects.filter(slot__start__date=today).exclude(status=Booking.Status.CANCELLED).count(),
        "bookings_today": Booking.objects.filter(created_at__date=today).count(),
        "reviews_today": Review.objects.filter(created_at__date=today).count(),
        "pending": Booking.objects.filter(status=Booking.Status.PENDING, slot__start__gte=timezone.now()).count(),
    }
    return panel_render(request, "dashboard.html", {
        "rooms": rooms, "stats": stats, "chart": week_chart(today), "today": today,
    }, "dashboard")


# --------------------------------------------------------------------------- #
# Kalendarz: pasek tygodnia + wiersz kafelków dla każdego pokoju
# --------------------------------------------------------------------------- #
def slot_state(slot, now):
    """Stan kafelka w kalendarzu: past / blocked / free / pending / confirmed / completed."""
    booking = next(
        (b for b in slot.bookings.all() if b.is_active or b.status == Booking.Status.COMPLETED), None
    )
    slot.booking = booking
    if booking:
        return booking.status
    if slot.is_blocked:
        return "blocked"
    return "past" if slot.start <= now else "free"


@staff_required
def calendar(request):
    today = timezone.localdate()
    day = parse_date(request.GET.get("dzien") or "") or today
    mode = "blokowanie" if request.GET.get("tryb") == "blokowanie" else "edycja"
    room_id = request.GET.get("pokoj", "")
    room_id = int(room_id) if room_id.isdigit() else None

    rooms = list(Room.objects.filter(pk=room_id) if room_id else Room.objects.filter(is_active=True).order_by("name"))
    # terminy powstają z harmonogramu „w locie”, gdy pracownik otworzy dzień (tylko przyszłe, do N dni naprzód)
    if today <= day <= today + timedelta(days=settings.BOOKING_DAYS_AHEAD):
        generate_slots(rooms=rooms, date_from=day, date_to=day)

    now = timezone.now()
    slots = (
        TimeSlot.objects.filter(room__in=rooms, start__date=day)
        .prefetch_related("bookings__user").order_by("start")
    )
    by_room = {room.pk: [] for room in rooms}
    for slot in slots:
        slot.state = slot_state(slot, now)
        by_room[slot.room_id].append(slot)
    for room in rooms:
        decorate_room(room)
        room.day_slots = by_room[room.pk]
        room.has_schedule = room.schedule.exists()

    week_start = day - timedelta(days=1)
    week = [week_start + timedelta(days=i) for i in range(7)]
    return panel_render(request, "calendar.html", {
        "day": day, "today": today, "week": week, "mode": mode, "rooms": rooms,
        "prev_week": day - timedelta(days=7), "next_week": day + timedelta(days=7),
        "room_id": room_id or "", "active_room": room_id,
    }, "room" if room_id else "calendar")


@staff_required
@require_POST
def slot_toggle_block(request, pk):
    with transaction.atomic():
        slot = get_object_or_404(TimeSlot.objects.select_for_update(), pk=pk)
        if not slot.is_blocked and slot.bookings.filter(status__in=Booking.ACTIVE_STATUSES).exists():
            messages.error(request, "Termin ma aktywną rezerwację – najpierw ją anuluj.")
        elif slot.start <= timezone.now():
            messages.error(request, "Nie można zmieniać terminów z przeszłości.")
        else:
            slot.is_blocked = not slot.is_blocked
            slot.save(update_fields=["is_blocked"])
            messages.success(
                request, f"{slot.room.name} {timezone.localtime(slot.start):%d.%m %H:%M}: "
                + ("termin zablokowany." if slot.is_blocked else "termin odblokowany.")
            )
    return back(request, "panel:calendar")


@staff_required
def slot_detail(request, pk):
    """Szczegóły terminu: rezerwacja (z akcjami) albo formularz rezerwacji telefonicznej."""
    slot = get_object_or_404(TimeSlot.objects.select_related("room"), pk=pk)
    slot.state = slot_state(slot, timezone.now())
    room = decorate_room(slot.room)
    form = None
    if slot.state == "free":
        form = PanelBookingForm(request.POST or None, room=room)
        if request.method == "POST" and form.is_valid():
            email = form.cleaned_data.get("email")
            user = get_guest_user(email=email, full_name=form.cleaned_data["customer_name"]) if email else request.user
            try:
                booking = book_slot(user=user, slot_id=slot.pk, source="panel", enforce_margin=False,
                                    **form.booking_data(), **form.contact_data())
                confirm_booking(booking_id=booking.pk)  # rezerwacja przyjęta przez pracownika = od razu potwierdzona
            except (ValidationError, APIException) as exc:
                form.add_error(None, error_text(exc))
            else:
                messages.success(request, f"Dodano rezerwację #{booking.pk}.")
                return redirect(f"{reverse('panel:calendar')}?dzien={timezone.localdate(slot.start):%Y-%m-%d}")
    back_url = f"{reverse('panel:calendar')}?dzien={timezone.localdate(slot.start):%Y-%m-%d}"
    booking = slot.booking
    # rezerwacja telefoniczna bez e-maila jest zapisana na konto pracownika – wtedy nie pokazujemy jego adresu
    contact_email = booking.user.email if booking and not is_staff_member(booking.user) else ""
    return panel_render(request, "slot_detail.html", {
        "slot": slot, "room": room, "booking": booking, "form": form, "back_url": back_url,
        "contact_email": contact_email, "is_past": slot.start <= timezone.now(),
    }, "calendar")


# --------------------------------------------------------------------------- #
# Harmonogram godzin pokoi
# --------------------------------------------------------------------------- #
@staff_required
def schedule(request):
    rooms = list(Room.objects.order_by("name").prefetch_related("schedule"))
    room_id = request.GET.get("pokoj") or request.POST.get("pokoj") or ""
    room = next((r for r in rooms if str(r.pk) == room_id), rooms[0] if rooms else None)
    form = ScheduleTimesForm(request.POST or None)
    if request.method == "POST" and room and form.is_valid():
        created = form.save(room)
        messages.success(request, f"{room.name}: dodano {created} godzin(y) do harmonogramu.")
        return redirect(f"{reverse('panel:schedule')}?pokoj={room.pk}")
    day_names = dict(WEEKDAY_CHOICES)
    for r in rooms:
        decorate_room(r)
        for entry in r.schedule.all():
            entry.day_labels = "codziennie" if entry.weekdays == RoomScheduleTime.ALL_DAYS else ", ".join(
                day_names[d] for d in entry.weekdays
            )
    return panel_render(request, "schedule.html", {
        "rooms": rooms, "room": room, "form": form, "days_ahead": settings.BOOKING_DAYS_AHEAD,
    }, "schedule")


@staff_required
@require_POST
def schedule_delete(request, pk):
    entry = get_object_or_404(RoomScheduleTime.objects.select_related("room"), pk=pk)
    # usuwamy też przyszłe, wolne terminy o tej godzinie (zarezerwowane zostają)
    removed = 0
    for slot in TimeSlot.objects.filter(room=entry.room, start__gt=timezone.now(), bookings__isnull=True):
        if timezone.localtime(slot.start).time() == entry.start_time:
            slot.delete()
            removed += 1
    entry.delete()
    messages.success(request, f"Usunięto godzinę {entry.start_time:%H:%M} i {removed} wolnych terminów.")
    return redirect(f"{reverse('panel:schedule')}?pokoj={entry.room_id}")


@staff_required
@require_POST
def schedule_generate(request):
    today = timezone.localdate()
    rooms = Room.objects.filter(is_active=True)
    if request.POST.get("pokoj", "").isdigit():
        rooms = rooms.filter(pk=request.POST["pokoj"])
    created = generate_slots(rooms=rooms, date_from=today, date_to=today + timedelta(days=settings.BOOKING_DAYS_AHEAD))
    messages.success(request, f"Utworzono {created} nowych terminów na {settings.BOOKING_DAYS_AHEAD} dni.")
    return back(request, "panel:schedule")


# --------------------------------------------------------------------------- #
# Widżet rezerwacji – generator kodu do wklejenia na stronę firmy
# --------------------------------------------------------------------------- #
@staff_required
def widget_code(request):
    rooms = Room.objects.filter(is_active=True).order_by("name")
    room_id = request.GET.get("pokoj", "")
    theme = "jasny" if request.GET.get("motyw") == "jasny" else "ciemny"
    color = request.GET.get("kolor", "#f5b301")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#f5b301"
    params = {"motyw": theme, "kolor": color}
    if room_id.isdigit():
        params["pokoj"] = room_id
    origin = request.build_absolute_uri("/").rstrip("/")
    iframe_src = f"{origin}{reverse('widget:home')}?{urlencode(params)}"
    data_attrs = " ".join(f'data-{k}="{v}"' for k, v in params.items())
    script_code = f'<div id="profesor-escape-widget"></div>\n<script src="{origin}{reverse("widget:embed")}" {data_attrs} async></script>'
    iframe_code = (
        f'<iframe src="{iframe_src}" title="Rezerwacja escape room" '
        f'style="width:100%;min-height:720px;border:0;border-radius:12px" loading="lazy"></iframe>'
    )
    return panel_render(request, "widget_code.html", {
        "rooms": rooms, "room_id": room_id, "theme": theme, "color": color,
        "iframe_src": iframe_src, "script_code": script_code, "iframe_code": iframe_code,
    }, "widget")


# --------------------------------------------------------------------------- #
# Rezerwacje
# --------------------------------------------------------------------------- #
@staff_required
def booking_list(request):
    qs = Booking.objects.select_related("user", "slot__room").order_by("-slot__start")
    status = request.GET.get("status", "")
    if status:
        qs = qs.filter(status=status)
    if request.GET.get("pokoj", "").isdigit():
        qs = qs.filter(slot__room_id=request.GET["pokoj"])
    date_from, date_to = parse_date(request.GET.get("od") or ""), parse_date(request.GET.get("do") or "")
    if date_from:
        qs = qs.filter(slot__start__date__gte=date_from)
    if date_to:
        qs = qs.filter(slot__start__date__lte=date_to)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q) | Q(user__email__icontains=q) | Q(notes__icontains=q)
            | Q(customer_name__icontains=q) | Q(customer_phone__icontains=q)
        )
    page = Paginator(qs, 25).get_page(request.GET.get("strona"))
    params = request.GET.copy()
    params.pop("strona", None)
    return panel_render(request, "bookings.html", {
        "page": page, "statuses": Booking.Status.choices, "rooms": Room.objects.order_by("name"),
        "filters": request.GET, "querystring": params.urlencode(), "now": timezone.now(),
    }, "bookings")


@staff_required
@require_POST
def booking_action(request, pk, action):
    try:
        if action == "potwierdz":
            confirm_booking(booking_id=pk)
            messages.success(request, f"Rezerwacja #{pk} potwierdzona.")
        elif action == "anuluj":
            cancel_booking(booking_id=pk, by_staff=True)
            messages.success(request, f"Rezerwacja #{pk} anulowana.")
        elif action == "zrealizowana":
            with transaction.atomic():
                booking = get_object_or_404(Booking.objects.select_for_update().select_related("slot"), pk=pk)
                if not booking.is_active or booking.slot.start > timezone.now():
                    messages.error(request, "Jako zrealizowaną można oznaczyć tylko aktywną rezerwację po starcie gry.")
                else:
                    booking.status = Booking.Status.COMPLETED
                    booking.save(update_fields=["status", "updated_at"])
                    messages.success(request, f"Rezerwacja #{pk} oznaczona jako zrealizowana.")
        else:
            raise PermissionDenied
    except (ValidationError, APIException) as exc:
        messages.error(request, error_text(exc))
    return back(request, "panel:bookings")


# --------------------------------------------------------------------------- #
# Opinie, pokoje, ustawienia
# --------------------------------------------------------------------------- #
@staff_required
def review_list(request):
    qs = Review.objects.select_related("user", "room").order_by("-created_at")
    page = Paginator(qs, 25).get_page(request.GET.get("strona"))
    return panel_render(request, "reviews.html", {"page": page}, "reviews")


@staff_required
@require_POST
def review_toggle(request, pk):
    review = get_object_or_404(Review, pk=pk)
    review.is_visible = not review.is_visible
    review.save(update_fields=["is_visible"])
    messages.success(request, "Opinia widoczna na stronie." if review.is_visible else "Opinia ukryta.")
    return back(request, "panel:reviews")


@staff_required
def room_list(request):
    rooms = [decorate_room(r) for r in Room.objects.prefetch_related("tags").annotate(
        bookings_total=Count("slots__bookings", filter=~Q(slots__bookings__status=Booking.Status.CANCELLED)),
    ).order_by("name")]
    return panel_render(request, "rooms.html", {"rooms": rooms}, "rooms")


@staff_required
def booking_settings(request):
    branch = BranchSettings.load()
    form = BranchSettingsForm(request.POST or None, instance=branch)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Zapisano ustawienia oddziału.")
        return redirect("panel:settings")
    rules = [
        ("Anulowanie przez klienta", f"najpóźniej {settings.BOOKING_CANCEL_DEADLINE_HOURS} h przed grą",
         "BOOKING_CANCEL_DEADLINE_HOURS"),
        ("Pierwsza gra", f"{settings.BOOKING_OPEN_HOUR}:00", "BOOKING_OPEN_HOUR"),
        ("Ostatnia gra", f"{settings.BOOKING_LAST_START_HOUR}:00", "BOOKING_LAST_START_HOUR"),
    ]
    return panel_render(request, "settings.html", {"rules": rules, "form": form, "branch": branch}, "settings")
