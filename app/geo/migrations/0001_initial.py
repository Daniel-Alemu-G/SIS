import django.contrib.gis.db.models.fields
import django.contrib.postgres.indexes
import django.db.models.deletion
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        TrigramExtension(),
        migrations.CreateModel(
            name='SoilSample',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('plot_code', models.CharField(blank=True, max_length=40)),
                ('geom', django.contrib.gis.db.models.fields.PointField(srid=4326)),
                ('ca', models.FloatField(null=True)),
                ('oc', models.FloatField(help_text='Measured OC in %, not an IDW input', null=True)),
                ('cu', models.FloatField(null=True)),
                ('fe', models.FloatField(null=True)),
                ('mg', models.FloatField(null=True)),
                ('mn', models.FloatField(null=True)),
                ('mo', models.FloatField(null=True)),
                ('p', models.FloatField(help_text='Measured P in mg/kg; not the stack phosphorus product', null=True)),
                ('k', models.FloatField(null=True)),
                ('si', models.FloatField(null=True)),
                ('na', models.FloatField(null=True)),
                ('s', models.FloatField(null=True)),
                ('zn', models.FloatField(null=True)),
            ],
            options={
                'db_table': 'soil_sample',
            },
        ),
        migrations.CreateModel(
            name='Place',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source_id', models.CharField(max_length=160, unique=True)),
                ('source', models.CharField(max_length=160)),
                ('source_version', models.CharField(blank=True, max_length=40)),
                ('name', models.CharField(db_index=True, max_length=160)),
                ('admin_level', models.PositiveSmallIntegerField()),
                ('local_pcode', models.CharField(blank=True, max_length=20)),
                ('woreda_pcode', models.CharField(blank=True, max_length=20)),
                ('woreda_name', models.CharField(blank=True, max_length=120)),
                ('zone_pcode', models.CharField(blank=True, max_length=8)),
                ('zone_name', models.CharField(blank=True, max_length=120)),
                ('region_pcode', models.CharField(blank=True, max_length=8)),
                ('region_name', models.CharField(blank=True, max_length=120)),
                ('geom', django.contrib.gis.db.models.fields.PointField(srid=4326)),
            ],
            options={
                'db_table': 'place',
                'indexes': [django.contrib.postgres.indexes.GinIndex(fields=['name'], name='place_name_trgm', opclasses=['gin_trgm_ops'])],
                'constraints': [models.CheckConstraint(condition=models.Q(('admin_level__range', (0, 3))), name='place_capital_admin_level')],
            },
        ),
        migrations.CreateModel(
            name='Woreda',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('pcode', models.CharField(max_length=8, unique=True)),
                ('name', models.CharField(db_index=True, max_length=120)),
                ('zone_pcode', models.CharField(max_length=8)),
                ('zone_name', models.CharField(max_length=120)),
                ('region_pcode', models.CharField(max_length=8)),
                ('region_name', models.CharField(max_length=120)),
                ('raster_id', models.PositiveIntegerField(unique=True)),
                ('centroid', django.contrib.gis.db.models.fields.PointField(spatial_index=False, srid=4326)),
                ('geom', django.contrib.gis.db.models.fields.MultiPolygonField(srid=4326)),
            ],
            options={
                'db_table': 'woreda',
                'indexes': [django.contrib.postgres.indexes.GinIndex(fields=['name'], name='woreda_name_trgm', opclasses=['gin_trgm_ops'])],
                'constraints': [models.CheckConstraint(condition=models.Q(('raster_id__range', (1, 65535))), name='woreda_raster_id_uint16')],
            },
        ),
        migrations.CreateModel(
            name='Road',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source_id', models.CharField(db_index=True, max_length=80)),
                ('source_part', models.PositiveIntegerField()),
                ('fclass', models.CharField(db_index=True, max_length=30)),
                ('name', models.CharField(blank=True, max_length=160)),
                ('source_names', models.JSONField(default=dict)),
                ('ref', models.CharField(blank=True, max_length=30)),
                ('surface', models.CharField(blank=True, max_length=30)),
                ('derived_context', models.CharField(blank=True, max_length=240)),
                ('context_provenance', models.CharField(blank=True, max_length=80)),
                ('is_main', models.BooleanField(default=False)),
                ('geom', django.contrib.gis.db.models.fields.LineStringField(srid=4326)),
                ('context_capital', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to='geo.place')),
            ],
            options={
                'db_table': 'road',
                'indexes': [django.contrib.postgres.indexes.GistIndex(condition=models.Q(('is_main', True)), fields=['geom'], name='road_main_gist')],
                'constraints': [models.UniqueConstraint(fields=('source_id', 'source_part'), name='road_source_part_key'), models.CheckConstraint(condition=models.Q(models.Q(('fclass__in', ('motorway', 'trunk', 'primary', 'secondary', 'motorway_link', 'trunk_link', 'primary_link', 'secondary_link')), ('is_main', True)), models.Q(('fclass__in', ('tertiary', 'tertiary_link', 'unclassified', 'residential', 'living_street', 'service', 'road', 'track')), ('is_main', False)), _connector='OR'), name='road_approved_motor_classes')],
            },
        ),
        migrations.CreateModel(
            name='WoredaStat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('layer', models.CharField(max_length=60)),
                ('stack_version', models.PositiveSmallIntegerField()),
                ('mean', models.FloatField(null=True)),
                ('valid_cells', models.PositiveIntegerField()),
                ('woreda', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='geo.woreda')),
            ],
            options={
                'db_table': 'woreda_stat',
                'constraints': [models.UniqueConstraint(fields=('stack_version', 'layer', 'woreda'), name='woreda_stat_layer_key')],
            },
        ),
        migrations.RunSQL(
            [
                'CREATE INDEX road_geography_gist ON road USING gist ((geom::geography))',
                'CREATE INDEX road_main_geography_gist ON road USING gist ((geom::geography)) WHERE is_main',
                'CREATE INDEX place_geography_gist ON place USING gist ((geom::geography))',
                'CREATE INDEX sample_geography_gist ON soil_sample USING gist ((geom::geography))',
            ],
            [
                'DROP INDEX sample_geography_gist',
                'DROP INDEX place_geography_gist',
                'DROP INDEX road_main_geography_gist',
                'DROP INDEX road_geography_gist',
            ],
        ),
    ]
