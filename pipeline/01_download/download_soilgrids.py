"""
Download SoilGrids layers for Ethiopia, one GeoTIFF per property per depth.
Pausable and resumable.

Controls while running:  p = pause / resume   q = quit safely

Output layout (next to this script):
  phh2o/phh2o_0-5cm_mean.tif, ..., sand/, clay/, silt/, cec/, soc/, cfvo/

How resuming works:
  - Each file is downloaded in strips of CHUNK rows into <name>.partial.tif.
  - <name>.progress.json records which strips are finished (saved after every strip).
  - When all strips are done, the file is tagged COMPLETE and renamed to <name>.tif.
  - On every run, finished files are verified (size, CRS, bands, tag, readable data).
    Broken ones are re-downloaded, partial ones continue from the last finished strip.

Install:  pip install rasterio numpy geopandas
"""

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling
from rasterio.windows import Window, transform as window_transform

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent

WEST, SOUTH, EAST, NORTH = 32.9, 3.4, 48.0, 14.9
RES = 0.01  # ~1.1 km. Use 0.0025 for native 250 m (16x larger).

LAYERS = {
    "phh2o": 10,  # pH
    "sand":  10,  # %
    "clay":  10,  # %
    "silt":  10,  # %
    "cec":   10,  # cmol(c)/kg
    "soc":   10,  # g/kg
    "cfvo":  10,  # vol %
}
DEPTHS = ["0-5cm", "5-15cm", "15-30cm"]
STAT = "mean"

BORDER_FILE = SCRIPT_DIR / "ethiopia.geojson"  # set to None to skip
NODATA = -9999.0
BASE_URL = "/vsicurl/https://files.isric.org/soilgrids/latest/data"

CHUNK = 128          # rows per strip; also the GeoTIFF tile size (multiple of 16)
RETRIES = 3          # attempts per strip before giving up on the file for this run
RETRY_WAIT = 5       # seconds between attempts

GDAL_OPTIONS = {
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "5",
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
}


# ---------------------------------------------------------------------------
# Keyboard: non-blocking single key reads (Windows + Linux/macOS)
# ---------------------------------------------------------------------------
class QuitRequested(Exception):
    pass


class Keys:
    def __init__(self):
        self.enabled = sys.stdin.isatty()
        self._old = None

    def __enter__(self):
        if self.enabled and os.name != "nt":
            import termios, tty
            self._fd = sys.stdin.fileno()
            self._old = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
        return self

    def __exit__(self, *exc):
        if self._old is not None:
            import termios
            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)

    def poll(self):
        if not self.enabled:
            return None
        if os.name == "nt":
            import msvcrt
            return msvcrt.getwch().lower() if msvcrt.kbhit() else None
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.read(1).lower()
        return None

    def checkpoint(self):
        """Call between strips: handles pause / quit."""
        key = self.poll()
        if key == "q":
            raise QuitRequested
        if key == "p":
            print("\n  || PAUSED. Press p to resume, q to quit.")
            while True:
                time.sleep(0.1)
                key = self.poll()
                if key == "p":
                    print("  >> Resumed")
                    return
                if key == "q":
                    raise QuitRequested


# ---------------------------------------------------------------------------
# Output grid + border mask (True = outside Ethiopia)
# ---------------------------------------------------------------------------
width = round((EAST - WEST) / RES)
height = round((NORTH - SOUTH) / RES)
transform = from_origin(WEST, NORTH, RES, RES)
n_chunks = -(-height // CHUNK)
print(f"Grid: {width} x {height} ({width * height:,} pixels), {n_chunks} strips per file")

outside_border = None
border_sig = None
if BORDER_FILE and Path(BORDER_FILE).exists():
    import geopandas as gpd
    from rasterio.features import geometry_mask

    border = gpd.read_file(BORDER_FILE).to_crs("EPSG:4326")
    outside_border = geometry_mask(
        border.geometry, out_shape=(height, width), transform=transform, invert=False
    )
    border_sig = Path(BORDER_FILE).stat().st_size
    print(f"Border mask applied from {Path(BORDER_FILE).name}")
else:
    print("No border file found: output will be the full bounding box")


# ---------------------------------------------------------------------------
# Verification and progress helpers
# ---------------------------------------------------------------------------
def signature(prop, depth):
    return {
        "prop": prop, "depth": depth, "stat": STAT,
        "bbox": [WEST, SOUTH, EAST, NORTH], "res": RES,
        "chunk": CHUNK, "border": border_sig,
    }


def is_valid_final(path, prop, depth):
    """True only if the file is a complete, readable download matching current settings."""
    try:
        with rasterio.open(path) as src:
            tags = src.tags()
            if (src.width, src.height, src.count) != (width, height, 1):
                return False
            if src.crs is None or src.crs.to_string() != "EPSG:4326":
                return False
            if not src.transform.almost_equals(transform):
                return False
            if tags.get("COMPLETE") != "yes" or tags.get("SIGNATURE") != json.dumps(signature(prop, depth)):
                return False
            # read every strip to catch truncated/corrupt data
            for r in range(0, height, CHUNK):
                src.read(1, window=Window(0, r, width, min(CHUNK, height - r)))
        return True
    except Exception:
        return False


def load_progress(progress_path, partial_path, sig):
    """Return set of finished strip indices, or empty set if nothing usable."""
    if not (progress_path.exists() and partial_path.exists()):
        return set()
    try:
        info = json.loads(progress_path.read_text())
        if info.get("signature") != sig:
            return set()
        with rasterio.open(partial_path) as src:
            if (src.width, src.height, src.count) != (width, height, 1):
                return set()
        return {i for i in info.get("done", []) if 0 <= i < n_chunks}
    except Exception:
        return set()


def save_progress(progress_path, sig, done):
    tmp = progress_path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"signature": sig, "done": sorted(done)}))
    os.replace(tmp, progress_path)


