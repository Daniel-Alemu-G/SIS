"""Compute per-woreda offline means by the frozen raster ID (no zonal warp)."""

from django.db import connection, transaction
import numpy as np

from config import grid

from ..catalogue import stats_layers
from ..models import Woreda, WoredaStat
from ..rasters import dataset


def accumulate(ids, mask, values, largest):
    valid = (mask == 1) & (ids > 0) & np.isfinite(values) & (values != grid.NODATA)
    groups = ids[valid]
    return np.bincount(groups, minlength=largest + 1), np.bincount(groups, weights=values[valid], minlength=largest + 1)


def build_stats(runtime):
    package = runtime.package
    lookup = {key: item.pcode for key, item in runtime.lookup.items() if item is not None}
    layers = stats_layers(runtime.layers)
    if not lookup or not layers:
        raise ValueError("no active woreda IDs or continuous layers to aggregate")
    largest = max(lookup)
    counts = np.zeros((len(layers), largest + 1), dtype=np.int64)
    totals = np.zeros(counts.shape, dtype=np.float64)
    indices = [package.indices[name] for name in ("woreda_id", "ethiopia_mask", *layers.values())]
    src = dataset(package.stack_path)
    for _, window in src.block_windows(indices[0]):
        ids, mask, *values = src.read(indices, window=window)
        if not (set(np.unique(ids)) - {0, grid.NODATA} <= lookup.keys()):
            raise ValueError("woreda_id band has an ID absent from the active lookup")
        ids = ids.astype(np.int32)
        for i, layer in enumerate(values):
            n, sums = accumulate(ids, mask, layer, largest)
            counts[i] += n
            totals[i] += sums

    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("LOCK TABLE woreda IN SHARE MODE")
        cursor.execute("LOCK TABLE woreda_stat IN SHARE ROW EXCLUSIVE MODE")
        woredas = {number: (pcode, pk) for number, pcode, pk in Woreda.objects.values_list("raster_id", "pcode", "id")}
        if lookup != {number: pcode for number, (pcode, _) in woredas.items()}:
            raise ValueError("PostGIS woreda IDs do not match the accepted lookup; run load_woredas")
        if not runtime.files_unchanged():
            raise ValueError("serving inputs changed during aggregation; retry with an immutable release")
        rows = []
        for i, key in enumerate(layers):
            for number, (_, pk) in woredas.items():
                count = int(counts[i, number])
                rows.append(WoredaStat(woreda_id=pk, layer=key, stack_version=package.version,
                                       valid_cells=count, mean=float(totals[i, number] / count) if count else None))
        WoredaStat.objects.filter(stack_version=package.version).delete()
        WoredaStat.objects.bulk_create(rows, batch_size=5000)
    return {"stack_version": package.version, "raster_sha256": runtime.meta["raster_sha256"], "loaded": len(rows),
            "layers": {key: {"valid_cells": int(counts[i].sum()), "woredas_with_values": int(np.count_nonzero(counts[i]))}
                       for i, key in enumerate(layers)},
            "method": "Unweighted mean of valid nominal 1 km raster cells grouped by their woreda_id; zero valid cells yields null"}
