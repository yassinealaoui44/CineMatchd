"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()

# Each production worker verifies its own CURRENT/DB view and warms its cache.
# Management commands/builds do not import WSGI and never load artifacts here.
from django.conf import settings

if not settings.DEBUG:
    from movies.catalog import bootstrap_catalog
    bootstrap_catalog()
