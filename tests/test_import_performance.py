from time import sleep
from threading import Lock
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from imports.services import _persist_user_history
from library.models import UserMovie
from movies.models import Movie
from src.artifacts.store import load_current_catalog_snapshot, save_catalog_snapshot
from src.catalog.expansion import append_movie_to_catalog, append_movies_to_catalog
from src.engine.profile import build_user_preference_vector
from src.engine.recommender import recommend_for_user
from src.importers import letterboxd
from src.services.import_service import resolve_unmatched_movies


def resolved_movie(number, *, represented=True):
    return {
        "tmdb_id": 10_000 + number,
        "title": f"New Film {number}",
        "year": 2024,
        "genres": ["Drama"] if represented else [],
        "keywords": ["Family"] if represented else [],
        "directors": [],
        "cast": [],
    }


class DeterministicTMDB:
    def __init__(self, *, fail=None, delay=0):
        self.fail = fail
        self.delay = delay
        self.calls = []

    def resolve_and_fetch(self, title, year=None):
        self.calls.append((title, year))
        if self.delay:
            sleep(self.delay)
        number = int(title.rsplit(" ", 1)[-1])
        if number == self.fail:
            raise RuntimeError("private upstream failure")
        return resolved_movie(number)


def unmatched_rows(count):
    return pd.DataFrame([
        {
            "title": f"New Film {index}",
            "year": 2024,
            "rating": np.nan,
            "has_rating": False,
            "watched": True,
            "in_watchlist": False,
        }
        for index in range(count)
    ])


def test_duplicate_identity_is_resolved_once_and_flags_are_combined(
    small_artifacts, tmp_path,
):
    client = DeterministicTMDB()
    unmatched = pd.DataFrame([
        {"title": "New Film 1", "year": 2024, "watched": True, "in_watchlist": False},
        {"title": "New Film 1", "year": 2024, "watched": False, "in_watchlist": True},
    ])
    result = resolve_unmatched_movies(
        pd.DataFrame(), unmatched, small_artifacts, client, tmp_path,
    )
    assert client.calls == [("New Film 1", 2024)]
    assert len(result.expanded_movies) == len(result.user_history) == 1
    row = result.user_history.iloc[0]
    assert bool(row.watched) and bool(row.in_watchlist)


def test_catalog_matching_builds_one_linear_lookup(monkeypatch, small_artifacts):
    interactions = pd.DataFrame([
        {
            "movie_key": letterboxd.build_movie_key(row.title, row.year),
            "title": row.title,
            "year": row.year,
            "rating": 4.0,
            "has_rating": True,
            "watched": True,
            "in_watchlist": False,
        }
        for row in small_artifacts.movies.itertuples()
    ])
    original = letterboxd.build_movie_key
    calls = 0

    def counting_key(*args):
        nonlocal calls
        calls += 1
        return original(*args)

    monkeypatch.setattr(letterboxd, "build_movie_key", counting_key)
    matched, unmatched = letterboxd.match_interactions_to_catalog(
        interactions, small_artifacts.movies,
    )
    assert calls == len(small_artifacts.movies)
    assert len(matched) == len(interactions)
    assert unmatched.empty


def test_many_movies_use_one_batch_two_stacks_and_one_reloadable_snapshot(
    small_artifacts, tmp_path,
):
    client = DeterministicTMDB()
    with patch(
        "src.services.import_service.save_catalog_snapshot",
        wraps=save_catalog_snapshot,
    ) as publish, patch(
        "src.catalog.expansion.vstack",
        wraps=__import__("scipy.sparse", fromlist=["vstack"]).vstack,
    ) as stack:
        result = resolve_unmatched_movies(
            pd.DataFrame(), unmatched_rows(25), small_artifacts, client, tmp_path,
        )

    assert publish.call_count == 1
    assert stack.call_count == 2
    assert result.expanded_movies.catalog_index.tolist() == list(range(14, 39))
    reloaded = load_current_catalog_snapshot(tmp_path, small_artifacts.feature_names)
    assert reloaded.movies.catalog_index.tolist() == list(range(39))
    assert reloaded.metadata_matrix.shape == reloaded.contextual_matrix.shape == (39, 4)


def test_partial_tmdb_failure_does_not_block_other_resolutions(
    small_artifacts, tmp_path,
):
    result = resolve_unmatched_movies(
        pd.DataFrame(), unmatched_rows(5), small_artifacts,
        DeterministicTMDB(fail=2), tmp_path,
    )
    assert result.expanded_movies.tmdb_id.tolist() == [10_000, 10_001, 10_003, 10_004]
    assert result.unresolved_movies.unresolved_reason.tolist() == ["tmdb_error"]
    assert result.final_catalog_size == 18


