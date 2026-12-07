from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import function_views, views

router = DefaultRouter()
router.register("tags", views.TagViewSet, basename="tag")
router.register("rooms", views.RoomViewSet, basename="room")
router.register("slots", views.TimeSlotViewSet, basename="slot")
router.register("bookings", views.BookingViewSet, basename="booking")
router.register("reviews", views.ReviewViewSet, basename="review")

urlpatterns = [
    path("me/", views.MeView.as_view(), name="me"),
    path("register/", views.RegisterView.as_view(), name="register"),
    path("stats/", views.StatsView.as_view(), name="stats"),
        path("fv/rooms/", function_views.room_list, name="fv-room-list"),
    path("fv/rooms/<int:pk>/", function_views.room_detail, name="fv-room-detail"),
    path("fv/bookings/", function_views.booking_list, name="fv-booking-list"),
    path("fv/bookings/<int:pk>/", function_views.booking_detail, name="fv-booking-detail"),
    path("", include(router.urls)),
]
