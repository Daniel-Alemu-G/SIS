from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import os
from pathlib import Path
import re
from threading import Thread
from time import monotonic
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from PIL import Image

from app.geo.raster_sources import ObjectIdentity, RemoteRasterChecks, raster_options, raster_path
from app.geo.runtime import get_runtime


class RasterSourceTests(SimpleTestCase):
    def test_local_paths_and_s3_uris(self):
        self.assertEqual(raster_path("data/inputs/Road data/sample.tif"), Path("data/inputs/Road data/sample.tif").absolute())
        self.assertEqual(raster_path("s3://cvis-runtime/releases/v2/one%20band.tif"), "/vsis3/cvis-runtime/releases/v2/one band.tif")
        for uri in ("https://example.org/raster.tif", "s3://bucket", "s3://key@bucket/stack.tif",
                    "s3://bucket/../stack.tif", "s3://bucket/stack.tif?signature=placeholder"):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                raster_path(uri)

    @override_settings(R2_ENDPOINT_URL="http://example.org")
    def test_remote_endpoint_requires_https(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "Set R2_ENDPOINT_URL"):
            raster_options(raster_path("s3://cvis-runtime/stack.tif"))

    def test_remote_checks_cache_successes_and_failures(self):
        path = "/vsis3/cvis-runtime/releases/v2/stack.tif"
        identity = ObjectIdentity(300, '"release-1"')
        checks = RemoteRasterChecks({path: identity})
        with patch("app.geo.raster_sources.head_raster", side_effect=[identity, OSError("unavailable"), identity]) as head:
            with patch("app.geo.raster_sources.monotonic", return_value=100):
                self.assertTrue(checks.unchanged())
                self.assertTrue(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 1)
            with patch("app.geo.raster_sources.monotonic", return_value=116):
                self.assertFalse(checks.unchanged(cached=True))
                self.assertFalse(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 2)
            with patch("app.geo.raster_sources.monotonic", return_value=132):
                self.assertTrue(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 3)


@contextmanager
def range_server(objects):
    """A loopback S3 endpoint that never serves an unbounded or anonymous GET."""
    requests, etags, denied = [], {}, set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def object_request(self):
            def reject(status):
                requests.append((self.command, self.path, status, 0))
                self.send_error(status)

            auth = self.headers.get("Authorization", "")
            if not auth.startswith("AWS4-HMAC-SHA256 Credential=range-test/") or "/auto/s3/aws4_request" not in auth:
                return reject(403)
            path = objects.get(self.path)
            if path is None:
                return reject(404)
            size = path.stat().st_size
            if self.command == "HEAD":
                status, length = 200, size
            else:
                if self.path in denied:
                    return reject(403)
                span = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
                if not span:
                    return reject(400)
                start, end = int(span[1]), min(int(span[2]), size - 1)
                if not 0 <= start <= end:
                    return reject(416)
                status, length = 206, end + 1 - start
            requests.append((self.command, self.path, status, length if status == 206 else 0))
            self.send_response(status)
            self.send_header("ETag", etags.get(self.path, '"published"'))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if status == 206:
                with path.open("rb") as file:
                    file.seek(start)
                    while length:
                        block = file.read(min(length, 65536))
                        self.wfile.write(block)
                        length -= len(block)

        do_HEAD = do_GET = object_request

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests, etags, denied
        finally:
            server.shutdown()
            thread.join()


@skipUnless(os.environ.get("TEST_STACK_V2"), "set TEST_STACK_V2 to use the accepted rasters in the loopback S3 test")
@override_settings(SOIL_REQUESTS_PER_MINUTE=0, POSTGIS_ENABLED=False)
class PublishedRemoteRasterTests(SimpleTestCase):
    @contextmanager
    def remote_release(self, label):
        get_runtime.cache_clear()
        self.addCleanup(get_runtime.cache_clear)
        keys = {name: f"/cvis-runtime/releases/{label}/{name.lower()}.tif"
                for name in ("STACK_PATH", "DEM90_PATH", "SLOPE90_PATH")}
        objects = {key: Path(getattr(settings, name)) for name, key in keys.items()}
        refs = {name: f"s3:/{key}" for name, key in keys.items()}
        creds = {"AWS_ACCESS_KEY_ID": "range-test", "AWS_SECRET_ACCESS_KEY": "test-only-secret"}
        with range_server(objects) as (url, requests, etags, denied), patch.dict(os.environ, creds):
            os.environ.pop("AWS_SESSION_TOKEN", None)
            with override_settings(R2_ENDPOINT_URL=url, **refs):
                yield keys, objects, requests, etags, denied

    def test_range_only_startup_reports_and_low_zoom_tile(self):
        get_runtime.cache_clear()
        point = "/api/point/?lon=38.74&lat=9.03"
        tile = "/tiles/v2/soil_score_overall/5/19/15.png"
        local_point, local_tile = self.client.get(point), self.client.get(tile)
        self.assertEqual((local_point.status_code, local_tile.status_code), (200, 200))
        with Image.open(BytesIO(local_tile.content)) as image:
            self.assertIsNotNone(image.getchannel("A").getbbox())
        with self.remote_release("published") as (keys, objects, requests, etags, _):
            runtime = get_runtime()
            self.assertTrue(runtime.package.stack_path.startswith("/vsis3/"))
            for key, path in objects.items():
                self.assertIn(("HEAD", key, 200, 0), requests)
                self.assertLess(sum(n for _, obj, _, n in requests if obj == key), path.stat().st_size // 100)
            before_health = len(requests)
            self.assertEqual(self.client.get("/api/health/").status_code, 200)
            self.assertEqual(len(requests), before_health)

            before_tile = len(requests)
            self.assertEqual(self.client.get(tile).content, local_tile.content)
            tile_bytes = sum(n for _, _, _, n in requests[before_tile:])
            self.assertLess(tile_bytes, objects[keys["STACK_PATH"]].stat().st_size // 4)

            before_point = len(requests)
            self.assertEqual(self.client.get(point).json(), local_point.json())
            for key, path in objects.items():
                self.assertLess(sum(n for _, obj, _, n in requests[before_point:] if obj == key), path.stat().st_size // 10)
            raster_gets = [status for method, key, status, _ in requests if method == "GET" and key in objects]
            self.assertIn(206, raster_gets)
            self.assertEqual(set(raster_gets), {206}, requests)

            etags[keys["STACK_PATH"]] = '"replaced"'
            with patch("app.geo.raster_sources.monotonic", return_value=monotonic() + 16):
                self.assertEqual(self.client.get("/api/health/").status_code, 503)

            del objects[keys["DEM90_PATH"]]
            get_runtime.cache_clear()
            with self.assertRaisesMessage(ImproperlyConfigured, "Cannot inspect R2 raster"):
                get_runtime()

    def test_failed_range_read_returns_503(self):
        with self.remote_release("denied") as (keys, _, requests, _, denied):
            get_runtime()
            denied.add(keys["DEM90_PATH"])
            report = self.client.get("/api/point/?lon=38.74&lat=9.03")
            self.assertEqual(report.status_code, 503)
            self.assertEqual(report.json()["error"]["code"], "raster_unavailable")
            denied.add(keys["STACK_PATH"])
            tile = self.client.get("/tiles/v2/soil_score_overall/5/19/15.png")
            self.assertEqual(tile.status_code, 503)
            self.assertEqual(tile.json()["error"]["code"], "raster_unavailable")
            for name in ("STACK_PATH", "DEM90_PATH"):
                self.assertIn(("GET", keys[name], 403, 0), requests)
