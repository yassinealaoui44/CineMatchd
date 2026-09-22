import hashlib
from io import BytesIO
import json
from unittest.mock import patch

from botocore.exceptions import ClientError
import pytest

from src.artifacts.storage import ArtifactStorageError, R2ArtifactStore, SNAPSHOT_FILES
from src.services.import_service import resolve_unmatched_movies
import pandas as pd


class FakeS3:
    """In-memory S3 with conditional writes, remote corruption, and failure injection."""
    def __init__(self):
        self.objects = {}
        self.events = []
        self.fail_suffix = None
        self.corrupt_suffix = None

    def get_object(self, *, Bucket, Key):
        self.events.append(("get", Key))
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        value = self.objects[Key]
        return {"Body": BytesIO(value), "ETag": hashlib.md5(value).hexdigest()}

    def put_object(self, *, Bucket, Key, Body, **kwargs):
        self.events.append(("put", Key))
        if self.fail_suffix and Key.endswith(self.fail_suffix):
            raise OSError("simulated upload failure")
        old = self.objects.get(Key)
        if ((kwargs.get("IfNoneMatch") == "*" and old is not None) or
            (kwargs.get("IfMatch") and (old is None or hashlib.md5(old).hexdigest() != kwargs["IfMatch"]))):
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        value = Body.read() if hasattr(Body, "read") else Body
        if self.corrupt_suffix and Key.endswith(self.corrupt_suffix):
            value += b"corrupt"
        self.objects[Key] = value
        return {"ETag": hashlib.md5(value).hexdigest()}


@pytest.fixture
def r2(tmp_path):
    store = R2ArtifactStore(FakeS3(), "test-bucket", tmp_path)
    yield store
    store._directory.cleanup()


def test_publish_verifies_all_files_before_current_and_loads_once(r2, small_artifacts):
    snapshot_id = r2.publish(small_artifacts, expected_snapshot_id=None)
    events = r2.client.events
    assert events[-1] == ("put", "catalog_snapshots/CURRENT")
    for name in (*SNAPSHOT_FILES, "manifest.json"):
        key = f"catalog_snapshots/{snapshot_id}/{name}"
        assert events.index(("put", key)) < events.index(("get", key)) < len(events) - 1
    loaded = r2.load()
    assert loaded.movies.catalog_index.tolist() == list(range(14))
    assert (loaded.metadata_matrix != small_artifacts.metadata_matrix).nnz == 0
    event_count = len(events)
    assert r2.load() is loaded
    assert events[event_count:] == [("get", "catalog_snapshots/CURRENT")]


@pytest.mark.parametrize("failure", ["metadata_matrix.npz", "manifest.json"])
def test_partial_upload_never_switches_current(r2, small_artifacts, failure):
    old = r2.publish(small_artifacts, expected_snapshot_id=None)
    r2.client.events.clear()
    r2.client.fail_suffix = failure
    with pytest.raises(ArtifactStorageError, match="publication failed"):
        r2.publish(small_artifacts, expected_snapshot_id=old)
    assert r2.current()[0] == old
    assert ("put", "catalog_snapshots/CURRENT") not in r2.client.events


def test_remote_corruption_never_switches_current(r2, small_artifacts):
    r2.client.corrupt_suffix = "movies.pkl"
    with pytest.raises(ArtifactStorageError):
        r2.publish(small_artifacts, expected_snapshot_id=None)
    assert "catalog_snapshots/CURRENT" not in r2.client.objects


def test_invalid_artifacts_never_publish(r2, small_artifacts):
    small_artifacts.movies.loc[0, "catalog_index"] = 7
    with pytest.raises(ArtifactStorageError):
        r2.publish(small_artifacts, expected_snapshot_id=None)
    assert not r2.client.objects


def test_missing_and_unsafe_current_fail_loudly(r2):
    with pytest.raises(ArtifactStorageError, match="CURRENT is missing"):
        r2.load()
    r2.client.objects["catalog_snapshots/CURRENT"] = b"../../outside"
    with pytest.raises(ArtifactStorageError, match="invalid snapshot ID"):
        r2.load()


