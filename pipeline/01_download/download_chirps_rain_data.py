#!/usr/bin/env python3
"""
Bulk-download CHIRPS v3.0 Africa monthly rainfall GeoTIFFs.

- Scrapes the directory index, so new months are picked up automatically
- Resumes partial downloads (HTTP Range) after network drops
- Retries with exponential backoff + jitter
- Verifies size against Content-Length before finalizing (atomic rename)
- Skips files that are already complete, so re-running is always safe

Usage:
    python download_chirps.py
    python download_chirps.py --years 15          # default: latest month and 15 years back
    python download_chirps.py --out data/chirps --years 10 --workers 4
"""
import argparse
import http.client
import random
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/monthly/africa/tifs/"
PATTERN = re.compile(r'href="(chirps-v3\.0\.(\d{4})\.(\d{2})\.tif)"')
UA = "chirps-bulk-downloader/1.0"
CHUNK = 1 << 20  # 1 MiB
TRANSIENT = (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError)


def open_url(url, headers=None, method="GET", timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def with_retries(fn, tries, label):
    for attempt in range(1, tries + 1):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404):  # not worth retrying
                raise
            err = e
        except TRANSIENT as e:
            err = e
        if attempt == tries:
            raise err
        delay = min(60, 2 ** attempt) + random.random()
        print(f"[retry {attempt}/{tries - 1}] {label}: {err!r} -> sleeping {delay:.1f}s", file=sys.stderr)
        time.sleep(delay)


def list_files(tries):
    def fetch():
        with open_url(BASE) as r:
            return r.read().decode("utf-8", "replace")

    html = with_retries(fetch, tries, "directory listing")
    return sorted({m.group(1): (int(m.group(2)), int(m.group(3))) for m in PATTERN.finditer(html)}.items())


def download(name, out_dir, tries):
    url, dest, part = BASE + name, out_dir / name, out_dir / (name + ".part")

    def attempt():
        with open_url(url, method="HEAD") as r:
            total = int(r.headers["Content-Length"])

        if dest.exists() and dest.stat().st_size == total:
            return "skipped"

        pos = part.stat().st_size if part.exists() else 0
        if pos > total:  # corrupt partial
            part.unlink()
            pos = 0

        if pos < total:
            headers = {"Range": f"bytes={pos}-"} if pos else {}
            with open_url(url, headers) as r:
                if pos and r.status != 206:  # server ignored Range -> restart
                    pos = 0
                with open(part, "ab" if pos else "wb") as f:
                    while chunk := r.read(CHUNK):
                        f.write(chunk)

        if part.stat().st_size != total:
            raise IOError(f"incomplete: {part.stat().st_size}/{total} bytes")

        part.replace(dest)
        return "downloaded"

    return with_retries(attempt, tries, name)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="chirps_v3_africa_monthly", help="output directory")
    p.add_argument("--years", type=int, default=15,
                   help="how many years back from the latest available month (inclusive)")
    p.add_argument("--workers", type=int, default=4, help="parallel downloads (be polite; 2-4 is plenty)")
    p.add_argument("--retries", type=int, default=8, help="attempts per file")
    args = p.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    listing = list_files(args.retries)
    if not listing:
        sys.exit("No CHIRPS files found in the directory listing.")
    idx = lambda ym: ym[0] * 12 + (ym[1] - 1)  # months since year 0
    latest = max((ym for _, ym in listing), key=idx)
    cutoff = idx(latest) - args.years * 12
    files = [n for n, ym in listing if idx(ym) >= cutoff]
    first = min((ym for n, ym in listing if n in files), key=idx)
    print(f"Latest: {latest[0]}.{latest[1]:02d} | range: {first[0]}.{first[1]:02d} -> {latest[0]}.{latest[1]:02d}")
    print(f"{len(files)} files to process -> {out_dir.resolve()}")

    done, failed = 0, []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(download, n, out_dir, args.retries): n for n in files}
        for fut in as_completed(futures):
            name = futures[fut]
            done += 1
            try:
                print(f"[{done}/{len(files)}] {fut.result():<10} {name}")
            except Exception as e:
                failed.append(name)
                print(f"[{done}/{len(files)}] FAILED     {name}: {e!r}", file=sys.stderr)

    if failed:
        print(f"\n{len(failed)} failed. Re-run the script to resume:\n  " + "\n  ".join(sorted(failed)), file=sys.stderr)
        sys.exit(1)
    print("All done.")



if __name__ == "__main__":
    main()
