from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import os
from pathlib import Path
import re
from threading import Thread
from time import monotonic
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from PIL import Image

from app.geo.raster_sources import raster_options, raster_path
from app.geo.runtime import get_runtime, read_json
from app.geo.storage import ObjectIdentity, RemoteObjectChecks, input_path


RASTER_SETTINGS = ("STACK_PATH", "DEM90_PATH", "SLOPE90_PATH")
METADATA_SETTINGS = ("MANIFEST_PATH", "WOREDA_LOOKUP_PATH", "LAYERS_PATH", "FACTOR_LABELS_PATH", "CROPS_META_PATH", "ATTRIBUTION_PATH")


class RasterSourceTests(SimpleTestCase):
    def test_local_paths_and_s3_uris(self):
        self.assertEqual(input_path("data/inputs/Road data/sample.tif"), Path("data/inputs/Road data/sample.tif").absolute())
        self.assertEqual(raster_path(input_path("s3://cvis-runtime/releases/v2/one%20band.tif")),
                         "/vsis3/cvis-runtime/releases/v2/one band.tif")
        for uri in ("https://example.org/raster.tif", "s3://bucket", "s3://key@bucket/stack.tif",
                    "s3://bucket/../stack.tif", "s3://bucket/stack.tif?signature=placeholder"):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                input_path(uri)

    @override_settings(R2_ENDPOINT_URL="http://example.org")
    def test_remote_endpoint_requires_https(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "Set R2_ENDPOINT_URL"):
            raster_options(raster_path(input_path("s3://cvis-runtime/stack.tif")))

    def test_remote_checks_cache_successes_and_failures(self):
        path = input_path("s3://cvis-runtime/releases/v2/stack.tif")
        identity = ObjectIdentity(300, '"release-1"')
        checks = RemoteObjectChecks({path: identity})
        with patch("app.geo.storage.head_object", side_effect=[identity, OSError("unavailable"), identity]) as head:
            with patch("app.geo.storage.monotonic", return_value=100):
                self.assertTrue(checks.unchanged())
                self.assertTrue(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 1)
            with patch("app.geo.storage.monotonic", return_value=116):
                self.assertFalse(checks.unchanged(cached=True))
                self.assertFalse(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 2)
            with patch("app.geo.storage.monotonic", return_value=132):
                self.assertTrue(checks.unchanged(cached=True))
                self.assertEqual(head.call_count, 3)


class RemoteMetadataTests(SimpleTestCase):
    def setUp(self):
        self.source = input_path("s3://cvis-runtime/releases/v2/manifest.json")
        patcher = patch("app.geo.storage._object_client")
        self.client_mock = patcher.start().return_value
        self.addCleanup(patcher.stop)

    def test_get_parses_json_and_records_the_object_identity(self):
        raw = b'{"stack_version": 2}'
        body = BytesIO(raw)
        self.client_mock.get_object.return_value = {"Body": body, "ContentLength": len(raw), "ETag": '"v2"'}
        identities = {}
        self.assertEqual(read_json(self.source, identities=identities), {"stack_version": 2})
        self.assertEqual(identities, {self.source: ObjectIdentity(len(raw), '"v2"')})
        self.client_mock.get_object.assert_called_once_with(Bucket="cvis-runtime", Key="releases/v2/manifest.json")
        self.assertTrue(body.closed)

    def test_large_object_is_closed_without_reading(self):
        body = Mock()
        self.client_mock.get_object.return_value = {"Body": body, "ContentLength": 1024 * 1024 + 1, "ETag": '"large"'}
        with self.assertRaisesMessage(OSError, "exceeds the 1 MiB limit"):
            read_json(self.source)
        body.read.assert_not_called()
        body.close.assert_called_once()

    def test_short_object_does_not_yield_partial_metadata(self):
        body = BytesIO(b'{}')
        self.client_mock.get_object.return_value = {"Body": body, "ContentLength": 5, "ETag": '"short"'}
        with self.assertRaisesMessage(OSError, "did not return its declared size"):
            read_json(self.source)
        self.assertTrue(body.closed)


