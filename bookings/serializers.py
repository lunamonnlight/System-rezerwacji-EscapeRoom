from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import Booking, Profile, Review, Room, Tag, TimeSlot
from .roles import is_staff_member
from .services import book_slot

User = get_user_model()


# --------------------------------------------------------------------------- #
# Użytkownicy
# --------------------------------------------------------------------------- #
class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def validate_email(self, value):
        if value and User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Użytkownik z tym adresem e-mail już istnieje.")
        return value.lower()

    def validate(self, attrs):
        validate_password(attrs["password"], user=User(username=attrs.get("username")))
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)  # profil tworzy sygnał post_save


class MeSerializer(serializers.ModelSerializer):
    """Profil zalogowanego użytkownika (/api/me/)."""

    role = serializers.ReadOnlyField(source="profile.role")
    phone = serializers.CharField(source="profile.phone", required=False, allow_blank=True)
    active_bookings = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "phone", "active_bookings"]
        read_only_fields = ["id", "username"]

    @extend_schema_field(OpenApiTypes.INT)
    def get_active_bookings(self, obj):
        return obj.bookings.filter(status__in=Booking.ACTIVE_STATUSES).count()

    def validate_phone(self, value):
        # walidator z modelu (RegexValidator) – uruchamiamy go ręcznie dla pola zagnieżdżonego
        if value:
            for validator in Profile._meta.get_field("phone").validators:
                try:
                    validator(value)
                except Exception as exc:  # django ValidationError → DRF
                    raise serializers.ValidationError(getattr(exc, "messages", [str(exc)]))
        return value

    def update(self, instance, validated_data):
        profile_data = validated_data.pop("profile", {})
        instance = super().update(instance, validated_data)
        if "phone" in profile_data:
            instance.profile.phone = profile_data["phone"]
            instance.profile.save(update_fields=["phone"])
        return instance


# --------------------------------------------------------------------------- #
# Tagi / pokoje
# --------------------------------------------------------------------------- #
class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "name", "slug"]


class RoomListSerializer(serializers.ModelSerializer):
    """Lekki serializator listy pokoi."""

    tags = serializers.SlugRelatedField(many=True, read_only=True, slug_field="slug")
    average_rating = serializers.SerializerMethodField()

    class Meta:
        model = Room
        fields = [
            "id", "name", "difficulty", "min_players", "max_players",
            "duration_minutes", "base_price", "included_players", "extra_player_fee",
            "min_age", "has_actor", "is_active", "tags", "average_rating",
                ]

    @extend_schema_field(OpenApiTypes.FLOAT)
    def get_average_rating(self, obj):
        # wartość z adnotacji w get_queryset() – bez dodatkowych zapytań
        value = getattr(obj, "avg_rating", None)
        return round(float(value), 2) if value is not None else None


class ReviewInlineSerializer(serializers.ModelSerializer):
    author = serializers.ReadOnlyField(source="user.username")

    class Meta:
        model = Review
        fields = ["id", "author", "rating", "comment", "created_at"]


class SlotInlineSerializer(serializers.ModelSerializer):
    class Meta:
        model = TimeSlot
        fields = ["id", "start", "end"]


class RoomDetailSerializer(RoomListSerializer):
    """Szczegóły pokoju: zagnieżdżone tagi, najbliższe wolne terminy i opinie."""

    tags = TagSerializer(many=True, read_only=True)
    tag_ids = serializers.PrimaryKeyRelatedField(
        many=True, write_only=True, required=False, source="tags", queryset=Tag.objects.all()
    )
    reviews_count = serializers.SerializerMethodField()
    upcoming_free_slots = serializers.SerializerMethodField()
    recent_reviews = serializers.SerializerMethodField()

    class Meta(RoomListSerializer.Meta):
        fields = RoomListSerializer.Meta.fields + [
            "description", "tag_ids", "reviews_count", "upcoming_free_slots", "recent_reviews", "created_at",
        ]
        read_only_fields = ["created_at"]

    @extend_schema_field(OpenApiTypes.INT)
    def get_reviews_count(self, obj):
        return getattr(obj, "reviews_total", None) or 0

    @extend_schema_field(SlotInlineSerializer(many=True))
    def get_upcoming_free_slots(self, obj):
        # korzysta z prefetch_related("slots", "slots__bookings")
        now = timezone.now()
        free = [
            s for s in obj.slots.all()
            if s.start > now and not s.is_blocked
            and not any(b.status in Booking.ACTIVE_STATUSES for b in s.bookings.all())
        ][:5]
        return SlotInlineSerializer(free, many=True).data

    @extend_schema_field(ReviewInlineSerializer(many=True))
    def get_recent_reviews(self, obj):
        visible = [r for r in obj.reviews.all() if r.is_visible][:3]
        return ReviewInlineSerializer(visible, many=True).data

    # --- walidacja pól ---
    def validate_name(self, value):
        value = value.strip()
        if value.isdigit():
            raise serializers.ValidationError("Nazwa pokoju nie może składać się z samych cyfr.")
        return value

    def validate_base_price(self, value):
        if value > 5000:
            raise serializers.ValidationError("Cena za grupę nie może przekraczać 5000 zł.")
        return value

    # --- walidacja obiektu ---
    def validate(self, attrs):
        min_p = attrs.get("min_players", getattr(self.instance, "min_players", None))
        max_p = attrs.get("max_players", getattr(self.instance, "max_players", None))
        if min_p is not None and max_p is not None and min_p > max_p:
            raise serializers.ValidationError(
                {"min_players": "Minimalna liczba graczy nie może być większa od maksymalnej."}
            )
        included = attrs.get("included_players", getattr(self.instance, "included_players", None))
        if included is not None and min_p is not None and included < min_p:
            raise serializers.ValidationError(
                {"included_players": "Cena bazowa musi obejmować co najmniej minimalną liczbę graczy."}
            )
        return attrs


