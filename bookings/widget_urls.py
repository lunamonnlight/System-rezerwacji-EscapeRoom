from django.urls import path

from . import widget_views as v

app_name = "widget"

urlpatterns = [
    path("", v.home, name="home"),
    path("termin/<int:slot_id>/", v.book, name="book"),
    path("gotowe/<int:pk>/", v.done, name="done"),
    path("embed.js", v.embed_js, name="embed"),
]
