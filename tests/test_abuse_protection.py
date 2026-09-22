from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone
import pytest
import requests

from core.models import RateLimitBucket
from core.security import get_client_ip
from imports.models import ImportJob
from library.models import UserMovie
from movies.models import Movie


FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def registration_data(index=0, **changes):
    data = {
        "username": f"new-viewer-{index}",
        "email": f"viewer-{index}@example.com",
        "password1": "strong-cinema-password",
        "password2": "strong-cinema-password",
    }
    data.update(changes)
    return data


@pytest.mark.django_db
@override_settings(PASSWORD_HASHERS=FAST_HASHERS, TURNSTILE_ENABLED=False)
def test_normal_registration_succeeds(client):
    response = client.post(reverse("accounts:register"), registration_data())

    assert response.status_code == 302
    assert get_user_model().objects.filter(username="new-viewer-0").exists()


@pytest.mark.django_db
@override_settings(
    REGISTRATION_RATE_LIMIT=5,
    REGISTRATION_RATE_WINDOW_SECONDS=600,
    REGISTRATION_BURST_RATE_LIMIT=20,
    TURNSTILE_ENABLED=False,
)
def test_repeated_registration_is_rate_limited_and_does_not_create_user(client):
    for _ in range(5):
        assert client.post(reverse("accounts:register"), {}).status_code == 200

    response = client.post(reverse("accounts:register"), registration_data(99))

    assert response.status_code == 429
    assert int(response["Retry-After"]) > 0
    assert b"Too many signup attempts" in response.content
    assert not get_user_model().objects.filter(username="new-viewer-99").exists()


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    REGISTRATION_RATE_LIMIT=5,
    REGISTRATION_BURST_RATE_LIMIT=20,
    TURNSTILE_ENABLED=False,
)
def test_registration_limits_are_isolated_by_validated_ip(client):
    url = reverse("accounts:register")
    for _ in range(5):
        client.post(url, {}, REMOTE_ADDR="198.51.100.10")
    assert client.post(url, {}, REMOTE_ADDR="198.51.100.10").status_code == 429

    response = Client().post(
        url,
        registration_data(),
        REMOTE_ADDR="198.51.100.11",
    )
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(TURNSTILE_ENABLED=False)
def test_registration_still_requires_csrf():
    client = Client(enforce_csrf_checks=True)
    response = client.post(reverse("accounts:register"), registration_data())

    assert response.status_code == 403
    assert not get_user_model().objects.filter(username="new-viewer-0").exists()
    assert not RateLimitBucket.objects.exists()


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    TURNSTILE_ENABLED=True,
    TURNSTILE_SITE_KEY="test-site-key",
    TURNSTILE_SECRET_KEY="test-secret-key",
)
def test_missing_turnstile_token_is_rejected_without_user(client):
    with patch("accounts.turnstile.requests.post") as siteverify:
        response = client.post(reverse("accounts:register"), registration_data())

    assert response.status_code == 400
    assert b"complete the verification" in response.content
    siteverify.assert_not_called()
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    TURNSTILE_ENABLED=True,
    TURNSTILE_SITE_KEY="test-site-key",
    TURNSTILE_SECRET_KEY="test-secret-key",
)
def test_invalid_turnstile_token_is_rejected_without_user(client):
    siteverify_response = Mock()
    siteverify_response.raise_for_status.return_value = None
    siteverify_response.json.return_value = {
        "success": False,
        "error-codes": ["invalid-input-response"],
    }
    with patch("accounts.turnstile.requests.post", return_value=siteverify_response):
        response = client.post(
            reverse("accounts:register"),
            registration_data(**{"cf-turnstile-response": "invalid"}),
        )

    assert response.status_code == 400
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    TURNSTILE_ENABLED=True,
    TURNSTILE_SITE_KEY="test-site-key",
    TURNSTILE_SECRET_KEY="test-secret-key",
)
def test_valid_turnstile_token_allows_registration(client):
    siteverify_response = Mock()
    siteverify_response.raise_for_status.return_value = None
    siteverify_response.json.return_value = {
        "success": True,
        "action": "register",
        "hostname": "testserver",
    }
    with patch("accounts.turnstile.requests.post", return_value=siteverify_response) as siteverify:
        response = client.post(
            reverse("accounts:register"),
            registration_data(**{"cf-turnstile-response": "valid"}),
        )

    assert response.status_code == 302
    assert get_user_model().objects.filter(username="new-viewer-0").exists()
    payload = siteverify.call_args.kwargs["data"]
    assert payload["secret"] == "test-secret-key"
    assert payload["response"] == "valid"
    assert payload["remoteip"] == "127.0.0.1"
    assert siteverify.call_args.kwargs["timeout"] == 3


