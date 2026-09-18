from django.db import models

from .presentation import movie_poster_url


class Movie(models.Model):
    tmdb_id = models.PositiveIntegerField(
        unique=True,
        null=True,
        blank=True,
    )

    catalog_index = models.PositiveIntegerField(
        unique=True,
        db_index=True,
    )

    title = models.CharField(
        max_length=300,
    )

    original_title = models.CharField(
        max_length=300,
        blank=True,
        default="",
    )

    year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        db_index=True,
    )

    release_date = models.DateField(
        null=True,
        blank=True,
    )

    overview = models.TextField(
        blank=True,
        default="",
    )

    tagline = models.TextField(
        blank=True,
        default="",
    )

    genres = models.JSONField(
        default=list,
        blank=True,
    )

    keywords = models.JSONField(
        default=list,
        blank=True,
    )

    directors = models.JSONField(
        default=list,
        blank=True,
    )

    cast = models.JSONField(
        default=list,
        blank=True,
    )

    runtime = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    original_language = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )

    poster_path = models.CharField(
        max_length=500,
        blank=True,
        default="",
    )

    backdrop_path = models.CharField(
        max_length=500,
        blank=True,
        default="",
    )

    imdb_id = models.CharField(
        max_length=30,
        blank=True,
        default="",
    )

    vote_average = models.FloatField(
        null=True,
        blank=True,
    )

    vote_count = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    popularity = models.FloatField(
        null=True,
        blank=True,
    )

    catalog_source = models.CharField(
        max_length=50,
        blank=True,
        default="base",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["catalog_index"]

    def __str__(self):
        if self.year:
            return f"{self.title} ({self.year})"

        return self.title

    def get_poster_url(self, *, size="w342"):
        return movie_poster_url(self.poster_path, size=size)

    @property
    def poster_url(self):
        return self.get_poster_url()
