"""Isolated settings for local Django tests.

The development PostgreSQL role intentionally has no database-creation
permission, so tests use an in-memory database instead of touching the synced
movie catalog.
"""

from .settings import *  # noqa: F403


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
