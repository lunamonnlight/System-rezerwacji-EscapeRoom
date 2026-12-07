from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from bookings.models import Booking, Profile, Review, Room, RoomScheduleTime, Tag, TimeSlot
from bookings.services import generate_slots

User = get_user_model()

# Pokoje Profesor Escape (Olsztyn). Opisy napisane własnymi słowami.
# (nazwa, trudność 1–5, min graczy, max graczy, czas [min], cena za grupę 2–5 os., min. wiek, aktor, tagi, opis,
#  godziny startu gier – harmonogram jest nieregularny, każdy pokój ma własny)
ROOMS = [
    ("Plan A – Napad na Bank", 2, 2, 6, 60, "200.00", 10, False, ["akcja", "rodzinny"],
     "Macie godzinę, żeby dostać się do skarbca i wynieść łup, zanim wróci ochrona. "
     "Dynamiczna gra akcji bez elementów grozy – dobra na pierwszy raz i dla rodzin.",
     "10:00 11:15 12:30 13:45 15:00 16:15 17:30 18:45 20:00"),
    ("Pościg za El Patronem", 4, 2, 6, 60, "200.00", 12, False, ["kryminal", "akcja"],
     "Jako agenci specjalni depczecie po piętach kartelowi. Przeszukajcie kryjówkę, "
     "połączcie tropy i zdobądźcie dowody, zanim ślad się urwie.",
     "09:50 11:00 12:10 13:25 14:40 15:55 17:10 18:25 19:40 20:55"),
    ("Opuszczony Szpital", 5, 2, 6, 60, "250.00", 14, False, ["horror", "historyczny"],
     "Mroczny thriller w dawnym szpitalu. Półmrok, efekty świetlne i historia, która nie daje spokoju. "
     "Najtrudniejszy pokój – dla doświadczonych i odpornych graczy.",
     "10:20 11:35 12:50 14:00 15:20 16:35 17:55 19:10 20:25"),
    ("Leśna Chatka Wiedźmy", 3, 2, 6, 60, "270.00", 10, False, ["fantasy", "rodzinny"],
     "Zgubiliście się w lesie i trafiliście do chatki wiedźmy. Odkryjcie jej sekrety i uciekajcie, "
     "zanim wróci. Baśniowy klimat z nutką napięcia.",
     "09:40 10:55 12:15 13:30 14:50 16:20 17:40 19:00 20:15"),
    ("Tajemnice Szkoły Magii", 3, 2, 6, 90, "340.00", 10, True, ["fantasy", "rodzinny", "z-aktorem"],
     "Pierwszy dzień w szkole magii i od razu kłopoty. 90 minut zagadek, zaklęć i spotkanie "
     "z prawdziwym aktorem. Jeden z najbardziej rodzinnych pokoi.",
     "09:20 11:30 13:40 15:45 17:50 20:00"),
]
OLD_NAMES = {"Kolumbijski Pościg": "Pościg za El Patronem"}  # zmiany nazw z wcześniejszych wersji seeda

TAGS = [
    ("akcja", "Akcja"), ("rodzinny", "Rodzinny"), ("kryminal", "Kryminał"), ("horror", "Horror"),
    ("historyczny", "Historyczny"), ("fantasy", "Fantasy"), ("z-aktorem", "Z aktorem"),
]
DAYS_BACK, DAYS_AHEAD = 3, 14


