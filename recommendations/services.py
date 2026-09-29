from dataclasses import dataclass

import pandas as pd
from django.db.models import Case, IntegerField, Value, When
from django.db.models.functions import Length

from library.models import UserMovie
from movies.models import Movie


@dataclass(frozen=True)
class RecommendationItem:
    rank: int
    catalog_index: int
    title: str
    year: int | None
    genres: list
    directors: list
    raw_score: float | None
    display_match_score: int | None
    poster_url: str = ""

    @property
    def score(self):
        """Backward-compatible access to the untouched engine score."""
        return self.raw_score


def build_user_history(user):
    """Translate UserMovie rows into the engine's user-history contract."""
    rows = []
    interactions = UserMovie.objects.filter(user=user).select_related("movie")
    for interaction in interactions:
        rows.append(
            {
                "catalog_index": interaction.movie.catalog_index,
                "rating": float(interaction.rating) if interaction.rating is not None else None,
                "has_rating": interaction.rating is not None,
                "watched": interaction.watched,
                "in_watchlist": interaction.in_watchlist,
                "first_watched": interaction.first_watched,
                "last_watched": interaction.last_watched,
                "diary_entries": interaction.diary_entries,
                "rewatch_count": interaction.rewatch_count,
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "catalog_index",
            "rating",
            "has_rating",
            "watched",
            "in_watchlist",
            "first_watched",
            "last_watched",
            "diary_entries",
            "rewatch_count",
        ],
    )


def _user_movies_and_artifacts(user):
    from src.artifacts.loader import load_recommender_artifacts
    from src.artifacts.movies import build_user_movies, split_catalog_and_user_history
    from movies.catalog import catalog_lock, validate_database_catalog

    with catalog_lock():
        artifacts = load_recommender_artifacts()
        validate_database_catalog(artifacts)
        movies_catalog, _ = split_catalog_and_user_history(artifacts.movies)
        user_movies = build_user_movies(movies_catalog, build_user_history(user))
    return user_movies, artifacts


def _as_list(value):
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item and not pd.isna(item)]


def _optional_year(value, fallback=None):
    if value is None or pd.isna(value):
        return fallback
    return int(value)


def _optional_score(value):
    if value is None or pd.isna(value):
        return None
    return float(value)


def normalize_display_match_scores(raw_scores, *, minimum=80, maximum=95):
    """Map one returned recommendation set to a relative UI-only range."""
    numeric_scores = [score for score in raw_scores if score is not None]
    if not numeric_scores:
        return [None for _ in raw_scores]

    lowest = min(numeric_scores)
    highest = max(numeric_scores)
    if highest == lowest:
        return [85 if score is not None else None for score in raw_scores]

    spread = highest - lowest
    return [
        None
        if score is None
        else int(round(minimum + (maximum - minimum) * ((score - lowest) / spread)))
        for score in raw_scores
    ]


def _recommendation_items(results, score_column):
    """Keep engine order/scores; hydrate current display data in one DB query."""
    result_rows = list(results.iterrows())
    raw_scores = [_optional_score(result.get(score_column)) for _, result in result_rows]
    display_scores = normalize_display_match_scores(raw_scores)
    catalog_indexes = [int(result["catalog_index"]) for _, result in result_rows]
    catalog_movies = {
        movie.catalog_index: movie
        for movie in Movie.objects.filter(catalog_index__in=catalog_indexes).only(
            "catalog_index",
            "title",
            "year",
            "poster_path",
        )
    }
    items = []
    for rank, ((_, result), raw_score, display_score) in enumerate(
        zip(result_rows, raw_scores, display_scores),
        start=1,
    ):
        catalog_index = int(result["catalog_index"])
        catalog_movie = catalog_movies.get(catalog_index)
        result_title = result.get("title")
        title = ""
        if result_title is not None and not pd.isna(result_title):
            title = str(result_title).strip()
        if catalog_movie:
            title = catalog_movie.title

        items.append(
            RecommendationItem(
                rank=rank,
                catalog_index=catalog_index,
                title=title or "Untitled movie",
                year=catalog_movie.year if catalog_movie else _optional_year(result.get("year")),
                genres=_as_list(result.get("genres")),
                directors=_as_list(result.get("directors")),
                raw_score=raw_score,
                display_match_score=display_score,
                poster_url=(
                    catalog_movie.get_poster_url(size="w185")
                    if catalog_movie
                    else ""
                ),
            )
        )
    return items


def get_top_recommendations(user, n=10):
    """Return V1's metadata-matrix recommendations without changing scoring."""
    from src.engine.profile import build_user_preference_vector
    from src.engine.recommender import recommend_for_user

    user_movies, artifacts = _user_movies_and_artifacts(user)
    user_vector = build_user_preference_vector(
        user_movies,
        artifacts.metadata_matrix,
    )
    results = recommend_for_user(
        user_movies,
        artifacts.metadata_matrix,
        user_vector,
        n=n,
    )
    return _recommendation_items(results, "preference_score")


def get_more_like_this(user, seed_movie, n=10):
    """Return contextual 80/20 recommendations using the existing engine."""
    from src.engine.contextual import recommend_more_like_this
    from src.engine.profile import build_user_preference_vector

    user_movies, artifacts = _user_movies_and_artifacts(user)
    contextual_user_vector = build_user_preference_vector(
        user_movies,
        artifacts.contextual_matrix,
    )
    seed_row = artifacts.movies.iloc[seed_movie.catalog_index]
    seed_title = str(seed_row["title"])
    engine_movies = user_movies

    # The engine's public V1 API accepts a title. Give the selected catalog row
    # a unique internal title so remakes with identical titles still seed the
    # correct matrix row. Feature vectors and scoring remain untouched.
    if int((user_movies["title"] == seed_title).sum()) > 1:
        seed_title = f"{seed_title} [catalog:{seed_movie.catalog_index}]"
        engine_movies = user_movies.copy()
        title_column = engine_movies.columns.get_loc("title")
        engine_movies.iloc[seed_movie.catalog_index, title_column] = seed_title

    results = recommend_more_like_this(
        seed_title,
        engine_movies,
        artifacts.contextual_matrix,
        contextual_user_vector,
        n=n,
    )
    return _recommendation_items(results, "contextual_score")


def search_catalog(query, limit=10):
    """Autocomplete reads current Movie rows only; never load artifacts or TMDB."""
    query = " ".join(str(query or "").split())[:300]
    if len(query) < 2:
        return Movie.objects.none()

    limit = min(max(int(limit), 1), 10)
    return (
        Movie.objects.filter(title__icontains=query)
        .only("catalog_index", "tmdb_id", "title", "year", "poster_path", "genres")
        .annotate(
            match_priority=Case(
                When(title__iexact=query, then=Value(0)),
                When(title__istartswith=query, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
            title_length=Length("title"),
        )
        .order_by("match_priority", "title_length", "title", "year")[:limit]
    )
