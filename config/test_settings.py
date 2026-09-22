"""Isolated settings for local Django tests.

The development PostgreSQL role intentionally has no database-creation
permission, so tests use an in-memory database instead of touching the synced
movie catalog.
"""

import os

# Tests never read the developer's credentials or contact their PostgreSQL/R2.
os.environ["CINEMATCHD_LOAD_DOTENV"] = "False"
os.environ["DEBUG"] = "True"
os.environ["ARTIFACT_STORAGE_BACKEND"] = "local"
os.environ["SECURE_SSL_REDIRECT"] = "False"
os.environ["TURNSTILE_ENABLED"] = "False"

from .settings import *  # noqa: F403,E402


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
