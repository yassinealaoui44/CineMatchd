from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
import pytest

from library.models import UserMovie
from movies.catalog import append_missing_movies, catalog_lock, validate_database_catalog, CatalogConsistencyError
from movies.models import Movie


@pytest.mark.django_db
def test_bootstrap_idempotent_and_preserves_user_rows(small_artifacts):
    with patch("movies.catalog.load_recommender_artifacts", return_value=small_artifacts):
        call_command("bootstrap_production", stdout=StringIO())
        user = get_user_model().objects.create_user(username="existing")
        movie = Movie.objects.get(catalog_index=2)
        saved = UserMovie.objects.create(user=user, movie=movie, watched=True, rating=4)
        movie.poster_path = "/recovered.jpg"
        movie.save()
        call_command("bootstrap_production", stdout=StringIO())
        saved.refresh_from_db()
        movie.refresh_from_db()
        assert saved.rating == 4
        assert movie.poster_path == "/recovered.jpg"
        assert Movie.objects.count() == 14


@pytest.mark.django_db
def test_bootstrap_refuses_partial_catalog_until_explicit_recovery(small_artifacts):
    Movie.objects.create(catalog_index=0, tmdb_id=100, title="Film 0", year=2000)
    with patch("movies.catalog.load_recommender_artifacts", return_value=small_artifacts):
        with pytest.raises(CommandError, match="mismatch"):
            call_command("bootstrap_production")
        assert Movie.objects.count() == 1
        call_command("bootstrap_production", recover_append_only=True, stdout=StringIO())
    assert Movie.objects.count() == 14


@pytest.mark.django_db
@pytest.mark.parametrize("corruption", ["gap", "identity", "extra", "matrix"])
def test_alignment_detects_dangerous_mismatch(small_artifacts, corruption):
    append_missing_movies(small_artifacts)
    if corruption == "gap":
        Movie.objects.filter(catalog_index=3).delete()
    elif corruption == "identity":
        Movie.objects.filter(catalog_index=3).update(tmdb_id=999)
    elif corruption == "extra":
        Movie.objects.create(catalog_index=14, title="Out of bounds")
    else:
        small_artifacts.contextual_matrix = small_artifacts.contextual_matrix[:-1]
    with pytest.raises((CatalogConsistencyError, ValueError)):
        validate_database_catalog(small_artifacts)


@pytest.mark.django_db
def test_recovery_refuses_reordered_identity(small_artifacts):
    Movie.objects.create(catalog_index=0, tmdb_id=101, title="Wrong movie")
    with patch("movies.catalog.load_recommender_artifacts", return_value=small_artifacts):
        with pytest.raises(CommandError, match="identity"):
            call_command("bootstrap_production", recover_append_only=True)
    assert Movie.objects.count() == 1


def test_health_does_not_access_database_or_artifacts(client):
    with patch("src.artifacts.loader.load_recommender_artifacts", side_effect=AssertionError("heavy load")):
        response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_environment_boolean_and_list_parsing(monkeypatch):
    from config.environment import env_bool, env_int, env_list
    from django.core.exceptions import ImproperlyConfigured

    monkeypatch.setenv("TEST_FLAG", " False ")
    assert env_bool("TEST_FLAG") is False
    monkeypatch.setenv("TEST_FLAG", "maybe")
    with pytest.raises(ImproperlyConfigured, match="TEST_FLAG"):
        env_bool("TEST_FLAG")
    monkeypatch.setenv("HOST_LIST", " a.example, ,b.example ")
    assert env_list("HOST_LIST") == ["a.example", "b.example"]
    monkeypatch.setenv("TEST_LIMIT", "12")
    assert env_int("TEST_LIMIT", 5) == 12
    monkeypatch.setenv("TEST_LIMIT", "zero")
    with pytest.raises(ImproperlyConfigured, match="TEST_LIMIT"):
        env_int("TEST_LIMIT", 5)


def test_neon_url_preserves_ssl(monkeypatch):
    from config.environment import database_config
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:dummy@host.example/db?sslmode=require&channel_binding=require")
    config = database_config()
    assert config["ENGINE"] == "django.db.backends.postgresql"
    assert config["NAME"] == "db"
    assert config["OPTIONS"] == {"sslmode": "require", "channel_binding": "require"}
    assert config["DISABLE_SERVER_SIDE_CURSORS"]


