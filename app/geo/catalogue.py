"""Resolve presentation-only configuration against the frozen band manifest."""

import math
import re


_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_LAYER_ID = re.compile(r"[a-z][a-z0-9_]{0,59}\Z")


def _color(value):
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _stops(stops):
    return (len(stops) >= 2 and stops[0][0] == 0 and stops[-1][0] == 1
            and all(_color(color) and 0 <= position <= 1 for position, color in stops)
            and all(p[0] < q[0] for p, q in zip(stops, stops[1:])))


def layer_catalogue(config, bands, crops):
    ramps, layers = {}, {}
    for name, ramp in config["ramps"].items():
        if "stops" in ramp and _stops(ramp["stops"]):
            ramps[name] = {"stops": ramp["stops"]}
    for name, ramp in config["ramps"].items():
        if (base := ramp.get("reverse_of")) in ramps:
            ramps[name] = {"stops": [[1 - p, color] for p, color in reversed(ramps[base]["stops"])]}

    for source in config["layers"]:
        layer = dict(source)
        key = layer["id"]
        if not _LAYER_ID.fullmatch(key) or key in layers:
            raise ValueError(f"invalid or duplicate layer ID: {key}")
        band = bands.get(layer.setdefault("band", key))
        kind = layer.setdefault("type", "continuous")
        if kind not in {"continuous", "categorical"}:
            raise ValueError(f"invalid layer type for {key}: {kind}")
        layer["resampling"] = "nearest" if kind == "categorical" else "bilinear"
        unit = layer.setdefault("unit", band.get("unit") if band else None)
        if unit == "TBD" or layer.get("display", {}).get("unit") == "TBD":
            continue
        reason = layer.pop("pending", None)
        if band is None:
            reason = "Band is absent from this stack"
        elif kind == "categorical":
            classes = layer.get("classes", {})
            if key == "best_crop":
                classes = {code: {"label": "No crop reaches the minimum" if crop == "none" else crops[crop]["display_name"],
                                  **({"color": classes[code]["color"]} if _color(classes.get(code, {}).get("color")) else {})}
                           for code, crop in band["lookup"].items()}
            layer["classes"] = {code: {k: v for k, v in item.items() if k != "color" or _color(v)}
                                for code, item in classes.items()}
            layer.setdefault("legend", {"type": "classes"})
            if not classes or not all(_color(item.get("color")) for item in classes.values()):
                reason = reason or "Categorical palette is incomplete"
        else:
            stats = band.get("statistics", {})
            if layer["category"] == "viability":
                layer.update(unit=None, min=0, max=1, ramp="score",
                             legend={"type": "gradient", "labels": ["WORST (0)", "MODERATE (50)", "BEST (100)"],
                                     "ticks": [0, 25, 50, 75, 100]})
            layer.setdefault("min", stats.get("min"))
            layer.setdefault("max", stats.get("max"))
            layer.setdefault("ramp", "sequential")
            layer.setdefault("legend", {"type": "gradient", "labels": ["Low", "High"]})
            low, high = layer["min"], layer["max"]
            if low is None or high is None or not (math.isfinite(low) and math.isfinite(high) and low < high):
                reason = reason or "Display range is missing or invalid"
            elif layer["ramp"] not in ramps:
                reason = reason or "Colour ramp is unavailable"
            elif layer.get("fade_by_confidence") and "es_confidence" not in bands:
                reason = reason or "Confidence band is absent from this stack"
        layer["available"] = reason is None
        if reason is not None:
            layer["unavailable_reason"] = reason
        layers[key] = layer
    return ramps, layers


def stats_layers(layers):
    return {key: layer["band"] for key, layer in layers.items()
            if layer["available"] and layer["type"] == "continuous"}
