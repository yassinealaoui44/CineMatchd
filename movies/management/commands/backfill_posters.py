from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from movies.models import Movie
from movies.posters import repair_movie_poster
from src.catalog.tmdb import TMDBClient


class Command(BaseCommand):
    help = "Recover missing Movie.poster_path values through the existing TMDB client."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            help="Process at most this many missing-poster movies.",
        )

    def handle(self, *args, **options):
        limit = options.get("limit")
        if limit is not None and limit < 1:
            raise CommandError("--limit must be a positive integer.")

        missing_movies = Movie.objects.filter(
            Q(poster_path="") | Q(poster_path__isnull=True)
        ).order_by("catalog_index")
        if limit is not None:
            missing_movies = missing_movies[:limit]

        movies_to_check = list(missing_movies)
        if not movies_to_check:
            self.stdout.write(self.style.SUCCESS("No missing posters found."))
            return

        try:
            tmdb_client = TMDBClient()
        except RuntimeError as error:
            raise CommandError(str(error)) from error

        recovered = 0
        tmdb_ids_resolved = 0
        errors = 0

        for movie in movies_to_check:
            catalog_index = movie.catalog_index
            result = repair_movie_poster(movie, tmdb_client=tmdb_client)
            if movie.catalog_index != catalog_index:
                raise CommandError(
                    f"catalog_index changed while repairing Movie {movie.pk}."
                )
            recovered += int(result.poster_recovered)
            tmdb_ids_resolved += int(result.tmdb_id_resolved)
            if result.status == "error":
                errors += 1
                self.stderr.write(
                    f"Movie {movie.pk} ({movie.title}): {result.error or 'TMDB lookup failed'}"
                )

        checked = len(movies_to_check)
        unresolved = checked - recovered
        self.stdout.write("")
        self.stdout.write("=== POSTER BACKFILL RESULT ===")
        self.stdout.write(f"Movies checked: {checked}")
        self.stdout.write(self.style.SUCCESS(f"Posters recovered: {recovered}"))
        self.stdout.write(f"TMDB IDs resolved: {tmdb_ids_resolved}")
        self.stdout.write(f"Still unresolved: {unresolved}")
        self.stdout.write(f"Lookup errors: {errors}")
