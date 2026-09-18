from django.contrib import admin

from .models import ImportJob


@admin.register(ImportJob)
class ImportJobAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "status",
        "matched_count",
        "expanded_count",
        "unresolved_count",
        "created_at",
    )

    search_fields = (
        "user__username",
    )

    list_filter = (
        "status",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )