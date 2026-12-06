"""Assemble the point contract; scoring formulas remain in the frozen engine."""

from decimal import Decimal, ROUND_HALF_UP
import math

from .rasters import sample_exact
from .runtime import SEASONS
from .woreda_lookup import location


RESOLUTION = "nominal 1 km cell"
TIER_LABELS = {"basic": "Basic estimate (SoilGrids only, micronutrients not checked)",
               "partial": "Partly detailed", "detailed": "Detailed (backed by nearby measured samples)"}
NUTRIENTS = {"nitrogen": ("%", 10_000), "phosphorus": ("mg/100kg", 1), "potassium": ("mg/kg", 1),
             "organic_carbon": ("%", 10), "ph": ("", 1)}


def value_source(band, bands):
    if band == "sg_p":
        return "Africa-wide SoilGrids product"
    if band.startswith("sg_"):
        return "SoilGrids"
    if band.startswith("es_"):
        return "EthioSIS estimate (IDW)"
    return bands[band]["source"] if band in bands else None


def presentation(runtime, factor, season=None):
    label = runtime.labels.get(factor["id"])
    band = factor["band"]
    seasonal = "<season>" in band
    band = (band.replace("<season>", season) if season else None) if seasonal else band
    status = factor["direction"]
    direction = status if status in ("low", "high") else None
    text = label.get(f"{direction}_text", factor["direction_text"]) if label is not None and direction else None
    result = {"id": factor["id"], "name": (label or {}).get("name", factor["name"]), "band": band,
              "season": season if seasonal else None, "group": (label or {}).get("group"),
              "value": factor["value"], "unit": factor["unit"], "score": factor["score"],
              "shape": factor["shape"], **factor["zones"], "ideal_min": factor["ideal_min"],
              "ideal_max": factor["ideal_max"], "status": status, "limiting": factor["limiting"],
              "source": factor["source"], "value_source": value_source(band, runtime.package.bands) if band else None,
              "resolution": RESOLUTION}
    if factor["id"] == "rain_reliability":
        target = runtime.meta["scoring"]["reliability_threshold_ratio"]
        result["note"] = (f"Chance of receiving at least {target:.0%} of the season's mean rainfall (Normal approximation). "
                          "Not the chance of meeting the crop's water need.")
    return result, direction, text


def tier(runtime, weight):
    if weight is None:
        return None
    if weight >= runtime.meta["scoring"]["detailed_label_min_weight"]:
        return "detailed"
    return "partial" if weight > 0 else "basic"


def lookup_class(package, bands, name):
    return package.bands[name]["lookup"].get(str(bands[name]))


def soil_report(runtime, bands, breakdown, mode):
    package = runtime.package
    data_weight = bands["data_weight"]
    badge = tier(runtime, data_weight)
    dominant = ("detailed" if badge == "detailed" else "basic") if badge is not None else None
    limiting_id = lookup_class(package, bands, "soil_limiting_factor")
    factors, directions = {}, {}
    for factor in breakdown["soil"]["factors"]:
        row, direction, text = presentation(runtime, factor)
        row.update(tier=factor["group"], source=row["value_source"], threshold_source=factor["source"])
        factors[row["id"]] = row
        directions[row["id"]] = (direction, text)
    limiting = {"id": limiting_id, "name": factors[limiting_id]["name"]} if limiting_id else None
    weak = []
    if limiting is not None:
        eligible = (row for row in factors.values() if row["score"] is not None and row["score"] < 0.6
                    and (dominant == "detailed" or row["tier"] == "basic"))
        for row in sorted(eligible, key=lambda row: row["score"])[:2]:
            direction, text = directions[row["id"]]
            weak.append({"id": row["id"], "name": row["name"], "direction": direction, "text": text, "score": row["score"]})
    quality = {"score": bands["soil_quality"], "tier": badge, "tier_label": TIER_LABELS.get(badge),
               "data_weight": data_weight, "dominant_tier": dominant, "limiting_factor": limiting, "limiting_factors": weak}
    risk = bands["drought_risk"]
    units = package.manifest["scoring"]["configuration"]["band_units"]
    properties = {}
    for name, value in bands.items():
        unit = units.get(name, package.bands[name].get("unit"))
        properties[name] = {"value": value, "unit": unit if unit != "TBD" else None,
                            "source": value_source(name, package.bands), "resolution": RESOLUTION}
    soil = {"status": "ok" if bands["soil_score_overall"] is not None else "missing_input",
            "overall_score": bands["soil_score_overall"], "quality": quality, "properties": properties,
            "drought_penalty": runtime.meta["scoring"]["drought_weight"] * risk if risk is not None else None}
    if mode == "soil":
        quality["factors"] = list(factors.values())
        soil["nutrients"] = []
        for nutrient, (unit, divisor) in NUTRIENTS.items():
            row = dict(factors[nutrient], display_unit=unit)
            for key in ("value", "ideal_min", "ideal_max", "a", "b", "c", "d"):
                row[f"display_{key}"] = row[key] / divisor if row[key] is not None else None
            if row["band"].startswith("es_"):
                row["confidence"] = bands["es_confidence"]
            soil["nutrients"].append(row)
    return soil


