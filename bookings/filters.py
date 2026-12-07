import django_filters
from django.db.models import Exists, OuterRef, Q

from .models import Booking, Review, Room, TimeSlot


class RoomFilter(django_filters.FilterSet):
    """Filtry zakresowe ceny/trudności, liczba graczy i tagi."""

    price_min = django_filters.NumberFilter(field_name="base_price", lookup_expr="gte")
    price_max = django_filters.NumberFilter(field_name="base_price", lookup_expr="lte")
    difficulty_min = django_filters.NumberFilter(field_name="difficulty", lookup_expr="gte")
    difficulty_max = django_filters.NumberFilter(field_name="difficulty", lookup_expr="lte")
    duration_max = django_filters.NumberFilter(field_name="duration_minutes", lookup_expr="lte")
    players = django_filters.NumberFilter(method="filter_players", label="Liczba graczy mieszcząca się w pokoju")
    tag = django_filters.CharFilter(field_name="tags__slug", lookup_expr="iexact", distinct=True)

    class Meta:
        model = Room
        fields = ["is_active", "difficulty"]

    def filter_players(self, queryset, name, value):
        return queryset.filter(Q(min_players__lte=value) & Q(max_players__gte=value))


class TimeSlotFilter(django_filters.FilterSet):
    start_from = django_filters.IsoDateTimeFilter(field_name="start", lookup_expr="gte")
    start_to = django_filters.IsoDateTimeFilter(field_name="start", lookup_expr="lte")
    date = django_filters.DateFilter(field_name="start", lookup_expr="date")
    available = django_filters.BooleanFilter(method="filter_available", label="Tylko wolne / tylko zajęte")

    class Meta:
        model = TimeSlot
        fields = ["room", "is_blocked"]

    def filter_available(self, queryset, name, value):
        active = Booking.objects.filter(slot=OuterRef("pk"), status__in=Booking.ACTIVE_STATUSES)
        cond = Q(Exists(active)) | Q(is_blocked=True)
        return queryset.exclude(cond) if value else queryset.filter(cond)


class BookingFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="slot__start", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="slot__start", lookup_expr="date__lte")
    price_min = django_filters.NumberFilter(field_name="total_price", lookup_expr="gte")
    price_max = django_filters.NumberFilter(field_name="total_price", lookup_expr="lte")
    room = django_filters.NumberFilter(field_name="slot__room")
    status = django_filters.MultipleChoiceFilter(choices=Booking.Status.choices)

    class Meta:
        model = Booking
        fields = ["status", "room"]


class ReviewFilter(django_filters.FilterSet):
    rating_min = django_filters.NumberFilter(field_name="rating", lookup_expr="gte")
    rating_max = django_filters.NumberFilter(field_name="rating", lookup_expr="lte")

    class Meta:
        model = Review
        fields = ["room"]
