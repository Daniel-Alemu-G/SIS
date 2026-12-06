from app.geo.ingest.common import LoadCommand
from app.geo.ingest.roads import load_roads


class Command(LoadCommand):
    help = "Load approved motor roads and derive capital context for unnamed lines."
    source_setting = "ROADS_SOURCE_PATH"
    table = "road"
    load = staticmethod(load_roads)
