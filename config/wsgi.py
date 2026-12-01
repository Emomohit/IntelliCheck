"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``
(and ``app`` for Vercel Python runtime).
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()

if os.getenv('VERCEL') and not os.path.exists('/tmp/db.sqlite3'):
    from django.core.management import call_command

    call_command('migrate', '--noinput', verbosity=0)

app = application