@pytest.mark.django_db
@override_settings(
    TURNSTILE_ENABLED=True,
    TURNSTILE_SITE_KEY="test-site-key",
    TURNSTILE_SECRET_KEY="test-secret-key",
)
def test_turnstile_network_failure_fails_closed_without_user(client):
    with patch(
        "accounts.turnstile.requests.post",
        side_effect=requests.Timeout("test timeout"),
    ):
        response = client.post(
            reverse("accounts:register"),
            registration_data(**{"cf-turnstile-response": "token"}),
        )

    assert response.status_code == 503
    assert b"temporarily unavailable" in response.content
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
@override_settings(TURNSTILE_ENABLED=False)
def test_registration_honeypot_rejects_without_validating_or_creating(client):
    with patch("accounts.views.RegistrationForm.is_valid") as validate:
        response = client.post(
            reverse("accounts:register"),
            registration_data(contact_fax="bot-filled"),
        )

    assert response.status_code == 400
    validate.assert_not_called()
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
@override_settings(
    REGISTRATION_RATE_LIMIT=5,
    REGISTRATION_BURST_RATE_LIMIT=20,
    TURNSTILE_ENABLED=False,
)
def test_fifty_post_burst_only_reaches_registration_validation_five_times():
    statuses = []
    with patch("accounts.views.RegistrationForm.is_valid", return_value=False) as validate:
        for _ in range(50):
            statuses.append(
                Client().post(
                    reverse("accounts:register"),
                    {},
                    REMOTE_ADDR="198.51.100.50",
                ).status_code
            )

    assert statuses.count(200) == 5
    assert statuses.count(429) == 45
    assert validate.call_count == 5
    assert not get_user_model().objects.exists()


