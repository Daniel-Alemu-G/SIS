from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from subprocess import CalledProcessError

from app.geo.ingest.common import require_postgis
from app.geo.ingest.display import build_display
from app.geo.runtime import configured_path, get_runtime


class Command(BaseCommand):
    help = "Build two-layer roads.pmtiles and gzip-ready display boundaries from approved named objects."

    def handle(self, *args, **options):
        require_postgis()
        try:
            report, directory = build_display(get_runtime(), configured_path("REGION_SOURCE_PATH"),
                                              configured_path("DISPLAY_WORK_DIR"), configured_path("DISPLAY_OUTPUT_DIR"))
        except (OSError, ValueError, KeyError, RuntimeError, CalledProcessError, DatabaseError, ImproperlyConfigured) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Display assets in {directory}: {report['roads']}; boundaries {report['boundaries']}")
