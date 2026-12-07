from django.contrib import admin
from django.urls import include, path
from drf_spectacular.utils import extend_schema, extend_schema_view
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

token_obtain = extend_schema_view(post=extend_schema(tags=["Konto"], summary="Logowanie – para tokenów JWT"))(
    TokenObtainPairView
)
token_refresh = extend_schema_view(post=extend_schema(tags=["Konto"], summary="Odświeżenie tokenu access"))(
    TokenRefreshView
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/token/", token_obtain.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", token_refresh.as_view(), name="token_refresh"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
    path("api/", include("bookings.urls")),
    path("panel/", include("bookings.panel_urls")),  # panel pracownika
    path("widget/", include("bookings.widget_urls")),  # widżet rezerwacji do osadzenia na stronie firmy
    path("", include("bookings.web_urls")),  # strona WWW dla klientów
]
