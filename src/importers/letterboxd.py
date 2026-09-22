from pathlib import Path
from contextlib import nullcontext
import re
import unicodedata

import numpy as np
import pandas as pd


def normalize_title(title):
    """
    Convert a movie title into a stable form
    used for matching.
    """

    if pd.isna(title):
        return ""

    title = str(title).lower().strip()

    # Remove accents
    title = unicodedata.normalize(
        "NFKD",
        title
    )

    title = "".join(
        char
        for char in title
        if not unicodedata.combining(char)
    )

    # Remove punctuation / spaces
    title = re.sub(
        r"[^a-z0-9]+",
        "",
        title
    )

    return title


def build_movie_key(title, year):
    """
    Create the identifier used to match
    Letterboxd movies with the CineMatch catalog.
    """

    normalized_title = normalize_title(
        title
    )

    if pd.isna(year):
        normalized_year = ""
    else:
        normalized_year = str(
            int(float(year))
        )

    return (
        f"{normalized_title}_{normalized_year}"
    )

def load_optional_csv(
    export_directory,
    filename
):
    """
    Load a Letterboxd CSV if it exists.

    If it doesn't exist, return an empty
    DataFrame instead of crashing.
    """

    filepath = (
        Path(export_directory)
        / filename
    )

    if not filepath.exists():
        return pd.DataFrame()

    return pd.read_csv(filepath)

def _combine_letterboxd_interactions(ratings, watched, watchlist, diary):
    interactions = {}
    if not ratings.empty:

        for _, row in ratings.iterrows():

            movie_key = build_movie_key(
                row["Name"],
                row["Year"]
            )

            interactions.setdefault(
                movie_key,
                {
                    "movie_key": movie_key,
                    "title": row["Name"],
                    "year": row["Year"],
                    "rating": np.nan,
                    "has_rating": False,
                    "watched": False,
                    "in_watchlist": False
                }
            )

            interactions[
                movie_key
            ]["rating"] = row["Rating"]

            interactions[
                movie_key
            ]["has_rating"] = True

            interactions[
                movie_key
            ]["watched"] = True
    if not watched.empty:

        for _, row in watched.iterrows():

            movie_key = build_movie_key(
                row["Name"],
                row["Year"]
            )

            interactions.setdefault(
                movie_key,
                {
                    "movie_key": movie_key,
                    "title": row["Name"],
                    "year": row["Year"],
                    "rating": np.nan,
                    "has_rating": False,
                    "watched": False,
                    "in_watchlist": False
                }
            )

            interactions[
                movie_key
            ]["watched"] = True
    if not watchlist.empty:

        for _, row in watchlist.iterrows():

            movie_key = build_movie_key(
                row["Name"],
                row["Year"]
            )

            interactions.setdefault(
                movie_key,
                {
                    "movie_key": movie_key,
                    "title": row["Name"],
                    "year": row["Year"],
                    "rating": np.nan,
                    "has_rating": False,
                    "watched": False,
                    "in_watchlist": False
                }
            )

            interactions[
                movie_key
            ]["in_watchlist"] = True
    if not diary.empty:

        for _, row in diary.iterrows():

            movie_key = build_movie_key(
                row["Name"],
                row["Year"]
            )

            interactions.setdefault(
                movie_key,
                {
                    "movie_key": movie_key,
                    "title": row["Name"],
                    "year": row["Year"],
                    "rating": np.nan,
                    "has_rating": False,
                    "watched": False,
                    "in_watchlist": False
                }
            )

            interactions[
                movie_key
            ]["watched"] = True
    return pd.DataFrame(
        interactions.values(),
        columns=["movie_key", "title", "year", "rating", "has_rating", "watched", "in_watchlist"],
    )


def load_letterboxd_interactions(export_directory, performance=None):
    csv_timer = performance.stage("csv_parsing") if performance else nullcontext()
    with csv_timer:
        ratings = load_optional_csv(export_directory, "ratings.csv")
        watched = load_optional_csv(export_directory, "watched.csv")
        watchlist = load_optional_csv(export_directory, "watchlist.csv")
        diary = load_optional_csv(export_directory, "diary.csv")
    normalization_timer = (
        performance.stage("normalization") if performance else nullcontext()
    )
    with normalization_timer:
        return _combine_letterboxd_interactions(ratings, watched, watchlist, diary)


def match_interactions_to_catalog(
    interactions,
    movies_catalog,
    performance=None,
):
    catalog = movies_catalog.copy()
    normalization_timer = (
        performance.stage("normalization") if performance else nullcontext()
    )
    with normalization_timer:
        catalog["movie_key"] = [
            build_movie_key(title, year)
            for title, year in zip(catalog["title"], catalog["year"])
        ]
    matching_timer = (
        performance.stage("catalog_matching") if performance else nullcontext()
    )
    with matching_timer:
        matched = interactions.merge(
            catalog[["catalog_index", "movie_key"]],
            on="movie_key",
            how="left",
        )

    unmatched_movies = (
        matched[
            matched["catalog_index"].isna()
        ][
            [
                "movie_key",
                "title",
                "year",
                "rating",
                "has_rating",
                "watched",
                "in_watchlist"
            ]
        ]
        .copy()
        .reset_index(drop=True)
    )

    user_history = (
        matched[
            matched["catalog_index"].notna()
        ][
            [
                "catalog_index",
                "rating",
                "has_rating",
                "watched",
                "in_watchlist"
            ]
        ]
        .copy()
    )

    user_history["catalog_index"] = (
        user_history["catalog_index"]
        .astype(int)
    )

    user_history = (
        user_history
        .drop_duplicates(
            subset="catalog_index"
        )
        .reset_index(drop=True)
    )

    return user_history, unmatched_movies
def import_letterboxd_user(
    export_directory,
    movies_catalog,
    performance=None,
):
    interactions = (
        load_letterboxd_interactions(
            export_directory,
            performance=performance,
        )
    )

    user_history, unmatched_movies = (
        match_interactions_to_catalog(
            interactions,
            movies_catalog,
            performance=performance,
        )
    )

    return (
        user_history,
        unmatched_movies
    )
