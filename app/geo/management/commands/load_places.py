from app.geo.ingest.admin import load_places
from app.geo.ingest.common import LoadCommand


class Command(LoadCommand):
    help = "Load the approved administrative capital points (not all towns)."
    source_setting = "PLACES_SOURCE_PATH"
    table = "place"
    load = staticmethod(load_places)
