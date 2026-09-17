from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import Q


class UserMovie(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="movie_interactions",
    )

    movie = models.ForeignKey(
        "movies.Movie",
        on_delete=models.CASCADE,
        related_name="user_interactions",
    )

    rating = models.DecimalField(
        max_digits=2,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[
            MinValueValidator(0.5),
            MaxValueValidator(5.0),
        ],
    )

    watched = models.BooleanField(
        default=False,
    )

    in_watchlist = models.BooleanField(
        default=False,
    )

    first_watched = models.DateField(
        null=True,
        blank=True,
    )

    last_watched = models.DateField(
        null=True,
        blank=True,
    )

    diary_entries = models.PositiveIntegerField(
        default=0,
    )

    rewatch_count = models.PositiveIntegerField(
        default=0,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "movie"],
                name="unique_user_movie",
            ),

            models.CheckConstraint(
                condition=(
                    Q(rating__isnull=True)
                    | Q(
                        rating__gte=0.5,
                        rating__lte=5.0,
                    )
                ),
                name="valid_movie_rating",
            ),
        ]

        indexes = [
            models.Index(
                fields=["user", "watched"],
                name="user_watched_idx",
            ),

            models.Index(
                fields=["user", "in_watchlist"],
                name="user_watchlist_idx",
            ),

            models.Index(
                fields=["user", "rating"],
                name="user_rating_idx",
            ),
        ]

    @property
    def has_rating(self):
        return self.rating is not None

    def __str__(self):
        return (
            f"{self.user} → "
            f"{self.movie}"
        )