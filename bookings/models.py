from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinLengthValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Profile(models.Model):
    """Profil użytkownika (OneToOne z User) przechowujący rolę w systemie."""

    class Role(models.TextChoices):
        CLIENT = "client", "Klient"
        STAFF = "staff", "Pracownik"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.CLIENT)
    phone = models.CharField(
        max_length=15,
        blank=True,
        default="",
        validators=[RegexValidator(r"^\+?\d{9,14}$", "Podaj poprawny numer telefonu (9–14 cyfr).")],
    )

    class Meta:
        verbose_name = "profil"
        verbose_name_plural = "profile"
        ordering = ["user__username"]

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def is_staff_member(self):
        return self.role == self.Role.STAFF


class Tag(models.Model):
    """Tematyka/kategoria pokoju, np. horror, sci-fi, dla dzieci."""

    name = models.CharField(max_length=40, unique=True)
    slug = models.SlugField(max_length=40, unique=True)

    class Meta:
        verbose_name = "tag"
        verbose_name_plural = "tagi"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Room(models.Model):
    """Pokój escape room."""

    name = models.CharField(max_length=100, unique=True, validators=[MinLengthValidator(3)])
    description = models.TextField(blank=True, default="")
    difficulty = models.PositiveSmallIntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    min_players = models.PositiveSmallIntegerField(default=2, validators=[MinValueValidator(1)])
    max_players = models.PositiveSmallIntegerField(default=6, validators=[MaxValueValidator(12)])
    duration_minutes = models.PositiveSmallIntegerField(
        default=60, validators=[MinValueValidator(30), MaxValueValidator(180)]
    )
    # --- cennik jak w Profesor Escape: cena za całą grupę + dopłata za dodatkowe osoby ---
    base_price = models.DecimalField(
        max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal("1.00"))],
        help_text="Cena za całą grupę (do `included_players` osób).",
    )
    included_players = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1)], help_text="Ilu graczy obejmuje cena bazowa."
    )
    extra_player_fee = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("40.00"), validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Dopłata za każdego gracza ponad `included_players`.",
    )
    min_age = models.PositiveSmallIntegerField(
        default=10, validators=[MaxValueValidator(18)], help_text="Minimalny wiek gracza."
    )
    has_actor = models.BooleanField(default=False, help_text="Czy w pokoju gra aktor.")
    is_active = models.BooleanField(default=True)
    tags = models.ManyToManyField(Tag, related_name="rooms", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "pokój"
        verbose_name_plural = "pokoje"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(min_players__lte=F("max_players")),
                name="room_min_players_lte_max_players",
            ),
        ]

    def __str__(self):
        return f"{self.name} (poziom {self.difficulty})"

    def price_for(self, players_count):
        """Cena za grupę: base_price + extra_player_fee za każdego gracza ponad included_players."""
        extra_players = max(0, players_count - self.included_players)
        return self.base_price + self.extra_player_fee * extra_players


class RoomScheduleTime(models.Model):
    """Stała godzina rozpoczęcia gry w pokoju (harmonogram), np. 13:40. Z niej powstają terminy."""

    ALL_DAYS = "0123456"  # 0 = poniedziałek … 6 = niedziela

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="schedule")
    start_time = models.TimeField()
    weekdays = models.CharField(
        max_length=7, default=ALL_DAYS,
        validators=[RegexValidator(r"^[0-6]{1,7}$", "Podaj dni tygodnia jako cyfry 0–6 (0 = poniedziałek).")],
        help_text="Dni tygodnia, w które obowiązuje godzina: cyfry 0–6, 0 = poniedziałek.",
    )

    class Meta:
        verbose_name = "godzina w harmonogramie"
        verbose_name_plural = "harmonogram godzin"
        ordering = ["room", "start_time"]
        constraints = [
            models.UniqueConstraint(fields=["room", "start_time"], name="unique_schedule_time_per_room"),
        ]

    def __str__(self):
        return f"{self.room.name} – {self.start_time:%H:%M}"

    def applies_to(self, day):
        return str(day.weekday()) in self.weekdays


