from django.contrib.auth import views as auth_views
from django.urls import path

from . import web_views

app_name = "web"

urlpatterns = [
    path("", web_views.home, name="home"),
    path("pokoje/<int:pk>/", web_views.room_detail, name="room-detail"),
    path("cennik/", web_views.pricing, name="pricing"),
    path("rezerwuj/<int:slot_id>/", web_views.booking_create, name="booking-create"),
    path("moje-rezerwacje/", web_views.my_bookings, name="my-bookings"),
    path("moje-rezerwacje/<int:pk>/anuluj/", web_views.booking_cancel, name="booking-cancel"),
    path("logowanie/", auth_views.LoginView.as_view(template_name="bookings/login.html"), name="login"),
    path("wyloguj/", auth_views.LogoutView.as_view(), name="logout"),
    path("rejestracja/", web_views.register, name="register"),
    path("polityka-prywatnosci/", web_views.privacy_policy, name="privacy"),
]
