from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Booking, BranchSettings, Profile, Review, Room, RoomScheduleTime, Tag, TimeSlot

User = get_user_model()
PASSWORD = "Haslo123!"


class BaseAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("staff", password=PASSWORD)
        cls.staff.profile.role = Profile.Role.STAFF
        cls.staff.profile.save()
        cls.client_a = User.objects.create_user("anna", password=PASSWORD)
        cls.client_b = User.objects.create_user("marek", password=PASSWORD)

        cls.horror = Tag.objects.create(name="Horror", slug="horror")
        cls.room = Room.objects.create(
            name="Opuszczony szpital", difficulty=5, min_players=2, max_players=6, base_price=Decimal("250.00"),
            min_age=14
        )
        cls.room.tags.add(cls.horror)
        cls.cheap_room = Room.objects.create(
            name="Skarb Piratów", difficulty=2, min_players=2, max_players=8, base_price=Decimal("200.00")
        )
        cls.hidden_room = Room.objects.create(
            name="Pokój w budowie", difficulty=3, base_price=Decimal("270.00"), is_active=False
        )
        now = timezone.now()
        cls.slot = TimeSlot.objects.create(
            room=cls.room, start=now + timedelta(days=3), end=now + timedelta(days=3, hours=1)
        )
        cls.soon_slot = TimeSlot.objects.create(
            room=cls.room, start=now + timedelta(hours=5), end=now + timedelta(hours=6)
        )
        cls.past_slot = TimeSlot.objects.create(
            room=cls.room, start=now - timedelta(days=2), end=now - timedelta(days=2) + timedelta(hours=1)
        )

    def auth(self, user):
        self.client.force_authenticate(user=user)