def explanation(name, score, row, kind, text):
    shown = (Decimal(str(score)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    measurement = f"{row['value']:.4g} {row['unit'] or ''}".rstrip() if row["value"] is not None else ""
    details = ", ".join(filter(None, (measurement, text)))
    factor = f"{row['name']} ({details})" if details else row["name"]
    if kind == "additional":
        return f"{name} viability {shown}: held back by soil and terrain conditions. Weakest factor: {factor}."
    return f"{name} viability {shown}: limited by {factor}."


def viability_report(runtime, bands, breakdown, mode, crop):
    crops = runtime.crops
    scores = [{"crop": key, "display_name": row["display_name"], "score": bands[row["layer_id"]]} for key, row in crops.items()]
    scores.sort(key=lambda row: (row["score"] is None, -(row["score"] or 0), crops[row["crop"]]["index"]))
    code = bands["best_crop"]
    best_id = lookup_class(runtime.package, bands, "best_crop") if code else None
    margin = bands["best_crop_margin"]
    best = {"status": "no_data" if code is None else "none_reach_minimum" if code == 0 else "ok",
            "crop": best_id, "display_name": crops[best_id]["display_name"] if best_id else None,
            "score": bands["best_crop_score"], "margin": margin,
            "multiple_suited": margin is not None and margin < runtime.meta["scoring"]["best_crop_tie_margin"]}
    landcover = bands["landcover"]
    excluded = landcover in (None, 50, 80)
    report = {"status": "excluded_land_cover" if excluded else "ok" if scores[0]["score"] is not None else "missing_input",
              "all": scores, "best": best}
    if crop is None:
        return report
    source = breakdown["crops"][crop]
    layer_id = crops[crop]["layer_id"]
    score = bands[layer_id]
    limit = lookup_class(runtime.package, bands, f"{layer_id}_limiting")
    rows, descriptions = [], {}
    for factor in source["factors"]:
        row, direction, text = presentation(runtime, factor, source["chosen_season"])
        row.update(scoring_group=factor["group"], limiting=row["id"] == limit)
        rows.append(row)
        descriptions[row["id"]] = (row, direction, text)
    hard_zero = score is not None and descriptions["slope_deg"][0]["score"] == 0
    badge = tier(runtime, bands["data_weight"])
    selected = {"crop": crop, "display_name": crops[crop]["display_name"], "score": score,
                "tier": badge, "tier_label": TIER_LABELS.get(badge), "data_weight": bands["data_weight"],
                "chosen_season": source["chosen_season"], "limiting": None, "explanation": None}
    if limit is not None:
        row, direction, text = descriptions[limit]
        kind = "slope_hard_zero" if hard_zero else row["scoring_group"]
        selected["limiting"] = {"id": limit, "name": row["name"], "kind": kind, "direction": direction, "text": text}
        selected["explanation"] = explanation(selected["display_name"], score, row, kind, text)
    if mode == "viability":
        rows.sort(key=lambda row: (not row["limiting"], row["score"] is None, row["score"] or 0))
        selected.update({key: source[key] if score is not None else None for key in ("gate", "additional_score", "modifier")},
                        floor=runtime.meta["scoring"]["fertility_floor"],
                        slope_hard_zero=hard_zero if score is not None else None, factors=rows)
    if score is None and not excluded:
        report["status"] = "missing_input"
    report["selected"] = selected
    return report


def point_report(runtime, cell, bands, lon, lat, mode, crop):
    breakdown = runtime.package.engine.score_cell(bands)
    slope = sample_exact(runtime.slope, lon, lat)
    rainfall = {season: {key: bands[f"{season}_{key}"] for key in ("mean_mm", "std_mm", "cv")} for season in SEASONS}
    rainfall.update(main_season=breakdown["main_season"], drought_risk=bands["drought_risk"],
                    drought_basis="CV of the main rainy season (larger kiremt or belg mean; bega excluded)",
                    source=value_source("kiremt_mean_mm", runtime.package.bands), resolution=RESOLUTION)
    landcover = bands["landcover"]
    return {"stack_version": runtime.package.version,
            "query": {"lon": lon, "lat": lat, "mode": mode, "crop": crop}, "cell": cell,
            "location": location(runtime.lookup.get(bands["woreda_id"]), "cell_centre"),
            "landcover": {"code": landcover,
                          "label": runtime.layers.get("landcover", {}).get("classes", {}).get(str(landcover), {}).get("label"),
                          "source": value_source("landcover", runtime.package.bands), "resolution": RESOLUTION},
            "terrain": {
                "elevation": {"value_m": sample_exact(runtime.dem, lon, lat), "resolution_m": 90,
                              "source": "Copernicus DEM GLO-90", "cell_mean_1km_m": bands["elevation_m"]},
                "slope": {"value_deg": math.degrees(math.atan(slope / 100)) if slope is not None else None,
                          "native_value": slope, "native_unit": "percent", "conversion": "degrees(arctan(percent / 100))",
                          "source": "Copernicus DEM-derived Albers slope", "resolution_m": 90,
                          "cell_mean_1km_deg": bands["slope_mean_deg"]},
            }, "rainfall": rainfall,
            "temperature": {**{season: {"mean_c": bands[f"tmean_{season}_c"]} for season in SEASONS},
                            "source": value_source("tmean_kiremt_c", runtime.package.bands), "resolution": RESOLUTION},
            "soil": soil_report(runtime, bands, breakdown, mode),
            "viability": viability_report(runtime, bands, breakdown, mode, crop),
            "unavailable": [{"section": "fertilizer", "reason": "no sourced rules table"},
                            {"section": "markets", "reason": "no approved market locations"}],
            "attribution": runtime.meta["attribution"]}
