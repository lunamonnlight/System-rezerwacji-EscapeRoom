from django.urls import path

from . import panel_views as v

app_name = "panel"

urlpatterns = [
    path("", v.dashboard, name="dashboard"),
    path("kalendarz/", v.calendar, name="calendar"),
    path("terminy/<int:pk>/", v.slot_detail, name="slot-detail"),
    path("terminy/<int:pk>/blokada/", v.slot_toggle_block, name="slot-toggle-block"),
    path("harmonogram/", v.schedule, name="schedule"),
    path("harmonogram/<int:pk>/usun/", v.schedule_delete, name="schedule-delete"),
    path("harmonogram/generuj/", v.schedule_generate, name="schedule-generate"),
    path("widzet/", v.widget_code, name="widget"),
    path("rezerwacje/", v.booking_list, name="bookings"),
    path("rezerwacje/<int:pk>/<str:action>/", v.booking_action, name="booking-action"),
    path("opinie/", v.review_list, name="reviews"),
    path("opinie/<int:pk>/widocznosc/", v.review_toggle, name="review-toggle"),
    path("pokoje/", v.room_list, name="rooms"),
    path("ustawienia/", v.booking_settings, name="settings"),
]