@contextmanager
def range_server(objects, *, metadata_keys=()):
    """A loopback S3 endpoint that requires signing and ranges for TIFFs."""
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
                header = self.headers.get("Range", "")
                if self.path in metadata_keys and not header:
                    start = 0
                    status, length = 200, size
                else:
                    span = re.fullmatch(r"bytes=(\d+)-(\d+)", header)
                    if not span:
                        return reject(400)
                    start, end = int(span[1]), min(int(span[2]), size - 1)
                    if not 0 <= start <= end:
                        return reject(416)
                    status, length = 206, end + 1 - start
            requests.append((self.command, self.path, status, length if self.command == "GET" else 0))
            self.send_response(status)
            self.send_header("ETag", etags.get(self.path, '"published"'))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "GET":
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
    def remote_release(self, label, *, include_metadata=False):
        get_runtime.cache_clear()
        self.addCleanup(get_runtime.cache_clear)
        metadata_settings = METADATA_SETTINGS if include_metadata else ()
        paths = {name: Path(getattr(settings, name)) for name in (*RASTER_SETTINGS, *metadata_settings)}
        keys = {name: f"/cvis-runtime/releases/{label}/{path.name}" for name, path in paths.items()}
        objects = {key: paths[name] for name, key in keys.items()}
        refs = {name: f"s3:/{key}" for name, key in keys.items()}
        creds = {"AWS_ACCESS_KEY_ID": "range-test", "AWS_SECRET_ACCESS_KEY": "test-only-secret"}
        with range_server(objects, metadata_keys={keys[name] for name in metadata_settings}) as (url, requests, etags, denied), patch.dict(os.environ, creds):
            os.environ.pop("AWS_SESSION_TOKEN", None)
            with override_settings(R2_ENDPOINT_URL=url, **refs):
                yield keys, objects, requests, etags, denied

    def test_all_serving_data_can_load_from_r2(self):
        get_runtime.cache_clear()
        point = "/api/point/?lon=38.74&lat=9.03"
        tile = "/tiles/v2/soil_score_overall/5/19/15.png"
        local_point, local_tile = self.client.get(point), self.client.get(tile)
        self.assertEqual((local_point.status_code, local_tile.status_code), (200, 200))
        local_metadata = {url: self.client.get(url).json() for url in ("/api/meta/", "/api/layers/", "/api/crops/")}
        with Image.open(BytesIO(local_tile.content)) as image:
            self.assertIsNotNone(image.getchannel("A").getbbox())
        with self.remote_release("published", include_metadata=True) as (keys, objects, requests, etags, _):
            runtime = get_runtime()
            self.assertEqual(runtime.signatures, {})
            self.assertTrue(runtime.package.stack_path.startswith("/vsis3/"))
            raster_keys = {keys[name] for name in RASTER_SETTINGS}
            metadata_keys = {keys[name] for name in METADATA_SETTINGS}
            for key in raster_keys:
                self.assertIn(("HEAD", key, 200, 0), requests)
                self.assertLess(sum(n for _, obj, _, n in requests if obj == key), objects[key].stat().st_size // 100)
            for key in metadata_keys:
                self.assertIn(("HEAD", key, 200, 0), requests)
            before_health = len(requests)
            self.assertEqual(self.client.get("/api/health/").status_code, 200)
            self.assertEqual(len(requests), before_health)
            for url, expected in local_metadata.items():
                self.assertEqual(self.client.get(url).json(), expected)

            before_tile = len(requests)
            self.assertEqual(self.client.get(tile).content, local_tile.content)
            tile_bytes = sum(n for _, _, _, n in requests[before_tile:])
            self.assertLess(tile_bytes, objects[keys["STACK_PATH"]].stat().st_size // 4)

            before_point = len(requests)
            self.assertEqual(self.client.get(point).json(), local_point.json())
            for key in raster_keys:
                self.assertLess(sum(n for _, obj, _, n in requests[before_point:] if obj == key), objects[key].stat().st_size // 10)
            raster_gets = [status for method, key, status, _ in requests if method == "GET" and key in raster_keys]
            self.assertIn(206, raster_gets)
            self.assertEqual(set(raster_gets), {206}, requests)
            self.assertCountEqual([req for req in requests if req[0] == "GET" and req[1] in metadata_keys],
                                  [("GET", key, 200, objects[key].stat().st_size) for key in metadata_keys])

            etags[keys["LAYERS_PATH"]] = '"replaced"'
            before_refresh = len(requests)
            with patch("app.geo.storage.monotonic", return_value=monotonic() + 16):
                self.assertEqual(self.client.get("/api/health/").status_code, 503)
            self.assertIn(("HEAD", keys["LAYERS_PATH"], 200, 0), requests[before_refresh:])
            self.assertTrue(all(method == "HEAD" for method, *_ in requests[before_refresh:]))

            del objects[keys["MANIFEST_PATH"]]
            get_runtime.cache_clear()
            with self.assertRaisesMessage(ImproperlyConfigured, "Cannot read R2 object"):
                get_runtime()

    def test_failed_range_read_returns_503(self):
        with self.remote_release("denied") as (keys, objects, requests, _, denied):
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

            del objects[keys["DEM90_PATH"]]
            get_runtime.cache_clear()
            with self.assertRaisesMessage(ImproperlyConfigured, "Cannot inspect R2 object"):
                get_runtime()
