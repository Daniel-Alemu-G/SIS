from app.geo.ingest.common import LoadCommand
from app.geo.ingest.samples import load_samples


class Command(LoadCommand):
    help = "Clean and load EthioSIS field sample points; do not change IDW or scoring."
    source_setting = "SAMPLES_SOURCE_PATH"
    table = "soil_sample"
    load = staticmethod(load_samples)
