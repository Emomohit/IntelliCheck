"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``
(and ``app`` for Vercel Python runtime).
"""

import os
import threading

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

_django_app = get_wsgi_application()
_migrate_lock = threading.Lock()
_migrated = False


def _ensure_vercel_db():
    global _migrated
    if _migrated or not os.getenv('VERCEL'):
        return
    with _migrate_lock:
        if _migrated:
            return
        from django.core.management import call_command
        from django.db import connection

        tables = set(connection.introspection.table_names())
        required = {
            'analyzer_comparisonhistory', 'analyzer_internetcheckhistory',
            'analyzer_versioncomparison', 'analyzer_recommendationhistory',
            'analyzer_integritypassport',
        }
        if not required.issubset(tables):
            call_command('migrate', '--noinput', verbosity=0)
        _migrated = True


def application(environ, start_response):
    _ensure_vercel_db()
    return _django_app(environ, start_response)


app = application
