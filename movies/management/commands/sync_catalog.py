import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from django.core.management.base import (
    BaseCommand,
    CommandError,
)
from movies.presentation import normalized_poster_path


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


def movie_defaults(row):
    return {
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
            normalized_poster_path(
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


class Command(BaseCommand):
    help = "Safely synchronize missing catalog rows without rewriting existing identities."

    def handle(self, *args, **options):
        from movies.catalog import bootstrap_catalog

        try:
            count = bootstrap_catalog(recover_append_only=True)
        except Exception as error:
            from movies.catalog import CatalogConsistencyError
            from src.artifacts.storage import ArtifactStorageError
            message = str(error) if isinstance(error, (CatalogConsistencyError, ArtifactStorageError)) else type(error).__name__
            raise CommandError(f"Catalog sync failed: {message}") from None
        self.stdout.write(self.style.SUCCESS(f"Catalog aligned: {count} movies."))