# --------------------------------------------------------------------------- #
# Terminy
# --------------------------------------------------------------------------- #
class TimeSlotListSerializer(serializers.ModelSerializer):
    room_name = serializers.ReadOnlyField(source="room.name")
    is_available = serializers.SerializerMethodField()

    class Meta:
        model = TimeSlot
        fields = ["id", "room", "room_name", "start", "end", "is_blocked", "is_available"]

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_is_available(self, obj):
        booked = getattr(obj, "is_booked", None)
        if booked is None:
            booked = obj.bookings.filter(status__in=Booking.ACTIVE_STATUSES).exists()
        return not booked and not obj.is_blocked and obj.start > timezone.now()


class TimeSlotDetailSerializer(TimeSlotListSerializer):
    room_details = RoomListSerializer(source="room", read_only=True)

    class Meta(TimeSlotListSerializer.Meta):
        fields = TimeSlotListSerializer.Meta.fields + ["room_details"]

    def validate_start(self, value):
        if value <= timezone.now():
            raise serializers.ValidationError("Termin musi zaczynać się w przyszłości.")
        return value

    def validate(self, attrs):
        room = attrs.get("room", getattr(self.instance, "room", None))
        start = attrs.get("start", getattr(self.instance, "start", None))
        end = attrs.get("end", getattr(self.instance, "end", None))
        if start and end and end <= start:
            raise serializers.ValidationError({"end": "Koniec musi być po początku terminu."})
        if start:
            # godziny otwarcia (czas lokalny, np. 12:00–20:00)
            local = timezone.localtime(start)
            open_h, last_h = settings.BOOKING_OPEN_HOUR, settings.BOOKING_LAST_START_HOUR
            if not (open_h <= local.hour < last_h or (local.hour == last_h and local.minute == 0)):
                raise serializers.ValidationError(
                    {"start": f"Gry rozpoczynają się między {open_h}:00 a {last_h}:00."}
                )
        if room and start and end:
            overlapping = TimeSlot.objects.filter(room=room).filter(Q(start__lt=end) & Q(end__gt=start))
            if self.instance:
                overlapping = overlapping.exclude(pk=self.instance.pk)
            if overlapping.exists():
                raise serializers.ValidationError("Termin nachodzi na inny termin w tym pokoju.")
        return attrs


class BookSlotSerializer(serializers.Serializer):
    """Wejście dla akcji POST /api/slots/{id}/book/."""

    players_count = serializers.IntegerField(min_value=1, max_value=12)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    
# --------------------------------------------------------------------------- #
# Rezerwacje
# --------------------------------------------------------------------------- #
class BookingListSerializer(serializers.ModelSerializer):
    room_name = serializers.ReadOnlyField(source="slot.room.name")
    start = serializers.DateTimeField(source="slot.start", read_only=True)
    user = serializers.ReadOnlyField(source="user.username")

    class Meta:
        model = Booking
        fields = ["id", "user", "room_name", "start", "players_count", "status", "total_price"]


class BookingDetailSerializer(serializers.ModelSerializer):
    user = serializers.ReadOnlyField(source="user.username")
    slot = TimeSlotListSerializer(read_only=True)
    room = RoomListSerializer(source="slot.room", read_only=True)
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            "id", "user", "slot", "room", "players_count", "status", "total_price",
              "notes","can_cancel", "created_at", "updated_at",
        ]

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_can_cancel(self, obj):
        from datetime import timedelta

        from django.conf import settings

        if not obj.is_active:
            return False
        request = self.context.get("request")
        if request and is_staff_member(request.user):
            return True
        return timezone.now() < obj.slot.start - timedelta(hours=settings.BOOKING_CANCEL_DEADLINE_HOURS)


