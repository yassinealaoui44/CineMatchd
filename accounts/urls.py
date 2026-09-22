from django.urls import path
from django.contrib.auth import views as auth_views

from . import views


app_name = "accounts"


urlpatterns = [
    path(
        "login/",
        views.AbuseProtectedLoginView.as_view(),
        name="login",
    ),
    path(
        "logout/",
        auth_views.LogoutView.as_view(next_page="accounts:login"),
        name="logout",
    ),
    path("register/", views.register, name="register"),
    path("profile/", views.profile, name="profile"),
]
