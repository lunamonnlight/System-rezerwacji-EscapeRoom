"""
Widżet rezerwacji do osadzenia na stronie firmy (iframe lub skrypt embed.js).

Rezerwacja bez logowania: klient podaje imię, telefon i e-mail. Widoki są dostępne w ramce (iframe)
z innej domeny, więc mają wyłączone X-Frame-Options, a formularz wyłączone CSRF – działa anonimowo,
bez sesji użytkownika, więc CSRF nie ma tu czego chronić. Boty odsiewa ukryte pole-pułapka.
"""

import re
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from rest_framework.exceptions import APIException, ValidationError

from .forms import WidgetBookingForm
from .models import Booking, Room, TimeSlot
from .services import book_slot, generate_slots, get_guest_user
from .web_views import decorate_room, error_text, free_slots, rooms_queryset

WIDGET_DAYS = 14


def widget_options(request):
    """Wygląd z parametrów adresu: ?motyw=jasny|ciemny&kolor=%23f5b301&pokoj=3"""
    color = request.GET.get("kolor", "#f5b301")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#f5b301"
    room = request.GET.get("pokoj", "")
    params = {"motyw": "jasny" if request.GET.get("motyw") == "jasny" else "ciemny", "kolor": color}
    if room.isdigit():
        params["pokoj"] = room
    return params


def widget_url(name, params, *args, **extra):
    return f"{reverse(name, args=args)}?{urlencode({**params, **extra})}"


@xframe_options_exempt
def home(request):
    opts = widget_options(request)
    rooms = [decorate_room(r) for r in rooms_queryset()]
    room = next((r for r in rooms if str(r.pk) == opts.get("pokoj")), None)
    if room is None and len(rooms) == 1:
        room = rooms[0]
    today = timezone.localdate()
    days = [today + timedelta(days=i) for i in range(WIDGET_DAYS)]
    selected = parse_date(request.GET.get("dzien") or "") or today
    if selected not in days:
        selected = today
    slots = []
    if room:
        generate_slots(rooms=[room], date_from=selected, date_to=selected)
        slots = free_slots().filter(room=room, start__date=selected).order_by("start")
    return render(request, "bookings/widget/home.html", {
        "opts": opts, "rooms": rooms, "room": room, "days": days, "selected": selected, "slots": slots,
        "base_params": urlencode({k: v for k, v in opts.items() if k != "pokoj"}),
        "locked_room": "pokoj" in opts,
    })


@xframe_options_exempt
@csrf_exempt
def book(request, slot_id):
    opts = widget_options(request)
    slot = get_object_or_404(TimeSlot.objects.select_related("room"), pk=slot_id, room__is_active=True)
    room = decorate_room(slot.room)
    form = WidgetBookingForm(request.POST or None, room=room)
    if request.method == "POST" and form.is_valid():
        try:
            user = get_guest_user(email=form.cleaned_data["email"], full_name=form.cleaned_data["customer_name"])
            booking = book_slot(user=user, slot_id=slot.pk, source="widget", privacy_consent_at=timezone.now(),
                                **form.booking_data(), **form.contact_data())
        except (ValidationError, APIException) as exc:
            form.add_error(None, error_text(exc))
        else:
            return redirect(widget_url("widget:done", opts, booking.pk, t=booking_token(booking)))
    back_params = {**opts, "pokoj": room.pk, "dzien": f"{timezone.localdate(slot.start):%Y-%m-%d}"}
    return render(request, "bookings/widget/book.html", {
        "opts": opts, "slot": slot, "room": room, "form": form,
        "back_url": f"{reverse('widget:home')}?{urlencode(back_params)}",
        "cancel_hours": settings.BOOKING_CANCEL_DEADLINE_HOURS,
    })


def booking_token(booking):
    """Krótki podpis, żeby strony potwierdzenia nie dało się podejrzeć, zgadując numer rezerwacji."""
    from django.core.signing import Signer

    return Signer(salt="widget-done").sign(str(booking.pk)).split(":")[-1][:12]


@xframe_options_exempt
def done(request, pk):
    opts = widget_options(request)
    booking = get_object_or_404(Booking.objects.select_related("slot__room"), pk=pk)
    if request.GET.get("t") != booking_token(booking):
        return redirect(widget_url("widget:home", opts))
    return render(request, "bookings/widget/done.html", {
        "opts": opts, "booking": booking, "again_url": widget_url("widget:home", opts),
    })


def embed_js(request):
    """Skrypt do wklejenia na stronę: tworzy iframe z widżetem i dopasowuje jego wysokość."""
    origin = request.build_absolute_uri("/").rstrip("/")
    js = render_to_string("bookings/widget/embed.js", {"origin": origin, "path": reverse("widget:home")})
    response = HttpResponse(js, content_type="application/javascript; charset=utf-8")
    response["Cache-Control"] = "public, max-age=300"
    return response
