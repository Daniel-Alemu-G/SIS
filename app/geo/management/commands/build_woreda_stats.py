from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection

from app.geo.ingest.common import require_postgis, write_audit
from app.geo.ingest.stats import build_stats
from app.geo.runtime import configured_path, get_runtime


class Command(BaseCommand):
    help = "Build versioned woreda means of published continuous layers from the accepted raster IDs."

    def handle(self, *args, **options):
        require_postgis()
        try:
            directory = configured_path("LOAD_AUDIT_DIR")
            directory.mkdir(parents=True, exist_ok=True)
            report = build_stats(get_runtime())
            path = write_audit(directory, "woreda_stat.json", report)
            with connection.cursor() as cursor:
                cursor.execute("VACUUM (ANALYZE) woreda_stat")
        except (OSError, ValueError, DatabaseError, RuntimeError, ImproperlyConfigured) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{report['loaded']:,} woreda statistics across {len(report['layers'])} layers; audit: {path}")
