"""Motor-road classes approved in data/inventory_report.md §§5.2 and 11."""

MAIN = ("motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link", "primary_link", "secondary_link")
LOCAL = ("tertiary", "tertiary_link")
MINOR = ("unclassified", "residential", "living_street", "service", "road")
OTHER = (*LOCAL, *MINOR, "track")
LABELS = {**dict.fromkeys(MAIN, "main road"), **dict.fromkeys(LOCAL, "local road"),
          **dict.fromkeys(MINOR, "minor road"), "track": "track"}
CAPITAL_CONTEXT = "derived_nearest_administrative_capital"
CAPITAL_SOURCE = "administrative_capitals"
CENTRE_COVERAGE = "Approved administrative capitals only; not a complete town or market catalogue."
