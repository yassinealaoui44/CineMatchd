from django.contrib import admin

from .models import UserMovie


@admin.register(UserMovie)
class UserMovieAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "movie",
        "rating",
        "watched",
        "in_watchlist",
        "updated_at",
    )

    search_fields = (
        "user__username",
        "movie__title",
    )

    list_filter = (
        "watched",
        "in_watchlist",
        "rating",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )