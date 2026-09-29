import json

from django.core.management.base import BaseCommand, CommandError

from movies.models import Movie
from movies.posters import missing_poster_movies


class Command(BaseCommand):
    help = "Read-only poster diagnostics: database totals and missing rows. No TMDB or artifact access."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20)
        parser.add_argument("--catalog-index", type=int, nargs="+", help="Show these rows, including populated posters.")

    def handle(self, *args, **options):
        if options["limit"] < 1:
            raise CommandError("--limit must be a positive integer.")
        indexes = options["catalog_index"]
        if indexes and any(index < 0 for index in indexes):
            raise CommandError("--catalog-index must be nonnegative.")
        missing = missing_poster_movies()
        self.stdout.write(f"Total Movie rows: {Movie.objects.count()}")
        self.stdout.write(f"Missing posters: {missing.count()}")
        movies = Movie.objects.filter(catalog_index__in=indexes) if indexes else missing
        rows = movies.order_by("catalog_index").values(
            "catalog_index", "title", "year", "tmdb_id", "poster_path",
        )[:options["limit"]]
        for row in rows:
            self.stdout.write(json.dumps(row, ensure_ascii=False))