class AuthTests(BaseAPITestCase):
    def test_obtain_jwt_and_get_me(self):
        """200: logowanie JWT, potem /api/me/ z nagłówkiem Bearer."""
        res = self.client.post(reverse("token_obtain_pair"), {"username": "anna", "password": PASSWORD})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("access", res.data)
        self.assertIn("refresh", res.data)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")
        me = self.client.get(reverse("me"))
        self.assertEqual(me.status_code, status.HTTP_200_OK)
        self.assertEqual(me.data["username"], "anna")
        self.assertEqual(me.data["role"], Profile.Role.CLIENT)

    def test_refresh_token(self):
        res = self.client.post(reverse("token_obtain_pair"), {"username": "anna", "password": PASSWORD})
        refreshed = self.client.post(reverse("token_refresh"), {"refresh": res.data["refresh"]})
        self.assertEqual(refreshed.status_code, status.HTTP_200_OK)
        self.assertIn("access", refreshed.data)

    def test_unauthenticated_request_returns_401(self):
        """401: brak tokenu."""
        self.assertEqual(self.client.get(reverse("me")).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get(reverse("room-list")).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_register_creates_client_profile(self):
        res = self.client.post(
            reverse("register"), {"username": "nowy", "email": "nowy@example.com", "password": "Bardzo$ilne1"}
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(User.objects.get(username="nowy").profile.role, Profile.Role.CLIENT)


class RoomTests(BaseAPITestCase):
    def test_client_cannot_create_room_403(self):
        """403: klient nie może dodawać pokoi."""
        self.auth(self.client_a)
        res = self.client.post(reverse("room-list"), {"name": "Nowy", "base_price": "40.00"})
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_creates_room_201(self):
        """201: pracownik dodaje pokój z tagami."""
        self.auth(self.staff)
        res = self.client.post(
            reverse("room-list"),
            {"name": "Stacja Kosmiczna", "base_price": "55.00", "min_players": 2, "max_players": 6,
             "tag_ids": [self.horror.pk]},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["tags"][0]["slug"], "horror")

    def test_room_validation_400(self):
        """400: walidacja obiektu – min_players > max_players."""
        self.auth(self.staff)
        res = self.client.post(
            reverse("room-list"),
            {"name": "Zły pokój", "base_price": "40.00", "min_players": 6, "max_players": 2},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("min_players", res.data)

    def test_role_based_visibility_of_inactive_rooms(self):
        """Klient nie widzi nieaktywnych pokoi, pracownik widzi wszystkie."""
        self.auth(self.client_a)
        names = [r["name"] for r in self.client.get(reverse("room-list")).data["results"]]
        self.assertNotIn(self.hidden_room.name, names)

        self.auth(self.staff)
        names = [r["name"] for r in self.client.get(reverse("room-list")).data["results"]]
        self.assertIn(self.hidden_room.name, names)

    def test_filter_price_range_tag_and_search(self):
        """Filtry gte/lte, filtr po tagu i wyszukiwanie."""
        self.auth(self.client_a)
        res = self.client.get(reverse("room-list"), {"price_min": "240", "price_max": "260"})
        self.assertEqual([r["name"] for r in res.data["results"]], [self.room.name])

        res = self.client.get(reverse("room-list"), {"price_max": "220"})
        self.assertEqual([r["name"] for r in res.data["results"]], [self.cheap_room.name])

        res = self.client.get(reverse("room-list"), {"tag": "horror"})
        self.assertEqual(res.data["count"], 1)

        res = self.client.get(reverse("room-list"), {"search": "pirat"})
        self.assertEqual([r["name"] for r in res.data["results"]], [self.cheap_room.name])

    def test_list_and_detail_use_different_serializers(self):
        self.auth(self.client_a)
        list_item = self.client.get(reverse("room-list")).data["results"][0]
        detail = self.client.get(reverse("room-detail", args=[self.room.pk])).data
        self.assertNotIn("upcoming_free_slots", list_item)
        self.assertIn("upcoming_free_slots", detail)
        self.assertIn("recent_reviews", detail)


class BookingTests(BaseAPITestCase):
    def test_book_slot_201_and_price_calculated(self):
        """201: rezerwacja przez akcję /book/ – cena za grupę do 5 osób nie zależy od liczby graczy."""
        self.auth(self.client_a)
        res = self.client.post(reverse("slot-book", args=[self.slot.pk]), {"players_count": 4})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(res.data["total_price"]), Decimal("250.00"))
        self.assertEqual(res.data["status"], Booking.Status.PENDING)

    def test_double_booking_returns_409(self):
        """409: drugi klient próbuje zarezerwować zajęty termin."""
        self.auth(self.client_a)
        self.client.post(reverse("slot-book", args=[self.slot.pk]), {"players_count": 3})
        self.auth(self.client_b)
        res = self.client.post(reverse("booking-list"), {"slot": self.slot.pk, "players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)

    def test_too_many_players_400(self):
        """400: liczba graczy poza zakresem pokoju."""
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-list"), {"slot": self.slot.pk, "players_count": 9})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("players_count", res.data)

    def test_past_slot_400(self):
        self.auth(self.staff)  # pracownik widzi przeszłe terminy, ale i tak nie może ich rezerwować
        res = self.client.post(reverse("booking-list"), {"slot": self.past_slot.pk, "players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_client_sees_only_own_bookings(self):
        Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_b)
        self.assertEqual(self.client.get(reverse("booking-list")).data["count"], 0)
        self.auth(self.staff)
        self.assertEqual(self.client.get(reverse("booking-list")).data["count"], 1)

    def test_other_client_cannot_cancel_booking(self):
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_b)
        res = self.client.post(reverse("booking-cancel", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)  # cudza rezerwacja jest niewidoczna

    def test_cancel_then_cancel_again_409_and_slot_released(self):
        """Anulowanie zwalnia termin; ponowne anulowanie → 409."""
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-cancel", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["status"], Booking.Status.CANCELLED)

        res = self.client.post(reverse("booking-cancel", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)

        self.auth(self.client_b)
        res = self.client.post(reverse("slot-book", args=[self.slot.pk]), {"players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

    def test_cancel_too_late_403(self):
        """403: reguła domenowa – anulowanie mniej niż 12 h przed startem."""
        booking = Booking.objects.create(user=self.client_a, slot=self.soon_slot, players_count=2, total_price=90)
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-cancel", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        # pracownik może
        self.auth(self.staff)
        self.assertEqual(self.client.post(reverse("booking-cancel", args=[booking.pk])).status_code, 200)

    def test_confirm_only_by_staff(self):
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_a)
        self.assertEqual(self.client.post(reverse("booking-confirm", args=[booking.pk])).status_code, 403)
        self.auth(self.staff)
        res = self.client.post(reverse("booking-confirm", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["status"], Booking.Status.CONFIRMED)
        self.assertEqual(self.client.post(reverse("booking-confirm", args=[booking.pk])).status_code, 409)

    def test_available_slot_filter(self):
        Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_b)
        res = self.client.get(reverse("slot-list"), {"available": "true"})
        ids = [s["id"] for s in res.data["results"]]
        self.assertNotIn(self.slot.pk, ids)
        self.assertIn(self.soon_slot.pk, ids)


class ReviewAndStatsTests(BaseAPITestCase):
    def test_review_requires_played_game(self):
        self.auth(self.client_a)
        res = self.client.post(reverse("review-list"), {"room": self.room.pk, "rating": 5, "comment": "Super pokój"})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        Booking.objects.create(user=self.client_a, slot=self.past_slot, players_count=2, total_price=90,
                               status=Booking.Status.COMPLETED)
        res = self.client.post(reverse("review-list"), {"room": self.room.pk, "rating": 5, "comment": "Super pokój"})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

    def test_stats_aggregations_staff_only(self):
        Booking.objects.create(user=self.client_a, slot=self.slot, players_count=4, total_price=180)
        Booking.objects.create(user=self.client_b, slot=self.soon_slot, players_count=2, total_price=90,
                               status=Booking.Status.CANCELLED)
        Review.objects.create(user=self.client_a, room=self.room, rating=4)
        Review.objects.create(user=self.client_b, room=self.room, rating=5)

        self.auth(self.client_a)
        self.assertEqual(self.client.get(reverse("stats")).status_code, status.HTTP_403_FORBIDDEN)

        self.auth(self.staff)
        res = self.client.get(reverse("stats"))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["total_bookings"], 1)
        self.assertEqual(res.data["cancelled_bookings"], 1)
        self.assertEqual(Decimal(res.data["total_revenue"]), Decimal("180.00"))
        room_stats = next(r for r in res.data["rooms"] if r["room_id"] == self.room.pk)
        self.assertEqual(room_stats["bookings_count"], 1)
        self.assertEqual(room_stats["average_rating"], 4.5)

    def test_stats_invalid_date_400(self):
        self.auth(self.staff)
        res = self.client.get(reverse("stats"), {"date_from": "2026-12-10", "date_to": "2026-12-01"})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_docs_available(self):
        self.assertEqual(self.client.get(reverse("swagger-ui")).status_code, status.HTTP_200_OK)


class AdditionalCoverageTests(BaseAPITestCase):
    """Testy uzupełniające: błędne logowanie, uprawnienia własności, filtry rezerwacji, paginacja, edycja."""

    def test_wrong_password_returns_401(self):
        """401: /api/token/ z błędnym hasłem nie wydaje tokenu."""
        res = self.client.post(reverse("token_obtain_pair"), {"username": "anna", "password": "zle-haslo"})
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn("access", res.data)

    def test_invalid_jwt_returns_401(self):
        """401: zepsuty token Bearer jest odrzucany."""
        self.client.credentials(HTTP_AUTHORIZATION="Bearer to-nie-jest-token")
        self.assertEqual(self.client.get(reverse("me")).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_anonymous_cannot_book_401(self):
        """401: rezerwacja bez logowania niczego nie tworzy."""
        res = self.client.post(reverse("slot-book", args=[self.slot.pk]), {"players_count": 3})
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(Booking.objects.exists())

    def test_other_client_cannot_edit_review_403(self):
        """403 (IsOwnerOrStaff): klient nie może edytować cudzej opinii."""
        review = Review.objects.create(user=self.client_a, room=self.room, rating=4, comment="Fajnie")
        self.auth(self.client_b)
        url = reverse("review-detail", args=[review.pk])
        self.assertEqual(self.client.get(url).status_code, status.HTTP_200_OK)  # czytać może
        res = self.client.patch(url, {"rating": 1})
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        review.refresh_from_db()
        self.assertEqual(review.rating, 4)

    def test_owner_updates_booking_price_recalculated_200(self):
        """200: właściciel zmienia liczbę graczy > 12 h przed grą, cena się przelicza (6. gracz +40 zł)."""
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=250)
        self.auth(self.client_a)
        res = self.client.patch(reverse("booking-detail", args=[booking.pk]), {"players_count": 6})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        booking.refresh_from_db()
        self.assertEqual(booking.total_price, Decimal("290.00"))

    def test_update_booking_too_many_players_400(self):
        """400: walidacja validate() w serializatorze edycji rezerwacji."""
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        self.auth(self.client_a)
        res = self.client.patch(reverse("booking-detail", args=[booking.pk]), {"players_count": 9})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_client_cannot_delete_booking_staff_can(self):
        """403 dla klienta, 204 dla pracownika (usuwanie rezerwacji)."""
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        url = reverse("booking-detail", args=[booking.pk])
        self.auth(self.client_a)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_403_FORBIDDEN)
        self.auth(self.staff)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_204_NO_CONTENT)

    def test_booking_filters_range_status_and_search(self):
        """Filtry zakresowe gte/lte na rezerwacjach (data, cena), status i wyszukiwanie."""
        b_big = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=4, total_price=180)
        b_small = Booking.objects.create(user=self.client_b, slot=self.soon_slot, players_count=2, total_price=90,
                                         status=Booking.Status.CANCELLED)
        self.auth(self.staff)
        url = reverse("booking-list")

        def ids(params):
            res = self.client.get(url, params)
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            return {b["id"] for b in res.data["results"]}

        self.assertEqual(ids({"price_min": 100}), {b_big.pk})
        self.assertEqual(ids({"price_max": 100}), {b_small.pk})
        self.assertEqual(ids({"date_from": self.slot.start.date().isoformat()}), {b_big.pk})
        self.assertEqual(ids({"date_to": self.soon_slot.start.date().isoformat()}), {b_small.pk})
        self.assertEqual(ids({"status": Booking.Status.CANCELLED}), {b_small.pk})
        self.assertEqual(ids({"search": "marek"}), {b_small.pk})

    def test_staff_sees_all_bookings(self):
        """Rola staff widzi rezerwacje wszystkich klientów (get_queryset z Q)."""
        Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=90)
        Booking.objects.create(user=self.client_b, slot=self.soon_slot, players_count=2, total_price=90)
        self.auth(self.staff)
        self.assertEqual(self.client.get(reverse("booking-list")).data["count"], 2)

    def test_booking_blocked_slot_409(self):
        """409: termin zablokowany przez pracownika nie może być zarezerwowany."""
        self.slot.is_blocked = True
        self.slot.save()
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-list"), {"slot": self.slot.pk, "players_count": 3})
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertFalse(Booking.objects.exists())

    def test_pagination(self):
        """Paginacja: PAGE_SIZE=10, odpowiedź zawiera count/next/results."""
        for i in range(12):
            Room.objects.create(name=f"Pokój {i}", difficulty=1, base_price=Decimal("20.00"))
        self.auth(self.client_a)
        res = self.client.get(reverse("room-list"))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 14)  # 12 nowych + 2 aktywne z setUp (nieaktywny ukryty)
        self.assertEqual(len(res.data["results"]), 10)
        self.assertIsNotNone(res.data["next"])
        res2 = self.client.get(reverse("room-list"), {"page": 2})
        self.assertEqual(len(res2.data["results"]), 4)


class FunctionViewTests(BaseAPITestCase):
    """Widoki funkcyjne @api_view pod /api/fv/."""

    def test_fv_room_list_client_sees_only_active_rooms(self):
        self.auth(self.client_a)
        res = self.client.get(reverse("fv-room-list"))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        names = {r["name"] for r in res.data["results"]}
        self.assertIn(self.room.name, names)
        self.assertNotIn(self.hidden_room.name, names)

    def test_fv_room_crud_by_staff(self):
        self.auth(self.staff)
        res = self.client.post(reverse("fv-room-list"), {
            "name": "Laboratorium", "difficulty": 3, "min_players": 2, "max_players": 6,
            "duration_minutes": 60, "base_price": "40.00",
        })
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        url = reverse("fv-room-detail", args=[res.data["id"]])
        res = self.client.patch(url, {"base_price": "55.00"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["base_price"], "55.00")
        res = self.client.put(url, {
            "name": "Laboratorium 2", "difficulty": 4, "min_players": 2, "max_players": 4,
            "duration_minutes": 75, "base_price": "60.00",
        })
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["name"], "Laboratorium 2")
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_204_NO_CONTENT)

    def test_fv_room_create_forbidden_for_client_and_cross_validation(self):
        self.auth(self.client_a)
        payload = {"name": "Zły pokój", "min_players": 6, "max_players": 2, "base_price": "40.00"}
        self.assertEqual(self.client.post(reverse("fv-room-list"), payload).status_code, status.HTTP_403_FORBIDDEN)
        self.auth(self.staff)
        res = self.client.post(reverse("fv-room-list"), payload)
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("min_players", res.data)

    def test_fv_booking_create_patch_and_owner_isolation(self):
        self.auth(self.client_a)
        res = self.client.post(reverse("fv-booking-list"), {"slot": self.slot.pk, "players_count": 3})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["user"], "anna")
        url = reverse("fv-booking-detail", args=[res.data["id"]])
        res = self.client.patch(url, {"players_count": 4})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(res.data["total_price"]), Decimal("250.00"))
        # inny klient nie widzi cudzej rezerwacji, nie może jej też usunąć
        self.auth(self.client_b)
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.get(reverse("fv-booking-list")).data["count"], 0)
        # klient nie usuwa rezerwacji (403), pracownik tak (204)
        self.auth(self.client_a)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_403_FORBIDDEN)
        self.auth(self.staff)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_204_NO_CONTENT)

    def test_fv_booking_conflict_and_unauthenticated(self):
        self.assertEqual(self.client.get(reverse("fv-booking-list")).status_code, status.HTTP_401_UNAUTHORIZED)
        self.auth(self.client_a)
        self.client.post(reverse("fv-booking-list"), {"slot": self.slot.pk, "players_count": 2})
        self.auth(self.client_b)
        res = self.client.post(reverse("fv-booking-list"), {"slot": self.slot.pk, "players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)

    def test_fv_room_list_query_count_is_constant(self):
        """prefetch_related('tags') – liczba zapytań nie rośnie z liczbą pokoi."""
        self.auth(self.staff)
        with self.assertNumQueries(3):  # count + pokoje + tagi
            self.client.get(reverse("fv-room-list"))


class ProfesorEscapeRulesTests(BaseAPITestCase):
    """Cennik za grupę, zasady wiekowe, godziny otwarcia i anulowanie 12 h (wg Profesor Escape)."""

    def test_price_for_group_with_extra_players(self):
        """Cena bazowa obejmuje 2–5 osób, każda kolejna osoba to +40 zł."""
        self.assertEqual(self.room.price_for(2), Decimal("250.00"))
        self.assertEqual(self.room.price_for(5), Decimal("250.00"))
        self.assertEqual(self.room.price_for(6), Decimal("290.00"))
        self.assertEqual(self.cheap_room.price_for(7), Decimal("280.00"))

    def test_booking_six_players_201(self):
        """201: rezerwacja dla 6 osób dolicza dopłatę za 6. gracza."""
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-list"), {"slot": self.slot.pk, "players_count": 6})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Booking.objects.get(pk=res.data["id"]).total_price, Decimal("290.00"))

    def test_cancel_allowed_more_than_12h_before(self):
        """200: anulowanie 15 h przed grą jest już dozwolone (limit 12 h)."""
        start = timezone.now() + timedelta(hours=15)
        slot = TimeSlot.objects.create(room=self.room, start=start, end=start + timedelta(hours=1))
        booking = Booking.objects.create(user=self.client_a, slot=slot, players_count=2, total_price=250)
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-cancel", args=[booking.pk]))
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_slot_outside_opening_hours_400(self):
        """400: pracownik nie utworzy terminu poza godzinami 9:00–21:00."""
        self.auth(self.staff)
        day = timezone.localdate() + timedelta(days=5)
        tz = timezone.get_current_timezone()

        def at(hour, minute=0):
            return timezone.make_aware(datetime.combine(day, time(hour, minute)), tz)

        res = self.client.post(reverse("slot-list"), {"room": self.room.pk, "start": at(8), "end": at(9)})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("start", res.data)
        res = self.client.post(reverse("slot-list"), {"room": self.room.pk, "start": at(21, 30), "end": at(22, 30)})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        res = self.client.post(reverse("slot-list"), {"room": self.room.pk, "start": at(21), "end": at(22)})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)


class WebPagesTests(BaseAPITestCase):
    """Strona WWW (szablony Django) i panel pracownika."""

    def test_public_pages_200(self):
        for name, args in [("web:home", []), ("web:pricing", []), ("web:room-detail", [self.room.pk])]:
            res = self.client.get(reverse(name, args=args))
            self.assertEqual(res.status_code, 200, name)
        self.assertContains(self.client.get(reverse("web:home")), self.room.name)

    def test_booking_form_requires_login_then_books(self):
        url = reverse("web:booking-create", args=[self.slot.pk])
        self.assertEqual(self.client.get(url).status_code, 302)  # przekierowanie do logowania
        self.client.force_login(self.client_a)
        res = self.client.post(url, {"players_count": 6, "notes": "urodziny"})
        self.assertRedirects(res, reverse("web:my-bookings"))
        booking = Booking.objects.get(slot=self.slot)
        self.assertEqual(booking.total_price, Decimal("290.00"))
        # drugi raz ten sam termin – błąd wyświetlony w formularzu, bez nowej rezerwacji
        self.client.force_login(self.client_b)
        res = self.client.post(url, {"players_count": 2})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "już zarezerwowany")
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)

    def test_my_bookings_cancel(self):
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=250)
        self.client.force_login(self.client_a)
        self.assertContains(self.client.get(reverse("web:my-bookings")), self.room.name)
        self.client.post(reverse("web:booking-cancel", args=[booking.pk]))
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)

    def test_panel_only_for_staff(self):
        url = reverse("panel:dashboard")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.client_a)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        for name in ["dashboard", "calendar", "bookings", "reviews", "rooms", "settings"]:
            self.assertEqual(self.client.get(reverse(f"panel:{name}")).status_code, 200, name)

    def test_panel_confirm_and_block(self):
        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=250)
        self.client.force_login(self.staff)
        self.client.post(reverse("panel:booking-action", args=[booking.pk, "potwierdz"]))
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        # termin z aktywną rezerwacją nie da się zablokować, wolny tak
        self.client.post(reverse("panel:slot-toggle-block", args=[self.slot.pk]))
        self.slot.refresh_from_db()
        self.assertFalse(self.slot.is_blocked)
        self.client.post(reverse("panel:slot-toggle-block", args=[self.soon_slot.pk]))
        self.soon_slot.refresh_from_db()
        self.assertTrue(self.soon_slot.is_blocked)


