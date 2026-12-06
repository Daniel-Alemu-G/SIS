from app.geo.ingest.admin import load_woredas
from app.geo.ingest.common import LoadCommand


class Command(LoadCommand):
    help = "Load the full supplied woreda polygons using the published raster IDs."
    source_setting = "WOREDA_SOURCE_PATH"
    table = "woreda"
    load = staticmethod(load_woredas)