def test_tmdb_concurrency_is_bounded_and_final_order_is_deterministic(
    small_artifacts, tmp_path,
):
    class TrackingTMDB(DeterministicTMDB):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.maximum_active = 0
            self.lock = Lock()

        def resolve_and_fetch(self, title, year=None):
            with self.lock:
                self.active += 1
                self.maximum_active = max(self.maximum_active, self.active)
            try:
                sleep(0.01)
                return super().resolve_and_fetch(title, year)
            finally:
                with self.lock:
                    self.active -= 1

    client = TrackingTMDB()
    result = resolve_unmatched_movies(
        pd.DataFrame(), unmatched_rows(20), small_artifacts, client, tmp_path,
    )
    assert 1 < client.maximum_active <= 4
    assert result.expanded_movies.tmdb_id.tolist() == list(range(10_000, 10_020))


def test_batch_publication_failure_does_not_mutate_input_artifacts(
    small_artifacts, tmp_path,
):
    with patch(
        "src.services.import_service.save_catalog_snapshot",
        side_effect=OSError("simulated snapshot failure"),
    ), pytest.raises(OSError, match="snapshot failure"):
        resolve_unmatched_movies(
            pd.DataFrame(), unmatched_rows(4), small_artifacts,
            DeterministicTMDB(), tmp_path,
        )
    assert len(small_artifacts.movies) == 14
    assert small_artifacts.metadata_matrix.shape == (14, 4)
    assert not (tmp_path / "CURRENT").exists()


def test_batch_vectors_preserve_sequential_recommendation_output(small_artifacts):
    additions = [resolved_movie(index) for index in range(5)]
    sequential = small_artifacts
    for movie in additions:
        step = append_movie_to_catalog(
            sequential.movies, sequential.metadata_matrix,
            sequential.contextual_matrix, sequential.vectorizer,
            sequential.feature_names, movie,
        )
        sequential = type(small_artifacts)(
            step.movies, step.metadata_matrix, step.contextual_matrix,
            small_artifacts.vectorizer, small_artifacts.feature_names, "test",
        )
    batch = append_movies_to_catalog(
        small_artifacts.movies, small_artifacts.metadata_matrix,
        small_artifacts.contextual_matrix, small_artifacts.vectorizer,
        small_artifacts.feature_names, additions,
    )
    assert (sequential.metadata_matrix != batch.metadata_matrix).nnz == 0
    assert (sequential.contextual_matrix != batch.contextual_matrix).nnz == 0

    def ranking(movies, matrix):
        view = movies.copy()
        view["watched"] = False
        view["in_watchlist"] = False
        view["has_rating"] = False
        view["rating"] = np.nan
        view.loc[0, ["watched", "has_rating", "rating"]] = [True, True, 5.0]
        profile = build_user_preference_vector(view, matrix)
        result = recommend_for_user(view, matrix, profile, n=10)
        return result.catalog_index.tolist(), result.preference_score.to_numpy()

    sequential_indices, sequential_scores = ranking(
        sequential.movies, sequential.metadata_matrix,
    )
    batch_indices, batch_scores = ranking(batch.movies, batch.metadata_matrix)
    assert sequential_indices == batch_indices
    np.testing.assert_allclose(sequential_scores, batch_scores, rtol=0, atol=0)


@pytest.mark.django_db
def test_user_movie_persistence_is_batched_and_reimport_updates_in_place(
    django_user_model, django_assert_max_num_queries,
):
    user = django_user_model.objects.create_user(username="bulk-import")
    movies = Movie.objects.bulk_create([
        Movie(catalog_index=index, tmdb_id=20_000 + index, title=f"Film {index}")
        for index in range(200)
    ])
    history = pd.DataFrame([
        {
            "catalog_index": movie.catalog_index,
            "rating": 4.0,
            "has_rating": True,
            "watched": True,
            "in_watchlist": False,
        }
        for movie in movies
    ])
    with django_assert_max_num_queries(12):
        assert _persist_user_history(user, history) == 200
    identities = dict(UserMovie.objects.values_list("movie_id", "pk"))
    history["rating"] = 4.5
    with django_assert_max_num_queries(12):
        assert _persist_user_history(user, history) == 200
    assert UserMovie.objects.count() == 200
    assert dict(UserMovie.objects.values_list("movie_id", "pk")) == identities
    assert set(UserMovie.objects.values_list("rating", flat=True)) == {4.5}