def test_client_ip_ignores_spoofable_forwarded_headers():
    request = RequestFactory().get(
        "/",
        REMOTE_ADDR="192.0.2.10",
        HTTP_X_FORWARDED_FOR="203.0.113.99",
        HTTP_X_REAL_IP="203.0.113.20",
    )
    with override_settings(TRUST_PROXY_HEADERS=False):
        assert get_client_ip(request) == "192.0.2.10"
    with override_settings(TRUST_PROXY_HEADERS=True):
        assert get_client_ip(request) == "203.0.113.20"

    mapped_request = RequestFactory().get("/", REMOTE_ADDR="::ffff:192.0.2.10")
    with override_settings(TRUST_PROXY_HEADERS=False):
        assert get_client_ip(mapped_request) == "192.0.2.10"


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    LOGIN_RATE_LIMIT=10,
    LOGIN_IDENTITY_RATE_LIMIT=5,
)
def test_normal_login_succeeds_and_does_not_leave_failure_counters(client):
    user = get_user_model().objects.create_user(username="viewer", password="correct-password")

    response = client.post(
        reverse("accounts:login"),
        {"username": user.username, "password": "correct-password"},
    )

    assert response.status_code == 302
    assert client.session.get("_auth_user_id") == str(user.pk)
    assert not RateLimitBucket.objects.filter(scope__startswith="login-").exists()


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    LOGIN_RATE_LIMIT=10,
    LOGIN_IDENTITY_RATE_LIMIT=5,
)
def test_repeated_failed_login_is_rate_limited(client):
    user = get_user_model().objects.create_user(username="viewer", password="correct-password")
    url = reverse("accounts:login")
    for _ in range(5):
        assert client.post(url, {"username": user.username, "password": "wrong"}).status_code == 200

    response = client.post(url, {"username": user.username, "password": "wrong"})

    assert response.status_code == 429
    assert b"Too many login attempts" in response.content


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    LOGIN_RATE_LIMIT=10,
    LOGIN_IDENTITY_RATE_LIMIT=5,
)
def test_login_ip_limit_applies_across_different_usernames(client):
    url = reverse("accounts:login")
    for index in range(10):
        response = client.post(
            url,
            {"username": f"unknown-{index}", "password": "wrong"},
        )
        assert response.status_code == 200

    response = client.post(url, {"username": "another-user", "password": "wrong"})
    assert response.status_code == 429


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    LOGIN_RATE_LIMIT=10,
    LOGIN_IDENTITY_RATE_LIMIT=5,
    LOGIN_RATE_WINDOW_SECONDS=600,
)
def test_login_limit_expires_and_does_not_permanently_lock_user(client):
    user = get_user_model().objects.create_user(username="viewer", password="correct-password")
    url = reverse("accounts:login")
    initial = timezone.now()
    with patch("core.security.timezone.now", return_value=initial):
        for _ in range(5):
            client.post(url, {"username": user.username, "password": "wrong"})
        assert client.post(url, {"username": user.username, "password": "correct-password"}).status_code == 429

    with patch("core.security.timezone.now", return_value=initial + timedelta(minutes=11)):
        response = client.post(url, {"username": user.username, "password": "correct-password"})
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(
    PASSWORD_HASHERS=FAST_HASHERS,
    LOGIN_RATE_LIMIT=10,
    LOGIN_IDENTITY_RATE_LIMIT=5,
)
def test_login_rate_limit_does_not_reveal_account_existence():
    get_user_model().objects.create_user(username="known-user", password="correct-password")
    url = reverse("accounts:login")

    responses = []
    for username, remote_addr in (
        ("known-user", "198.51.100.70"),
        ("unknown-user", "198.51.100.71"),
    ):
        client = Client()
        for _ in range(5):
            client.post(url, {"username": username, "password": "wrong"}, REMOTE_ADDR=remote_addr)
        responses.append(
            client.post(url, {"username": username, "password": "wrong"}, REMOTE_ADDR=remote_addr)
        )

    assert [response.status_code for response in responses] == [429, 429]
    assert responses[0].content == responses[1].content


@pytest.mark.django_db
@override_settings(
    REGISTRATION_RATE_LIMIT=1,
    REGISTRATION_BURST_RATE_LIMIT=20,
    TURNSTILE_ENABLED=False,
)
def test_security_log_uses_anonymous_client_identifier(client, caplog):
    remote_addr = "198.51.100.88"
    url = reverse("accounts:register")
    client.post(url, {}, REMOTE_ADDR=remote_addr)

    with caplog.at_level("WARNING", logger="cinematchd.security"):
        response = client.post(url, {}, REMOTE_ADDR=remote_addr)

    assert response.status_code == 429
    assert "security_event endpoint=register event=rate_limited" in caplog.text
    assert "client_id=" in caplog.text
    assert remote_addr not in caplog.text


@pytest.mark.django_db
def test_suspicious_user_command_inspects_and_only_deletes_explicitly():
    User = get_user_model()
    suspicious = User.objects.create_user(username="ratelimit_example")
    User.objects.create_user(username="ordinary")
    movie = Movie.objects.create(catalog_index=999, title="Test Movie")
    UserMovie.objects.create(user=suspicious, movie=movie, watched=True)
    ImportJob.objects.create(user=suspicious)

    output = StringIO()
    call_command("inspect_suspicious_users", prefix="ratelimit_", stdout=output)
    text = output.getvalue()
    assert "'ratelimit_example'" in text
    assert "\t1\t1" in text
    assert User.objects.filter(pk=suspicious.pk).exists()

    output = StringIO()
    call_command(
        "inspect_suspicious_users",
        prefix="ratelimit_",
        delete=True,
        dry_run=True,
        stdout=output,
    )
    assert "DRY RUN" in output.getvalue()
    assert User.objects.filter(pk=suspicious.pk).exists()

    call_command("inspect_suspicious_users", prefix="ratelimit_", delete=True, stdout=StringIO())
    assert not User.objects.filter(pk=suspicious.pk).exists()
    assert User.objects.filter(username="ordinary").exists()
