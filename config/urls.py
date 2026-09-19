from django.contrib import admin
from django.urls import include, path
from core.views import health


urlpatterns = [
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("movies/", include("movies.urls")),
    path("library/", include("library.urls")),
    path("import/", include("imports.urls")),
    path(
        "recommendations/",
        include("recommendations.urls"),
    ),
]