def create_partial(path, desc):
    with rasterio.open(
        path, "w", driver="GTiff", height=height, width=width, count=1,
        dtype="float32", crs="EPSG:4326", transform=transform, nodata=NODATA,
        compress="deflate", tiled=True, blockxsize=CHUNK, blockysize=CHUNK,
        sparse_ok=True,
    ) as dst:
        dst.set_band_description(1, desc)


# ---------------------------------------------------------------------------
# Download one file, strip by strip
# ---------------------------------------------------------------------------
def download_file(prop, depth, divide_by, out_path, keys):
    name = f"{prop}_{depth}_{STAT}"
    partial = out_path.with_name(name + ".partial.tif")
    progress = out_path.with_name(name + ".progress.json")
    sig = signature(prop, depth)
    url = f"{BASE_URL}/{prop}/{name}.vrt"

    done = load_progress(progress, partial, sig)
    if done:
        print(f"Resuming {name}: {len(done)}/{n_chunks} strips already done")
    else:
        print(f"Fetching {name}\n  {url}")
        create_partial(partial, name)
        save_progress(progress, sig, done)

    with rasterio.Env(**GDAL_OPTIONS):
        src = None
        try:
            for idx in range(n_chunks):
                if idx in done:
                    continue
                keys.checkpoint()

                row_off = idx * CHUNK
                h = min(CHUNK, height - row_off)
                window = Window(0, row_off, width, h)
                out = np.full((h, width), NODATA, dtype="float32")

                for attempt in range(1, RETRIES + 1):
                    try:
                        if src is None:
                            src = rasterio.open(url)
                        reproject(
                            source=rasterio.band(src, 1),
                            destination=out,
                            src_nodata=src.nodata,
                            dst_transform=window_transform(window, transform),
                            dst_crs="EPSG:4326",
                            dst_nodata=NODATA,
                            resampling=Resampling.average,
                        )
                        break
                    except Exception as e:
                        if src is not None:
                            src.close()
                            src = None
                        if attempt == RETRIES:
                            raise
                        print(f"  strip {idx} failed ({e}); retry {attempt}/{RETRIES - 1}")
                        time.sleep(RETRY_WAIT)

                valid = out != NODATA
                out[valid] /= divide_by
                if outside_border is not None:
                    out[outside_border[row_off:row_off + h]] = NODATA

                # write, close (flush to disk), then record progress
                with rasterio.open(partial, "r+") as dst:
                    dst.write(out, 1, window=window)
                done.add(idx)
                save_progress(progress, sig, done)
                print(f"  strip {len(done)}/{n_chunks}", end="\r", flush=True)
        finally:
            if src is not None:
                src.close()

    # finalize: tag, verify, rename
    with rasterio.open(partial, "r+") as dst:
        dst.update_tags(COMPLETE="yes", SIGNATURE=json.dumps(sig))
    os.replace(partial, out_path)
    progress.unlink(missing_ok=True)

    with rasterio.open(out_path) as src_f:
        data = src_f.read(1, masked=True)
        print(
            f"  wrote {out_path.relative_to(SCRIPT_DIR)}: "
            f"min={data.min():.2f} max={data.max():.2f} "
            f"mean={data.mean():.2f} valid={data.count():,}"
        )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    jobs = [(p, d, f) for p, f in LAYERS.items() for d in DEPTHS]
    failed = []
    skipped = 0

    print("\nControls: p = pause/resume, q = quit safely\n")
    with Keys() as keys:
        try:
            for prop, depth, divide_by in jobs:
                prop_dir = SCRIPT_DIR / prop
                prop_dir.mkdir(exist_ok=True)
                out_path = prop_dir / f"{prop}_{depth}_{STAT}.tif"

                if out_path.exists():
                    if is_valid_final(out_path, prop, depth):
                        print(f"OK (verified) {prop}/{out_path.name}")
                        skipped += 1
                        continue
                    print(f"Found invalid/incomplete {out_path.name}, re-downloading")
                    out_path.unlink()

                try:
                    download_file(prop, depth, divide_by, out_path, keys)
                except QuitRequested:
                    raise
                except Exception as e:
                    print(f"\nFAILED {prop} {depth}: {e} (progress kept, re-run to continue)")
                    failed.append(f"{prop} {depth}")
        except (QuitRequested, KeyboardInterrupt):
            print("\n\nStopped. Progress saved, re-run the script to continue.")
            return

    print(f"\nDone. {len(jobs) - len(failed)}/{len(jobs)} files complete "
          f"({skipped} already present).")
    if failed:
        print("Incomplete, re-run to retry:", ", ".join(failed))


if __name__ == "__main__":
    main()