class TimeSlot(models.Model):
    """Termin (sesja) w danym pokoju, który można zarezerwować."""

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="slots")
    start = models.DateTimeField()
    end = models.DateTimeField()
    is_blocked = models.BooleanField(default=False, help_text="Termin wyłączony przez obsługę.")

    class Meta:
        verbose_name = "termin"
        verbose_name_plural = "terminy"
        ordering = ["start"]
        constraints = [
            models.UniqueConstraint(fields=["room", "start"], name="unique_slot_per_room_start"),
            models.CheckConstraint(condition=Q(end__gt=F("start")), name="slot_end_after_start"),
        ]

    def __str__(self):
        return f"{self.room.name} – {self.start:%Y-%m-%d %H:%M}"

    def clean(self):
        if self.start and self.end and self.end <= self.start:
            raise ValidationError({"end": "Koniec terminu musi być po jego początku."})


class Booking(models.Model):
    """Rezerwacja terminu przez klienta."""

    class Status(models.TextChoices):
        PENDING = "pending", "Oczekująca"
        CONFIRMED = "confirmed", "Potwierdzona"
        CANCELLED = "cancelled", "Anulowana"
        COMPLETED = "completed", "Zrealizowana"

    ACTIVE_STATUSES = (Status.PENDING, Status.CONFIRMED)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookings")
    slot = models.ForeignKey(TimeSlot, on_delete=models.PROTECT, related_name="bookings")
    players_count = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    total_price = models.DecimalField(max_digits=9, decimal_places=2, default=Decimal("0.00"))
    notes = models.CharField(max_length=255, blank=True, default="")
    # dane kontaktowe podane przy rezerwacji (widżet / telefon); konto klienta to pole `user`
    customer_name = models.CharField(max_length=120, blank=True, default="")
    customer_phone = models.CharField(
        max_length=20, blank=True, default="",
        validators=[RegexValidator(r"^\+?[\d ]{9,18}$", "Podaj poprawny numer telefonu.")],
    )
    privacy_consent_at = models.DateTimeField(
        null=True, blank=True, help_text="Kiedy klient zaakceptował politykę prywatności (RODO)."
    )
    source = models.CharField(
        max_length=10, default="api",
        choices=[("api", "API"), ("www", "Strona"), ("widget", "Widżet"), ("panel", "Panel / telefon")],
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "rezerwacja"
        verbose_name_plural = "rezerwacje"
        ordering = ["-created_at"]
        constraints = [
            # Jeden termin może mieć tylko jedną aktywną rezerwację (anulowane nie blokują).
            models.UniqueConstraint(
                fields=["slot"],
                condition=Q(status__in=["pending", "confirmed"]),
                name="unique_active_booking_per_slot",
            ),
        ]

    def __str__(self):
        return f"#{self.pk} {self.user.username} → {self.slot} [{self.get_status_display()}]"

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES


class Review(models.Model):
    """Opinia klienta o pokoju (jedna na użytkownika i pokój)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews")
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(blank=True, default="")
    is_visible = models.BooleanField(default=True, help_text="Ukryte opinie widzi tylko autor i obsługa.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "opinia"
        verbose_name_plural = "opinie"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "room"], name="unique_review_per_user_room"),
        ]

    def __str__(self):
        return f"{self.user.username} o {self.room.name}: {self.rating}/5"


class BranchSettings(models.Model):
    """Ustawienia oddziału (jeden wiersz, edytowany w panelu /panel/ustawienia/)."""

    name = models.CharField(max_length=120, default="Profesor Escape Olsztyn")
    booking_margin_hours = models.DecimalField(
        "margines godzinowy [h]", max_digits=4, decimal_places=2, default=Decimal("1.50"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("72"))],
        help_text="Najmniejszy czas przed startem gry, w którym klient może jeszcze zarezerwować online "
                  "(widżet, strona, API). Bliższe terminy rezerwuje tylko pracownik w panelu.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "ustawienia oddziału"
        verbose_name_plural = "ustawienia oddziału"

    def __str__(self):
        return self.name

    @classmethod
    def load(cls):
        """Zwraca jedyny wiersz ustawień (tworzy go z wartościami domyślnymi, gdy go nie ma)."""
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def booking_margin(self):
        return timedelta(minutes=float(self.booking_margin_hours) * 60)

    def online_booking_cutoff(self):
        """Najwcześniejszy start terminu, który klient może jeszcze zarezerwować online."""
        return timezone.now() + self.booking_margin