def test_initial_upload_refuses_existing_current(r2, small_artifacts):
    current = r2.publish(small_artifacts, expected_snapshot_id=None)
    with pytest.raises(ArtifactStorageError, match="refusing to overwrite"):
        r2.publish(small_artifacts, expected_snapshot_id=None)
    assert r2.current()[0] == current


def test_compare_and_swap_blocks_a_competing_publisher(r2, small_artifacts):
    current = r2.publish(small_artifacts, expected_snapshot_id=None)
    original = r2.client.put_object

    def competing_write(**kwargs):
        if kwargs["Key"] == "catalog_snapshots/CURRENT":
            r2.client.objects[kwargs["Key"]] = b"another-complete-snapshot"
        return original(**kwargs)

    with patch.object(r2.client, "put_object", side_effect=competing_write):
        with pytest.raises(ArtifactStorageError):
            r2.publish(small_artifacts, expected_snapshot_id=current)
    assert r2.current()[0] == "another-complete-snapshot"


def test_corrupt_download_rejected_before_unpickling(r2, small_artifacts):
    current = r2.publish(small_artifacts, expected_snapshot_id=None)
    r2.client.objects[f"catalog_snapshots/{current}/movies.pkl"] = b"bad pickle"
    with pytest.raises(ArtifactStorageError, match="checksum mismatch"):
        r2.load()


def test_manifest_dimensions_are_checked(r2, small_artifacts):
    current = r2.publish(small_artifacts, expected_snapshot_id=None)
    key = f"catalog_snapshots/{current}/manifest.json"
    manifest = json.loads(r2.client.objects[key])
    manifest["movie_count"] += 1
    r2.client.objects[key] = json.dumps(manifest).encode()
    with pytest.raises(ArtifactStorageError, match="dimensions"):
        r2.load()


def test_r2_expansion_survives_an_empty_runtime_cache(r2, small_artifacts, tmp_path):
    from unittest.mock import Mock

    r2.publish(small_artifacts, expected_snapshot_id=None)
    before = r2.load()
    client = Mock()
    client.resolve_and_fetch.return_value = {
        "tmdb_id": 900, "title": "New Film", "year": 2024,
        "genres": ["Drama"], "keywords": ["Family"], "directors": [], "cast": [],
    }
    unmatched = pd.DataFrame([{"title": "New Film", "year": 2024, "watched": True}])
    with patch("src.artifacts.storage.get_r2_store", return_value=r2):
        result = resolve_unmatched_movies(pd.DataFrame(), unmatched, before, client)
    restarted = R2ArtifactStore(r2.client, "test-bucket", tmp_path)
    try:
        after = restarted.load()
        assert after.snapshot_id == result.snapshot_id
        assert after.movies.catalog_index.tolist() == list(range(15))
        assert after.movies.iloc[14].tmdb_id == 900
        assert (after.metadata_matrix[:14] != before.metadata_matrix).nnz == 0
        assert (after.contextual_matrix[:14] != before.contextual_matrix).nnz == 0
        assert after.metadata_matrix.shape == after.contextual_matrix.shape
    finally:
        restarted._directory.cleanup()


