from django.contrib import admin

from .models import Movie


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = (
        "catalog_index",
        "title",
        "year",
        "tmdb_id",
        "catalog_source",
    )

    search_fields = (
        "title",
        "original_title",
        "tmdb_id",
    )

    list_filter = (
        "catalog_source",
        "original_language",
    )

    ordering = ("catalog_index",)

    readonly_fields = (
        "created_at",
        "updated_at",
    )