def test_local_database_fallback(monkeypatch):
    from config.environment import database_config
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key, value in {"DB_NAME": "local_db", "DB_USER": "local_user", "DB_PASSWORD": "dummy", "DB_PORT": "5433"}.items():
        monkeypatch.setenv(key, value)
    config = database_config()
    assert config["NAME"] == "local_db"
    assert config["USER"] == "local_user"
    assert config["PORT"] == "5433"


@pytest.mark.parametrize("missing", ["SECRET_KEY", "ALLOWED_HOSTS", "R2_BUCKET_NAME", "DATABASE_URL", "CSRF_TRUSTED_ORIGINS", "TMDB_API_READ_TOKEN", "TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY"])
def test_missing_production_config_is_clear(missing):
    env = {key: value for key, value in os.environ.items() if key in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
    env.update(CINEMATCHD_LOAD_DOTENV="False", DEBUG="False", SECRET_KEY="test-key-" * 10,
               ALLOWED_HOSTS="test.example", ARTIFACT_STORAGE_BACKEND="r2",
               R2_ENDPOINT_URL="https://r2.example", R2_ACCESS_KEY_ID="test",
               R2_SECRET_ACCESS_KEY="test", R2_BUCKET_NAME="test",
               DATABASE_URL="postgresql://test:dummy@localhost/test?sslmode=require",
               CSRF_TRUSTED_ORIGINS="https://test.example", TMDB_API_READ_TOKEN="test",
               TURNSTILE_ENABLED="True", TURNSTILE_SITE_KEY="test-site", TURNSTILE_SECRET_KEY="test-secret")
    env.pop(missing)
    result = subprocess.run([sys.executable, "-c", "import config.settings"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert missing in result.stderr
    assert "test-key-" not in result.stderr


def test_dry_run_never_contacts_r2_or_database(small_artifacts):
    with patch("movies.management.commands.upload_artifacts_to_r2.load_recommender_artifacts", return_value=small_artifacts), \
         patch("movies.management.commands.upload_artifacts_to_r2.get_r2_store", side_effect=AssertionError("R2 called")):
        call_command("upload_artifacts_to_r2", dry_run=True, stdout=StringIO())


@pytest.mark.django_db
def test_catalog_lock_uses_transaction_scoped_postgres_lock():
    from unittest.mock import MagicMock
    cursor = MagicMock()
    with patch("movies.catalog.connection") as connection:
        connection.vendor = "postgresql"
        connection.cursor.return_value.__enter__.return_value = cursor
        with catalog_lock():
            cursor.execute.assert_called_once_with("SELECT pg_advisory_xact_lock(%s)", [1129137220])


def test_error_pages_render_without_debug(client):
    from django.views.defaults import server_error
    from django.test import RequestFactory
    with override_settings(DEBUG=False):
        response = client.get("/this-page-does-not-exist/")
        assert response.status_code == 404
        assert b"CineMatchd" in response.content
        response = server_error(RequestFactory().get("/"))
        assert response.status_code == 500
        assert b"Something went wrong" in response.content
        assert b"Traceback" not in response.content


@pytest.mark.django_db
def test_production_static_files_and_login_render(client, tmp_path):
    from django.contrib.staticfiles.storage import staticfiles_storage

    storage = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
    with override_settings(DEBUG=False, STATIC_ROOT=tmp_path / "staticfiles", STORAGES=storage,
                           SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
                           SECURE_SSL_REDIRECT=True):
        call_command("collectstatic", interactive=False, verbosity=0)
        for asset in ("css/cinematchd.css", "js/cinematchd.js", "images/cinematchd-mark.svg",
                      "images/tmdb-logo.svg", "images/letterboxd-logo.svg", "images/movie-placeholder.svg"):
            response = client.get(staticfiles_storage.url(asset), HTTP_X_FORWARDED_PROTO="https")
            assert response.status_code == 200
            response.close()
        response = client.get("/accounts/login/", HTTP_X_FORWARDED_PROTO="https")
        assert response.status_code == 200
        assert b"CineMatchd" in response.content
        assert client.get("/health/").status_code == 200
        assert client.get("/accounts/login/").status_code == 301
