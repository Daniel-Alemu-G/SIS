"""Read the persisted ID mapping used by the published woreda raster."""

from dataclasses import dataclass
import csv


@dataclass(frozen=True)
class WoredaRecord:
    raster_id: int
    pcode: str
    name: str
    zone_pcode: str
    zone_name: str
    region_pcode: str
    region_name: str
    source_version: str
    valid_on: str


def read_lookup(path):
    records, pcodes = {}, set()
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            number = int(row["raster_id"])
            pcode = row["adm3_pcode"]
            if not 0 < number <= 65535 or not pcode or number in records or pcode in pcodes:
                raise ValueError(f"invalid or duplicate woreda raster ID/P-code: {number}/{pcode}")
            if row["active"] not in {"0", "1"}:
                raise ValueError(f"invalid active flag for woreda {pcode}")
            pcodes.add(pcode)
            records[number] = WoredaRecord(
                number, pcode, row["adm3_name"], row["adm2_pcode"], row["adm2_name"],
                row["adm1_pcode"], row["adm1_name"], row["source_version"], row["valid_on"],
            ) if row["active"] == "1" else None
    return records


def location(record, method):
    if record is None:
        return None
    return {"method": method, "woreda": {"pcode": record.pcode, "name": record.name},
            "zone": {"pcode": record.zone_pcode, "name": record.zone_name},
            "region": {"pcode": record.region_pcode, "name": record.region_name}}
