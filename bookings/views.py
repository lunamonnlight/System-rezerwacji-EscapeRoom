from django.contrib.auth import get_user_model
from django.db.models import (
    Avg, Count, DecimalField, Exists, FloatField, IntegerField, OuterRef, Prefetch, ProtectedError, Q,
    Subquery, Sum, Value,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.fields import DateField
from rest_framework.response import Response
from rest_framework.views import APIView

from .exceptions import Conflict
from .filters import BookingFilter, ReviewFilter, RoomFilter, TimeSlotFilter
from .models import Booking, Review, Room, Tag, TimeSlot
from .permissions import CanModifyBooking, IsOwnerOrStaff, IsStaffMember, IsStaffOrReadOnly
from .roles import is_staff_member
from .serializers import (
    BookingCreateSerializer, BookingDetailSerializer, BookingListSerializer, BookingUpdateSerializer,
    BookSlotSerializer, MeSerializer, RegisterSerializer, ReviewSerializer, ReviewStaffSerializer,
    RoomDetailSerializer, RoomListSerializer, StatsSerializer, TagSerializer, TimeSlotDetailSerializer,
    TimeSlotListSerializer,
)
from .services import book_slot, cancel_booking, confirm_booking

User = get_user_model()

CONFLICT_RESPONSE = OpenApiResponse(description="Konflikt stanu (np. termin już zajęty).")


# --------------------------------------------------------------------------- #
# Użytkownik
# --------------------------------------------------------------------------- #
@extend_schema(tags=["Konto"], summary="Rejestracja nowego klienta")
class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []


@extend_schema_view(
    get=extend_schema(tags=["Konto"], summary="Profil zalogowanego użytkownika"),
    put=extend_schema(tags=["Konto"], summary="Aktualizacja profilu"),
    patch=extend_schema(tags=["Konto"], summary="Częściowa aktualizacja profilu"),
)
class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = MeSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return User.objects.select_related("profile").get(pk=self.request.user.pk)


# --------------------------------------------------------------------------- #
# Tagi
# --------------------------------------------------------------------------- #
@extend_schema_view(
    list=extend_schema(tags=["Tagi"]), retrieve=extend_schema(tags=["Tagi"]), create=extend_schema(tags=["Tagi"]),
    update=extend_schema(tags=["Tagi"]), partial_update=extend_schema(tags=["Tagi"]),
    destroy=extend_schema(tags=["Tagi"]),
)
class TagViewSet(viewsets.ModelViewSet):
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    permission_classes = [IsStaffOrReadOnly]
    search_fields = ["name"]
    pagination_class = None


# --------------------------------------------------------------------------- #
# Pokoje
# --------------------------------------------------------------------------- #
@extend_schema_view(
    list=extend_schema(tags=["Pokoje"], summary="Lista pokoi (filtry, wyszukiwanie, paginacja)"),
    retrieve=extend_schema(tags=["Pokoje"], summary="Szczegóły pokoju"),
    create=extend_schema(tags=["Pokoje"], summary="Dodanie pokoju (pracownik)"),
    update=extend_schema(tags=["Pokoje"]),
    partial_update=extend_schema(tags=["Pokoje"]),
    destroy=extend_schema(tags=["Pokoje"], responses={204: None, 409: CONFLICT_RESPONSE}),
)
class RoomViewSet(viewsets.ModelViewSet):
    permission_classes = [IsStaffOrReadOnly]
    filterset_class = RoomFilter
    search_fields = ["name", "description", "tags__name"]
    ordering_fields = ["name", "base_price", "difficulty", "avg_rating"]
    ordering = ["name"]

    def get_queryset(self):
        visible_reviews = Review.objects.filter(room=OuterRef("pk"), is_visible=True)
        qs = Room.objects.annotate(
            # podzapytania – brak duplikatów przy łączeniu z tagami
            avg_rating=Subquery(
                visible_reviews.values("room").annotate(a=Avg("rating")).values("a"), output_field=FloatField()
            ),
            reviews_total=Coalesce(
                Subquery(visible_reviews.values("room").annotate(c=Count("pk")).values("c"),
                         output_field=IntegerField()),
                Value(0),
            ),
        ).prefetch_related("tags")

        if self.action == "retrieve":
            qs = qs.prefetch_related(
                Prefetch("slots", queryset=TimeSlot.objects.filter(start__gt=timezone.now()).order_by("start")),
                "slots__bookings",
                Prefetch("reviews", queryset=Review.objects.select_related("user").order_by("-created_at")),
            )

        user = self.request.user
        if is_staff_member(user):
            return qs
        # klient widzi tylko aktywne pokoje
        return qs.filter(Q(is_active=True)).distinct()

    def get_serializer_class(self):
        if self.action == "list":
            return RoomListSerializer
        return RoomDetailSerializer

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflict("Pokój ma rezerwacje – zamiast usuwać, ustaw is_active=false.")


# --------------------------------------------------------------------------- #
# Terminy
# --------------------------------------------------------------------------- #
@extend_schema_view(
    list=extend_schema(tags=["Terminy"], summary="Lista terminów"),
    retrieve=extend_schema(tags=["Terminy"]),
    create=extend_schema(tags=["Terminy"], summary="Dodanie terminu (pracownik)"),
    update=extend_schema(tags=["Terminy"]),
    partial_update=extend_schema(tags=["Terminy"]),
    destroy=extend_schema(tags=["Terminy"], responses={204: None, 409: CONFLICT_RESPONSE}),
)
class TimeSlotViewSet(viewsets.ModelViewSet):
    permission_classes = [IsStaffOrReadOnly]
    filterset_class = TimeSlotFilter
    search_fields = ["room__name"]
    ordering_fields = ["start", "room__name"]
    ordering = ["start"]

    def get_queryset(self):
        active = Booking.objects.filter(slot=OuterRef("pk"), status__in=Booking.ACTIVE_STATUSES)
        qs = TimeSlot.objects.select_related("room").annotate(is_booked=Exists(active))
        if is_staff_member(self.request.user):
            return qs
        # klient: tylko przyszłe, niezablokowane terminy w aktywnych pokojach
        return qs.filter(Q(start__gte=timezone.now()) & Q(room__is_active=True) & Q(is_blocked=False))

    def get_serializer_class(self):
        if self.action == "list":
            return TimeSlotListSerializer
        if self.action == "book":
            return BookSlotSerializer
        return TimeSlotDetailSerializer

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflict("Termin ma rezerwacje – zablokuj go zamiast usuwać.")

    @extend_schema(
        tags=["Terminy"],
        summary="Zarezerwuj termin (transakcja + select_for_update)",
        request=BookSlotSerializer,
        responses={
            201: BookingDetailSerializer,
            400: OpenApiResponse(description="Błędna liczba graczy lub termin w przeszłości."),
            409: CONFLICT_RESPONSE,
        },
    )
    @action(detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated])
    def book(self, request, pk=None):
        slot = self.get_object()  # 404 gdy klient nie widzi terminu
        serializer = BookSlotSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        booking = book_slot(user=request.user, slot_id=slot.pk, **serializer.validated_data)
        return Response(
            BookingDetailSerializer(booking, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )


# --------------------------------------------------------------------------- #
# Rezerwacje
# --------------------------------------------------------------------------- #
@extend_schema_view(
    list=extend_schema(tags=["Rezerwacje"], summary="Lista rezerwacji (klient: własne, pracownik: wszystkie)"),
    retrieve=extend_schema(tags=["Rezerwacje"]),
    create=extend_schema(
        tags=["Rezerwacje"], summary="Nowa rezerwacja",
        responses={201: BookingDetailSerializer, 409: CONFLICT_RESPONSE},
    ),
    update=extend_schema(tags=["Rezerwacje"]),
    partial_update=extend_schema(tags=["Rezerwacje"]),
    destroy=extend_schema(tags=["Rezerwacje"], summary="Usunięcie rezerwacji (tylko pracownik)"),
)
class BookingViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsOwnerOrStaff, CanModifyBooking]
    filterset_class = BookingFilter
    search_fields = ["slot__room__name", "user__username", "notes"]
    ordering_fields = ["created_at", "slot__start", "total_price"]
    ordering = ["-created_at"]

    def get_queryset(self):
        qs = Booking.objects.select_related("user", "slot__room").prefetch_related("slot__room__tags")
        if getattr(self, "swagger_fake_view", False):  # generowanie schematu OpenAPI
            return qs.none()
        user = self.request.user
        if is_staff_member(user):
            return qs
        return qs.filter(Q(user=user))

    def get_serializer_class(self):
        return {
            "list": BookingListSerializer,
            "create": BookingCreateSerializer,
            "update": BookingUpdateSerializer,
            "partial_update": BookingUpdateSerializer,
        }.get(self.action, BookingDetailSerializer)

    def get_permissions(self):
        if self.action == "destroy" or self.action == "confirm":
            return [permissions.IsAuthenticated(), IsStaffMember()]
        return super().get_permissions()

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)  # właściciel = zalogowany użytkownik

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        data = BookingDetailSerializer(serializer.instance, context=self.get_serializer_context()).data
        return Response(data, status=status.HTTP_201_CREATED)
    @extend_schema(
        tags=["Rezerwacje"],
        summary="Anuluj rezerwację (transakcja, walidacja stanu i czasu)",
        request=None,
        responses={
            200: BookingDetailSerializer,
            403: OpenApiResponse(description="Za późno na anulowanie lub cudza rezerwacja."),
            409: CONFLICT_RESPONSE,
        },
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        booking = self.get_object()  # sprawdza IsOwnerOrStaff i CanModifyBooking
        booking = cancel_booking(booking_id=booking.pk, by_staff=is_staff_member(request.user))
        return Response(BookingDetailSerializer(booking, context=self.get_serializer_context()).data)

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Potwierdź rezerwację (pracownik)",
        request=None,
        responses={200: BookingDetailSerializer, 409: CONFLICT_RESPONSE},
    )
    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        booking = self.get_object()
        booking = confirm_booking(booking_id=booking.pk)
        return Response(BookingDetailSerializer(booking, context=self.get_serializer_context()).data)
    @extend_schema(
        tags=["Rezerwacje"],
        summary="Moje nadchodzące rezerwacje",
        responses=BookingListSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def upcoming(self, request):
        qs = self.filter_queryset(self.get_queryset()).filter(
            slot__start__gt=timezone.now()
        ).exclude(status=Booking.Status.CANCELLED).order_by("slot__start")
        page = self.paginate_queryset(qs)
        serializer = BookingListSerializer(page, many=True, context=self.get_serializer_context())
        return self.get_paginated_response(serializer.data)    

# --------------------------------------------------------------------------- #
# Opinie
# --------------------------------------------------------------------------- #
@extend_schema_view(
    list=extend_schema(tags=["Opinie"]), retrieve=extend_schema(tags=["Opinie"]),
    create=extend_schema(tags=["Opinie"], summary="Dodaj opinię (tylko po rozegranej grze)"),
    update=extend_schema(tags=["Opinie"]), partial_update=extend_schema(tags=["Opinie"]),
    destroy=extend_schema(tags=["Opinie"]),
)
class ReviewViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated, IsOwnerOrStaff]
    filterset_class = ReviewFilter
    search_fields = ["comment", "room__name"]
    ordering_fields = ["created_at", "rating"]
    ordering = ["-created_at"]

    def get_queryset(self):
        qs = Review.objects.select_related("user", "room")
        if getattr(self, "swagger_fake_view", False):
            return qs.none()
        user = self.request.user
        if is_staff_member(user):
            return qs
        # klient: widoczne opinie + własne ukryte
        return qs.filter(Q(is_visible=True) | Q(user=user))

    def get_serializer_class(self):
        if self.request and is_staff_member(self.request.user):
            return ReviewStaffSerializer
        return ReviewSerializer

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)  # autor opinii = zalogowany użytkownik

