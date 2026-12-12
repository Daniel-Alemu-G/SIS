"""Settings for the read-only advisory API; no accounts or session middleware."""

import os

from django.core.exceptions import ImproperlyConfigured
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict


def csv_env(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
DEBUG = False
ALLOWED_HOSTS = csv_env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
ROOT_URLCONF = "app.urls"
WSGI_APPLICATION = "app.wsgi.application"
ASGI_APPLICATION = "app.asgi.application"
INSTALLED_APPS = ["django.contrib.gis", "app.geo"]
MIDDLEWARE = ["app.geo.http.RequestMetadata", "corsheaders.middleware.CorsMiddleware"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True


def postgis_settings(url):
    if not url.startswith(("postgresql://", "postgres://")):
        raise ImproperlyConfigured("DATABASE_URL must be a PostgreSQL URL.")
    try:
        params = conninfo_to_dict(url)
    except ProgrammingError:
        raise ImproperlyConfigured("DATABASE_URL is not a valid PostgreSQL URL.") from None
    keys = {"NAME": "dbname", "USER": "user", "PASSWORD": "password", "HOST": "host", "PORT": "port"}
    connection = {key: params.pop(param, "") for key, param in keys.items()}
    if not connection["NAME"]:
        raise ImproperlyConfigured("DATABASE_URL must name a database.")
    params.setdefault("connect_timeout", "5")
    return {"ENGINE": "django.contrib.gis.db.backends.postgis", "OPTIONS": params, **connection}


DATABASE_URL = os.environ.get("DATABASE_URL")
POSTGIS_ENABLED = bool(DATABASE_URL)
DATABASES = {"default": postgis_settings(DATABASE_URL)} if POSTGIS_ENABLED else {}

CORS_ALLOWED_ORIGINS = csv_env("CORS_ALLOWED_ORIGINS")
CORS_EXPOSE_HEADERS = ["X-Stack-Version", "Retry-After"]
SOIL_REQUESTS_PER_MINUTE = int(os.environ.get("API_REQUESTS_PER_MINUTE", "60"))
TILE_CACHE_SECONDS = int(os.environ.get("TILE_CACHE_SECONDS", "31536000"))
TILE_MAX_ZOOM = 10
GDAL_CACHE_MAX_MB = int(os.environ.get("GDAL_CACHE_MAX_MB", "64"))

STACK_PATH = os.environ.get("STACK_PATH")
MANIFEST_PATH = os.environ.get("MANIFEST_PATH")
DEM90_PATH = os.environ.get("DEM90_PATH")
SLOPE90_PATH = os.environ.get("SLOPE90_PATH")
SLOPE90_UNIT = os.environ.get("SLOPE90_UNIT", "percent")
R2_ENDPOINT_URL = os.environ.get("R2_ENDPOINT_URL")
WOREDA_LOOKUP_PATH = os.environ.get("WOREDA_LOOKUP_PATH")
LAYERS_PATH = os.environ.get("LAYERS_PATH")
FACTOR_LABELS_PATH = os.environ.get("FACTOR_LABELS_PATH")
CROPS_META_PATH = os.environ.get("CROPS_META_PATH")
ATTRIBUTION_PATH = os.environ.get("ATTRIBUTION_PATH")

WOREDA_SOURCE_PATH = os.environ.get("WOREDA_SOURCE_PATH")
PLACES_SOURCE_PATH = os.environ.get("PLACES_SOURCE_PATH")
ROADS_SOURCE_PATH = os.environ.get("ROADS_SOURCE_PATH")
SAMPLES_SOURCE_PATH = os.environ.get("SAMPLES_SOURCE_PATH")
LOAD_AUDIT_DIR = os.environ.get("LOAD_AUDIT_DIR")
REGION_SOURCE_PATH = os.environ.get("REGION_SOURCE_PATH")
DISPLAY_WORK_DIR = os.environ.get("DISPLAY_WORK_DIR")
DISPLAY_OUTPUT_DIR = os.environ.get("DISPLAY_OUTPUT_DIR")
TIPPECANOE_PATH = os.environ.get("TIPPECANOE_PATH", "tippecanoe")
TILE_JOIN_PATH = os.environ.get("TILE_JOIN_PATH", "tile-join")
ASSET_BASE_URL = os.environ.get("ASSET_BASE_URL", "").rstrip("/")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}, "discard": {"class": "logging.NullHandler"}},
    "loggers": {
        "soil.requests": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # Django's development server access log includes the query string.
        "django.server": {"handlers": ["discard"], "propagate": False},
    },
}