class Command(BaseCommand):
    help = "Dane demo Profesor Escape: konta, 5 pokoi z harmonogramem godzin, terminy, rezerwacje i opinie."

    def add_arguments(self, parser):
        parser.add_argument(
            "--bez-demo", action="store_true",
            help="Tylko pokoje, tagi, harmonogram i terminy – bez kont demo (hasło Haslo123!) i rezerwacji testowych.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        tags = {slug: Tag.objects.get_or_create(slug=slug, defaults={"name": name})[0] for slug, name in TAGS}
        rooms = self.create_rooms(tags)
        today = timezone.localdate()
        created = generate_slots(
            rooms=rooms, date_from=today, date_to=today + timedelta(days=DAYS_AHEAD),
        )
        if options["bez_demo"]:
            self.stdout.write(self.style.SUCCESS(
                f"Gotowe: {len(rooms)} pokoi z harmonogramem, {created} nowych terminów. Kont demo nie tworzono."
            ))
            return
        created += generate_slots(rooms=rooms, date_from=today - timedelta(days=DAYS_BACK), date_to=today,
                                  only_future=False)
        self.create_demo(rooms, created)

    def create_rooms(self, tags):
        for old, new in OLD_NAMES.items():
            if not Room.objects.filter(name=new).exists():
                Room.objects.filter(name=old).update(name=new)
        rooms = []
        for name, diff, mn, mx, dur, price, age, actor, tag_slugs, desc, hours in ROOMS:
            room, _ = Room.objects.update_or_create(
                name=name,
                defaults=dict(
                    difficulty=diff, min_players=mn, max_players=mx, duration_minutes=dur,
                    base_price=Decimal(price), included_players=5, extra_player_fee=Decimal("40.00"),
                    min_age=age, has_actor=actor, description=desc, is_active=True,
                ),
            )
            room.tags.set([tags[s] for s in tag_slugs])
            for hhmm in hours.split():
                h, m = map(int, hhmm.split(":"))
                RoomScheduleTime.objects.get_or_create(room=room, start_time=time(h, m))
            rooms.append(room)
        return rooms

    def create_demo(self, rooms, created):
        staff, _ = User.objects.get_or_create(username="pracownik", defaults={"email": "staff@example.com"})
        staff.set_password("Haslo123!")
        staff.save()
        Profile.objects.filter(user=staff).update(role=Profile.Role.STAFF)

        clients = []
        for name in ("anna", "marek"):
            u, _ = User.objects.get_or_create(username=name, defaults={"email": f"{name}@example.com"})
            u.set_password("Haslo123!")
            u.save()
            clients.append(u)

        anna, marek = clients
        now = timezone.now()
        past_slot = TimeSlot.objects.filter(room=rooms[0], start__lt=now).first()
        future_slot = TimeSlot.objects.filter(room=rooms[4], start__gt=now + timedelta(days=2)).first()
        if past_slot and not past_slot.bookings.exists():
            Booking.objects.create(user=anna, slot=past_slot, players_count=4, status=Booking.Status.COMPLETED,
                                   total_price=rooms[0].price_for(4), customer_name="Anna Nowak")
            Review.objects.get_or_create(user=anna, room=rooms[0], defaults={"rating": 5, "comment": "Świetna zabawa!"})
        if future_slot and not future_slot.bookings.exists():
            Booking.objects.create(user=marek, slot=future_slot, players_count=6,
                                   total_price=rooms[4].price_for(6), customer_name="Marek Kowalski")

        # kilka nadchodzących rezerwacji, żeby panel pracownika nie był pusty
        if Booking.objects.filter(slot__start__gt=now).count() <= 1:
            for i, room in enumerate(rooms[:4]):
                slot = TimeSlot.objects.filter(room=room, start__gt=now, bookings__isnull=True).order_by("start")[i:i + 1].first()
                if slot:
                    players = 3 + i
                    Booking.objects.create(
                        user=clients[i % 2], slot=slot, players_count=players, total_price=room.price_for(players),
                        status=Booking.Status.CONFIRMED if i % 2 else Booking.Status.PENDING,
                        customer_name=["Anna Nowak", "Marek Kowalski"][i % 2], customer_phone="500 600 700",
                        source="widget" if i % 2 else "panel",
                    )

        self.stdout.write(self.style.SUCCESS(
            f"Gotowe: {len(rooms)} pokoi, {created} nowych terminów. "
            "Konta (hasło: Haslo123!): pracownik (rola staff), anna, marek (rola client)."
        ))
