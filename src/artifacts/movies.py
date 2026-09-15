import numpy as np


def split_catalog_and_user_history(movies):

    movies = movies.copy()

    movies["catalog_index"] = np.arange(
        len(movies)
    )

    user_columns = [
        "rating",
        "has_rating",
        "watched",
        "in_watchlist",
        "first_watched",
        "last_watched",
        "diary_entries",
        "rewatch_count"
    ]

    user_columns = [
        column
        for column in user_columns
        if column in movies.columns
    ]

    catalog_columns = [
        column
        for column in movies.columns
        if column not in user_columns
    ]

    movies_catalog = movies[
        catalog_columns
    ].copy()

    user_history = movies[
        ["catalog_index"] + user_columns
    ].copy()

    return movies_catalog, user_history


def build_user_movies(
    movies_catalog,
    user_history
):

    user_movies = movies_catalog.merge(
        user_history,
        on="catalog_index",
        how="left"
    )

    user_movies = (
        user_movies
        .sort_values("catalog_index")
        .reset_index(drop=True)
    )

    boolean_columns = [
        "watched",
        "has_rating",
        "in_watchlist"
    ]

    for column in boolean_columns:

        if column in user_movies.columns:

            user_movies[column] = (
                user_movies[column]
                .fillna(False)
                .astype(bool)
            )

    return user_movies