# --------------------------------------------------------------------------- #
# Statystyki (agregacje ORM)
# --------------------------------------------------------------------------- #
class StatsView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsStaffMember]

    @extend_schema(
        tags=["Statystyki"],
        summary="Statystyki rezerwacji i przychodów (Count/Sum/Avg)",
        parameters=[
            OpenApiParameter("date_from", OpenApiTypes.DATE, description="Od dnia (YYYY-MM-DD)"),
            OpenApiParameter("date_to", OpenApiTypes.DATE, description="Do dnia (YYYY-MM-DD)"),
        ],
        responses={200: StatsSerializer},
    )
    def get(self, request):
        params = {}
        for key in ("date_from", "date_to"):
            raw = request.query_params.get(key)
            try:
                params[key] = DateField().to_internal_value(raw) if raw else None
            except ValidationError:
                raise ValidationError({key: "Niepoprawna data, użyj formatu YYYY-MM-DD."})
        date_from, date_to = params["date_from"], params["date_to"]
        if date_from and date_to and date_from > date_to:
            raise ValidationError({"date_from": "date_from nie może być późniejsza niż date_to."})

        bookings = Booking.objects.all()
        if date_from:
            bookings = bookings.filter(slot__start__date__gte=date_from)
        if date_to:
            bookings = bookings.filter(slot__start__date__lte=date_to)

        # liczymy rezerwacje aktywne i zrealizowane (bez anulowanych) w zadanym okresie
        counted = Q(slots__bookings__status__in=[*Booking.ACTIVE_STATUSES, Booking.Status.COMPLETED])
        if date_from:
            counted &= Q(slots__start__date__gte=date_from)
        if date_to:
            counted &= Q(slots__start__date__lte=date_to)

        avg_rating = Subquery(
            Review.objects.filter(room=OuterRef("pk"), is_visible=True)
            .values("room").annotate(a=Avg("rating")).values("a"),
            output_field=FloatField(),
        )
        rooms = (
            Room.objects.annotate(
                bookings_count=Count("slots__bookings", filter=counted),
                players_total=Coalesce(Sum("slots__bookings__players_count", filter=counted), 0),
                revenue=Coalesce(
                    Sum("slots__bookings__total_price", filter=counted),
                    Value(0), output_field=DecimalField(max_digits=12, decimal_places=2),
                ),
                average_players=Avg("slots__bookings__players_count", filter=counted),
                average_rating=avg_rating,
            )
            .order_by("-revenue", "name")
        )

        not_cancelled = ~Q(status=Booking.Status.CANCELLED)
        totals = bookings.aggregate(
            total_bookings=Count("pk", filter=not_cancelled),
            cancelled_bookings=Count("pk", filter=Q(status=Booking.Status.CANCELLED)),
            total_revenue=Coalesce(
                Sum("total_price", filter=not_cancelled), Value(0),
                output_field=DecimalField(max_digits=12, decimal_places=2),
            ),
        )
        data = {
            "date_from": date_from,
            "date_to": date_to,
            **totals,
            "rooms": [
                {
                    "room_id": r.pk,
                    "room_name": r.name,
                    "bookings_count": r.bookings_count,
                    "players_total": r.players_total,
                    "revenue": r.revenue,
                    "average_players": round(r.average_players, 2) if r.average_players is not None else None,
                    "average_rating": round(r.average_rating, 2) if r.average_rating is not None else None,
                }
                for r in rooms
            ],
        }
        return Response(StatsSerializer(data).data)
