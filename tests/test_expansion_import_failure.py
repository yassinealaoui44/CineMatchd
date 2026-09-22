"""Synthetic coverage for TMDB metadata outside the fixed vocabulary."""
from unittest.mock import Mock, patch
import logging

import pandas as pd
import pytest

from src.artifacts.store import load_current_catalog_snapshot
from src.services.import_service import resolve_unmatched_movies
from config.logging import SafeFormatter


def unknown_features_movie():
    return {
        "tmdb_id": 900, "title": "Unrepresented Film", "year": 2024,
        "genres": [], "keywords": [],
        "directors": ["Unrepresented Director"], "cast": ["Unrepresented Actor"],
    }


@pytest.mark.parametrize("empty_metadata", [False, True])
def test_unrepresented_metadata_remains_unresolved_and_next_movie_expands(
    small_artifacts, tmp_path, empty_metadata,
):
    unavailable = unknown_features_movie()
    if empty_metadata:
        unavailable.update(directors=[], cast=[])
    new_movie = dict(unavailable, tmdb_id=901, title="Represented Film", genres=["Drama"])
    client = Mock()
    client.resolve_and_fetch.side_effect = [unavailable, new_movie]
    unmatched = pd.DataFrame([
        {"title": movie["title"], "year": 2024, "watched": True}
        for movie in (unavailable, new_movie)
    ])
    with patch.object(small_artifacts.vectorizer, "fit", side_effect=AssertionError("No refit")), \
         patch.object(small_artifacts.vectorizer, "fit_transform", side_effect=AssertionError("No refit")):
        result = resolve_unmatched_movies(pd.DataFrame(), unmatched, small_artifacts, client, tmp_path)

    assert result.unresolved_movies.unresolved_reason.tolist() == ["no_known_metadata_features"]
    assert result.user_history.catalog_index.tolist() == [14]
    assert result.expanded_movies.tmdb_id.tolist() == [901]
    assert (result.initial_catalog_size, result.final_catalog_size) == (14, 15)
    saved = load_current_catalog_snapshot(tmp_path, small_artifacts.feature_names)
    assert saved.movies.catalog_index.tolist() == list(range(15))
    assert saved.movies.iloc[14].tmdb_id == 901
    assert saved.metadata_matrix.shape == saved.contextual_matrix.shape == (15, 4)
    assert (saved.metadata_matrix[:14] != small_artifacts.metadata_matrix).nnz == 0
    assert (saved.contextual_matrix[:14] != small_artifacts.contextual_matrix).nnz == 0
    assert len(small_artifacts.movies) == 14


def test_only_unrepresented_movies_does_not_publish(small_artifacts, tmp_path):
    client = Mock()
    client.resolve_and_fetch.return_value = unknown_features_movie()
    with patch("src.services.import_service.save_catalog_snapshot") as publish:
        result = resolve_unmatched_movies(
            pd.DataFrame(), pd.DataFrame([{"title": "Unrepresented Film", "year": 2024}]),
            small_artifacts, client, tmp_path,
        )
    publish.assert_not_called()
    assert result.final_catalog_size == result.initial_catalog_size == 14
    assert result.user_history.empty and result.expanded_movies.empty
    assert len(result.unresolved_movies) == 1


@pytest.mark.parametrize("fatal", [False, True])
def test_expansion_logs_safe_message_identity_stage_and_location(
    small_artifacts, tmp_path, caplog, fatal,
):
    movie = unknown_features_movie()
    if fatal:
        movie["tmdb_id"] = None
    client = Mock()
    client.resolve_and_fetch.return_value = movie
    args = (pd.DataFrame(), pd.DataFrame([{"title": "private-history", "year": 2024}]),
            small_artifacts, client, tmp_path)
    if fatal:
        with pytest.raises(ValueError, match="without tmdb_id"):
            resolve_unmatched_movies(*args)
    else:
        resolve_unmatched_movies(*args)
    record = next(r for r in caplog.records if r.name == "src.services.import_service")
    output = SafeFormatter().format(record)
    assert "stage=append_movie_to_catalog" in output
    assert f"tmdb_id={movie['tmdb_id']}" in output
    assert "catalog_index=unallocated candidate_catalog_index=14" in output
    assert "expansion.py:" in output
    assert "Exception message:" in output and "Exception type:" in output
    assert "private-history" not in output and movie["title"] not in output


@pytest.mark.parametrize("suffix", [" DATABASE_URL=password", "\nAPI_TOKEN=secret"])
def test_safe_catalog_message_does_not_allow_appended_secrets(suffix):
    error = ValueError("Cannot add a movie without tmdb_id." + suffix)
    record = logging.LogRecord("test", logging.ERROR, __file__, 1, "Failure", (),
                               (ValueError, error, None))
    output = SafeFormatter().format(record)
    assert "Exception type: ValueError" in output
    assert "Exception message:" not in output
    assert "password" not in output and "secret" not in output
