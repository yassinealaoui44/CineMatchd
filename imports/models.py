from django.conf import settings
from django.db import models


class ImportJob(models.Model):

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="import_jobs",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    matched_count = models.PositiveIntegerField(
        default=0,
    )

    expanded_count = models.PositiveIntegerField(
        default=0,
    )

    unresolved_count = models.PositiveIntegerField(
        default=0,
    )

    error_message = models.TextField(
        blank=True,
        default="",
    )

    started_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["-created_at"]

        indexes = [
            models.Index(
                fields=["user", "status"],
                name="user_import_status_idx",
            ),
            models.Index(
                fields=["user", "-created_at"],
                name="user_import_date_idx",
            ),
        ]

    @property
    def total_processed(self):
        return (
            self.matched_count
            + self.expanded_count
            + self.unresolved_count
        )

    def __str__(self):
        return (
            f"Import #{self.pk} - "
            f"{self.user} - "
            f"{self.status}"
        )