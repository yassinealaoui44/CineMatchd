import math
import time

from django.core.management.base import BaseCommand, CommandError

from movies.models import Movie
from movies.posters import missing_poster_movies, repair_movie_poster
from movies.presentation import normalized_poster_path
from src.catalog.tmdb import TMDBClient


class Command(BaseCommand):
    help = "Repair missing/invalid posters without changing catalog rows or matrices."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Query TMDB and preview repairs without saving anything.")
        parser.add_argument("--limit", type=int, help="Inspect at most N incomplete movies (complete rows do not use the limit).")
        parser.add_argument("--only-missing", action="store_true", help="Compatibility flag: missing-only selection is now the default.")
        parser.add_argument("--include-invalid", action="store_true", help="Also inspect malformed nonempty paths; scans the metadata projection of the selected catalog.")
        parser.add_argument("--catalog-index", type=int, help="Inspect one catalog row.")
        parser.add_argument("--tmdb-id", type=int, help="Inspect the row with this existing TMDB ID.")
        parser.add_argument("--delay", type=float, default=0.25, help="Seconds between incomplete movies (default: 0.25). TMDB retry/backoff still applies.")

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit is not None and limit < 1:
            raise CommandError("--limit must be a positive integer.")
        if options["catalog_index"] is not None and options["catalog_index"] < 0:
            raise CommandError("--catalog-index must be nonnegative.")
        if options["tmdb_id"] is not None and options["tmdb_id"] < 1:
            raise CommandError("--tmdb-id must be a positive integer.")
        delay = options["delay"]
        if not math.isfinite(delay) or delay < 0:
            raise CommandError("--delay must be a finite nonnegative number.")

        movies = Movie.objects.all() if options["include_invalid"] else missing_poster_movies()
        movies = movies.order_by("catalog_index")
        for field in ("catalog_index", "tmdb_id"):
            if options[field] is not None:
                movies = movies.filter(**{field: options[field]})
        if limit is not None and not options["include_invalid"]:
            movies = movies[:limit]
        # Materialize only missing rows' small metadata projection, avoiding a long-lived
        # database cursor/transaction while waiting for external API requests.
        movies = list(movies.only("catalog_index", "title", "year", "tmdb_id", "poster_path"))
        scanned = complete = attempted = recovered = by_id = resolved = unresolved = errors = 0
        tmdb_client = None
        dry_run = options["dry_run"]
        if dry_run:
            self.stdout.write("DRY RUN: TMDB reads only; proposed counts below. No database writes.")

        for movie in movies:
            if limit is not None and attempted >= limit:
                break
            scanned += 1
            description = f"[{movie.catalog_index}] {movie.title} ({movie.year or 'year unknown'}), TMDB {movie.tmdb_id or 'missing'}"
            if normalized_poster_path(movie.poster_path):
                complete += 1
                if options["verbosity"] >= 1 and not options["only_missing"]:
                    self.stdout.write(f"{description}: already complete")
                continue

            if options["verbosity"] >= 1:
                self.stdout.write(f"Inspecting {description}")
            if attempted:
                time.sleep(delay)
            attempted += 1
            if tmdb_client is None:
                try:
                    tmdb_client = TMDBClient()
                except Exception as error:
                    raise CommandError(f"Cannot initialize TMDB client ({type(error).__name__}); check TMDB credentials.") from None
            had_id = movie.tmdb_id is not None
            result = repair_movie_poster(movie, tmdb_client=tmdb_client, dry_run=dry_run)
            recovered += int(result.poster_recovered)
            by_id += int(result.poster_recovered and had_id)
            resolved += int(result.tmdb_id_resolved)
            errors += int(result.status == "error")
            unresolved += int(result.status == "unresolved")
            if result.status == "error":
                self.stderr.write(f"{description}: {result.error}")
            elif options["verbosity"] >= 1:
                action = "would repair" if dry_run else "repaired"
                if result.poster_recovered:
                    self.stdout.write(f"{description}: {action}; TMDB {result.tmdb_id}, poster {result.poster_path}")
                else:
                    self.stdout.write(f"{description}: unresolved; {result.reason}")

        self.stdout.write("\n=== POSTER BACKFILL RESULT ===")
        for label, value in (
            ("Scanned", scanned), ("Already complete", complete),
            ("Attempted", attempted),
            ("Posters proposed" if dry_run else "Posters repaired", recovered),
            ("Posters proposed from tmdb_id" if dry_run else "Poster repaired from tmdb_id", by_id),
            ("TMDB IDs proposed" if dry_run else "TMDB IDs resolved", resolved),
            ("Unresolved", unresolved), ("Errors", errors),
        ):
            self.stdout.write(f"{label}: {value}")