@pytest.mark.django_db
def test_signup_import_top10_more_like_search_and_restart(r2, small_artifacts, monkeypatch, client, tmp_path):
    from imports.tests import export_zip
    from django.core.management import call_command
    from django.urls import reverse
    from movies.models import Movie
    from library.models import UserMovie
    from imports.models import ImportJob
    from unittest.mock import Mock

    r2.publish(small_artifacts, expected_snapshot_id=None)
    monkeypatch.setenv("ARTIFACT_STORAGE_BACKEND", "r2")
    tmdb = Mock()
    tmdb.resolve_and_fetch.return_value = {
        "tmdb_id": 900, "title": "New Film", "year": 2024,
        "genres": ["Drama"], "keywords": ["Family"], "directors": [], "cast": [],
        "poster_path": "/new.jpg",
    }
    uploads = {"letterboxd_zip": export_zip([
        ("export/ratings.csv", b"Date,Name,Year,Letterboxd URI,Rating\n2026-01-01,Film 0,2000,https://letterboxd.com/film/film-0/,5\n"),
        ("export/watched.csv", b"Date,Name,Year,Letterboxd URI\n2026-01-01,Film 0,2000,https://letterboxd.com/film/film-0/\n2026-01-02,Film 1,2001,https://letterboxd.com/film/film-1/\n"),
        ("export/watchlist.csv", b"Date,Name,Year,Letterboxd URI\n2026-01-03,New Film,2024,https://letterboxd.com/film/new-film/\n"),
        ("export/reviews.csv", b"Unrelated export data is ignored"),
    ])}
    with patch("src.artifacts.storage.get_r2_store", return_value=r2), \
         patch("src.catalog.tmdb.TMDBClient", return_value=tmdb):
        call_command("bootstrap_production")
        response = client.post(reverse("accounts:register"), {
            "username": "new-cinema-user", "email": "user@example.test", "password1": "Cinema!Passphrase2099",
            "password2": "Cinema!Passphrase2099",
        })
        assert response.status_code == 302
        client.post(reverse("accounts:logout"))
        response = client.post(reverse("accounts:login"), {
            "username": "new-cinema-user", "password": "Cinema!Passphrase2099",
        })
        assert response.status_code == 302
        response = client.post(reverse("imports:index"), uploads)
        assert response.status_code == 302
        assert ImportJob.objects.get().status == ImportJob.Status.COMPLETED
        assert ImportJob.objects.get().expanded_count == 1
        assert Movie.objects.count() == 15
        assert UserMovie.objects.count() == 3
        top = client.get(reverse("recommendations:top_ten"))
        assert top.status_code == 200
        assert b"95%" in top.content or b"85%" in top.content
        assert b"image.tmdb.org" in top.content
        seed = Movie.objects.get(catalog_index=14)
        similar = client.get(reverse("recommendations:more_like_this"), {"seed": seed.pk})
        assert similar.status_code == 200
        assert b"New Film" in similar.content
        search = client.get(reverse("recommendations:movie_autocomplete"), {"q": "New Film"})
        assert search.json()["results"][0]["catalog_index"] == 14
    restarted = R2ArtifactStore(r2.client, "test-bucket", tmp_path)
    try:
        with patch("src.artifacts.storage.get_r2_store", return_value=restarted):
            call_command("bootstrap_production")
            assert Movie.objects.get(catalog_index=14).tmdb_id == 900
            assert restarted.load().movies.iloc[14].tmdb_id == 900
            assert UserMovie.objects.count() == 3
    finally:
        restarted._directory.cleanup()


@pytest.mark.django_db
def test_database_failure_after_r2_publication_is_detected_and_recoverable(r2, small_artifacts, monkeypatch, tmp_path):
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from movies.models import Movie
    from imports.services import _process_transient_import
    from unittest.mock import Mock

    r2.publish(small_artifacts, expected_snapshot_id=None)
    monkeypatch.setenv("ARTIFACT_STORAGE_BACKEND", "r2")
    tmdb = Mock()
    tmdb.resolve_and_fetch.return_value = {
        "tmdb_id": 900, "title": "New Film", "year": 2024,
        "genres": ["Drama"], "keywords": ["Family"], "directors": [], "cast": [],
    }
    (tmp_path / "watchlist.csv").write_text("Name,Year\nNew Film,2024\n")
    with patch("src.artifacts.storage.get_r2_store", return_value=r2), \
         patch("src.catalog.tmdb.TMDBClient", return_value=tmdb):
        call_command("bootstrap_production")
        with patch("movies.catalog.append_missing_movies", side_effect=RuntimeError("database failure")):
            with pytest.raises(RuntimeError):
                _process_transient_import(tmp_path)
        assert Movie.objects.count() == 14
        assert len(r2.load().movies) == 15
        with pytest.raises(CommandError, match="mismatch"):
            call_command("bootstrap_production")
        call_command("bootstrap_production", recover_append_only=True)
        assert Movie.objects.count() == 15