class BookingCreateSerializer(serializers.ModelSerializer):
    slot = serializers.PrimaryKeyRelatedField(queryset=TimeSlot.objects.select_related("room"))

    class Meta:
        model = Booking
        fields = ["id", "slot", "players_count", "notes"]

    def validate_players_count(self, value):
        if value > 12:
            raise serializers.ValidationError("Maksymalnie 12 graczy w jednej rezerwacji.")
        return value

    def validate(self, attrs):
        slot, players = attrs["slot"], attrs["players_count"]
        if slot.start <= timezone.now():
            raise serializers.ValidationError({"slot": "Nie można rezerwować terminów z przeszłości."})
        if not slot.room.min_players <= players <= slot.room.max_players:
            raise serializers.ValidationError(
                {"players_count": f"Pokój przyjmuje od {slot.room.min_players} do {slot.room.max_players} graczy."}
            )
        return attrs

    def create(self, validated_data):
        # właściwy zapis: transakcja + select_for_update (409 przy konflikcie)
        return book_slot(
            user=validated_data["user"],
            slot_id=validated_data["slot"].pk,
            players_count=validated_data["players_count"],
            notes=validated_data.get("notes", ""),
        )
        


class BookingUpdateSerializer(serializers.ModelSerializer):
    """Klient może zmienić liczbę graczy i notatkę; cena przeliczana automatycznie."""

    class Meta:
        model = Booking
        fields = ["id", "players_count", "notes", "total_price", "status"]
        read_only_fields = ["total_price", "status"]

    def validate(self, attrs):
        if not self.instance.is_active:
            raise serializers.ValidationError("Nie można edytować nieaktywnej rezerwacji.")
        room = self.instance.slot.room
        players = attrs.get("players_count", self.instance.players_count)
        if not room.min_players <= players <= room.max_players:
            raise serializers.ValidationError(
                {"players_count": f"Pokój przyjmuje od {room.min_players} do {room.max_players} graczy."}
            )
        return attrs

    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)
        instance.total_price = instance.slot.room.price_for(instance.players_count)        
        instance.save(update_fields=["total_price", "updated_at"])
        return instance


# --------------------------------------------------------------------------- #
# Opinie
# --------------------------------------------------------------------------- #
class ReviewSerializer(serializers.ModelSerializer):
    user = serializers.HiddenField(default=serializers.CurrentUserDefault())
    author = serializers.ReadOnlyField(source="user.username")
    room_name = serializers.ReadOnlyField(source="room.name")

    class Meta:
        model = Review
        fields = ["id", "user", "author", "room", "room_name", "rating", "comment", "is_visible", "created_at"]
        read_only_fields = ["is_visible", "created_at"]

    def validate_rating(self, value):
        if not 1 <= value <= 5:
            raise serializers.ValidationError("Ocena musi być w skali 1–5.")
        return value

    def validate_comment(self, value):
        if value and len(value.strip()) < 5:
            raise serializers.ValidationError("Komentarz musi mieć co najmniej 5 znaków.")
        return value.strip()

    def validate(self, attrs):
        user = attrs.get("user") or self.context["request"].user
        room = attrs.get("room", getattr(self.instance, "room", None))
        if self.instance is None and not is_staff_member(user):
            played = Booking.objects.filter(
                user=user, slot__room=room, slot__start__lt=timezone.now()
            ).exclude(status=Booking.Status.CANCELLED)
            if not played.exists():
                raise serializers.ValidationError("Opinię można wystawić tylko po rozegraniu gry w tym pokoju.")
        return attrs


class ReviewStaffSerializer(ReviewSerializer):
    """Pracownik może dodatkowo ukrywać opinie (moderacja)."""

    class Meta(ReviewSerializer.Meta):
        read_only_fields = ["created_at"]


# --------------------------------------------------------------------------- #
# Statystyki
# --------------------------------------------------------------------------- #
class RoomStatsSerializer(serializers.Serializer):
    room_id = serializers.IntegerField()
    room_name = serializers.CharField()
    bookings_count = serializers.IntegerField()
    players_total = serializers.IntegerField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    average_players = serializers.FloatField(allow_null=True)
    average_rating = serializers.FloatField(allow_null=True)


class StatsSerializer(serializers.Serializer):
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    total_bookings = serializers.IntegerField()
    cancelled_bookings = serializers.IntegerField()
    total_revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    rooms = RoomStatsSerializer(many=True)



class TagManualSerializer(serializers.Serializer):
    """Ręczny serializator modelu Tag (bez ModelSerializer)."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(max_length=40)
    slug = serializers.SlugField(max_length=40)

    def validate_name(self, value):
        qs = Tag.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Tag o tej nazwie już istnieje.")
        return value

    def create(self, validated_data):
        return Tag.objects.create(**validated_data)

    def update(self, instance, validated_data):
        instance.name = validated_data.get("name", instance.name)
        instance.slug = validated_data.get("slug", instance.slug)
        instance.save()
        return instance
