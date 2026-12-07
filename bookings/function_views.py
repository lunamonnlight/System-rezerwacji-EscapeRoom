from django.db.models import Avg, Count, Prefetch, ProtectedError, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from .exceptions import Conflict
from .models import Booking, Review, Room, TimeSlot
from .permissions import CanModifyBooking, IsOwnerOrStaff, IsStaffOrReadOnly
from .roles import is_staff_member
from .serializers import (
    BookingCreateSerializer, BookingDetailSerializer, BookingListSerializer, BookingUpdateSerializer,
    RoomDetailSerializer, RoomListSerializer,
)

TAG = ["Widoki funkcyjne"]


# Pokoje
def _rooms_queryset(user, detail=False):
    qs = Room.objects.annotate(
        avg_rating=Avg("reviews__rating", filter=Q(reviews__is_visible=True)),
        reviews_total=Count("reviews", filter=Q(reviews__is_visible=True), distinct=True),
    ).prefetch_related("tags")
    if detail:
        qs = qs.prefetch_related(
            Prefetch("slots", queryset=TimeSlot.objects.filter(start__gt=timezone.now()).order_by("start")),
            "slots__bookings",
            Prefetch("reviews", queryset=Review.objects.select_related("user").order_by("-created_at")),
        )
    if is_staff_member(user):
        return qs.order_by("name")
    return qs.filter(Q(is_active=True)).order_by("name")


@extend_schema(methods=["GET"], tags=TAG, summary="Lista pokoi (@api_view)", responses=RoomListSerializer(many=True))
@extend_schema(methods=["POST"], tags=TAG, summary="Dodanie pokoju (@api_view, pracownik)",
               request=RoomDetailSerializer, responses={201: RoomDetailSerializer})
@api_view(["GET", "POST"])
@permission_classes([IsStaffOrReadOnly])
def room_list(request):
    if request.method == "GET":
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(_rooms_queryset(request.user), request)
        serializer = RoomListSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)

    serializer = RoomDetailSerializer(data=request.data, context={"request": request})
    serializer.is_valid(raise_exception=True)
    room = serializer.save()
    room = _rooms_queryset(request.user, detail=True).get(pk=room.pk)
    return Response(RoomDetailSerializer(room, context={"request": request}).data, status=status.HTTP_201_CREATED)


@extend_schema(methods=["GET"], tags=TAG, summary="Szczegóły pokoju (@api_view)", responses=RoomDetailSerializer)
@extend_schema(methods=["PUT", "PATCH"], tags=TAG, summary="Edycja pokoju (@api_view, pracownik)",
               request=RoomDetailSerializer, responses=RoomDetailSerializer)
@extend_schema(methods=["DELETE"], tags=TAG, summary="Usunięcie pokoju (@api_view, pracownik)",
               responses={204: None, 409: OpenApiResponse(description="Pokój ma rezerwacje.")})
@api_view(["GET", "PUT", "PATCH", "DELETE"])
@permission_classes([IsStaffOrReadOnly])
def room_detail(request, pk):
    room = get_object_or_404(_rooms_queryset(request.user, detail=True), pk=pk)

    if request.method == "GET":
        return Response(RoomDetailSerializer(room, context={"request": request}).data)

    if request.method in ("PUT", "PATCH"):
        serializer = RoomDetailSerializer(
            room, data=request.data, partial=request.method == "PATCH", context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        room = _rooms_queryset(request.user, detail=True).get(pk=pk)
        return Response(RoomDetailSerializer(room, context={"request": request}).data)

    try:
        room.delete()
    except ProtectedError:
        raise Conflict("Pokój ma rezerwacje, zamiast usuwać ustaw is_active=false.")
    return Response(status=status.HTTP_204_NO_CONTENT)


# Rezerwacje
def _bookings_queryset(user):
    qs = Booking.objects.select_related("user", "slot__room").prefetch_related("slot__room__tags")
    if is_staff_member(user):
        return qs.order_by("-created_at")
    return qs.filter(Q(user=user)).order_by("-created_at")


def _check_object_permissions(request, obj, perms):
    for perm in perms:
        if not perm.has_object_permission(request, None, obj):
            raise PermissionDenied(getattr(perm, "message", None))


@extend_schema(methods=["GET"], tags=TAG, summary="Lista rezerwacji (@api_view)",
               responses=BookingListSerializer(many=True))
@extend_schema(methods=["POST"], tags=TAG, summary="Nowa rezerwacja (@api_view)",
               request=BookingCreateSerializer,
               responses={201: BookingDetailSerializer, 409: OpenApiResponse(description="Termin już zajęty.")})
@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def booking_list(request):
    if request.method == "GET":
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(_bookings_queryset(request.user), request)
        serializer = BookingListSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(serializer.data)

    serializer = BookingCreateSerializer(data=request.data, context={"request": request})
    serializer.is_valid(raise_exception=True)
    booking = serializer.save(user=request.user)
    booking = _bookings_queryset(request.user).get(pk=booking.pk)
    return Response(BookingDetailSerializer(booking, context={"request": request}).data,
                    status=status.HTTP_201_CREATED)


@extend_schema(methods=["GET"], tags=TAG, summary="Szczegóły rezerwacji (@api_view)",
               responses=BookingDetailSerializer)
@extend_schema(methods=["PUT", "PATCH"], tags=TAG, summary="Zmiana liczby graczy lub notatki (@api_view)",
               request=BookingUpdateSerializer, responses=BookingDetailSerializer)
@extend_schema(methods=["DELETE"], tags=TAG, summary="Usunięcie rezerwacji (@api_view, pracownik)",
               responses={204: None})
@api_view(["GET", "PUT", "PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def booking_detail(request, pk):
    booking = get_object_or_404(_bookings_queryset(request.user), pk=pk)

    if request.method == "GET":
        return Response(BookingDetailSerializer(booking, context={"request": request}).data)

    if request.method == "DELETE":
        if not is_staff_member(request.user):
            raise PermissionDenied("Rezerwację może usunąć tylko pracownik, klient może ją anulować.")
        booking.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    _check_object_permissions(request, booking, [IsOwnerOrStaff(), CanModifyBooking()])
    serializer = BookingUpdateSerializer(
        booking, data=request.data, partial=request.method == "PATCH", context={"request": request}
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return Response(BookingDetailSerializer(booking, context={"request": request}).data)