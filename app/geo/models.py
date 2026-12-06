"""Full-resolution named objects and offline aggregates; no mutable scoring tables."""

from django.contrib.gis.db import models
from django.contrib.postgres.indexes import GinIndex, GistIndex
from django.db.models import Q

from .road_policy import MAIN, OTHER


class Woreda(models.Model):
    pcode = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=120, db_index=True)
    zone_pcode = models.CharField(max_length=8)
    zone_name = models.CharField(max_length=120)
    region_pcode = models.CharField(max_length=8)
    region_name = models.CharField(max_length=120)
    raster_id = models.PositiveIntegerField(unique=True)
    centroid = models.PointField(srid=4326, spatial_index=False)
    geom = models.MultiPolygonField(srid=4326)

    class Meta:
        db_table = "woreda"
        indexes = [GinIndex(fields=["name"], name="woreda_name_trgm", opclasses=["gin_trgm_ops"])]
        constraints = [models.CheckConstraint(condition=Q(raster_id__range=(1, 65535)), name="woreda_raster_id_uint16")]


class Place(models.Model):
    source_id = models.CharField(max_length=160, unique=True)
    source = models.CharField(max_length=160)
    source_version = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=160, db_index=True)
    admin_level = models.PositiveSmallIntegerField()
    local_pcode = models.CharField(max_length=20, blank=True)
    # One capital carries ET0420112; this is source metadata, not a Woreda FK.
    woreda_pcode = models.CharField(max_length=20, blank=True)
    woreda_name = models.CharField(max_length=120, blank=True)
    zone_pcode = models.CharField(max_length=8, blank=True)
    zone_name = models.CharField(max_length=120, blank=True)
    region_pcode = models.CharField(max_length=8, blank=True)
    region_name = models.CharField(max_length=120, blank=True)
    geom = models.PointField(srid=4326)

    class Meta:
        db_table = "place"
        indexes = [GinIndex(fields=["name"], name="place_name_trgm", opclasses=["gin_trgm_ops"])]
        constraints = [models.CheckConstraint(condition=Q(admin_level__range=(0, 3)), name="place_capital_admin_level")]


class Road(models.Model):
    source_id = models.CharField(max_length=80, db_index=True)
    source_part = models.PositiveIntegerField()
    fclass = models.CharField(max_length=30, db_index=True)
    name = models.CharField(max_length=160, blank=True)
    source_names = models.JSONField(default=dict)
    ref = models.CharField(max_length=30, blank=True)
    surface = models.CharField(max_length=30, blank=True)
    context_capital = models.ForeignKey(Place, null=True, on_delete=models.SET_NULL)
    derived_context = models.CharField(max_length=240, blank=True)
    context_provenance = models.CharField(max_length=80, blank=True)
    is_main = models.BooleanField(default=False)
    geom = models.LineStringField(srid=4326)

    class Meta:
        db_table = "road"
        indexes = [GistIndex(fields=["geom"], condition=Q(is_main=True), name="road_main_gist")]
        constraints = [models.UniqueConstraint(fields=("source_id", "source_part"), name="road_source_part_key"),
                       models.CheckConstraint(condition=Q(is_main=True, fclass__in=MAIN) | Q(is_main=False, fclass__in=OTHER),
                                              name="road_approved_motor_classes")]


class SoilSample(models.Model):
    plot_code = models.CharField(max_length=40, blank=True)
    geom = models.PointField(srid=4326)
    ca = models.FloatField(null=True)
    oc = models.FloatField(null=True, help_text="Measured OC in %, not an IDW input")
    cu = models.FloatField(null=True)
    fe = models.FloatField(null=True)
    mg = models.FloatField(null=True)
    mn = models.FloatField(null=True)
    mo = models.FloatField(null=True)
    p = models.FloatField(null=True, help_text="Measured P in mg/kg; not the stack phosphorus product")
    k = models.FloatField(null=True)
    si = models.FloatField(null=True)
    na = models.FloatField(null=True)
    s = models.FloatField(null=True)
    zn = models.FloatField(null=True)

    class Meta:
        db_table = "soil_sample"


class WoredaStat(models.Model):
    woreda = models.ForeignKey(Woreda, on_delete=models.CASCADE)
    layer = models.CharField(max_length=60)
    stack_version = models.PositiveSmallIntegerField()
    mean = models.FloatField(null=True)
    valid_cells = models.PositiveIntegerField()

    class Meta:
        db_table = "woreda_stat"
        constraints = [models.UniqueConstraint(fields=("stack_version", "layer", "woreda"), name="woreda_stat_layer_key")]
