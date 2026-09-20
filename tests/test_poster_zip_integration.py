"""Exercise ZIP import, real ranking, metadata repair and rendered UI together."""
from io import StringIO
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from scipy.sparse import vstack

from imports.models import ImportJob
from imports.tests import export_zip
from library.models import UserMovie
from movies.catalog import append_missing_movies
from movies.models import Movie


@pytest.mark.django_db
def test_zip_import_and_lotr_repairs_reach_real_rankings_templates_and_autocomplete(
    client, small_artifacts, monkeypatch,
):
    # Synthetic features give these diagnostic rows high scores without changing
    # the real engine or mocking its results, presentation service or views.
    artifacts = small_artifacts
    rows = []
    for index in range(236):
        row = artifacts.movies.iloc[0].to_dict()
        row.update(catalog_index=index, tmdb_id=1000 + index, title=f"Film {index}", year=2000, poster_path="")
        rows.append(row)
    examples = {
        167: (120, "The Lord of the Rings: The Fellowship of the Ring", 2001),
        235: (121, "The Lord of the Rings: The Two Towers", 2002),
    }
    for index, (tmdb_id, title, year) in examples.items():
        rows[index].update(tmdb_id=tmdb_id, title=title, year=year)
    artifacts.movies = pd.DataFrame(rows)
    artifacts.metadata_matrix = vstack([
        artifacts.metadata_matrix[1 if index in (0, 1, 167, 235) else 0]
        for index in range(236)
    ]).tocsr()
    artifacts.contextual_matrix = artifacts.metadata_matrix.copy()
    original_movies = artifacts.movies.copy(deep=True)
    original_metadata = artifacts.metadata_matrix.copy()
    original_contextual = artifacts.contextual_matrix.copy()
    for target in ("src.artifacts.loader.load_recommender_artifacts",
                   "src.services.import_service.load_recommender_artifacts",
                   "movies.catalog.load_recommender_artifacts"):
        monkeypatch.setattr(target, lambda *args, **kwargs: artifacts)
    append_missing_movies(artifacts)
    identities = list(Movie.objects.values_list("pk", "catalog_index", "tmdb_id"))
    user = get_user_model().objects.create_user(username="zip-poster-viewer")
    client.force_login(user)
    uploads = [
        ("export/ratings.csv", b"Date,Name,Year,Letterboxd URI,Rating\n2026-01-01,Film 0,2000,https://example.test/film-0/,5\n"),
        ("export/watched.csv", b"Date,Name,Year,Letterboxd URI\n2026-01-01,Film 0,2000,https://example.test/film-0/\n"),
        ("export/watchlist.csv", b"Date,Name,Year,Letterboxd URI\n"),
    ]
    tmdb = Mock()
    tmdb.resolve_and_fetch.side_effect = AssertionError("All imported movies already exist")
    with patch("src.catalog.tmdb.TMDBClient", return_value=tmdb):
        response = client.post(reverse("imports:index"), {"letterboxd_zip": export_zip(uploads)})
    assert response.status_code == 302 and response.url == reverse("core:home")
    assert ImportJob.objects.get().status == ImportJob.Status.COMPLETED
    assert UserMovie.objects.filter(user=user).count() == 1
    user.profile.refresh_from_db()
    assert user.profile.onboarding_completed_at is not None
    tmdb.resolve_and_fetch.assert_not_called()
    seed = Movie.objects.get(catalog_index=1)

    def pages():
        with patch("requests.sessions.Session.request", side_effect=AssertionError("No rendering HTTP calls")), \
             patch("src.catalog.tmdb.TMDBClient", side_effect=AssertionError("No rendering TMDB client")):
            responses = [
                client.get(reverse("recommendations:top_ten")),
                client.get(reverse("recommendations:more_like_this"), {"seed": seed.pk}),
            ]
            autocomplete = client.get(reverse("recommendations:movie_autocomplete"), {"q": "The Lord of the Rings"})
        assert all(response.status_code == 200 for response in responses)
        return responses, {row["catalog_index"]: row for row in autocomplete.json()["results"]}

    before, before_search = pages()
    for response in before:
        items = {item.catalog_index: item for item in response.context["recommendations"]}
        for index, (_, title, _) in examples.items():
            assert items[index].poster_url == ""
            assert f'alt="Poster unavailable for {title}"'.encode() in response.content
            assert before_search[index]["poster_url"] == ""

    tmdb.get_movie_metadata.side_effect = lambda tmdb_id: {"tmdb_id": tmdb_id, "poster_path": f"/poster-{tmdb_id}.jpg"}
    with patch("movies.management.commands.backfill_posters.TMDBClient", return_value=tmdb):
        for index in examples:
            call_command("backfill_posters", catalog_index=index, delay=0, stdout=StringIO())
    assert [call.args[0] for call in tmdb.get_movie_metadata.call_args_list] == [120, 121]
    tmdb.search_movie.assert_not_called()
    after, after_search = pages()
    for initial, repaired in zip(before, after):
        # Compare actual engine scores, order and display normalization, not mocks.
        signature = lambda response: [(item.catalog_index, item.rank, item.raw_score, item.display_match_score)
                                      for item in response.context["recommendations"]]
        assert signature(initial) == signature(repaired)
        for index, (tmdb_id, title, _) in examples.items():
            path = f"/poster-{tmdb_id}.jpg"
            assert Movie.objects.get(catalog_index=index).poster_path == path
            assert f'src="https://image.tmdb.org/t/p/w185{path}" alt="{title} poster"'.encode() in repaired.content
            assert after_search[index]["poster_url"] == f"https://image.tmdb.org/t/p/w92{path}"
    assert list(Movie.objects.values_list("pk", "catalog_index", "tmdb_id")) == identities
    pd.testing.assert_frame_equal(artifacts.movies, original_movies)
    assert (artifacts.metadata_matrix != original_metadata).nnz == 0
    assert (artifacts.contextual_matrix != original_contextual).nnz == 0
