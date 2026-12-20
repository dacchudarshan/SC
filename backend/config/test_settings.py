"""Isolated settings for local development and functional tests.

Usage (from /Users/darshu/Projects/SC/backend):

    DJANGO_SETTINGS_MODULE=config.test_settings python manage.py check
    DJANGO_SETTINGS_MODULE=config.test_settings python manage.py test

This module never reads the remote TiDB/MySQL configuration for its database.
It inherits every other setting from config.settings, then replaces DATABASES
with an in-memory SQLite database and disables the optional cloud alias so
that no remote connection can be opened while tests run.

It does not read or modify .env, and it does not import any credentials.
"""

from .settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

CLOUD_DATABASE_ALIAS = ""
