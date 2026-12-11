"""Resolve serving rasters and inspect R2 objects without downloading them."""

from dataclasses import dataclass, field
from functools import lru_cache
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from urllib.parse import unquote, urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


RasterPath = Path | str  # A local Path or a GDAL /vsis3/ string, never a URL passed to Path.
_VSI_S3 = "/vsis3/"
_HEALTH_TTL = 15


def raster_path(value: str | Path) -> RasterPath:
    value = os.fspath(value)
    if not value.startswith("s3://"):
        if "://" in value:
            raise ValueError("expected a local path or an s3://bucket/key URI")
        return Path(value).absolute()
    uri = urlsplit(value)
    key = unquote(uri.path[1:], errors="strict")
    if (not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", uri.netloc)
            or "?" in value or "#" in value
            or any(part in {"", ".", ".."} for part in key.split("/"))
            or any(ord(char) < 32 or char == "\x7f" for char in value + key)):
        raise ValueError("expected an s3://bucket/key URI without credentials, query or fragment")
    return f"{_VSI_S3}{uri.netloc}/{key}"


def _endpoint():
    uri = urlsplit(settings.R2_ENDPOINT_URL or "")
    # Plain HTTP is allowed only for a loopback S3 test server.
    secure = uri.scheme == "https" or (uri.scheme == "http" and uri.hostname in {"127.0.0.1", "::1"})
    if not secure or not uri.hostname or "@" in uri.netloc or uri.path not in {"", "/"} or uri.query or uri.fragment:
        raise ImproperlyConfigured("Set R2_ENDPOINT_URL to the R2 S3 HTTPS endpoint without a bucket or key.")
    return uri


def raster_options(path: RasterPath) -> dict[str, str]:
    options = {"GDAL_PAM_ENABLED": "NO"}
    if isinstance(path, str) and path.startswith(_VSI_S3):
        endpoint = _endpoint()
        options.update(
            AWS_S3_ENDPOINT=endpoint.netloc,  # GDAL < 3.11 expects the host without a URL scheme.
            AWS_HTTPS="YES" if endpoint.scheme == "https" else "NO",
            AWS_DEFAULT_REGION="auto", AWS_VIRTUAL_HOSTING="FALSE", AWS_NO_SIGN_REQUEST="NO",
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_USE_HEAD="YES",
            CPL_VSIL_CURL_ALLOWED_FILENAME=path,  # Do not probe for external overviews or metadata sidecars.
            GDAL_HTTP_CONNECTTIMEOUT="2", GDAL_HTTP_TIMEOUT="5", GDAL_HTTP_MAX_RETRY="1", GDAL_HTTP_RETRY_DELAY="0.5",
        )
    return options


@lru_cache(maxsize=1)
def _r2_client(endpoint_url, pid):  # Keep SDK connections process-local if the web server forks.
    access_key, secret_key = os.environ.get("AWS_ACCESS_KEY_ID"), os.environ.get("AWS_SECRET_ACCESS_KEY")
    if not access_key or not secret_key:
        raise ImproperlyConfigured("Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY to read-only R2 S3 credentials.")
    return boto3.session.Session().client(
        "s3", endpoint_url=endpoint_url, region_name="auto",
        aws_access_key_id=access_key, aws_secret_access_key=secret_key,
        aws_session_token=os.environ.get("AWS_SESSION_TOKEN"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=2, read_timeout=5,
                      retries={"mode": "standard", "total_max_attempts": 1}),
    )


@dataclass(frozen=True)
class ObjectIdentity:
    size: int
    etag: str


def head_raster(path: str) -> ObjectIdentity:
    uri = _endpoint()
    bucket, key = path.removeprefix(_VSI_S3).split("/", 1)
    client = _r2_client(f"{uri.scheme}://{uri.netloc}", os.getpid())
    try:
        metadata = client.head_object(Bucket=bucket, Key=key)
    except (BotoCoreError, ClientError) as exc:
        reason = exc.response.get("Error", {}).get("Code", "S3 error") if isinstance(exc, ClientError) else type(exc).__name__
        raise OSError(f"Cannot inspect R2 raster s3://{bucket}/{key}: {reason}") from exc
    size, etag = metadata.get("ContentLength"), metadata.get("ETag")
    if type(size) is not int or size <= 0 or not etag:
        raise OSError(f"Missing size or ETag for R2 raster s3://{bucket}/{key}")
    if metadata.get("ContentEncoding", "identity") != "identity":
        raise OSError(f"Upload R2 raster s3://{bucket}/{key} without a Content-Encoding header")
    return ObjectIdentity(size, etag)


@dataclass
class RemoteRasterChecks:
    identities: dict[str, ObjectIdentity]
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _valid_until: float = field(default=0, init=False)
    _unchanged: bool = field(default=False, init=False)

    def unchanged(self, *, cached=False):
        if not self.identities:
            return True
        with self._lock:
            if not cached or monotonic() >= self._valid_until:
                try:
                    self._unchanged = all(head_raster(path) == old for path, old in self.identities.items())
                except OSError:
                    self._unchanged = False
                    if not cached:
                        raise
                self._valid_until = monotonic() + _HEALTH_TTL
            return self._unchanged
