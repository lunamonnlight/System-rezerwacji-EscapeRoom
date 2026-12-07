"""Formularze strony WWW (szablony Django) – osobno od serializatorów API."""

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.validators import RegexValidator

from .models import BranchSettings, RoomScheduleTime

User = get_user_model()


class BookingForm(forms.Form):
    """Formularz rezerwacji terminu. Właściwy zapis robi services.book_slot (transakcja)."""

    players_count = forms.TypedChoiceField(label="Liczba graczy", coerce=int)
    notes = forms.CharField(
        label="Uwagi", required=False, max_length=255,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Np. urodziny, pierwszy raz w escape roomie…"}),
    )

    def __init__(self, *args, room, **kwargs):
        super().__init__(*args, **kwargs)
        self.room = room
        self.fields["players_count"].choices = [
            (n, f"{n} os. – {room.price_for(n):.0f} zł") for n in range(room.min_players, room.max_players + 1)
        ]
        self.fields["players_count"].initial = min(4, room.max_players)


class RegisterForm(UserCreationForm):
    email = forms.EmailField(label="E-mail", required=True)
    accept_privacy = forms.BooleanField(
        label="Znam politykę prywatności i zgadzam się na przetwarzanie moich danych w celu obsługi konta i rezerwacji.",
        required=True, error_messages={"required": "Ta zgoda jest wymagana do założenia konta."},
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "email"]

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Konto z tym adresem e-mail już istnieje.")
        return email


class ContactBookingForm(BookingForm):
    """Rezerwacja bez logowania (widżet) lub przez pracownika (telefon): dochodzą dane kontaktowe."""

    customer_name = forms.CharField(label="Imię i nazwisko", max_length=120)
    customer_phone = forms.CharField(
        label="Telefon", max_length=20,
        validators=[RegexValidator(r"^\+?[\d ]{9,18}$", "Podaj poprawny numer telefonu.")],
    )
    email = forms.EmailField(label="E-mail")

    field_order = ["customer_name", "customer_phone", "email", "players_count", "notes"]

    def contact_data(self):
        return {
            "customer_name": self.cleaned_data["customer_name"].strip(),
            "customer_phone": self.cleaned_data["customer_phone"].strip(),
        }

    def booking_data(self):
        return {k: self.cleaned_data[k] for k in ("players_count", "notes")}


PRIVACY_LABEL = (
    "Wyrażam zgodę na przetwarzanie moich danych (imię, telefon, e-mail) w celu obsługi rezerwacji. "
    "Znam politykę prywatności."
)


class WidgetBookingForm(ContactBookingForm):
    accept_rules = forms.BooleanField(label="Akceptuję regulamin i zasady rezerwacji", required=True)
    accept_privacy = forms.BooleanField(
        label=PRIVACY_LABEL, required=True,
        error_messages={"required": "Bez tej zgody nie możemy przyjąć rezerwacji."},
    )
    website = forms.CharField(required=False, widget=forms.HiddenInput)  # pułapka na boty – ludzie jej nie widzą

    def clean_website(self):
        if self.cleaned_data.get("website"):
            raise forms.ValidationError("Nie udało się wysłać formularza.")
        return ""


class PanelBookingForm(ContactBookingForm):
    """Pracownik wpisuje rezerwację telefoniczną – e-mail jest opcjonalny."""

    email = forms.EmailField(label="E-mail (opcjonalnie)", required=False)


WEEKDAY_CHOICES = [("0", "pon"), ("1", "wt"), ("2", "śr"), ("3", "czw"), ("4", "pt"), ("5", "sob"), ("6", "nd")]


class ScheduleTimesForm(forms.Form):
    """Dodawanie kilku godzin naraz, np. „13:40, 15:45 17:50”."""

    times = forms.CharField(label="Godziny startu", help_text="Kilka godzin oddziel przecinkiem lub spacją, np. 13:40, 15:45")
    weekdays = forms.MultipleChoiceField(
        label="Dni tygodnia", choices=WEEKDAY_CHOICES, widget=forms.CheckboxSelectMultiple,
        initial=[c for c, _ in WEEKDAY_CHOICES],
    )

    def clean_times(self):
        from datetime import time

        result = []
        for raw in self.cleaned_data["times"].replace(",", " ").split():
            try:
                h, m = raw.split(":")
                t = time(int(h), int(m))
            except ValueError:
                raise forms.ValidationError(f"„{raw}” to nie jest godzina w formacie GG:MM.")
            if not settings.BOOKING_OPEN_HOUR <= t.hour <= settings.BOOKING_LAST_START_HOUR:
                raise forms.ValidationError(
                    f"{raw}: gry mogą startować między {settings.BOOKING_OPEN_HOUR}:00 a {settings.BOOKING_LAST_START_HOUR}:00."
                )
            result.append(t)
        if not result:
            raise forms.ValidationError("Podaj co najmniej jedną godzinę.")
        return result

    def save(self, room):
        days = "".join(sorted(self.cleaned_data["weekdays"]))
        created = 0
        for t in self.cleaned_data["times"]:
            _, was_created = RoomScheduleTime.objects.update_or_create(
                room=room, start_time=t, defaults={"weekdays": days}
            )
            created += was_created
        return created


class BranchSettingsForm(forms.ModelForm):
    booking_margin_hours = forms.DecimalField(
        label="Margines godzinowy [h]", min_value=0, max_value=72, decimal_places=2, localize=True,
        widget=forms.TextInput(attrs={"inputmode": "decimal"}),
        help_text="Np. 1,5 – klient nie zarezerwuje online gry, która zaczyna się za mniej niż 1,5 h. "
                  "Pracownik w panelu może.",
    )

    class Meta:
        model = BranchSettings
        fields = ["name", "booking_margin_hours"]
        labels = {"name": "Nazwa oddziału"}
