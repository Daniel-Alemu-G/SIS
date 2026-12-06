import os

from django.core.asgi import get_asgi_application

from app.geo.runtime import get_runtime

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "app.settings")
application = get_asgi_application()
get_runtime()