class ScheduleAndWidgetTests(BaseAPITestCase):
    """Harmonogram godzin pokoju, kalendarz w panelu i widżet rezerwacji bez logowania."""

    def setUp(self):
        self.day = timezone.localdate() + timedelta(days=4)
        for t in (time(13, 40), time(15, 45)):
            RoomScheduleTime.objects.create(room=self.cheap_room, start_time=t)

    def test_generate_slots_from_schedule(self):
        from .services import generate_slots

        created = generate_slots(rooms=[self.cheap_room], date_from=self.day, date_to=self.day)
        self.assertEqual(created, 2)
        starts = [timezone.localtime(s.start).strftime("%H:%M") for s in self.cheap_room.slots.order_by("start")]
        self.assertEqual(starts, ["13:40", "15:45"])
        # drugie wywołanie nie dubluje terminów
        self.assertEqual(generate_slots(rooms=[self.cheap_room], date_from=self.day, date_to=self.day), 0)

    def test_panel_calendar_creates_day_slots_and_schedule_form(self):
        self.client.force_login(self.staff)
        res = self.client.get(reverse("panel:calendar"), {"dzien": self.day.isoformat()})
        self.assertContains(res, "13:40")
        self.assertContains(res, "15:45")
        # dodanie godzin przez formularz harmonogramu
        self.client.post(reverse("panel:schedule"), {"pokoj": self.cheap_room.pk, "times": "17:50, 20:00",
                                                     "weekdays": list("0123456")})
        self.assertEqual(self.cheap_room.schedule.count(), 4)
        res = self.client.post(reverse("panel:schedule"), {"pokoj": self.cheap_room.pk, "times": "23:30",
                                                           "weekdays": ["0"]})
        self.assertEqual(res.status_code, 200)  # godzina poza godzinami otwarcia – błąd formularza
        self.assertEqual(self.cheap_room.schedule.count(), 4)

    def test_widget_booking_without_login(self):
        res = self.client.get(reverse("widget:home"), {"pokoj": self.cheap_room.pk, "dzien": self.day.isoformat()})
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("X-Frame-Options", res.headers)  # widżet można osadzić w ramce
        slot = self.cheap_room.slots.order_by("start").first()
        url = reverse("widget:book", args=[slot.pk])
        data = {"customer_name": "Ola Nowak", "customer_phone": "+48 501 502 503", "email": "Ola@Example.com",
                "players_count": 6, "accept_rules": "on", "accept_privacy": "on"}
        res = self.client.post(url, data)
        self.assertEqual(res.status_code, 302)
        booking = Booking.objects.get(slot=slot)
        self.assertEqual(booking.status, Booking.Status.PENDING)
        self.assertEqual(booking.source, "widget")
        self.assertEqual(booking.user.email, "ola@example.com")
        self.assertEqual(booking.total_price, Decimal("240.00"))
        self.assertContains(self.client.get(res["Location"]), "Ola Nowak")
        # ten sam termin drugi raz – komunikat o zajętym terminie
        res = self.client.post(url, {**data, "email": "ktos@example.com"})
        self.assertContains(res, "już zarezerwowany")

    def test_widget_rejects_bots_and_missing_rules(self):
        slot = TimeSlot.objects.create(room=self.cheap_room, start=self.slot.start, end=self.slot.end)
        url = reverse("widget:book", args=[slot.pk])
        base = {"customer_name": "Bot", "customer_phone": "500600700", "email": "bot@example.com", "players_count": 2}
        self.client.post(url, base)  # brak akceptacji regulaminu
        self.client.post(url, {**base, "accept_rules": "on", "accept_privacy": "on", "website": "http://spam"})  # pułapka na boty
        self.assertFalse(Booking.objects.filter(slot=slot).exists())
        self.assertEqual(self.client.get(reverse("widget:embed")).status_code, 200)

    def test_panel_phone_booking_is_confirmed(self):
        slot = TimeSlot.objects.create(room=self.cheap_room, start=self.slot.start, end=self.slot.end)
        self.client.force_login(self.staff)
        res = self.client.post(reverse("panel:slot-detail", args=[slot.pk]),
                               {"customer_name": "Jan Telefon", "customer_phone": "600100200", "players_count": 3})
        self.assertEqual(res.status_code, 302)
        booking = Booking.objects.get(slot=slot)
        self.assertEqual((booking.status, booking.source), (Booking.Status.CONFIRMED, "panel"))
        self.assertEqual(self.client.get(reverse("panel:widget")).status_code, 200)


