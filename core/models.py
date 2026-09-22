from django.db import models


class RateLimitBucket(models.Model):
    """A shared, anonymous fixed-window abuse counter."""

    key = models.CharField(max_length=64, primary_key=True)
    scope = models.CharField(max_length=40, db_index=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["expires_at"]

    def __str__(self):
        return f"{self.scope} counter expiring {self.expires_at.isoformat()}"