@pytest.mark.django_db
@pytest.mark.parametrize("fatal", [False, True])
def test_zip_expansion_unrepresented_metadata_and_atomic_failure(
    r2, small_artifacts, monkeypatch, tmp_path, fatal,
):
    from unittest.mock import Mock
    from django.contrib.auth import get_user_model
    from imports.forms import LetterboxdImportForm
    from imports.models import ImportJob
    from imports.services import run_letterboxd_import, ImportProcessingError
    from imports.tests import export_zip
    from library.models import UserMovie
    from movies.catalog import append_missing_movies, validate_database_catalog
    from movies.models import Movie
    from src.artifacts.movies import build_user_movies
    from src.engine.recommender import recommend_for_user

    initial_id = r2.publish(small_artifacts, expected_snapshot_id=None)
    monkeypatch.setenv("ARTIFACT_STORAGE_BACKEND", "r2")
    append_missing_movies(small_artifacts)
    user = get_user_model().objects.create_user(username="expansion-regression")
    saved = UserMovie.objects.create(user=user, movie=Movie.objects.get(catalog_index=0), rating=4)
    new_movie = {"tmdb_id": 901, "title": "Represented Film", "year": 2024,
                 "genres": ["Drama"], "keywords": [], "directors": [], "cast": []}
    bad_movie = dict(new_movie, tmdb_id=None if fatal else 900, title="Unrepresented Film",
                     genres=[], directors=["Unrepresented Director"], cast=["Unrepresented Actor"])
    tmdb = Mock()
    tmdb.resolve_and_fetch.side_effect = lambda title, year: (
        new_movie if title == "Represented Film" else bad_movie
    )

    def run_zip():
        form = LetterboxdImportForm(data={}, files={"letterboxd_zip": export_zip([
            ("ratings.csv", b"Name,Year,Rating\nFilm 0,2000,5\n"),
            ("watched.csv", b"Name,Year\nFilm 0,2000\n"),
            ("watchlist.csv", b"Name,Year\nRepresented Film,2024\nUnrepresented Film,2024\n"),
        ])})
        assert form.is_valid()
        try:
            return run_letterboxd_import(user, form.uploads_by_filename())
        finally:
            form.close_uploads()

    with patch("src.artifacts.storage.get_r2_store", return_value=r2), \
         patch("src.catalog.tmdb.TMDBClient", return_value=tmdb):
        if fatal:
            # One valid append has already happened in memory before the fatal one.
            # Neither publication nor any catalog/user database writes may survive.
            with pytest.raises(ImportProcessingError):
                run_zip()
            assert r2.current()[0] == initial_id
            assert Movie.objects.count() == 14 and UserMovie.objects.count() == 1
            saved.refresh_from_db()
            assert saved.rating == 4
            assert ImportJob.objects.get().status == ImportJob.Status.FAILED
            validate_database_catalog(r2.load())
            return

        result = run_zip()
        assert result.job.status == ImportJob.Status.COMPLETED
        assert result.expanded_count == result.unresolved_count == 1
        assert Movie.objects.count() == 15 and UserMovie.objects.count() == 2
        assert not Movie.objects.filter(tmdb_id=900).exists()
        assert Movie.objects.get(tmdb_id=901).catalog_index == 14
        published = r2.current()[0]
        repeated = run_zip()
        assert repeated.expanded_count == 0 and repeated.unresolved_count == 1
        assert r2.current()[0] == published
        assert Movie.objects.count() == 15 and UserMovie.objects.count() == 2

    restarted = R2ArtifactStore(r2.client, "test-bucket", tmp_path)
    try:
        after = restarted.load()
        validate_database_catalog(after)
        assert after.metadata_matrix.shape == after.contextual_matrix.shape == (15, 4)
        assert after.movies.catalog_index.tolist() == list(range(15))
        assert (after.metadata_matrix[:14] != small_artifacts.metadata_matrix).nnz == 0
        assert (after.contextual_matrix[:14] != small_artifacts.contextual_matrix).nnz == 0
        movies = build_user_movies(after.movies, pd.DataFrame(columns=[
            "catalog_index", "watched", "in_watchlist", "has_rating", "rating",
        ]))
        recommendations = recommend_for_user(movies, after.metadata_matrix, after.metadata_matrix[14], n=15)
        assert 14 in recommendations.catalog_index.tolist()
    finally:
        restarted._directory.cleanup()