class BookingMarginTests(BaseAPITestCase):
    """Margines godzinowy oddziału: klient nie rezerwuje online terminów startujących zbyt szybko."""

    def setUp(self):
        start = timezone.now() + timedelta(hours=1)  # za godzinę – wewnątrz domyślnego marginesu 1,5 h
        self.near_slot = TimeSlot.objects.create(room=self.cheap_room, start=start, end=start + timedelta(hours=1))

    def test_client_api_booking_inside_margin_400(self):
        self.auth(self.client_a)
        res = self.client.post(reverse("booking-list"), {"slot": self.near_slot.pk, "players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("1,5 h", str(res.data["slot"]))
        # po zmniejszeniu marginesu do 0,5 h ten sam termin jest już dostępny
        BranchSettings.objects.filter(pk=BranchSettings.load().pk).update(booking_margin_hours=Decimal("0.5"))
        res = self.client.post(reverse("booking-list"), {"slot": self.near_slot.pk, "players_count": 2})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

    def test_widget_hides_and_rejects_slot_inside_margin(self):
        day = timezone.localdate(self.near_slot.start)
        res = self.client.get(reverse("widget:home"), {"pokoj": self.cheap_room.pk, "dzien": day.isoformat()})
        self.assertNotContains(res, reverse("widget:book", args=[self.near_slot.pk]))
        res = self.client.post(reverse("widget:book", args=[self.near_slot.pk]), {
            "customer_name": "Ola", "customer_phone": "500600700", "email": "ola@example.com",
            "players_count": 2, "accept_rules": "on", "accept_privacy": "on",
        })
        self.assertContains(res, "najpóźniej")
        self.assertFalse(Booking.objects.filter(slot=self.near_slot).exists())

    def test_staff_can_book_inside_margin_in_panel_and_edit_setting(self):
        self.client.force_login(self.staff)
        res = self.client.post(reverse("panel:slot-detail", args=[self.near_slot.pk]),
                               {"customer_name": "Jan Telefon", "customer_phone": "600100200", "players_count": 2})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(Booking.objects.filter(slot=self.near_slot).exists())
        # zmiana marginesu w panelu (polski format z przecinkiem)
        self.client.post(reverse("panel:settings"), {"name": "Olsztyn", "booking_margin_hours": "2,5"})
        self.assertEqual(BranchSettings.load().booking_margin_hours, Decimal("2.5"))


class EmailAndPrivacyTests(BaseAPITestCase):
    """E-maile o rezerwacjach (płatność na miejscu) i zgoda RODO w widżecie."""

    def test_widget_booking_needs_privacy_consent_and_sends_email(self):
        from django.core import mail

        slot = TimeSlot.objects.create(room=self.cheap_room, start=self.slot.start, end=self.slot.end)
        url = reverse("widget:book", args=[slot.pk])
        data = {"customer_name": "Ola Nowak", "customer_phone": "500600700", "email": "ola@example.com",
                "players_count": 3, "accept_rules": "on"}
        res = self.client.post(url, data)  # brak zgody RODO
        self.assertContains(res, "Bez tej zgody")
        self.assertFalse(Booking.objects.filter(slot=slot).exists())

        with self.captureOnCommitCallbacks(execute=True):
            res = self.client.post(url, {**data, "accept_privacy": "on"})
        self.assertEqual(res.status_code, 302)
        booking = Booking.objects.get(slot=slot)
        self.assertIsNotNone(booking.privacy_consent_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ola@example.com"])
        self.assertIn("PŁATNOŚĆ NA MIEJSCU", mail.outbox[0].body)

    def test_confirm_and_cancel_send_emails(self):
        from django.core import mail

        booking = Booking.objects.create(user=self.client_a, slot=self.slot, players_count=2, total_price=250)
        self.client_a.email = "anna@example.com"
        self.client_a.save()
        self.client.force_login(self.staff)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("panel:booking-action", args=[booking.pk, "potwierdz"]))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("panel:booking-action", args=[booking.pk, "anuluj"]))
        self.assertEqual([m.subject.split(" –")[0] for m in mail.outbox],
                         ["Rezerwacja potwierdzona", "Rezerwacja anulowana"])

    def test_privacy_page(self):
        self.assertContains(self.client.get(reverse("web:privacy")), "Administrator danych")
