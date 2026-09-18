import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from django.core.management.base import (
    BaseCommand,
    CommandError,
)
from django.db import transaction

from movies.models import Movie

from src.artifacts.loader import (
    load_recommender_artifacts,
)


def optional_int(value):
    if value is None:
        return None

    if isinstance(
        value,
        (float, np.floating),
    ) and math.isnan(value):
        return None

    return int(value)


def optional_float(value):
    if value is None:
        return None

    if isinstance(
        value,
        (float, np.floating),
    ) and math.isnan(value):
        return None

    return float(value)


def optional_string(value):
    if value is None:
        return ""

    if isinstance(
        value,
        (float, np.floating),
    ) and math.isnan(value):
        return ""

    return str(value)


def safe_list(value):
    if isinstance(value, list):
        return value

    if isinstance(
        value,
        (tuple, np.ndarray),
    ):
        return list(value)

    return []


def optional_date(value):
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    try:
        parsed = pd.to_datetime(
            value,
            errors="coerce",
        )

        if pd.isna(parsed):
            return None

        return parsed.date()

    except Exception:
        return None


class Command(BaseCommand):
    help = (
        "Synchronize the CineMatchd ML catalog "
        "with the PostgreSQL Movie table."
    )

    def handle(self, *args, **options):

        self.stdout.write(
            "Loading CineMatchd artifacts..."
        )

        artifacts = (
            load_recommender_artifacts()
        )

        movies = (
            artifacts.movies
            .copy()
            .reset_index(drop=True)
        )

        metadata_matrix = (
            artifacts.metadata_matrix
        )

        contextual_matrix = (
            artifacts.contextual_matrix
        )

        catalog_size = len(movies)

        self.stdout.write(
            f"Catalog source: "
            f"{artifacts.source}"
        )

        self.stdout.write(
            f"Catalog movies: "
            f"{catalog_size}"
        )

        self.stdout.write(
            f"Metadata matrix: "
            f"{metadata_matrix.shape}"
        )

        self.stdout.write(
            f"Contextual matrix: "
            f"{contextual_matrix.shape}"
        )

        # ----------------------------------
        # 1. Validate matrix alignment
        # ----------------------------------

        if (
            metadata_matrix.shape[0]
            != catalog_size
        ):
            raise CommandError(
                "Metadata matrix row count "
                "does not match catalog size."
            )

        if (
            contextual_matrix.shape[0]
            != catalog_size
        ):
            raise CommandError(
                "Contextual matrix row count "
                "does not match catalog size."
            )

        # ----------------------------------
        # 2. Validate catalog_index
        # ----------------------------------

        if "catalog_index" not in movies.columns:
            raise CommandError(
                "Catalog has no catalog_index."
            )

        actual_indices = (
            movies["catalog_index"]
            .astype(int)
            .to_numpy()
        )

        expected_indices = np.arange(
            catalog_size
        )

        if not np.array_equal(
            actual_indices,
            expected_indices,
        ):
            raise CommandError(
                "catalog_index is not aligned "
                "with DataFrame/matrix row order."
            )

        # ----------------------------------
        # 3. Validate uniqueness
        # ----------------------------------

        if movies[
            "catalog_index"
        ].duplicated().any():
            raise CommandError(
                "Duplicate catalog_index found."
            )

        if "tmdb_id" in movies.columns:

            tmdb_ids = (
                pd.to_numeric(
                    movies["tmdb_id"],
                    errors="coerce",
                )
                .dropna()
                .astype(int)
            )

            if tmdb_ids.duplicated().any():
                raise CommandError(
                    "Duplicate TMDB ID found."
                )

        self.stdout.write(
            self.style.SUCCESS(
                "Artifact validation passed."
            )
        )

        created_count = 0
        updated_count = 0

        # ----------------------------------
        # 4. Synchronize PostgreSQL
        # ----------------------------------

        with transaction.atomic():

            for _, row in movies.iterrows():

                catalog_index = int(
                    row["catalog_index"]
                )

                defaults = {
                    "tmdb_id": optional_int(
                        row.get("tmdb_id")
                    ),

                    "title": optional_string(
                        row.get("title")
                    ),

                    "original_title":
                        optional_string(
                            row.get(
                                "original_title"
                            )
                        ),

                    "year": optional_int(
                        row.get("year")
                    ),

                    "release_date":
                        optional_date(
                            row.get(
                                "release_date"
                            )
                        ),

                    "overview":
                        optional_string(
                            row.get("overview")
                        ),

                    "tagline":
                        optional_string(
                            row.get("tagline")
                        ),

                    "genres": safe_list(
                        row.get("genres")
                    ),

                    "keywords": safe_list(
                        row.get("keywords")
                    ),

                    "directors": safe_list(
                        row.get("directors")
                    ),

                    "cast": safe_list(
                        row.get("cast")
                    ),

                    "runtime": optional_int(
                        row.get("runtime")
                    ),

                    "original_language":
                        optional_string(
                            row.get(
                                "original_language"
                            )
                        ),

                    "poster_path":
                        optional_string(
                            row.get(
                                "poster_path"
                            )
                        ),

                    "backdrop_path":
                        optional_string(
                            row.get(
                                "backdrop_path"
                            )
                        ),

                    "imdb_id":
                        optional_string(
                            row.get("imdb_id")
                        ),

                    "vote_average":
                        optional_float(
                            row.get(
                                "vote_average"
                            )
                        ),

                    "vote_count":
                        optional_int(
                            row.get("vote_count")
                        ),

                    "popularity":
                        optional_float(
                            row.get("popularity")
                        ),

                    "catalog_source":
                        optional_string(
                            row.get(
                                "catalog_source",
                                "base",
                            )
                        )
                        or "base",
                }

                movie, created = (
                    Movie.objects
                    .update_or_create(
                        catalog_index=
                            catalog_index,
                        defaults=defaults,
                    )
                )

                if created:
                    created_count += 1
                else:
                    updated_count += 1

        # ----------------------------------
        # 5. Verify database
        # ----------------------------------

        database_count = (
            Movie.objects.count()
        )

        self.stdout.write("")
        self.stdout.write(
            "=== SYNC RESULT ==="
        )

        self.stdout.write(
            f"Created: {created_count}"
        )

        self.stdout.write(
            f"Updated: {updated_count}"
        )

        self.stdout.write(
            f"Database movies: "
            f"{database_count}"
        )

        if database_count < catalog_size:
            raise CommandError(
                "Database contains fewer movies "
                "than the ML catalog."
            )

        self.stdout.write(
            self.style.SUCCESS(
                "CineMatchd catalog "
                "synchronized successfully."
            )
        )