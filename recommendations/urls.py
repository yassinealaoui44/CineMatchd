from django.urls import path

from . import views


app_name = "recommendations"


urlpatterns = [
    path("top-10/", views.top_ten, name="top_ten"),
    path("more-like-this/", views.more_like_this, name="more_like_this"),
    path("movie-search/", views.movie_autocomplete, name="movie_autocomplete"),
]
