"""Validation and audit helpers for offline loaders, never used by HTTP views."""

from contextlib import contextmanager
from hashlib import file_digest
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection
from osgeo import gdal, osr

from config import grid

from ..runtime import configured_path, signature


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


@contextmanager
def vector_layer(path, driver, field_names, layer_name=None):
    with gdal.ExceptionMgr():
        data = gdal.OpenEx(str(path), gdal.OF_VECTOR | gdal.OF_READONLY, allowed_drivers=[driver])
    layer = data.GetLayerByName(layer_name) if layer_name else data.GetLayer(0)
    if layer is None:
        raise ValueError(f"expected vector layer is absent in {path}")
    expected = osr.SpatialReference()
    expected.SetFromUserInput(grid.CRS)
    expected.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    crs = layer.GetSpatialRef()
    if crs is None or not crs.IsSame(expected):
        raise ValueError(f"{path} must use WGS 84 longitude/latitude (no automatic reprojection)")
    fields = {field.GetName() for field in layer.schema}
    if missing := set(field_names) - fields:
        raise ValueError(f"{path} is missing fields: {', '.join(sorted(missing))}")
    yield layer


def fingerprint(path):
    return {"path": str(path), "size_bytes": path.stat().st_size, "sha256": sha256(path)}


def write_audit(directory, name, report):
    path = directory / name
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as temp:
        staged = Path(temp.name)
        try:
            json.dump(report, temp, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
            temp.write("\n")
            temp.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    return path


def require_postgis():
    if not settings.POSTGIS_ENABLED:
        raise CommandError("Set DATABASE_URL to the PostGIS database for this command.")


def update_rows(model, rows, key):
    """Update by source identity so reloading does not break references."""
    fields = [f.name for f in model._meta.concrete_fields if not f.primary_key and f.name != key]
    model.objects.bulk_create(rows, batch_size=100, update_conflicts=True, unique_fields=[key], update_fields=fields)
    model.objects.exclude(**{f"{key}__in": [getattr(row, key) for row in rows]}).delete()


class LoadCommand(BaseCommand):
    source_setting = None
    table = None
    load = None

    def handle(self, *args, **options):
        require_postgis()
        try:
            path = configured_path(self.source_setting)
            output = configured_path("LOAD_AUDIT_DIR")
            output.mkdir(parents=True, exist_ok=True)
            initial = signature(path)
            source = fingerprint(path)
            report = self.load(path, initial, source)
            audit = write_audit(output, f"{self.table}.json", {"source": source, **report})
            # Outside atomic(); user-facing reads never call VACUUM or a loader.
            with connection.cursor() as cursor:
                cursor.execute(f"VACUUM (ANALYZE) {self.table}")
        except (OSError, ValueError, KeyError, RuntimeError, DatabaseError, ImproperlyConfigured) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{self.table}: {report['loaded']:,} loaded from {report['source_rows']:,} source rows; audit: {audit}")


def unchanged(path, initial):
    if signature(path) != initial:
        raise ValueError(f"source changed during load: {path}")
