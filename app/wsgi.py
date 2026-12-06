import os

from django.core.wsgi import get_wsgi_application

from app.geo.runtime import get_runtime

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "app.settings")
application = get_wsgi_application()
get_runtime()  # Fail before accepting traffic, not on the first click.
